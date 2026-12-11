# Task 3 review: Mode A, complete a Work Order from a carton (c3711fb..acbb87f)

Reviewer: read-only, spec compliance and code quality. Inputs: task-3-brief.md, task-3-report.md, the review diff, task-2 review and re-review, spec sections 4, 5 and 14, plan Global Constraints and Review Focus, ERPNext v16 and Frappe source on the bench, and the dev site's MariaDB settings.

## Verdicts

- **Spec compliance: PASS WITH FIXES.** Every brief interface and test point is present and tested. Spec points met: Mode A is refused when the Manufacturing serial switch is on; the carton code is the serial; the Work Order's FG warehouse wins; Held is used for No Work Order; the Mode B fallback works; and `work_order`, `warehouse` and `company` are written back. One anti-goal is not met under concurrency: two cartons for one Work Order can overshoot it and corrupt `produced_qty` (C1). The picker rule also needs tightening (I1).
- **Code quality: APPROVE WITH FIXES.** The refactor into `make_entry` / `make_manufacture` / `make_receipt` with the shared `finish_entry` and `posted_values` is clean. Mode B behaviour is unchanged. `work_order_problem` gives good messages. The test module is thorough. The Work Order lock does not do what its comment says (C1).

Counts: **Critical 1, Important 1, Minor 6.**

## Checks run

- `uv run pilot -b ssie frappe --site waorder.localhost run-tests --app ob_packstation`: **223 tests OK** (66 s), which matches the report.
- `uvx ruff check .`: all checks passed.
- Dev site after my run: 0 Stock Entries, 0 Work Orders, 0 BOMs, 0 Serial Nos, 0 Job Cards, 0 `PSP-*` items, workstations or operations, and 17 cartons. Manufacturing Settings still has the serial switch at 0 and the allowance at 0. Frappe's `rollback` clears `value_cache`, so the Manufacturing Settings values the tests set do not leak.
- Dev DB: **MariaDB 10.11.16, REPEATABLE-READ, `innodb_snapshot_isolation = OFF`.** Neither Frappe nor ERPNext sets another isolation level (grepped).

## Verified (no finding)

- **Exactly once still holds for Mode A.**
  - The carton is locked first and re-checked, and the Manufacture entry and the link are in one transaction.
  - I found no `db.commit()` or enqueue in `work_order.py`, `production_plan.py`, `job_card.py` or `stock_entry.py` on this path.
  - A failure rolls back to the savepoint, so it leaves no entry, no Serial No and no `produced_qty` change (tested for the serial switch, the missing transfer, Job Cards and over-production).
- **Lock order and deadlocks.** These are fine in themselves; C1 is about stale reads, not deadlocks.
  - Our order is Carton, then Work Order, then (inside ERPNext's submit) the Bin, SLE and Production Plan rows.
  - ERPNext's own `StockEntry.on_submit` runs `update_work_order` (a Work Order row write) before `update_stock_ledger` (Bins), so it is also Work Order before Bin. There is no inversion with a desk Manufacture entry for the same Work Order.
  - Our Stock Entry hooks take the Carton lock after ERPNext's Work Order write (desk submit or cancel of a carton's entry: Work Order, then Carton). A cycle would need `post_carton` to hold that same carton while posting. That cannot happen, because `post_carton` proceeds only when the carton has no `stock_entry`, and a carton whose entry is being submitted or cancelled has one. The amendment path links the carton at insert (Task 2), so Repost refuses before reaching the Work Order.
  - Real deadlocks and lock timeouts are re-raised and retried by the job runner (Task 2).
- **Serial / Manufacturing switch (focus 4).**
  - `validate_item_posting` runs before any entry is built, and `mode_a_blocked` reads with `cache=False`. The carton becomes Failed with `mode_a_message()`, with no entry and no Serial No (tested word for word).
  - The serial is set only for the Carton basis on a serial item, with `use_serial_batch_fields`. ERPNext's `set_serial_no_batch_for_finished_good` does nothing while the switch is off, so no series serial is ever made (tested: Serial No == carton code, in the FG warehouse).
- **No Work Order (focus 5).**
  - The message starts with "No Work Order". The sweeper queues only Pending and Failed cartons, so Held is never swept (tested a day later).
  - Repost and pin both take a carton out of Held. "Receive as finished goods" posts Mode B with `stock_mode_used = Receive Finished Goods`.
- **Semi-finished goods.** These Work Orders are excluded both in the picker query and in `work_order_problem`, so they can never be picked or pinned.
- **Quantity.** Pack = `pack_count x factor` and Piece = `qty x factor`, in stock UOM, passed to `make_stock_entry`, which is in the Work Order's stock UOM (spec 14.7). FG warehouse write-back is from the finished row.
- **`pin_work_order` (focus 3).**
  - It is whitelisted with POST only and guarded by `only_for("Pack Station Manager")`. Administrator bypasses this, and that is Frappe's own rule.
  - It takes a Carton row lock, so it serialises with a running job, and a pin after the posting refuses ("Pending, Held, Failed or Cancelled"; tested).
  - It requires `status == Closed` and no `stock_entry`.
  - The Work Order must be submitted, for the same item and the same company, open with quantity left, and not tracking semi-finished goods.
  - Only `work_order` changes, plus status, attempts and error for Held. It writes through `save_carton`, so Carton.validate's allow-list still applies.
  - The audit comment names the user and the previous status. A Manager still has no Carton write (tested).
- **Fixtures (focus 8).**
  - `test_stock_posting.py` changes only the class split into `PostingFixtures` + `TestStockPosting(PostingFixtures, IntegrationTestCase)`. No Task 2 test body or assertion changed.
  - The new class builds everything inside the test transaction. The cleanups run LIFO: drop the Manufacturing Settings cache, roll back, reset the user, drop the other caches.

## Findings

### Critical

**C1. The Work Order lock does not make concurrent cartons see each other: over-production past the allowance and a lost `produced_qty` update are possible.**
- Where: `make_manufacture`, `frappe.db.get_value("Work Order", work_order, "name", for_update=True)`, with the comment "so each sees what the last one produced". The report repeats the claim in concern 5.
- Why it fails:
  - The dev DB is MariaDB 10.11, REPEATABLE READ, `innodb_snapshot_isolation = OFF`.
  - InnoDB fixes a transaction's read view at its first non-locking read. In `post_carton` that happens long before the Work Order lock: `frappe.get_doc("Carton")`, the station and item reads, and `pick_work_order`'s own query on `tabWork Order`.
  - Carton B therefore picks W, builds its read view and blocks on W's row lock while carton A submits and commits. When B gets the lock, `SELECT ... FOR UPDATE` returns the current row. Every later plain read in B still sees the old snapshot:
    - `make_stock_entry`'s `frappe.get_doc("Work Order")`;
    - `check_duplicate_entry_for_work_order`, which sums the other entries;
    - above all, `update_work_order_qty` → `get_transferred_or_manufactured_qty`, the `SUM(transfer_qty)` of submitted Manufacture entries, which cannot see A's entry.
- Effect:
  - B's cumulative over-production check runs on a sum without A, so it can pass when A + B exceed `qty x (1 + allowance)`. Example: Work Order 10 with 9 made, two cartons of 1. Both post, and 11 are made against a cap of 10.
  - B then writes `db_set("produced_qty", stale_sum)`. That UPDATE is a current write, so it overwrites A's value. Example: A sets 10, B writes 10, but 11 were made. More generally, `produced_qty` loses A's carton until the next uncontended posting re-sums.
  - This is the "posted with the wrong quantity" anti-goal and Review Focus 1 and 2. It is not rare:
    - Every carton is its own job.
    - The sweeper queues up to 500 at once.
    - Two stations, or one station with more than one default worker, contend on the same Work Order.
  - With the lock, the interleaving is deterministic, not a narrow race. Each waiter is stale by construction.
- Fix (pick one, with a test):
  - (a) Recommended, smallest. After the `FOR UPDATE`, compare the locked row's `modified` with a plain read of the same row. ERPNext's `db_set` on `produced_qty` bumps `modified` on every Manufacture submit and cancel. On a mismatch, raise an error that `frappe.db.is_deadlocked` recognises, such as a `pymysql`/`MySQLdb` OperationalError with code 1020 (ER_CHECKREAD), or a small helper. `post_carton` re-raises it, and the job runner retries in a fresh transaction. A web Repost shows "try again". This is exactly what MariaDB 11.8+ does natively with `innodb_snapshot_isolation = ON`, and Frappe already treats 1020 as a deadlock (`mariadb/database.py:28`).
  - (b) Run the posting job's transaction at READ COMMITTED. That needs `SET TRANSACTION ISOLATION LEVEL READ COMMITTED` before the transaction's first statement. Repost calls `post_carton` inside an open web transaction, so (a) is simpler.
  - Test: with a second real connection (as Task 2's M3 test does), commit a change to a committed Work Order's `modified` after the test transaction has read it. `make_manufacture` must then raise the retryable error, not post. If no committed Work Order can exist on the dev site, unit-test the guard by patching the plain read, and cover the real race in Task 8.
  - Correct the code comment and the report's concern 5 either way.

### Important

**I1. Picker rule (the report's concern 1): the oldest Work Order with any quantity left but not enough room for the carton jams every retry. Recommend the exact rule below.**
- The concern is confirmed and slightly wider than reported:
  - It also applies to process loss and to draft entries (`auto_submit` off). With drafts, ERPNext's `check_duplicate_entry_for_work_order` counts drafts and refuses once drafts plus submitted entries reach `qty`. The picker ignores drafts, so with `auto_submit` off every later carton fails with "Stock Entries already created for Work Order W: <every draft name>", even when a newer Work Order is open.
  - A carton picked that way fails up to `max_attempts` and then stops, while a newer Work Order sits idle. A pin is the only way out.
- Exact rule, in stock UOM, with `p` = Manufacturing Settings `overproduction_percentage_for_work_order` and `need` = the carton's quantity (`stock_quantity x factor`):
  - `draft(W)` = SUM(`transfer_qty`) of finished rows (`is_finished_item = 1`) of Manufacture entries for W with docstatus 0.
  - Keep the current filters: docstatus 1, item, company, status Not Started or In Process, not tracking semi-finished goods.
  - Add both of these conditions (round to the Work Order `qty` precision):
    - `produced_qty + draft(W) < qty`. This is ERPNext's duplicate-entry rule, which ignores the allowance.
    - `qty x (1 + p/100) - produced_qty - process_loss_qty - draft(W) >= need`. This is `update_work_order_qty`'s rule (`qty + process loss` against `qty + allowance`).
  - Order by creation, then name, as now.
- If open Work Orders exist but none has room, make the carton **Failed** (not Held, and no Mode B fallback even with "Receive as finished goods": a Work Order is planned). Use a clear message, for example "No open Work Order for item X has room for N (oldest W has R left): raise it, create a new one or pin one". Failed means the sweeper's retries pick up a newer or raised Work Order by themselves. Keep Held for "no open Work Order at all" (spec 4).
- Pins use the same rule:
  - `work_order_problem` should take `need` and refuse a Work Order without room ("Work Order W has R left; the carton needs N").
  - At posting time, a pin without room falls back to the picker, just as a closed pin does now.
- For the Carton basis with allowance 0 and no drafts this is the same as the current `qty > produced_qty`, so nothing changes for the demo.
- Tests to add:
  - The oldest Work Order has 10 left and a newer one 48, with a 48 carton: it posts against the newer one.
  - None has room: Failed with the message.
  - `auto_submit` off: a second carton skips a Work Order saturated by drafts.
  - Also a sequential cumulative overshoot: the Work Order has 23 of 24 made and a 24-unit carton arrives. The existing over-production test only covers a single carton larger than the whole Work Order, which is `validate_finished_goods`. That check is per entry, not cumulative, so the report's description "refuses ... honours the allowance" overstates it. The cumulative guard is `update_work_order_qty` at submit.

### Minor

**M1. A Mode B posting can leave a stale `work_order` on the carton.**
- `make_receipt` does not clear `work_order`. In each case below, the Material Receipt carton keeps showing a Work Order it did not complete:
  - a carton pinned to W whose effective mode is Receive (pin does not check the mode);
  - a pinned W that closed while `if_no_work_order` is Receive;
  - a carton that once posted in Mode A, whose entry was cancelled, and that was then reposted after the mode changed or with no open Work Order and the fallback on.
- Later reports that group by `Carton.work_order` would be wrong.
- Fix: Mode B write-back sets `work_order = None` (the pin is still in the comment). Optionally, `pin_work_order` refuses when the carton's effective mode is not Complete Work Order.

**M2. Job Card Work Orders (focus 6): acceptable, with a doc note.**
- After `strip_html_tags` ERPNext's text reads "Row #1: Operation PSP Moulding is not completed for 1.0 qty of finished goods in Work Order MFG-WO-... Please update operation status via Job Card ...". That is understandable to a manager, and it names the Work Order and the Job Card.
- Failing (repostable after the Job Cards are updated) fits spec 9, which defers Job Cards.
- The real cost: the oldest such Work Order jams the item's cartons, the same pattern as I1.
- Document it, with the pin as the remedy. Optionally prefix the error with "Work Order W needs its Job Cards completed first: ".
- I would not make the picker skip these Work Orders silently.

**M3. The zero-cost message is misleading in Mode A.**
- A Manufacture FG row's rate is the raw-material cost. A zero rate means the BOM inputs have no valuation, but the carton says "Item has no valuation rate: <FG item>".
- Suggest a Mode A wording such as "Finished good X would be valued at zero: its raw materials have no valuation rate".
- The guard itself is right (no made-up cost, and the flag is ticked only after the rate resolves to 0).

**M4. A Draft Manufacture entry edited in the desk is accepted.** This is Task 2's parked M7, and it is more visible here: with `auto_submit` off a user can change `fg_completed_qty` or the Work Order on the draft. It is already parked; mention it in the docs.

**M5. Role asymmetry.** `pin_work_order` is Pack Station Manager only, as ruled, but `repost_carton` also admits System Manager. A System Manager without the Pack Station role can repost but not pin, yet can still set `work_order` on an unposted carton in the desk (report concern 3, verified in Carton.validate's allow-list logic). Either align `pin_work_order` with `repost_carton`, or note it in the docs. It is not a safety problem.

**M6. Small code points.**
- `pick_work_order` calls `carton_company(carton)`, which reloads settings and the station that `make_entry` already has. Pass `company` in.
- `work_order_problem` treats `produced_qty >= qty` as "not open", but a Work Order inside the allowance is still In Process. That is harmless, since ERPNext's duplicate-entry rule refuses there anyway; it is subsumed by I1's rule.

## Report concerns

| # | Concern | Review |
|---|---|---|
| 1 | Oldest Work Order too small jams retries | Confirmed and wider (drafts, process loss). Exact rule in I1. |
| 2 | No company filter when no company is known | Agree. Harmless on a single-company site. |
| 3 | Pin is Manager only; System Manager can edit in the desk | Verified (M5). |
| 4 | Pinning a Failed carton keeps it Failed | Agree. Sensible: the backoff applies and Repost exists. |
| 5 | Work Order row lock | **Not correct as stated:** serialised, but not visible under REPEATABLE READ (C1). Deadlock analysis is fine. |
| 6 | Job Card Work Orders | Acceptable (M2). Semi-finished goods are correctly excluded. |
| 7 | Trailer | As instructed. |
