# Final whole-branch review: ERPNext manufacturing integration

Date: 2026-12-10. Reviewer: final whole-branch pass (read-only; tests only).

- App `ob_packstation` e683259..a05821f (Tasks 1-8)
- Station 8c404ec..cf396f7 (Task 13 printer 2e8be9e + 9c38064, telemetry b2939ea, docs cf396f7)

## Verdict

**Ready to merge with 3 Important items to settle; 0 Critical.**
The money path, the status machine and the lock order hold up across tasks. I found no way to post a carton twice, no Posted carton with a cancelled entry, and no state that no action leaves.
The Important items are one permission/README contradiction (small fix), one operability gap that will hurt at 35 stations, and one open hardware fact that blocks the Pi upgrade.

## Checks run

| Check | Result |
|---|---|
| App tests (`run-tests --app ob_packstation`, site waorder.localhost) | 345 run, OK (85 s) |
| Station tests (`.venv/bin/pytest -q`) | 1228 passed (52 s) |
| ruff, app (station venv's ruff, app config) | All checks passed |
| ruff, station | All checks passed |
| App working tree after the run | clean |

Not done: no two-worker race on a live site (accepted ruling), no browser pass, no fresh-site install (reasoned from Frappe source instead, see "Migrate safety").

## Critical

None.

## Important

### I1. `pin_work_order` and `enable_stock_tracking` refuse a System Manager; README says they may
- `ob_packstation/stock_posting.py:960` and `:1110` use `frappe.only_for("Pack Station Manager")`. The other three manager actions use `MANAGER_ROLES` (`:853`, `:884`, `:1279`).
- README "Roles" table says System Manager may do "Everything above", which lists pin and Enable stock tracking.
- `frappe.only_for` lets only the user `Administrator` through by name; a role is otherwise required.
- **Failure:** a System Manager who is not Administrator and lacks the Pack Station Manager role opens a Pack Station, presses **Stock > Enable stock tracking** (the button is shown to anyone who can open the form, `pack_station.js`), confirms, and gets a bare "Not permitted". Same for the pin API. The dev site was reviewed as Administrator, so this never showed.
- **Fix:** use `MANAGER_ROLES` in both, or correct the README table and hide the button. One line each.

### I2. Held cartons, and Failed cartons past Max Attempts, can only be released one at a time
- Held is never swept (`sweep_pending`, `stock_posting.py:237-264`), by spec. Failed stops after `max_attempts` (5 tries, about 50 minutes of backoff). The only release is **Repost**, one carton per click, each a synchronous web request that posts a Stock Entry (`posting_exceptions.js`, Carton form). `post_existing_cartons` skips them on purpose. Nothing hooks Work Order submit.
- **Failure at 35 stations:** Complete Work Order mode; the item's Work Order reaches its quantity at 02:00. Every later carton is Held (or Failed "no room", then stuck after 50 minutes). The planner submits the next Work Order at 08:00. Several hundred cartons now need an individual Repost click each, and each click waits for an ERPNext Manufacture submit.
- This matches the approved spec, so it is not a defect in the build. It is the item most likely to bite in production.
- **Options:** a manager-only "Repost all" on Posting Exceptions that sets the filtered Held/Failed cartons Pending with attempts 0 and lets the sweeper post them (reuses `repost`'s checks, no new posting path); or a Work Order `on_submit` hook that returns that item's Held cartons to Pending.

### I3. Station: the documented Helett 3-across config does not start with the default head width
- `station/src/packstation/config.py:117-126` refuses a row wider than `label_head_width_mm` (default 104). The runbook's own H30C Pro sample (`docs/demo-runbook.md:407-412`) is a 111 mm row with `label_head_width_mm: 104`, so that sample fails at start. Three 35 mm labels alone are 105 mm.
- The runbook states this openly as an open conflict (`:415-422`) and says not to upgrade the Pi until it is settled. The fix round's check is real and correct; the open part is a hardware fact nobody has verified.
- **Failure:** the Pi is upgraded past 2e8be9e with the runbook's config; the station service exits with "Invalid configuration" and the line has no station.
- **Needed before any Pi upgrade:** read the H30C Pro's printable width (manual or SELFTEST page) and set `label_head_width_mm`, or move to 2 columns.
- Nit on the same check: it compares the page width, which includes the right margin (111 mm), not the last label's right edge (`cells_width_mm`, 110 mm). A 110.5 mm head would be refused although every label fits.

## Minor

App:
- **M1. Posting User is editable by Pack Station Manager** (`pack_station_settings.json`, no permlevel). A manager can make every entry run as, and be owned by, any user. Default is Administrator, so there is no gain in rights, only in attribution. Consider System Manager only.
- **M2. README "valued at the item's valuation rate" is narrower than ERPNext.** For a receipt ERPNext resolves: last stock ledger rate in the warehouse, then Item valuation rate, then Item standard rate, then a buying Item Price (`erpnext/stock/stock_ledger.py:2533-2541`). No cost is invented by the app, and zero is refused unless allowed. A finished good can still be valued at a buying price-list rate. Say so in the README.
- **M3. Side effects registered before a savepoint rollback survive it.** `post_carton` rolls back to its savepoint on a posting error (`stock_posting.py:297`) and then commits the Failed status. Any `after_commit` callback or queued job ERPNext registered during the failed submit still fires. I found none that harm; noted as a standing risk of the savepoint design.
- **M4. A voided carton that is Failed at Max Attempts stays in Posting Exceptions** until someone presses Repost (it then becomes Not Applicable) or Cancel posting. Not stuck, just noisy.
- **M5. `choice()` puts the raw filter value in its error** (`reports.py:66`). Frappe's `msgprint` cleans HTML, so no script runs; escape it anyway for consistency with `parse_date`.
- **M6. Cancel posting accepts Pending, but no screen offers it for Pending** (the report lists Failed and Held only). API only.
- **M7. BOM process loss with the Carton basis is untested.** ERPNext reduces the finished quantity by the BOM's process loss, so a serial carton (quantity 1) would become a fraction and fail with ERPNext's text. Document or test.
- **M8. A remembered cancelled entry cannot be deleted in ERPNext**: `Carton.cancelled_stock_entry` is a Link, so Frappe's link check blocks the delete. Harmless; worth one README line.
- **M9. Log noise:** Frappe logs "Not queueing job ... already in queue" at error level for every Pending carton whose job is still queued, on every sweep (`start_job` with `deduplicate=True`).
- **M10. Duplicates and dead code:**
  - Stock status colours are defined three times and disagree on Draft (orange in `carton.js` and `carton_list.js`, blue in `posting_exceptions.js`).
  - Manager roles are spelled in three JS files and one Python constant; status lists live in both `reports.py` and `stock_posting.py`.
  - `RETRY_MESSAGES["cancel"][StaleWorkOrder]` is unreachable (cancel never touches a Work Order).
  - `patches/create_roles.py` is redundant: Frappe creates the roles when it syncs the doctypes (below). Harmless.
- **M11. Workspace `modified` is "2026-12-10 10:00:00"**, later than the commit that wrote it. Harmless today.

Station:
- **M12. TSPL `GAP` default changed from `0,0` to `3 mm`** for every TSPL station, not only the Helett. A station on continuous paper must set `label_row_gap_mm: 0`. The runbook says so (`:458-460`); call it out in the upgrade notes too.
- **M13. A fault reported after the label leads to Retry, which can print the row twice.** The message warns ("the row may have printed partly"). Accepted behaviour; operators should know.
- **M14. The I-1 font test uses short figures only** ("13.500 kg", "300 pcs"). I probed the worst cases by hand (below) and the floor holds; adding them to the parametrize list would lock that in.

## Verified, no finding

### Cross-task integration (Tasks 2, 3, 4, 6, 7)
- **Lock order** is Carton, then Work Order, then ERPNext's rows, on every path: job, Repost, pin, cancel. `apply_label` locks the Carton only.
- **Stale snapshot guards** (`lock_carton`, `lock_work_order`) cover every entry point, including the web ones, which turn a retryable error into a plain "do it again" message and roll back whole.
- **Exactly once:** the entry and the carton link are written in one transaction behind the Carton lock; a killed worker leaves neither. A resend does not queue again. A failed `save_carton` after submit rolls the entry back with the savepoint.
- **Status machine**, every state has an exit:

| State | Leaves by |
|---|---|
| Not Applicable | new carton with posting on; Post existing cartons |
| Pending | job or sweeper; Cancel posting; void (becomes Not Applicable) |
| Draft | submit the entry (Posted); delete it (Pending) |
| Posted | cancel the entry (Cancelled) |
| Failed | sweeper below Max Attempts; Repost; Cancel posting |
| Held | Repost; pin; Cancel posting |
| Cancelled | Repost; amendment of its last cancelled entry |

- **Posted with a cancelled entry:** not reachable. `on_cancel` unlinks and sets Cancelled; if the Carton's own validation fails, `record` writes the values directly.
- **Repost after Cancel posting:** allowed and tested; attempts reset.
- **Sweeper against cancel:** the cancel waits on the job's lock and then sees the changed row; a job that runs after a cancel reads Cancelled and returns.
- **Amendments:** linked through `cancelled_stock_entry`, refused once the carton has another entry, including when the two race (validate runs again at submit). The double-cancel gap is the parked, documented limitation.
- **Label updates and the job:** `apply_label` writes label fields only, so it cannot overwrite stock fields with a stale copy.

### `get_settings()` reading the database
- One Singles query per call. Callers: `post_carton` (once per job), `enqueue_posting` (once per new carton), `sweep_pending`, the Carton form, Pack Station save, and the manager actions.
- **The 10-second config pull never calls it** (`api.py`). The pull's added cost for telemetry is one `get_value`, and the write is merged into the existing `last_seen` update.
- `post_existing_cartons` reads settings once per carton (up to 500 per call): about 2000 small queries per run in total. Fine; parked M5 of Task 7 already covers it.

### Money path
- No cost is invented: the row's zero-rate flag is ticked only when ERPNext resolved a zero rate and the station allows it; a rated item never posts at zero. I checked ERPNext's `set_basic_rate`: on insert it does not raise for a missing rate, so the app's own message is what the user sees.
- Serial is the carton code in both modes; only with the Carton basis. Pack and Piece need the item's own conversion row; the global fallback to 1 is not used; whole-number UOMs are checked.
- Complete Work Order uses ERPNext's builder and never passes the room ERPNext allows.

### Security
- All whitelisted methods added or changed: POST-only where they write, role-checked first, inputs validated (dates parsed, station checked to exist, telemetry allow-listed, reason required).
- XSS: every JS file escapes values put into HTML; report text cells are escaped server-side; Link cells go through Frappe's formatter; the print format escapes each value. Station text (skip reason, version, device states) is cleaned on the way in as well.
- SQL: reports use the query builder with parameters throughout; no string-built SQL.
- Permission rows: no delete on Carton for anyone; manager has no Carton write; PIN and badge fields stay at permlevel 1; reports, charts, workspace and icon carry the three roles.

### Migrate safety
- **Fresh install:** Frappe does not run patches on install, but `DocType.on_update` calls `make_module_and_roles`, which creates both roles from the permission rows (`frappe/core/doctype/doctype/doctype.py:545`). So roles exist on a fresh site without the patch.
- **Existing site:** new Carton columns carry their defaults, so old cartons read Not Applicable; indexes on `stock_status`, `stock_entry`, `cancelled_stock_entry` and `closed_at` are in the doctype file. The Stock Entry hooks cost one indexed lookup per submit, cancel or delete site-wide, and nothing on validate unless the entry is an amendment.
- Workspace, sidebar, dock, icon, cards, charts, reports and print format are standard records synced by name; the suite's re-import test passes.

### README "Stock posting" claims
Checked each against code. Accurate apart from I1 and M2.
- **Serial switch (asked specifically):** correct. `erpnext/stock/doctype/stock_settings/stock_settings.py:140-167` refuses to switch it off when a submitted Serial and Batch Bundle exists **or any Item has `has_serial_no` or `has_batch_no` set**. Two consequences worth knowing:
  - It becomes irreversible as soon as the first item is given serial numbers by Enable stock tracking, before any stock is posted.
  - Until then it can still be switched off. Switching it on alone is reversible.
- Also confirmed: defaults table, retry timing (5 minutes x attempts), 500-carton batches, report defaults (7 and 31 days), the 5000-row cap, the 5-minute online window, and that Held is never swept.

### Station
- **I-1 (legible partial labels): real.** I rendered the 35 x 25 mm label for 15- and 24-character codes, full and partial, with "149.990 kg", "10000 pcs", "12000 pcs" and "120 packs". Code, quantity, PARTIAL and weight stay at font 2 (20 dots) or larger in all 20 cases; the time and item name still print.
- **I-2 (head width, direction): real** and tested (default 104, refusal message, range, `DIRECTION 1` in the output). See I3 for the open hardware fact.
- **I-3 (runbook): real.** Gap 0 as continuous media, GAP mismatch as a cause of status 06, and the GAP change are all there.
- **Printer transport:** status before and after the label, late-byte drain, closed-connection handling and the channel check read correctly; every fault bit has a recovery hint.
- **Telemetry sender:** never stops the pull (any error is caught and logged by type only), sends only the four known values, and reads state without the service lock.

## Scale notes (35 stations)
- Config pull: about 3.5 requests a second in total, each a handful of indexed queries and one row update. No concern.
- Posting runs on the `default` queue, one job per carton. One worker handles it at expected volumes; if several workers post one item against one Work Order, expect `StaleWorkOrder` retries (up to 5, then the sweeper). Throughput drops, correctness holds.
- Reports are bounded by the `closed_at` and `stock_status` indexes and the 5000-row cap.
- The real scale risk is I2.
