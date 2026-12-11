# Task 3 review: close engine (commit 6c494e8 on c1e0b68)

Verified: `run-tests --module ob_packstation.tests.test_shift_close` -> 44 tests, OK (156 s).

## Verdict 1: spec compliance -- PASS (with one gap noted under Important I-3)

| Requirement | Result |
|---|---|
| Up-front validation before anything is created (input > 0 and >= output, BOM with "Weigh and Pack" on the line, operator Employees, stock items, station/run line, all named at once) | Met (`shift_close.close`, `item_plan`, `bom_problems`); tests prove nothing is created and the run stays Open |
| Allocation: given JSON must name every item and sum to input exactly; default proportional with remainder to largest | Met (`allocate`, `given_allocation`); unit and integration tests |
| Status machine Open -> Closed -> Posting -> Posted / Failed; Repost | Met (`close`, `post_steps`, `repost`; Posting re-queue for a dead worker) |
| Each created document recorded on the row and committed before the next step; retry resumes; no second WO/JC/transfer/SE | Met for the engine's own paths (creation and recording share one transaction, then commit). A Desk save can undo it, see I-1 |
| Cartons Posted with stock_entry only on success | Met: carton update is in the same transaction as the Manufacture submit |
| Failure text "<step> for item <item> failed: <msg>", cartons stay Awaiting | Met |
| Roles (Pack Station Manager / System Manager), posting_user via run_as | Met |
| Scrap row: Scrap type, zero rate, allow_zero_valuation_rate, only when positive | Met |
| Job Card one time log per operator with Employee; operator with no cartons of an item gets none | Met |
| Serial numbers = carton codes on the FG row | Met (`use_serial_batch_fields`, serial_no joined) |

## Verdict 2: code quality -- NOT YET (2 Important issues touch stock correctness, 1 Important operability gap)

The engine itself is careful: lock order run -> rows -> cartons, snapshot comparison after the lock (same technique as `lock_work_order`), document creation and row recording in one transaction, savepoint rollback on a business error, full rollback and re-run on deadlock/timeout, job id dedupe. I traced every crash point:

- After WO insert/submit, before commit: whole step rolls back (WO gone); retry makes it once. After commit: row has work_order, retry goes to Job Card. OK.
- After Job Card submit, before commit: rolled back; retry finds the same draft card (only one, docstatus < 2) and submits. If the card is submitted but the row not recorded (impossible in one transaction, but guarded anyway): `card.docstatus == 1` returns it. OK.
- After transfer, before Manufacture: transfer recorded; retry goes straight to Manufacture; covered by `test_a_failure_after_the_transfer...`. OK.
- After Manufacture submit, before cartons Posted: same transaction (`make_manufacture` writes the cartons before returning), so no window. OK.
- Worker killed mid-step: transaction aborted, run stuck in Posting, Repost re-queues as Posting. OK.
- Close pressed twice: serialised on the run row lock; second is refused "is Closed". OK.
- Late carton during close/posting: `assign_to_shift_run` locks the run by name and re-checks Open under the lock (`find_run_by_name`), so a carton never joins a Closed/Posting run; `locked_cartons` only takes Awaiting cartons; the cartons marked Posted are exactly the ones whose codes are the serials of the entry. OK.

### Critical

None.

### Important

**I-1. A Desk save of a Closed/Posting Shift Run can erase recorded documents and cause a second Work Order / second foil transfer.**
`shift_close.py:602` records each step with `frappe.db.set_value("Shift Run Item", ..., update_modified=False)`, so the parent Shift Run's `modified` does not move between steps. Frappe's `check_if_latest` compares only the parent's `modified`, and `update_child_table` writes every child field back with `db_update`. The run is writable by Pack Station Manager (`shift_run.json` permissions) and `line`, `shift`, `shift_date` stay editable after close; `ShiftRun.validate_closed_input` (`pack_station/doctype/shift_run/shift_run.py:18`) only guards `input_kg` and `input_kg_allocated`.
Scenario: supervisor opens the run while it is Posting (after the WO step committed), the job then records `job_card` and `material_transfer`; supervisor corrects `shift_date` and saves. The save passes the timestamp check and writes back the row with `material_transfer` empty. The next step (or a Repost after a later failure) calls `make_transfer` again: a second Material Transfer moves the allocated foil out of Stores a second time. Blanking `work_order` gives a second Work Order. Editing `line`/`shift_date` on a Posted run also changes `run_key`, so a later carton for that shift creates a fresh Open run for an old shift instead of being flagged late.
Fix: refuse any Desk save of a run whose stored status is not Open (or make `line/shift/shift_date/items` read-only server-side once not Open), and/or bump the parent's `modified` when a step records a document so stale forms are refused. Add a test that saves a stale copy of a Posting run.

**I-2. A given allocation below an item's own output posts more scrap than the run has (stock wrong, silently).**
`given_allocation` (`shift_close.py:265-289`) checks only "every item, each > 0, sum == input". `item_plan` then computes `scrap_kg = allocated - net_kg` per item (`:351`) and `make_manufacture` adds a scrap row only when it is positive (`:746`).
Scenario: items A and B each 10 kg out, input 22, supervisor allocates A 8 / B 14. Run scrap_kg = 2, but the entries post A: consume 8 kg foil for 10 kg of goods, no scrap row; B: scrap row 4 kg. Scrap stock is overstated by 2 kg and A's finished goods are under-costed; nothing refuses or warns. The Review Focus rule "input below output: refused (negative scrap)" holds for the run but not per item.
Fix: in `close`, refuse an allocation where any item's kg is below its net kg ("Item A gets 8 kg but packed 10 kg"), naming the item; add the test.

**I-3. ERPNext's overlap checks make normal multi-item runs fail half-posted, after documents exist (report concern 1).**
Per-item logs are first-to-last carton per operator (`operator_logs`, `:409`). An operator who switches items during a shift (A 08-10, B 10-12, A 12-14) gets A 08-14 and B 10-12: ERPNext refuses the second Job Card ("Employee ... is already working"). Two items packed at the same time on a capacity-1 Workstation fail likewise (the test documents it). Item 1 is then fully posted (WO, JC, transfer, Manufacture) and the run is Failed at item 2's Job Card; Repost cannot fix it unless master data changes, and for the employee case nothing short of code fixes it. This contradicts the task's principle "refused up front ... before anything is created" for a foreseeable, common floor situation.
Fix (this task or an explicit follow-up before Task 6): at close, detect overlapping time logs for the same employee across items, and item overlap beyond the line Workstation's production capacity, and refuse with a clear message before anything is created; better, build non-overlapping per-item windows. At minimum document the Workstation capacity requirement in Task 6.

**I-4. Cancelling the shift's Manufacture entry corrupts carton state (report concern 2); must be handled before the feature is used.**
`hooks.py:280` -> `stock_posting.on_stock_entry_cancel` (`stock_posting.py:1063`) uses `linked_carton`, which returns ONE carton by `stock_entry`. Cancel of a shift Manufacture entry for N cartons: one arbitrary carton becomes Cancelled with `stock_entry` cleared, the other N-1 stay Posted pointing at a cancelled entry, the Shift Run stays Posted naming it, the Work Order is back to In Process. Worse, `repost_carton` accepts the Cancelled carton (`REPOSTABLE`), `make_entry` routes Shift Close cartons to `shift_close_values`, the original run is not Open, so the carton is attached late to the current open run and is received again in the next shift's Manufacture with the next shift's foil (that shift's balance is distorted), while the N-1 others are lost to stock with no repost path. Amending the cancelled entry links only that one carton. This is the engine's own cancel hook acting wrongly on the engine's own documents, so it belongs to this task. Minimal fix: in the Stock Entry cancel path, detect a shift-close entry (`stock_mode_used = "Shift Close"` or a Shift Run Item row naming it) and either refuse the cancel with guidance, or reset all its cartons to Awaiting, clear the row's `stock_entry` and set the run Failed so Repost rebuilds the Manufacture entry. Same thought for a cancelled transfer/WO recorded on a row (Repost would trust the recorded name).

### Minor

- M-1 `shift_close.py:627` `fail()` writes Failed without lock or status check. Two jobs (dedupe bypassed, or a Repost of Posting while the first job is alive) take turns; the loser can exhaust `RETRIES` on StaleShiftRun and overwrite a run the winner just set Posted with "busy ... Repost it". Recoverable by Repost, but wrong. Lock the run and only fail Closed/Posting.
- M-2 `pack_station/doctype/carton/carton.py` `validate_shift_run_open` reads the run status with a plain read. A void that started before close commits waits on the carton row lock (held by `locked_cartons`) and then succeeds on a Closed run; `on_update` -> `refresh_totals` changes the closed run's row totals. Docs stay consistent (post re-reads cartons), but a closed run changed; if the void lands after the WO step the run fails on the qty check and the carton cannot be restored (run not Open). Use `for_update=True`.
- M-3 Default allocation gives 0 kg to an item whose cartons have net_kg 0 (`allocate`), passing close and failing at the transfer after WO and JC exist. Refuse at close.
- M-4 Job Card completed quantities are rounded per operator (`flt(log.qty, 6)`) while the WO qty is the rounded total; with non-integer UOM conversions the sum can differ from WO qty in the last digit and ERPNext refuses the Job Card. Compute the WO qty as the sum of the rounded operator quantities.
- M-5 Stock entries carry the job's posting date/time, not the shift's end; a run closed the next morning books consumption and receipt on the next day. Decide and document (or set `set_posting_time` to the shift end).
- M-6 Tests patch `commit` to a no-op and `rollback_transaction` to a savepoint rollback, so they cannot detect a missing commit between steps; the "recorded and committed before the next step" property is only proven by reading the code. Consider one test that asserts `commit` is called after each recorded field (mock call order).
- M-7 The BOM's own scrap/secondary items would be added by `make_stock_entry` in addition to the engine's scrap row; `bom_problems` does not refuse a BOM with scrap items.

### Checked and fine

Quantity per basis (Carton = 1 per carton with serials, Pack/Piece via `posting_conversion`, mixing a serial item with Pack/Piece refused by `item_posting_problem`); time logs clamped to the shift window, overnight shifts via `shift_span` from the shift's start date, zero-length logs accepted; `run_as(posting_user or "Administrator")` matches `stock_posting.py:289` and restores the session; whitelisted functions are POST-only with `frappe.only_for`; migration adds only nullable Link fields and bumps `modified`.
