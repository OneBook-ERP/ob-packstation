### Task 4: Enable stock tracking actions

**Files:** Modify `pack_station_item.py`, `pack_station_item.json`/form JS (`public/js` or doctype JS), `stock_posting.py`; Test: `ob_packstation/tests/test_enable_tracking.py`

**Interfaces:** Produces whitelisted POST `enable_stock_tracking(item: str) -> dict` (Pack Station Manager): sets `is_stock_item = 1` and, when the effective basis is Carton, `has_serial_no = 1`, refusing with the message "Item X has submitted <doctype> history; use a new item code" whenever ERPNext reports linked submitted documents or stock transactions; and `activate_serial_batch_setting(confirm: int) -> dict` (Pack Station Manager, POST, requires `confirm=1`) that switches Stock Settings "Activate Serial / Batch No for Item" on once.

- [ ] **Step 1: Tests (red first):** converts a fresh item; refuses an item with a submitted Sales Order (message names it); refuses an item with stock ledger entries for `has_serial_no`; refuses without `confirm`; a non-manager gets PermissionError; idempotent on an already-converted item.
- [ ] **Step 2: Implement; add the form button "Enable stock tracking" on Pack Station Item rows and a Settings button for the activation (with a confirmation dialog).**
- [ ] **Step 3: Apply to the three demo items** (Round 500ML T/T, Rect 750ML W/T, Aluminium 750ML) on `waorder.localhost` through the action, set their Pack Station Item `allow_zero_valuation_rate = 1`, enable posting on the dev site in Mode B, and record exactly what was changed in the task report.
- [ ] **Step 4: Verify** suite, ruff. **Step 5: Commit** `feat: enable stock tracking actions`.

