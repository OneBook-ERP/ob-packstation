### Task 2: Mode B posting engine

**Files:**
- Modify: `ob_packstation/stock_posting.py`, `api.py` (enqueue only), `hooks.py` (scheduler_events cron every 5 minutes, doc_events for Stock Entry)
- Test: `ob_packstation/tests/test_stock_posting.py`

**Interfaces:**
- Consumes Task 1 settings/helpers.
- Produces `enqueue_posting(code: str) -> None` (called after commit by `receive_carton` only when posting is enabled; sets `stock_status = Pending`), `post_carton(code: str) -> str` (returns resulting `stock_status`), `repost_carton(code: str) -> str` (whitelisted POST, Pack Station Manager, only from Failed/Held/Cancelled), `sweep_pending() -> int`, `stock_quantity(carton, basis) -> float` (Carton: 1; Pack: `pack_count`; Piece: `qty`; transaction UOM Nos/Pack/Piece with conversion factor), doc event handlers `on_stock_entry_submit/cancel/trash(doc, method)` updating the Carton (`Posted`, `Cancelled`, back to `Pending`/`Failed` on delete).

- [ ] **Step 1: Tests (red first):** with posting on and Mode B, receiving a carton creates one submitted Material Receipt into the target warehouse (station override beats default), with the Serial No named by the carton code (Carton basis, serial item) and `stock_status = Posted`; resending the same carton creates nothing; calling `post_carton` twice or concurrently (simulate by calling inside a savepoint after the first) creates one entry; Pack basis posts `pack_count` with correct conversion; zero valuation without the flag -> Failed with the exact message and no entry; with the flag -> posts; `auto_submit` off -> `Draft`, a second `post_carton` does not create another, submitting the draft turns the Carton `Posted`, cancelling the entry turns it `Cancelled`, deleting a draft returns it to `Pending`; a failure increments `stock_attempts`, retries by sweeper up to `max_attempts` then stays Failed; `receive_carton` reply and speed unchanged when posting is on and when the job raises; posting off -> `Not Applicable` and no job.
- [ ] **Step 2: Implement** with a row lock on the Carton (`SELECT ... FOR UPDATE`), re-check `stock_entry`, build the Stock Entry (`purpose` Material Receipt, remarks with carton code and station), use the Serial and Batch Bundle for explicit serials from the carton code, run as `posting_user` via `frappe.set_user`, enqueue with `enqueue_after_commit=True`, scheduler hook, error text trimmed into `stock_error`.
- [ ] **Step 3: Verify** whole suite, ruff, and one manual migrate run.
- [ ] **Step 4: Commit** `feat: post cartons as stock receipts (mode B)`.

