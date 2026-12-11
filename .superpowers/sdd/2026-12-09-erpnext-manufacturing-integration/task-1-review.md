# Task 1 review: settings, schema, roles, validation (e683259..ba9e6e4)

Reviewer: read-only. Code read at ba9e6e4 (working tree clean).

## Verdicts

- **Spec compliance: PASS** (no Critical; 1 Important, Minor items mostly hand-offs to later tasks)
- **Code quality: PASS** (no Critical; Important item is about the validation scope)

Counts: Critical 0, Important 1, Minor 7.

## Evidence

- `uv run pilot -b ssie frappe --site waorder.localhost run-tests --app ob_packstation`: **Ran 153 tests, OK** (130 baseline + 23 new).
- `uvx ruff check .`: **All checks passed.**
- Dev site, read-only queries: `tabCarton` stock_status = `Not Applicable` x17; roles `Pack Station Manager`, `Pack Station User` exist with desk_access 1; Pack Station Settings has no rows in `tabSingles` (never saved; `frappe.get_doc` falls back to JSON defaults via `new_doc`, see note M6). Migrate was not re-run (read-only review); the report's three clean runs and the DB state agree.

## Binding checks

| Check | Result |
|---|---|
| All six `stock_*` fields read_only (+ no_copy) | Yes (carton.json). Server side, a desk/API save changing any of them is refused by `validate_unchanged` (`changed_fields(before, STOCK_FIELDS)`). Tested for 5 of 6 (stock_entry not in the loop, M3). |
| `flags.stock_posting` server-only | Yes. `BaseDocument.update()` drops every key in `RESERVED_KEYWORDS` (includes `"flags"`, frappe/model/base_document.py:292, 1601), so `frappe.client.save/insert/set_value`, `/api/resource` and Data Import cannot set it. The app has no whitelisted Carton controller methods and no `run_doc_method` path. Only server code can set it. |
| Posting path limited to allow-list | Yes: with the flag set every value field outside `STOCK_POSTING_FIELDS` is compared (`data_fieldnames()` minus allow-list), and the IMMUTABLE/packs/label checks still run first. Tested (status, review_note, qty refused). |
| Earlier immutability (proof, packs, label, operator fields) | Intact: IMMUTABLE_FIELDS, IMMUTABLE_PACK_FIELDS, LABEL_FIELDS logic unchanged; label diff refactored into `changed_fields` with identical semantics; full suite green. |
| Messages | "Missing UOM conversion Piece for item X": exact. Serial and Mode A messages start with the brief's exact text and add a reason (tests match the prefix); acceptable. The fractional-conversion message is not fixed by the brief. |
| Serial only with Carton basis | Yes (`item_posting_problem`: Pack/Piece + has_serial_no refused; Carton allowed). |
| UOM conversion checks | Yes: item table then template's; global UOM Conversion Factor deliberately ignored (spec 5); stock UOM == basis UOM needs no row; fractional factor refused when stock UOM `must_be_whole_number`. |
| Mode A refused with MFG serial switch on | Yes, both in Settings (default_mode) and per row (`production_mode`), read with `cache=False`. |
| Roles idempotent, perms | Patch idempotent (tested twice). Fresh install: roles also created by DocType sync (`make_module_and_roles`, doctype.py:545). Manager: Settings/Pack Station/Pack Operator read+write+create, no delete; Pack Operator perm row is permlevel 0 only, so PIN/badge hashes (permlevel 1) stay hidden. Carton: Manager read/report/export/print, User read/report/print; nobody has Carton delete or write besides System Manager. |
| Migrate on 17 cartons / fresh install | Column default fills existing rows (17 x Not Applicable confirmed). New Pack Station Item columns default "Use Site Default"; `effective_*` also handle NULL. No after_migrate hook saves stations or settings, so new validation cannot fire during migrate. |
| Draft/Posted carton: status/work_order/warehouse/company locked in desk save | Implemented and consistent with spec 4 ("posted carton cannot be voided") and 14.5 (pin before posting). See M2 for the Cancelled/repost interaction. |

## Findings

### Important

**I1. Validation runs on every save, over every station and row, regardless of `enable_stock_posting`, disabled stations/rows, or whether anything relevant changed.** (`stock_posting.validate_station_items`, `PackStation.validate_stock_posting`)
- Pack Station Settings save: re-checks every station's default item and every row (including `enabled = 0` rows, disabled stations, disabled Items). Pack Station save: re-checks the default item and all rows.
- With the shipped defaults (Carton, Receive) only explicit row overrides are checked, so no existing data is blocked today (agreed with report concern 5). But state changed *outside* the app makes unrelated saves fail:
  - Someone with Manufacturing Settings access turns on "Make Serial No / Batch from Work Order": every Pack Station with a `Complete Work Order` row (or every station at all, if the site default is Complete) can no longer be saved, even to set `enabled = 0` or fix a tolerance, and Pack Station Settings cannot be saved even to turn posting off or change `max_attempts` until each offending row is changed.
  - An item gets `has_serial_no` while the site default basis is Pack/Piece: every station using that item (also as a retired, disabled row) blocks its own save and the settings save.
- This is stricter than spec 14.1/14.3/14.7 need: the posting job re-checks Mode A at run time (14.3), so the configuration-time check is a convenience, not the only guard.
- Suggested fix: in Settings, check only enabled stations and enabled rows (and skip disabled Items), and only when `default_mode`, `default_stock_basis` or `enable_stock_posting` changed (`has_value_changed`); in Pack Station, check the default item only when `item` changed and a row only when it is new or its `item/production_mode/stock_basis/enabled` changed (or when the station is re-enabled). Keep the runtime refusal in Task 2. Add a test: station with a Complete row, switch turned on, `station.enabled = 0; station.save()` succeeds.

### Minor

**M1. Carton insert does not reset stock fields.** `validate_unchanged` returns when `before is None`, so an insert carrying `stock_status = "Posted"` / `stock_entry` is stored as given. Only Administrator (implicit all-perms) and server code can insert Cartons; `receive_carton` builds the dict from `CARTON_FIELDS` and does not pass stock fields, so it is not reachable from the station. Cheap hardening: in `before_insert`/`validate` for new docs without `flags.stock_posting`, force the STOCK_FIELDS to their defaults.

**M2. Desk lock keys on `before.stock_entry`, not only status.** If Task 2 keeps the cancelled Stock Entry link on a `Cancelled` carton (traceability, spec 6), a manager can no longer re-pin `work_order`/`warehouse` before a Repost (spec 4 "may be Reposted", 14.5). Task 2 must either clear `stock_entry` on cancel/delete or this rule should key on `stock_status in ("Draft", "Posted")` only. Also, a desk void (`status`) is still allowed while `Pending`; Task 2's locked re-check must skip a carton voided meanwhile.

**M3. Test gaps.** `test_desk_save_cannot_change_stock_fields` omits `stock_entry`; the post-posting lock test covers `warehouse` and `status` but not `work_order`/`company` nor the `stock_entry`-set/status-not-posted branch; no test that a `flags` key in an API dict is ignored (e.g. `frappe.get_doc({..., "flags": {"stock_posting": 1}})` then a stock field change is refused). Add them so the security property is pinned.

**M4. Pack Station Manager has no write on Carton** (as the brief says) but spec 14.5 has a manager pin a Work Order on the Carton. Report concern 2; needs a ruling before Task 2 (grant write, guarded by immutability, or a whitelisted pin action).

**M5. Manager cannot set operator PINs/badges** (`set_pin`/`set_badge` are System Manager only) though spec 8 gives the Manager "operators". Report concern 3; ruling needed, not a Task 1 defect.

**M6. `default_target_warehouse` has no default** (spec 4: "Finished Goods - SPPI when present"); and Settings were never saved on the dev site, so `frappe.db.get_single_value("Pack Station Settings", ...)` returns None rather than the JSON default (`posting_user`, `max_attempts`, `auto_submit`). Task 2 must read through `get_settings()` only, and a setup step should fill the warehouse when it exists.

**M7. Fractional rule is conservative.** It refuses any fractional factor even when a full carton converts to a whole stock quantity (24 Piece x 0.25 = 6 Box, which ERPNext's `validate_uom_is_integer` on `transfer_qty` would accept). Defensible (partial cartons could produce fractions) and within 14.7's wording; note it so Task 2's quantity logic matches. Also `max_attempts = 0` is allowed (`non_negative`); define whether 0 means "no automatic retries".

## Not issues (checked)

- Frappe does not run child `validate` itself (document.py:1414 runs only the parent's), so `PackStation.validate` calling `row.validate()` is not a double run.
- `get_settings()` uses `get_cached_doc`; Single save clears the doc cache, and the Settings validator works on `self`, so a save validates the values being saved.
- Commit trailer "Claude Sonnet 5.5" follows the plan's Global Constraints.
