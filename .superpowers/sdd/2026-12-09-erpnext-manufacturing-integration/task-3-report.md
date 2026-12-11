# Task 3 report: Mode A (complete a Work Order from a carton)

Status: DONE_WITH_CONCERNS. Nothing was pushed.

## Commit

- ob_packstation `acbb87f` feat: complete work orders from cartons (mode A). Parent is c3711fb.

## Checks

| Check | Result |
|---|---|
| `run-tests --app ob_packstation` | 223 OK (was 204; 19 new tests in `tests/test_stock_posting_wo.py`) |
| `uvx ruff check .` | clean. `ruff format` was run only on the 3 touched .py files. |
| Schema | unchanged, so no migrate was needed. |
| Dev site after the tests | 0 Stock Entries, 0 Work Orders, 0 BOMs, 0 Serial Nos, 0 PSP-* items or workstations, 17 cartons. Manufacturing Settings last modified 2026-12-02 (untouched). Pack Station Settings never saved. The demo items were not touched, and the 8102 server was not restarted. |

## Test-first

- 18 tests were written first. Stubs for `pick_work_order` and `pin_work_order` raised NotImplementedError. All 18 were red for the right reason:
  - 6 hit NotImplementedError.
  - The rest saw the old placeholder: Held "Complete Work Order posting is not available yet" instead of Posted, Failed or Draft.
  - The Item, BOM, Work Order and stock fixtures already built cleanly at this point.
- After the implementation, 2 failed only because of the tests themselves:
  - I had guessed ERPNext's over-production text. The assertion now uses ERPNext's real message.
  - Frappe skips Version records in tests (`ignore_version = frappe.in_test`), so the pin test now checks the Comment instead.
  - A third fix was in a test fixture: the amended Work Order needed `docstatus = 0`.
- The two missing-transfer tests first asserted only that the carton was Failed. They now pin ERPNext's exact messages, which I printed from a run.
- **Never red:** `test_a_work_order_with_unfinished_job_cards_fails_with_erpnexts_message` was added after the implementation and passed on its first run.

## What was built (`stock_posting.py`)

- **`make_entry(carton, settings)`** replaces `make_receipt` as the job's builder.
  - It resolves station, row, mode and basis, then runs `validate_item_posting`. In Mode A that check also refuses when the Manufacturing Settings serial switch is on, with `mode_a_message()`, and the carton becomes Failed.
  - It checks the item is a stock item.
  - It then dispatches:
    - Complete Work Order with a Work Order: `make_manufacture`.
    - Complete Work Order without one: raises `HoldCarton("No Work Order: no open Work Order for item X in company Y")`, so the carton is **Held**. When `if_no_work_order` is "Receive as finished goods", it falls through to Mode B instead, with `stock_mode_used = Receive Finished Goods` and `work_order` left empty.
    - Otherwise: `make_receipt` (Mode B, unchanged in behaviour).
- **`pick_work_order(carton) -> str | None`**
  - Returns the carton's pinned `work_order` while it is still open for the carton's item and company.
  - Otherwise it returns the oldest open Work Order (by creation, then name) that meets all of these:
    - docstatus 1;
    - `production_item` is the carton's item;
    - status is Not Started or In Process;
    - `qty > produced_qty`;
    - `track_semi_finished_goods = 0`;
    - same company.
  - A pin that is no longer open falls back to the oldest open Work Order (tested).
- **`carton_company`**: the carton's own `company` if an earlier posting wrote it. Otherwise it is the company of the warehouse Mode B would use (the station's, else the site default). With neither, there is no company filter.
- **`work_order_problem(name, item, company)`**: shared by the picker and the pin. It gives a clear message for: not found, not submitted, a different item, a different company, semi-finished-goods tracking, and not open (it names the status and how much is made).
- **`make_manufacture(posting, work_order)`**
  - It locks the Work Order row (`for_update`), so cartons of one Work Order post one at a time. The lock order is always Carton, then Work Order.
  - It calls ERPNext's `make_stock_entry(work_order, "Manufacture", qty)` with qty in stock UOM: Carton = 1, Pack = `pack_count x factor`, Piece = `qty x factor`.
  - On the single finished-good row it sets the carton code as `serial_no` with `use_serial_batch_fields = 1` (Carton basis and a serial item, as in Task 2). ERPNext builds the Serial and Batch Bundle and the Serial No on submit. It also sets the remarks.
  - It inserts the entry, then runs the shared no-made-up-cost check on the finished-good row (`finish_entry`, the Task 2 rule), and submits when `auto_submit` is on.
  - It writes back `work_order`, `warehouse` (the Work Order's FG warehouse, from the row) and `company` (the entry's).
  - No pre-check of its own on quantities. ERPNext decides:
    - over-production and its allowance,
    - missing raw material,
    - job cards,
    - transfers.
  - Its error text goes into `stock_error` through the existing savepoint rollback.
- **`pin_work_order(carton, work_order)`**
  - Whitelisted, POST only, `frappe.only_for("Pack Station Manager")` (Administrator passes).
  - It locks the Carton row. It refuses unless the carton:
    - is Pending, Held, Failed or Cancelled, and has no `stock_entry`;
    - is Closed (not voided);
    - and the Work Order passes `work_order_problem`.
  - It writes `work_order` through the posting-flag path (`save_carton`, so Carton.validate allows only the posting fields) and adds a comment "Work Order X pinned by U (carton was S)".
  - A **Held** carton (while posting is on) goes back to Pending with 0 attempts and is queued after commit (`after_commit(partial(start_job, ...))`). A Failed or Cancelled carton keeps its status: the next sweeper retry or Repost uses the pin. Pending stays Pending.
  - Managers still have no write on Carton (tested with `has_permission`).
- **Refactor**: `get_station`, `receipt_warehouse`, `remarks`, `finish_entry` and `posted_values` are shared by both modes. Mode B's output is unchanged, and all 204 earlier tests pass.

### Held cartons (decision, documented in the `make_entry` docstring)

- There is no automatic pickup. The sweeper still queues only Pending and retryable Failed cartons (tested: a Held carton is not swept even a day later).
- A Held carton leaves Held only when:
  - a manager presses Repost (tested: it posts against a Work Order created later), or
  - a manager pins a Work Order (tested: it goes back to Pending, is queued after commit, and posts).
- Task 7's "Post existing cartons" can requeue Held cartons in bulk.

## ERPNext v16 facts checked in source (16.52.1)

- `work_order.make_stock_entry` (`work_order.py:3198`)
  - It reads the Work Order with `check_permission="read"`, so `posting_user` needs read access.
  - It sets `fg_completed_qty = qty`, `to_warehouse = fg_warehouse`, and `from_warehouse` = `source_warehouse` when `skip_transfer` is on and `from_wip_warehouse` is off, else WIP.
  - It runs `get_items()`, which adds the finished good to the FG warehouse with `is_finished_item = 1`, then `set_serial_no_batch_for_finished_good()`. That last step does nothing while "Make Serial No / Batch from Work Order" is off (`stock_entry.py:4857`).
  - It returns a dict, which we turn into a doc with `frappe.get_doc(...)`.
- Raw materials (`get_items`, `stock_entry.py:3456`)
  - The backflush basis comes from the BOM's `backflush_based_on`, else Manufacturing Settings.
  - "Material Transferred for Manufacture" without `skip_transfer` uses `add_transfered_raw_materials_in_items`. It takes rows pro rata from what was transferred to WIP, and with nothing transferred it adds no rows.
  - Otherwise the rows come from the BOM (`get_bom_raw_materials`) and are taken from the source or WIP warehouse.
- Refusals (all verified in tests)
  - **Nothing transferred, transfer-based BOM**: "At least one raw material item must be present in the stock entry for the type Manufacture".
  - **BOM backflush from WIP with nothing in WIP**: "3.0 units of Item PSP-RM needed in Warehouse PSP WIP - SPPI to complete this transaction."
  - **Over-production**: `validate_finished_goods` (`stock_entry.py:2610`) refuses at insert with "For quantity 48.0 should not be greater than allowed quantity 24.0". It honours `overproduction_percentage_for_work_order`, and a 100% allowance posts 48 against 24 (tested). `update_work_order_qty` repeats the check at submit.
  - **Operations without completed Job Cards**: `check_if_operations_completed` (`stock_entry.py:1476`): "Row #1: Operation PSP Moulding is not completed for 1.0 qty ... Job Card ...".
  - Once the Work Order's quantity is fully entered, `check_duplicate_entry_for_work_order` refuses a further entry. Our picker never selects such a Work Order.
- Serial: `validate_finished_good_serial_batch_for_work_order` and `load_items_from_bom`'s batch path act only when the Manufacturing switch is on, which we refuse first. With it off, the carton-code serial on the finished-good row goes through the same `make_bundle_using_old_serial_batch_fields` path as Task 2.
- Cancel: cancelling the Manufacture entry lowers `produced_qty` back to 0. The carton becomes Cancelled, and Repost makes a new entry that reuses the Serial No (tested).
- Draft: with `auto_submit` off, the Manufacture draft blocks a second entry, and submitting it in the desk turns the carton Posted (tested).

## Tests (`tests/test_stock_posting_wo.py`, 19)

- **Fixtures**
  - `test_stock_posting.py`'s fixtures moved into a `PostingFixtures` mixin. Its tests are unchanged.
  - The new class adds, all inside the test transaction and rolled back:
    - Stores, WIP and FG warehouses;
    - a raw-material item with 100 in stock at rate 2;
    - a submitted BOM (3 raw material per finished good);
    - Work Orders as needed;
    - Manufacturing Settings and Stock Settings values set to known values.
- **Coverage**
  - Oldest-open pick with the serial: skip_transfer, backflush from the source warehouse. The Work Order's FG warehouse wins over the station and site warehouses; `work_order`, `warehouse` and `company` are written back; `produced_qty` advances; 3 raw material are consumed.
  - Picker exclusions: draft, Stopped, Completed, and other-item Work Orders.
  - Pinned beats older; a pin that is no longer open falls back.
  - Transfer for manufacture with the raw material already in WIP: only the Manufacture entry is the carton's.
  - The missing-transfer variants, with ERPNext's messages.
  - Job Cards.
  - No Work Order gives Held, which is not swept, and Repost later posts.
  - Pinning a Held carton requeues it.
  - "Receive as finished goods" posts Mode B.
  - Serial switch on gives Failed with the exact refusal text, no entry and no serial.
  - Over-production gives Failed with ERPNext's text. After the Work Order is raised (cancel, then amend to 48), Repost posts.
  - Allowance lets it post.
  - Cancel and repost; draft and submit.
  - Pin refusals: draft, other item, not open, missing, a Posted carton, a Pack Station User.
  - A Manager can pin but has no write on Carton.

## Concerns

1. **The oldest Work Order with too little left blocks the queue for Pack and Piece cartons.**
   - The picker follows the spec ("quantity remaining" > 0). It does not check whether the carton fits.
   - Example: the oldest Work Order has 10 left and the carton is worth 48. The carton fails with ERPNext's text on every retry, even if a newer Work Order has room. A pin to the newer Work Order fixes it.
   - With the Carton basis (1 per carton) this cannot happen.
   - Alternative if you prefer: pick the oldest Work Order whose remaining quantity plus the allowance covers the carton.
2. **No Work Order company.** When neither `Carton.company` nor a Mode B warehouse (station or site default) is known, the picker does not filter by company. That is harmless on a single-company site (spec 3 non-goal).
3. **`pin_work_order` is Pack Station Manager only**, as ruled. A System Manager without that role is refused, but can still edit the Carton's `work_order` in the desk before posting: their write permission and Carton.validate allow it on an unposted carton.
4. **Pinning a Failed carton keeps it Failed.** It retries with the sweeper's backoff (or Repost). If its attempts are already exhausted, the manager must press Repost after pinning. Only Held is requeued automatically by a pin.
5. **Work Order row lock.**
   - `make_manufacture` locks the Work Order after the Carton (Carton, then Work Order), so concurrent cartons on one Work Order cannot both pass ERPNext's over-production check.
   - A desk user submitting a Manufacture entry for the same Work Order at that moment just waits.
   - Deadlocks and lock timeouts are re-raised, and the job runner retries them, as in Task 2.
6. **Job Card Work Orders.**
   - A Work Order with operations fails every carton until its Job Cards report completed quantity. That is ERPNext's rule (tested).
   - Work Orders with `track_semi_finished_goods` are never picked and cannot be pinned (ERPNext's builder drops `work_order` for them).
7. The commit trailer says Claude Sonnet 5.5 as instructed; the work was done by Opus 5.5.

## Fix round 1

Status: DONE_WITH_CONCERNS. New commit `b41326e` on top of acbb87f; nothing was amended or pushed. The suite now runs 233 tests, all OK (was 223, +10 tests; 2 existing tests were rewritten for the new rule). `ruff check` is clean, and `ruff format` was run only on the touched files. The dev site after the run: 0 Stock Entries, Work Orders, BOMs, Serial Nos and PSP-* items, 17 cartons, Manufacturing Settings untouched, Pack Station Settings never saved.

### C1: stale Work Order snapshot (Critical)

I chose the guard, not "lock first". Locking first is not provably correct: the transaction's snapshot is fixed at its first plain read, and that happens before we can know the Work Order (the carton itself, the station, and the picker's own query). Inside a job, Frappe may already have read before our code runs.

**`lock_work_order(name)`**, called by `make_manufacture` before ERPNext's builder:
- It reads `docstatus, status, qty, produced_qty, process_loss_qty, modified` with `FOR UPDATE` (the current row), then the same fields with a plain read (the snapshot).
- If they differ it raises `StaleWorkOrder`.

Why equal rows are enough:
- Every Manufacture submit or cancel rewrites `produced_qty` (`db_set`, which also bumps `modified`) on the Work Order row, and a transaction commits as a whole.
- So equal rows mean the snapshot already contains every committed Manufacture entry of that Work Order. That includes the `SUM(transfer_qty)` that ERPNext's `update_work_order_qty` and `check_duplicate_entry_for_work_order` read.
- The lock keeps the next carton out until we commit.
- The picker's room check ran on the same snapshot, so it was also current.
- Lock order is unchanged: Carton, then Work Order, then ERPNext's Bin and ledger rows.
- The docstring explains this, and the misleading "each sees what the last one produced" comment is gone.

**`StaleWorkOrder`** subclasses `frappe.RetryBackgroundJobError`, with `args = (1020, message)`. That way `frappe.db.is_deadlocked` recognises it, and `execute_job` rolls back and re-runs the job in a fresh transaction (up to 5 times). After that the carton is unchanged (Pending or Failed), so the sweeper retries it. A web Repost shows "Work Order W changed while this carton was being posted; post it again".

**Found while doing this (corrects Task 2's report):**
- Frappe's `db.sql` turns a deadlock into `frappe.QueryDeadlockError(e)`, and a lock wait timeout into `QueryTimeoutError(e)` (`database.py:277-281`). Their `args[0]` is the driver exception, so `frappe.db.is_deadlocked` returned False for them.
- `execute_job` only retries `frappe.db.InternalError` (pymysql maps 1213 to OperationalError) or `RetryBackgroundJobError` (`background_jobs.py:275-290`).
- So before this fix, a real deadlock was caught as an ordinary failure: a rollback to a savepoint that no longer existed. It was never retried by the job runner.
- New `is_retryable(error)` covers QueryDeadlockError, QueryTimeoutError, RetryBackgroundJobError and the raw driver codes. `post_carton` raises those as RetryBackgroundJobError without recording anything, and `record()` re-raises them.

**Tests**
- `TestWorkOrderSnapshot.test_a_work_order_changed_by_another_connection_is_detected` uses a genuine second MariaDB connection:
  - It inserts and commits a throwaway raw `tabWork Order` row (produced 9).
  - This connection takes its snapshot; `lock_work_order` passes.
  - The other connection commits produced 10. This connection's plain read still shows 9, which demonstrates the REPEATABLE READ hazard. `lock_work_order` then raises StaleWorkOrder.
  - Cleanup rolls back and deletes the row.
  - This is the only committed write in the suite, a row that never existed before, and the net change is nil (verified after the run).
- `test_a_carton_that_saw_the_work_order_before_another_carton_committed_retries` covers the full scenario:
  - Work Order qty 10, allowance 10%, 9 made.
  - Carton A posts the 10th.
  - Carton B runs with the view from before A committed. That view is injected by patching `work_order_snapshot` (and the pick).
  - B raises StaleWorkOrder (a RetryBackgroundJobError, recognised as a deadlock) and records nothing; the carton stays Pending.
  - The retry sees 10 made: the Work Order is Completed, so B is Held (No Work Order). `produced_qty` stays 10, with 2 Manufacture entries.
  - Note: a full two-worker race on real cartons needs committed Items, BOM, Work Order and stock on the shared dev site. I did not do that because of the no-dev-site-changes rule; it belongs in Task 8's end-to-end run.
- `test_deadlocks_and_lock_timeouts_are_handed_to_the_job_runner_for_a_retry`: QueryDeadlockError and QueryTimeoutError from the builder become RetryBackgroundJobError, and the carton stays Pending with 0 attempts.

### I1: picker rule (Important), exactly as written

- Values are in stock UOM:
  - `need` = basis quantity x factor;
  - `p` = `overproduction_percentage_for_work_order`;
  - `draft(W)` = SUM(`transfer_qty`) of finished rows of W's docstatus-0 Manufacture entries.
- A Work Order qualifies when both hold, rounded to the Work Order `qty` precision:
  - `produced + draft < qty`, and
  - `qty x (1 + p/100) - produced - process_loss - draft >= need`.
- The other filters are kept. The oldest qualifying Work Order wins (creation, then name).
- Open Work Orders exist but none has room: the carton is **Failed** with "No open Work Order for item X has room for N (oldest W has R left): raise it, create a new one or pin one". It is never Held and never received through the Mode B fallback (tested with the fallback on).
- No open Work Order at all: Held, as before.
- `work_order_problem(..., need)` refuses a pin without room: "Work Order W has R left; the carton needs N".
- At posting time, a pinned Work Order without room falls back to the picker.
- Tests:
  - a newer Work Order with room wins;
  - none has room;
  - drafts fill a Work Order (`auto_submit` off; the second carton goes to the second Work Order);
  - cumulative 23 of 24 then a 24-unit carton (Failed, "has 1 left");
  - a pin without room is refused, and a pin that lost its room falls back.
- The old over-production test now expects the no-room message, and still reposts once the Work Order is raised.

### Minor

- **M1**: Mode B write-back sets `work_order = None` (tested: a Mode A carton cancelled, then reposted in Mode B).
- **M3**: Mode A zero cost now says "Finished good X would be valued at zero: its raw materials have no valuation rate" (tested with a zero-rate raw material).
- **M2**: documented in the `make_entry` docstring: the oldest Work Order with Job Cards holds up the item's cartons until its Job Cards are completed or a manager pins another Work Order.
- **M5**: kept as ruled.

### Red and green

- Red before the code, for the right reason (10 new tests plus the 1 rewritten over-production test):
  - newer-with-room, none-has-room, drafts, 23/24 (this one hit ERPNext's submit-time `update_work_order_qty` message instead of ours), and the pin room refusal;
  - the stale-snapshot scenario ("StaleWorkOrder not raised");
  - the second-connection test (the snapshot showed 9 after the other connection committed 10; "StaleWorkOrder not raised");
  - deadlock hand-off ("RetryBackgroundJobError not raised");
  - M1 (the work_order stayed);
  - M3 (the old message).
- The stale-snapshot scenario test failed once after the code, because I had expected Failed. Once 10 are made, ERPNext marks the Work Order Completed, so the 11th carton is correctly Held. The assertion was fixed; the behaviour is per the rule.
- None of the new tests were green from the start.

### Concerns

1. **Concern 5 is corrected:** the Work Order lock alone never gave visibility. The guard now does, for submitted Manufacture entries. **Drafts are not covered:** a draft insert does not touch the Work Order row, so two workers with `auto_submit` off can each create a draft past the room. ERPNext then refuses the second at submit (desk, fresh read), so no stock is posted wrongly. Only an extra draft can exist.
2. **No genuine two-worker posting race** in tests. The guard is proven with a real second connection on a throwaway row, and the scenario with an injected stale view. The real race needs committed data and belongs in Task 8.
3. **Task 2's deadlock claim was wrong** (see C1). It is fixed for `post_carton` and `record`. The Stock Entry hooks still let QueryDeadlockError propagate, which is correct: the desk transaction fails as a whole.
4. Concerns 2, 3, 4, 6 and 7 from the first report stand. Concern 1 is resolved by I1.
