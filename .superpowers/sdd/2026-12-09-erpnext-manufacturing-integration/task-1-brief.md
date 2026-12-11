### Task 1: Settings, schema, roles, validation

**Files:**
- Create: `ob_packstation/pack_station/doctype/pack_station_settings/` (Single doctype), roles via `fixtures`-free patch `ob_packstation/patches/create_roles.py` + `patches.txt`
- Modify: `pack_station_item.json`, `pack_station.json`, `carton.json`, `carton.py`, `pack_station.py`, `pack_station_item.py`
- Test: `ob_packstation/tests/test_settings.py`

**Interfaces:**
- Produces `Pack Station Settings` fields: `enable_stock_posting` Check 0, `default_mode` Select (`Receive Finished Goods`|`Complete Work Order`) default Receive, `default_stock_basis` Select (`Carton`|`Pack`|`Piece`) default Carton, `default_target_warehouse` Link Warehouse, `auto_submit` Check 1, `if_no_work_order` Select (`Hold for review`|`Receive as finished goods`), `posting_user` Link User default Administrator, `max_attempts` Int 5. Helper `get_settings()` in `ob_packstation/stock_posting.py` (create the module with only this helper now).
- Pack Station Item: `production_mode` Select (`Use Site Default`, plus the two modes), `stock_basis` Select (`Use Site Default`|`Carton`|`Pack`|`Piece`), `allow_zero_valuation_rate` Check 0. Pack Station: `target_warehouse` Link, `workstation` Link, read-only telemetry `sync_pending` Int, `scale_state` Data, `printer_state` Data, `software_version` Data.
- Carton read-only fields: `stock_status` Select (`Not Applicable`|`Pending`|`Draft`|`Posted`|`Failed`|`Held`|`Cancelled`) default Not Applicable, `stock_entry` Link Stock Entry, `stock_mode_used` Data, `stock_error` Small Text, `stock_posted_at` Datetime, `stock_attempts` Int. Carton.validate allow-list gains these plus `work_order, warehouse, company`.
- `effective_mode(item_row, settings) -> str` and `effective_basis(item_row, settings) -> str` in `stock_posting.py`.

- [ ] **Step 1: Tests (red first):** settings default values; new fields are read-only and not editable through a desk save of Carton (immutability test extended: stock_status change by a normal save is refused, the allow-list change by the posting path works); Pack Station with telemetry fields still saves (modified not bumped is already covered, keep); Settings validation: serial tracking (`has_serial_no`) on an item whose effective basis is Pack/Piece is refused with the exact message "Serial tracking needs the Carton basis"; Pack/Piece basis refused when the item lacks a UOM Conversion for the posting UOM ("Missing UOM conversion Piece for item X") or when stock UOM must be whole and the conversion is fractional; Mode A refused when Manufacturing Settings `make_serial_no_batch_from_work_order` is on ("Turn off 'Make Serial No / Batch from Work Order'"); roles created idempotently; effective_mode/basis resolve Use Site Default.
- [ ] **Step 2: Implement** doctypes JSON, validators (Pack Station Item.validate and Pack Station Settings.validate calling shared functions in `stock_posting.py`), the roles patch with permissions (Manager: all on settings/station/operator/carton read, no carton delete; User: read carton and reports), migrate the dev site.
- [ ] **Step 3: Verify** full app suite green, ruff clean, migrate clean twice.
- [ ] **Step 4: Commit** `feat: pack station settings, stock fields and roles`.

