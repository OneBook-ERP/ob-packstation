# Task 1 report: settings, schema, roles, validation

Status: DONE_WITH_CONCERNS. Nothing pushed.

## Commit

- ob_packstation `ba9e6e4` feat: pack station settings, stock fields and roles (from e683259)

## Tests

| Check | Before | After |
|---|---|---|
| `run-tests --app ob_packstation` | 130 OK | 153 OK (+23 in `tests/test_settings.py`) |
| `uvx ruff check .` | clean | clean; `ruff format` run only on the 7 touched .py files |
| migrate on waorder.localhost | - | clean, run three times (no errors) |

Test-first: the module was first red on import (no `stock_posting`); with a stub module 21 of 23 were red for the right reasons (missing doctype, columns, fields, patch, validation not raised). Two passed from the start because they are guards that only save: `test_fractional_conversion_allowed_when_the_stock_uom_allows_fractions` and `test_piece_basis_where_piece_is_the_stock_uom_needs_no_conversion`.

## What was built

- **Pack Station Settings** (Single, track_changes): `enable_stock_posting` 0, `default_mode` Receive Finished Goods | Complete Work Order (default Receive), `default_stock_basis` Carton | Pack | Piece (Carton), `default_target_warehouse` Link Warehouse, `auto_submit` 1, `if_no_work_order` Hold for review | Receive as finished goods (Hold), `posting_user` Link User (Administrator), `max_attempts` 5. Permissions: System Manager and Pack Station Manager read/write.
- **Pack Station Item**: `production_mode` (Use Site Default + two modes), `stock_basis` (Use Site Default | Carton | Pack | Piece), `allow_zero_valuation_rate` Check 0.
- **Pack Station**: Stock section with `target_warehouse` (Link Warehouse, described as Mode B only) and `workstation` (Link Workstation); read-only telemetry `sync_pending` Int, `scale_state`, `printer_state`, `software_version` Data in a new "Station" section with api_user and last_seen.
- **Carton**: Stock section with read-only, no_copy `stock_status` (Not Applicable | Pending | Draft | Posted | Failed | Held | Cancelled, default Not Applicable, standard filter), `stock_entry` Link Stock Entry, `stock_mode_used`, `stock_error`, `stock_posted_at`, `stock_attempts`. The 17 existing dev cartons read Not Applicable after migrate.
- **Carton immutability** (`carton.py`):
  - Desk save: any change to the six stock fields is refused ("A closed carton cannot be changed: stock_status").
  - Posting path: a save with `carton.flags.stock_posting = True` may change only `STOCK_POSTING_FIELDS` (the six stock fields plus `work_order, warehouse, company`); any other value field changed in that save is refused. All earlier rules (proof, packs, label) still apply.
  - Added: once a carton is Draft/Posted or has a `stock_entry`, a desk save may no longer change `status` (no voiding a posted carton, spec 4), `work_order`, `warehouse` or `company`. Before that, a manager may still pin them (spec 14.5).
- **`ob_packstation/stock_posting.py`**: `get_settings()` (cached doc), `effective_mode(row, settings)`, `effective_basis(row, settings)` (row None = station's default item, which always uses the site default), `validate_item_posting`, `item_posting_problem`, `validate_station_items(settings)`, `validate_mode_a`, `posting_conversion`.
  - Messages: "Serial tracking needs the Carton basis: item X has serial numbers, so it cannot post by Pack"; "Missing UOM conversion Piece for item X"; "Stock UOM Box must be a whole number, but 1 Piece is 0.25 Box for item X: use the Carton basis or a whole-number conversion"; "Turn off 'Make Serial No / Batch from Work Order' in Manufacturing Settings to use Complete Work Order: ...".
  - Pack Station.validate checks the default item with the site defaults and calls each row's `validate()` (Frappe does not run child `validate` itself; verified in `frappe/model/document.py::_validate`).
  - Pack Station Settings.validate checks every station's default item and rows against the settings being saved, and lists every problem in one message (otherwise one bad dev item hid the rest).
- **Roles**: patch `ob_packstation.patches.create_roles` (post_model_sync) creates Pack Station Manager and Pack Station User idempotently with desk access. Permissions are in the doctype JSON: Manager read/write/create (no delete) on Settings, Pack Station, Pack Operator (level 0 only, hashes stay unreadable); Manager read/report/export/print on Carton; User read/report/print on Carton only. No role has Carton or Pack Station delete (existing test kept).

## ERPNext v16 facts checked in source

- `Manufacturing Settings.make_serial_no_batch_from_work_order` exists and drives `WorkOrder.create_serial_no_batch_no` (`manufacturing/doctype/work_order/work_order.py`). Read with `cache=False`. It is off (unset) on the dev site.
- `get_conversion_factor` (`stock/get_item_details.py`) reads the item's (or template's) UOM Conversion Detail, then falls back to the global UOM Conversion Factor and finally to 1.0. Our check deliberately accepts only the item/template table (spec 5), so a missing row is refused rather than posting 1:1.
- Stock Entry calls `validate_uom_is_integer("uom", "qty")` and `("stock_uom", "transfer_qty")`, using `UOM.must_be_whole_number`; our fractional rule uses the same flag on the stock UOM.
- Stock Settings "Activate Serial / Batch No for Item" is `enable_serial_and_batch_no_for_item`; not used in this task.
- Frappe auto-creates roles named in doctype permissions on sync (`make_module_and_roles`), so a fresh install gets the roles even though patches are not run on install.

## Concerns

1. Posting UOM names: the Pack and Piece bases post in UOMs literally named "Pack" and "Piece" (as the required message implies). Neither UOM exists on the dev site (only Box, Nos, ...). Tests create them inside the rolled-back transaction. Task 2 must use the same names, or a setting is needed.
2. Pack Station Manager has only read on Carton (as the brief says). Spec 14.5 has a manager pin a Work Order on the Carton before posting, which needs write; today only System Manager can. Either grant Manager write on Carton (immutability already guards everything else) or add a whitelisted "pin Work Order" action in the repost task.
3. Pack Station Manager cannot set operator PINs or badges: `set_pin` / `set_badge` are `frappe.only_for("System Manager")`. Spec 8 gives the Manager "operators"; I did not widen a credential method without a ruling.
4. `default_target_warehouse` has no default value. Spec 4 says "Finished Goods - SPPI when present"; a static JSON default would name a site-specific warehouse, so I left it empty. Task 2 (or a setup patch) should fill it when present, or Mode B refuses without a warehouse.
5. Validation runs whether or not `enable_stock_posting` is on, so a manager sees a bad override when configuring. With the shipped defaults (Carton, Receive) nothing is checked except explicit row overrides, so existing stations and all earlier tests are unaffected.
6. Settings saves in tests are rolled back and the cached settings doc is cleared in a cleanup, so no test value lingers in redis.
7. Commit trailer says Claude Sonnet 5.5 as instructed; the work was done by Opus 5.5.

## Fix round 1

Status: DONE. Commit `8eb7732` (new commit on ba9e6e4, not amended, not pushed). App suite: 169 OK (was 153, +16). `ruff check` clean; `ruff format` only on touched files. Migrate on waorder.localhost clean.

### Changes

- **I1 validation scope.**
  - `Pack Station`: no check when the station is disabled. The default item is checked only when the station is new or re-enabled, or the item changed. A row is checked only when it is enabled and is new, or when the station is re-enabled, or when one of `item, production_mode, stock_basis, allow_zero_valuation_rate, enabled` changed.
  - `Pack Station Settings`: stations are re-checked only when `default_mode` or `default_stock_basis` changed, or posting is turned ON. Turning posting off, `max_attempts` and the other fields never re-check. Only enabled stations and enabled rows are checked.
  - `item_posting_problem` skips disabled Items, including the Mode A check.
  - A Single that was never saved or only partly stored has no before-image during save, so the comparison now uses the defaults (Receive, Carton, posting off). Found by the test `test_a_partly_stored_settings_record_ignores_invalid_legacy_rows`.
- **M1.** `Carton.before_insert` forces `stock_status` Not Applicable, empty entry, mode, error and posted-at, and 0 attempts, whatever the payload or flags.
- **M7.** `max_attempts` below 1 is refused with "Max Attempts must be at least 1".
- **M3 tests.**
  - Desk save of `stock_entry` is refused.
  - On a Posted carton, a desk save of `work_order` or `company` is refused, and the same change through the posting path is accepted.
  - A `stock_entry` link with status Pending locks `warehouse`.
  - A `flags: {stock_posting: 1}` key sent through `frappe.client.save` is ignored, and the stock change is refused.

### Test-first

Red first, then green:
- the four "invalid sibling" saves: posting off, `max_attempts`, disabling a station, a tolerance change;
- a partly stored settings record;
- disabled rows and items are skipped (station save, and settings save);
- a new carton starts without stock;
- `max_attempts` at least 1.

Passed from the start (guards on behaviour that already held):
- `test_a_changed_row_is_still_checked`, `test_re_enabling_a_station_checks_its_rows`, `test_turning_posting_on_checks_enabled_stations`;
- `test_desk_save_cannot_set_a_stock_entry`, `test_a_stock_entry_link_locks_the_stock_context`, `test_a_flags_key_sent_through_the_api_is_ignored`;
- `test_work_order_and_company_change_through_the_posting_path_only_once_posted`. Its first run failed only because of the test itself: the new carton already takes the user's default company, and Frappe v16 checks links before `validate`. The test now sets `ignore_links` for the made-up Stock Entry and Work Order names.

### Notes carried forward (not implemented)

- M2: the desk lock keys on `stock_entry` as well as Draft/Posted. Task 3's `pin_work_order` uses the posting flag to re-pin after a Cancelled carton.
- Task 2 must read settings only through `get_settings()`. Raw `get_single_value` returns blanks on a never-saved or partly stored Single.
