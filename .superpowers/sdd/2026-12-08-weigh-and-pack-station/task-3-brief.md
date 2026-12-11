### Task 3: Station API: config, receive carton (idempotent), public lookup

**Files:**
- Create: `ob_packstation/api.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Produces (all whitelisted):
  - `get_station_config() -> dict` with `station_code`, `item`, `item_name`, `target_weight_grams`, `tolerance_grams`, `packs_per_carton`. Resolves the station from the calling user's Pack Station.
  - `receive_carton(carton: dict) -> dict` accepts the Carton payload (code, packs list, targets, closed_at, is_partial, reprint_count), returns `{"carton_code": ..., "created": bool}`. A second call with the same code returns `created: false` and changes nothing. Sets `received_at` to server time and updates the station's `last_seen`.
  - `lookup_carton(code: str) -> dict` allow-guest, read-only, returns only `carton_code`, `item_name`, `pack_count`, `total_weight_grams`, `closed_at`, `is_partial`, `status`. Unknown code returns `{}`.

- [ ] **Step 1: Tests**: `test_receive_carton_is_idempotent` (two identical calls, one record, second returns `created: False`), `test_station_cannot_post_for_another_station` (payload for a different station raises `PermissionError`), `test_lookup_exposes_no_pack_weights` (response keys are exactly the six listed), `test_lookup_unknown_code_returns_empty`, `test_get_station_config_returns_item_master_values`.
- [ ] **Step 2: Run to confirm FAIL.**
- [ ] **Step 3: Implement the three functions.** Idempotency via `frappe.db.exists("Carton", code)` guarded by catching `DuplicateEntryError` for the race.
- [ ] **Step 4: Run tests.** Expected: PASS. Also run `uv run ruff check` in the app. Expected: clean.
- [ ] **Step 5: Commit** `feat: station api with idempotent carton receive`.

---

## Part B: Station software (`/Users/harris/projects/frappe-box/station`)

