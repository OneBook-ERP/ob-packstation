# Task 3 re-review: fix round 1 (acbb87f..b41326e), concurrency lens

Reviewer: read-only, scoped to C1 and I1 from task-3-review.md. Inputs: the fix diff, the "Fix round 1" section of task-3-report.md, ERPNext 16.52.1 and Frappe 16.50.0 source on the bench, and the dev DB.

## Verdict

**C1 resolved. I1 resolved. No regression in Task 2.**

Counts: **Critical 0, Important 0, Minor 5.**

The residual the implementer reported (drafts are not covered by the guard when `auto_submit` is off) is **acceptable**. It can create an extra Draft entry, but never wrong posted stock, and closing it is cheap if wanted (see M-residual below).

## Checks run

- `uv run pilot -b ssie frappe --site waorder.localhost run-tests --app ob_packstation`: **233 tests OK** (63.7 s).
- `uvx ruff check .`: all checks passed.
- Dev DB after the run:
  - 0 Work Orders, and no `PSP-SNAPSHOT-TEST` row;
  - 0 Stock Entries, BOMs, Serial Nos, Job Cards and `PSP-*` items;
  - 17 cartons;
  - Manufacturing Settings has the allowance at 0 and the serial switch at 0;
  - the isolation level is REPEATABLE-READ.

## 1. Compare-after-lock guard: is it sufficient?

**Confirmed for submitted entries.** I searched ERPNext for a counterexample and found none.

The claim being tested: every path that changes what the posting depends on rewrites the Work Order parent row, and with it `modified`. `Document.db_set` defaults to `update_modified=True`, and a transaction commits as a whole.

How each path writes the Work Order row:

- **Manufacture submit/cancel.** `StockEntry.update_work_order` (stock_entry.py:2942) runs on both submit and cancel. With `fg_completed_qty` it calls `update_work_order_qty`, which writes:
  - `db_set("process_loss_qty")` through `set_process_loss_qty`;
  - `db_set(produced_qty / material_transferred_for_manufacturing / additional_transferred_qty)`.
  - `update_status` then rewrites `material_transferred_for_manufacturing` (`refresh_material_transferred_for_manufacturing`, unless `skip_transfer`) and `status` when it changes.
  - When the Work Order has no operations, `set_actual_dates` does `db_set({...})` every time.
- **Process loss.** It is written in the same call, and it is in `WORK_ORDER_STATE`.
- **Job Cards.** `JobCard.update_work_order` → `update_work_order_data` → `wo.save()` is a full parent write. The semi-finished `db_set("produced_qty")` path only applies to Work Orders that track semi-finished goods, and those are excluded.
- **Material transfers and consumption.** `material_transferred_*` is written via `db_set`. This matters for backflush "based on Material Transferred", and the guard covers it.
- **Stop / Close / Cancel / disassembly.** All write the row with `db_set("status")` or `db_set("disassembled_qty")`.
- **`qty`.** It is not `allow_on_submit` (only the dates and `batch_size` are), so it cannot change in place.
- **Writes that skip `modified`.** There are no raw `UPDATE tabWork Order` statements in erpnext, ob_waorder or ssie_core outside patches. Every `update_modified=False` write in work_order.py targets Stock Reservation Entries or child rows, never the Work Order parent.

Why equal rows are enough:

- The snapshot copy equals the locked current row. So no transaction that wrote this Work Order committed after the snapshot.
- Every relevant change writes that row in the same transaction. So the snapshot already holds every committed Manufacture, transfer, process loss and Job Card change for this Work Order.
- The `FOR UPDATE` lock keeps out later writers until we commit.
- A plain read after `FOR UPDATE` still comes from the read view. If no read view existed yet, it creates one now, which is current. Either way the comparison is sound.

Out of scope: raw-material stock shared between *different* Work Orders is guarded by ERPNext's own SLE/Bin locking reads (`get_previous_sle(for_update)`, stock_ledger.py:2101-2410). The Work Order guard does not and need not cover it.

## 2. Does the job actually retry?

**Yes, as claimed. This is Frappe 16.50.0 `execute_job` (background_jobs.py:239-298).**

- The handler catches `(frappe.db.InternalError, frappe.RetryBackgroundJobError)`. `StaleWorkOrder` and the wrapped deadlock and timeout errors are `RetryBackgroundJobError`.
- On a catch it runs `rollback(chain=True)` and checks `retry < 5`. If so it calls `frappe.destroy()`, sleeps `retry+1` s, then calls `execute_job(..., retry+1)`. For an async job that re-runs `frappe.init`/`connect`, so each attempt gets a new connection and transaction.
  - That gives **5 retries (6 runs), about 15 s of sleeps in total**.
- After the 5th retry, the `else` branch runs `log_error` and re-raises, and RQ marks the job failed.
  - The transaction was rolled back, so the carton is exactly as before: Pending stays Pending, and Failed keeps its old `stock_attempts` and `modified`.
  - `sweep_pending` re-queues every Pending carton, and every Failed carton that is due and under `max_attempts`.
  - `deduplicate=True` only blocks queued or started jobs, so a failed job does not block the requeue.
- A side note: the retry call does not pass `user`, so retries run as Administrator. `post_carton` sets the user itself (`run_as(posting_user)`), so there is no effect.
- The implementer's Task 2 correction is right. `db.sql` wraps 1213 and 1205 in `QueryDeadlockError` and `QueryTimeoutError` (database.py:277-281). Those are plain `Exception`s, and `is_deadlocked` cannot see their driver code, so before this fix a deadlock was recorded as an ordinary failure and never retried.

## 3. `is_retryable` and the deadlock/timeout path

**Confirmed:**

- `post_carton` re-raises before touching the database: there is no savepoint rollback and no `record`.
  - On a deadlock InnoDB has already rolled back the whole transaction.
  - On a 1205 timeout only the statement is rolled back, and `execute_job` rolls back the rest.
  - The carton is not marked Failed, and `stock_attempts` does not increase. This is tested for both error classes.
- There is no infinite loop:
  - within a job, at most 6 runs;
  - across sweeps, one job per carton every 5 min (see M5).
- With N workers on one Work Order, the waiters are stale by construction, so each round one carton wins and the others retry. That is wasted work but always progress.
- `StaleWorkOrder.args[0] == 1020`, and `frappe.db.is_deadlocked` returns True for it (tested). Its `str()` is the tuple form `(1020, '...')` (see M4).

## 4. Picker rule

**Matches the reviewer's formula exactly.**

- `room_left` returns 0 when `flt(produced + draft, p) >= flt(qty, p)`. This is ERPNext's `check_duplicate_entry_for_work_order` rule. Otherwise it returns `max(0, flt(qty*(1+allow/100) - produced - process_loss - draft, p))`. `work_order_room` requires `left >= need`.
  - Note: ERPNext's own duplicate check builds `"%s" * n` inside one placeholder group (stock_entry.py:1539), so it matches nothing when there are 2 or more other entries. Our rule is stricter than ERPNext in practice, which is the safe side.
- `draft_quantities` sums `transfer_qty` over finished rows (`is_finished_item = 1`) of docstatus-0 Manufacture entries, grouped by Work Order. The filters are kept, and the order is creation, then name.
- The rule is checked against the submit-time check `qty + process_loss > qty*(1+p)` (`update_work_order_qty`). With BOM process loss, the entry splits `need` into produced and loss, so the sum is still `need`. Consistent.
- When open Work Orders exist but none has room, `frappe.throw` raises before the `if_no_work_order` check. The carton is **Failed**, never Held and never received. This is tested with the fallback on.
  - When there is no open Work Order at all, the carton is still Held.
- A pin without room is refused by `work_order_problem(..., need)`. A pin that has lost its room by posting time falls back to the picker. Both are tested.
  - When `carton_need` cannot convert, the pin skips the room check. The posting then refuses on the conversion itself, which is fine.

## 5. Second-connection test

**Genuine and clean.**

- It opens a real second `get_db` connection.
- After the other connection's commit, the main connection still reads `produced_qty` 9. That demonstrates REPEATABLE READ on the live server.
- `lock_work_order` passes on an unchanged row and raises once the row has changed.
- Cleanup is LIFO:
  - `drop()` first rolls back the main connection, which releases its `FOR UPDATE` lock so the DELETE cannot block. It then deletes the row through `other` and commits.
  - Then `other.close`.
- `drop` is registered before the INSERT, so it also runs on any failure.
- If the process were killed in the middle, the leftover row would make the next run's INSERT fail once, and that run's cleanup deletes it. So the leak heals itself.
- The only effect on others: an `In Process` Work Order row with no item or company is visible on the shared DB for under a second. The picker can never match it.
- No other committed writes. After the run the counts above are back to the baseline.
- `test_a_carton_that_saw_the_work_order_before_another_carton_committed_retries` covers the end-to-end path with an injected stale snapshot. A real two-worker race on committed data is still owed to Task 8, as reported.

## 6. Task 2 behaviours

No regression:

- The suite is green.
- Mode B now writes `work_order = None`. That is allowed under the `stock_posting` flag, and it is a no-op for cartons that never had one.
- The deadlock path now actually retries, where before it silently recorded Failed.

## Findings

### Minor

**M1. The same stale-snapshot class applies to the Carton row (pre-existing Task 2 for void, newly reachable by pin).**
- What happens:
  - `post_carton` locks the carton with `get_value(..., for_update=True)` (current), then loads it with a plain `frappe.get_doc` (snapshot).
  - `get_settings()` runs first. On a cache miss its read of Singles fixes the snapshot *before* the carton lock.
  - If a pin or a desk void commits in that gap:
    - the job works from the old carton (`status` Closed, `work_order` unpinned);
    - `check_if_latest` does not catch it, because `load_doc_before_save` reads the same snapshot;
    - `save_carton` rewrites every column.
  - Result: a lost pin, or a voided carton posted and flipped back to Closed.
- Repost and pin have the same pattern inside a web request, where reads before the lock always exist. For example, pin can lose a concurrent Failed record (attempts and error).
- Why only Minor: the window is milliseconds and needs a concurrent manager action.
- Fix, the same pattern as C1:
  - after the lock, compare the locked `modified` with `carton.modified` from `get_doc`, and raise a retry error on a mismatch;
  - or load with `frappe.get_doc("Carton", code, for_update=True)`.

**M2. Lock order is inverted against ERPNext for Work Orders that have a Production Plan.**
- ERPNext 16.52 locks the Production Plan row *before* the Work Order. See `update_work_order` → `lock_plan_row` (stock_entry.py:2971), and `set_process_loss_qty`'s `for_update` on the Work Order, whose comment reads "Lock the plan row before any Work Order quantity update takes a row lock".
- `lock_work_order` takes the Work Order first, and ERPNext then takes the plan row inside our submit.
- Effect: a carton posting and a desk Manufacture or cancel on the same Work Order can deadlock.
  - If ours is the victim, it is retried.
  - If the desk user is the victim, they see an error.
  - There is no data harm.
- The first review's statement "no inversion with a desk Manufacture" does not hold for plan-linked Work Orders.
- Fix (optional): in `lock_work_order`, when the Work Order has a `production_plan`, call `ProductionPlanWorkOrderQuantities(pp).lock_plan_row(wo)` before the Work Order `FOR UPDATE`.

**M3. `record()` re-raises a retryable error unwrapped.**
- `QueryDeadlockError` and `QueryTimeoutError` from `record` (for example in the voided-carton branch, or while recording a failure) leave `post_carton` as is.
- `execute_job` treats them as generic exceptions: it rolls back, logs, and does no retry.
- No data harm: the carton is unchanged and the sweeper picks it up. But the report's statement that `record()` hands these to the job runner for a retry only half holds.
- Fix: `raise retry_error(error) from error` in `record` as well.

**M4. A web Repost does not show the friendly message.**
- `RetryBackgroundJobError` is a plain `Exception`, so `/api/method` returns a generic 500. The `exc_type` and traceback are shown only to users allowed tracebacks.
- `str(StaleWorkOrder)` is also `(1020, 'Work Order W changed ...')`.
- The report's claim that "A web Repost shows 'Work Order W changed...; post it again'" is therefore not accurate.
- The rollback is correct: Repost's Pending record and comment are discarded.
- Fix (optional): in `repost_carton`, catch `RetryBackgroundJobError` and `frappe.throw(_("... try again"))`, and give `StaleWorkOrder` a `__str__` that returns the message.

**M5. Persistent retryable errors are invisible on the carton.**
- A Pending carton that keeps hitting lock timeouts (for example a long transaction holding the Work Order or the carton) is re-run every sweep: 6 runs, about 15 s of sleeps, and one Error Log entry.
- Its `stock_attempts` never grows and `stock_error` stays empty, so a manager sees only "Pending".
- This is bounded, not a tight loop. Document it, or record the last retryable reason without counting an attempt.

### Residual: drafts outside the guard (`auto_submit` off)

**Acceptable:**

- Inserting a draft does not write the Work Order row. So two workers can each create a Draft for the last room, and one Draft is extra.
- No stock posts wrongly: the Draft's desk submit runs `update_work_order_qty` in a fresh transaction and refuses the overshoot.
- Until the extra Draft is deleted, `draft(W)` makes the picker treat W as fuller than it is.
- Cheap closure if wanted:
  - after `lock_work_order`, re-sum `draft_quantities` with a locking read (`.for_update()`) and re-check the room;
  - raise `StaleWorkOrder` if the result changed.
  - Every carton-made draft is inserted while the Work Order lock is held, so a locking read sees all committed ones.
- Either way, it belongs in the docs together with Task 2's parked M7.

## Report claims checked

| Claim | Status |
|---|---|
| Every Manufacture submit/cancel rewrites the Work Order row; equal rows are enough | Confirmed (section 1) |
| `execute_job` retries up to 5 times; afterwards the carton is unchanged and swept | Confirmed (section 2) |
| Deadlocks were not retried before (Task 2) | Confirmed |
| `record()` re-raises for the runner to retry | Partly: re-raised but not wrapped (M3) |
| A web Repost shows "Work Order W changed..." | Not accurate (M4) |
| Lock order Carton, Work Order, then ERPNext rows, without inversion | Not for plan-linked Work Orders (M2) |
| Picker rule exactly as written; Failed when none has room; pin rules | Confirmed (section 4) |
| Second-connection test is the only committed write and nets to nil | Confirmed (section 5) |
