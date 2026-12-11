# Final re-review: the final fix wave (I1, I2, I3)

Date: 2026-12-10. Scope: app `a05821f..7ab5de9` and station docs `328ad42` only. I read the code and ran tests; I changed nothing.

## Verdict

**Critical 0, Important 0, Minor 5.** I1 and I2 are fixed correctly and I3 is documented correctly. The suite passes with no regressions. Ready to merge. The Minor items are optional polish.

## Checks run

| Check | Result |
|---|---|
| `uv run pilot -b ssie frappe --site waorder.localhost run-tests --app ob_packstation` | **355 run, OK** (98.9 s), none skipped |
| `uvx ruff check .` (app) | All checks passed |
| `uvx ruff format --check` on the 5 touched .py files | already formatted |
| `node --check` on both touched JS files | OK |
| Station runbook config, run through `python -m packstation --config` | exits `Invalid configuration: the label row is 111 mm wide ... label_head_width_mm 104 mm`; loads with 111 |
| App working tree after the run | clean |

## (1) I1: roles: fixed

- `pin_work_order` (`stock_posting.py:960`) and `enable_stock_tracking` (`:1110`) now call `frappe.only_for(MANAGER_ROLES)`. That is the same tuple as `repost_carton`, `cancel_posting`, `post_existing_cartons` and `repost_all`. No `only_for("Pack Station Manager")` is left.
- Both endpoints are still `@frappe.whitelist(methods=["POST"])`, so a GET is refused.
- A Pack Station User is still refused. The earlier refusal tests pass.
- The new tests use a real non-Administrator System Manager without the Pack Station role. I checked that they assert the role is missing.
- JS (`pack_station.js`):
  - `frappe.user.has_role(TRACKING_ROLES)` takes an array (checked in `frappe/public/js/frappe/utils/user.js:84`).
  - The form button is added only for the two roles.
  - The row Button field is hidden through `grid.update_docfield_property(..., "hidden")`, a real Grid API (`grid.js`).
  - The roles match the server. Not tried in a browser.

## (2) I2: Repost all: correct and safe

- **Access:** POST only (tested through `is_valid_http_method` with a GET). `MANAGER_ROLES` is checked first. Refused while posting is off.
- **Status gate:** `stock_status` must be in `(HELD, FAILED)`. The query adds `stock_entry is not set`. `requeue()` checks both again under `lock_carton`. So Posted, Draft, Cancelled, Pending, Not Applicable and any carton with an entry cannot be revived. The refusal text escapes the value (tested with markup).
- **Bounded:** `limit=REPOST_ALL_LIMIT + 1` returns `{count, more}`. Oldest first by `closed_at`, with the index already noted by the final review.
- **Lock:** each carton goes through `lock_carton`, the same row lock and stale-snapshot guard as Repost and pin. A StaleCarton or deadlock anywhere in the batch is turned by `explain_retry` into a plain "post it again" message, and the whole request rolls back. A full rollback calls `after_commit.reset()` (`frappe/database/database.py:1203`), so nothing is queued for a rolled-back batch.
- **No double queue:** a requeued carton becomes Pending, so a second run does not select it (tested: second run queues nothing). `start_job` also deduplicates on job id.
- **Enqueue:** runs after commit through `after_commit(partial(start_job, code))`. `start_job` catches and logs every error, so redis trouble never reaches the caller and the sweeper picks the Pending carton up.
- **Filters:**
  - All go through `frappe.get_all` filter lists, which are parameterised. No string-built SQL.
  - The station must exist; an unknown one is refused with its name escaped (tested).
  - Dates go through `reports.day_range` (`parse_date` escapes bad input; max 366 days).
  - Date semantics match the Posting Exceptions report exactly: same `day_range(…, 30)`, same `closed_at` column, same station and item columns. What the manager sees filtered is what is released.
- **Audit:** one Info comment per carton: "Reposted with Repost all by <user> (was <status>)". It is tested. Both values are system-controlled (user id, status enum), so not escaping them is safe. Version history also records the status change through `record()`.
- **cancel_posting interaction:**
  - Cancel posting accepts Pending, so a manager can still cancel a requeued carton. The queued job then reads Cancelled and returns.
  - Repost all never selects Cancelled.
  - pin then Repost all: a pinned Held carton is already Pending and is not selected again.
- **Voided cartons (bonus):** a voided Held/Failed carton is requeued and then set to Not Applicable by `post_carton`. This clears the noise in old M4. Harmless.
- **`stock_attempts` reset to 0:** this is consistent with `repost()` and with pin on a Held carton. It cannot loop forever, and I judge it safe:
  - Nothing calls `repost_all` automatically. Each run needs a manager's click.
  - A permanently failing carton gets at most `max_attempts` further tries per click (about 50 minutes of 5/10/15/20-minute backoff by the sweeper), then stops at Failed again.
  - A Held carton with no Work Order costs one job per click and goes back to Held.
  - The worst case is 200 failing jobs per click. That is bounded and visible in Posting Exceptions.
- **JS:**
  - The confirm message escapes station, item, dates and status.
  - The count is a number, and the result uses `cint()`.
  - The button is added in `onload`, which `refresh_report` runs right after `page.clear_custom_actions()`. `clear_inner_toolbar` is the same container, so the button is never stacked. The code comment names `load_report`, but both paths clear the toolbar.
  - Changing Draft from blue to orange in `INDICATOR` matches `carton.js`, which settles M10's colour mismatch.

## (3) README: true to code and ERPNext

- **Serial switch:** matches `erpnext/stock/doctype/stock_settings/stock_settings.py:140-167`. ERPNext refuses to switch it off while a submitted Serial and Batch Bundle exists or any Item has `has_serial_no`/`has_batch_no`. Switching it on alone can be undone.
- **Valuation fallback:** matches `erpnext/stock/stock_ledger.py:2502-2541`. The order is the last ledger rate in the warehouse, then Item `valuation_rate`, then `standard_rate`, then a buying Item Price.
- **Roles:** the table and steps now match `MANAGER_ROLES` on every action. "Only these roles see the buttons" is true for the JS.
- **Repost all paragraph:** checked line by line. It is accurate: 200 per click, "more", Held or Failed only, filters applied, entries skipped, Pending not queued again, no Work Order hook.
- **Cancelled entry cannot be deleted:** true. `on_stock_entry_trash` looks only at `stock_entry`, not at `cancelled_stock_entry`. No `ignore_links_on_delete` hook exists, and `check_if_doc_is_linked` refuses when the linking Carton is not cancelled (`frappe/model/delete_doc.py:404-423`).
- **BOM process loss:** stated as untested, which is honest.

## (4) Runbook head width: accurate

- The runbook's own H30C Pro config makes a 111 mm row (margin 1 + pitch 37 + 37 + label 35 + margin 1; `cells_width_mm` 110).
- With `label_head_width_mm: 104` the station exits through `__main__.py:222` with `Invalid configuration: the label row is 111 mm wide …`. I reproduced this.
- With 111 it loads.
- "3 × 35 = 105 mm > 104" is true, as is the range of up to 120 mm. The upgrade warning at the top of "Install or upgrade" and the note "will not start" are both correct.
- The GAP bullet matches the final review's M12.

## Critical

None.

## Important

None.

## Minor

1. **Stale description on the row button.** `pack_station_item.json:93`, the `enable_stock_tracking` description, still ends "(Pack Station Manager)". It should mention System Manager too, to match I1.
2. **`repost_all` arguments have no type hints.** `station`, `item`, `from_date` and `to_date` take whatever the request sends. A manager posting a JSON list or dict as `item` gets a broader or erroring filter. This is not a privilege gain, since a manager may release all Held/Failed cartons anyway. Adding `str | None` hints makes Frappe validate the types, as `repost_carton(code: str)` already does. `post_existing_cartons` has the same pattern, so this is not new.
3. **Batch-wide retry on a single stale carton.** The 200 `FOR UPDATE` locks are held in one request. One StaleCarton or deadlock, for example from a Failed carton whose sweeper job commits during the batch, rolls back the whole batch with "The carton changed while posting - post it again". That is safe and a re-click works. The wording says "posting" where nothing was posted; a message for this action would be clearer.
4. **The cap is hard-coded in JS.** The confirm text has `200` written out, duplicating `REPOST_ALL_LIMIT`. This is the same kind of duplication as M10.
5. **One test depends on site data.** `test_a_carton_with_a_live_stock_entry_is_skipped` borrows any existing Stock Entry from the site, and skips if there is none; it ran here and was not skipped. `skipTest` also comes after the `set_value`. A fixture-made entry would make it self-contained.

Not reviewed: code untouched by this wave.
