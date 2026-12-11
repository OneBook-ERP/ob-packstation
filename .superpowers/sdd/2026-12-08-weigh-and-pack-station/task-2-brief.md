### Task 2: Doctypes Pack Station, Carton, Carton Pack

**Files:**
- Create: doctype folders `pack_station`, `carton`, `carton_pack` under the module.
- Test: `tests/test_doctypes.py`

**Interfaces:**
- Produces doctypes:
  - **Pack Station**: `station_code` (unique, short, used as code prefix), `item` (Link Item), `target_weight_grams` (Int), `tolerance_grams` (Int), `packs_per_carton` (Int), `api_user` (Link User), `last_seen` (Datetime), `enabled` (Check).
  - **Carton**: `carton_code` (unique, name), `station` (Link Pack Station), `item` (Link Item), `pack_count` (Int), `total_weight_grams` (Int), `target_weight_grams`, `tolerance_grams`, `is_partial` (Check), `closed_at` (Datetime, station time), `received_at` (Datetime, server time), `reprint_count` (Int), `status` (Select: Closed, Voided), optional `company`, `warehouse`, `batch_no`, `work_order`, child table `packs`.
  - **Carton Pack** (child): `sequence` (Int), `weight_grams` (Int), `weighed_at` (Datetime).

- [ ] **Step 1: Tests**: `test_carton_code_is_unique` (inserting two Cartons with the same code raises `DuplicateEntryError`), `test_carton_totals_match_packs` (total_weight_grams equals sum of pack weights, pack_count equals row count, enforced in `validate`).
- [ ] **Step 2: Run to confirm FAIL.**
- [ ] **Step 3: Define the three doctypes as above and add `Carton.validate` for the totals check.** Carton and Pack Station are not submittable.
- [ ] **Step 4: Run tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: pack station, carton and carton pack doctypes`.

