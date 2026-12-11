# Task 3 report: close engine

Status: DONE_WITH_CONCERNS. Commit 6c494e8. Tests: test_shift_close 44 OK; full suite 457 OK (413 existing + 44 new), dev site left clean.

TDD: tests/test_shift_close.py written first; the first run failed at import (`close_shift_run` not in shift_run). Then wired the whitelisted functions, fields and guards, migrated, and the module went green. Three tests added after (stuck Posting repost, empty allocation, overlapping items), each run green.

## Built
- `ob_packstation/shift_close.py` (new): `close` (validation, allocation, Open -> Closed, queue), `repost`, `allocate`, `item_plan` (all checks + quantities), `post_shift_run` (job), `post_steps`, step makers `make_work_order`, `submit_job_card`, `make_transfer`, `make_manufacture`, `lock_run` + `StaleShiftRun`, `close_action`/`repost_action` (role gate + explain_retry).
- `shift_run.py`: whitelisted POST `close_shift_run(name, input_kg, allocation=None) -> dict` and `repost_shift_run(name) -> str` (thin wrappers; MANAGER_ROLES = Pack Station Manager, System Manager).
- Shift Run Item: new field `material_transfer` (Link Stock Entry, read-only) so the transfer is recorded like the other three documents.
- Pack Station Settings: `foil_warehouse`, `wip_warehouse`, `fg_warehouse` (the dev site's Company has no default WIP/FG warehouses and there was no foil source default).
- Guards: Shift Run Desk save refuses changing input_kg or any input_kg_allocated once the run is not Open; Carton refuses void/restore while its Shift Run is not Open (otherwise refresh_totals would change a closed run's numbers between steps).
- JSON `modified` bumped (settings, shift_run_item); migrated.

## Flow
close_shift_run: role gate; posting must be on; lock run (compare-after-lock); status must be Open; input > 0; refresh_totals; input >= output kg; allocation; then every item's plan is checked and ALL problems are thrown together, before anything is written. Then allocations on the rows, input_kg, status Closed, totals refreshed (ratio/scrap), comment, job queued after commit (queue "long", job_id `ob_packstation_post_shift_run::<run>`, deduplicate).

post_shift_run(name): loop of steps. Each step: savepoint, lock run + item rows (FOR UPDATE, compared with plain snapshot -> StaleShiftRun, a RetryBackgroundJobError with 1020), Closed -> Posting (commit), then the next missing document of the first unfinished item in row order: work_order, job_card, material_transfer, stock_entry. The document is made as `posting_user` (run_as), its name written on the row, committed. Done -> Posted. Non-retryable error -> rollback to the step savepoint, run Failed with "<step> for item <item> failed: <msg>", committed; earlier documents stay recorded. Retryable (deadlock, lock timeout, Stale*) -> full rollback and the job runs the steps again, up to 3 times, then Failed "Another process was busy ... Repost it". Not Closed/Posting -> returns the status without doing anything (double queue, Open run). Posting turned off before the job -> Failed with the reason.

Steps (ERPNext facts from the spike honoured):
1. Work Order: production item, default BOM, BOM company, qty, skip_transfer 0, source/wip/fg warehouses, planned_start_date = first time log start; `set_required_items()` + `set_work_order_operations()` before insert; submit (ERPNext makes the Job Card).
2. Job Card: the only one of the WO (else refused); time_logs replaced by one per operator (employee, first..last carton time, completed_qty); save, submit. Sum = WO qty exactly (ERPNext requires completed + loss + pending == for_quantity, so cartons without an operator are refused up front).
3. Material Transfer for Manufacture: ERPNext's make_stock_entry, its single foil row set to the allocated kg (uom = stock uom, factor 1), foil warehouse -> WIP.
4. Manufacture: make_stock_entry; the single raw row = allocated kg from WIP; FG row `serial_no = "\n".join(carton codes)`, `use_serial_batch_fields = 1` (Task 1 finding); scrap row (scrap item, scrap warehouse, qty = allocated - item net kg when > 0, basic_rate 0, allow_zero_valuation_rate 1, secondary_item_type "Scrap"); refuses a zero-valued FG; submit; cartons set Posted with stock_entry, stock_mode_used "Shift Close", stock_posted_at, work_order, warehouse (FG), company. WO qty must still equal the cartons' quantity (else refused).
All four documents are always submitted (each next step needs the previous one submitted); Pack Station Settings auto_submit does not apply here.

## Decisions
- Quantity unit: the engine's stock basis per carton, in the item's stock UOM, exactly what the per-carton engine would post: Carton basis = 1 per carton; Pack = pack_count x UOM conversion; Piece = qty x conversion (computed per carton from its station's effective basis; stations' bases may differ). WO qty = sum; each operator's Job Card completed_qty = sum over their cartons of that item. Test: Pack basis item, 2 cartons of 2 packs of 24 -> WO 96 Nos, Job Card 48 + 48, no serials.
- Serials: a Carton-basis item must have serial numbers (refused otherwise: "items stock-tracked with serials"); Pack/Piece items cannot have them (existing item_posting_problem rule) and post without. 'Make Serial No / Batch from Work Order' on is refused (would replace carton codes).
- Foil: the BOM must have exactly one raw material, kept in Kg (stock UOM kg/kgs/kilogram). Source warehouse: BOM row source_warehouse, else BOM default_source_warehouse, else Settings `foil_warehouse`. WIP: Settings `wip_warehouse`, else Company default WIP. FG: BOM default_target_warehouse, else Settings `fg_warehouse`, else Company default FG. Scrap: Settings `scrap_warehouse`, else the WO FG warehouse; scrap item from `get_scrap_item()`. Once a WO exists, its BOM and warehouses are used for later steps.
- BOM check: item's default active submitted BOM; with_operations and exactly one operation "Weigh and Pack" on the run's line workstation (another operation would need its own Job Card).
- Up-front checks (all named at once): posting on; run Open; input > 0 and >= output kg; run has a line; every carton's station has a line; item exists, stock item, serial rule, UOM conversion; default BOM with the operation on the line; one Kg raw material; warehouses resolvable; every carton has an operator; every operator has an Employee; scrap item exists (when scrap > 0); enough foil in the foil warehouse (unless negative stock allowed); a valid allocation.
- Allocation: default proportional to net kg, rounded to 3 decimals, remainder to the item with the most output kg (first on a tie); a given `{item: kg}` (dict or JSON; "" / "{}" mean default) must name every item, each > 0, sum == input (3 decimals). Items with zero cartons get 0 and no documents.
- Time logs: first to last carton of that operator and item, clamped to the run's shift window (from Settings shifts): a late carton closed in an earlier shift counts from this shift's start, so it cannot overlap the earlier run's Job Card for the same workstation/employee. One carton -> a zero-length log.
- Repost: Failed -> Closed and queued; a Closed run (queue failed) is re-queued; a Posting run (worker died) is re-queued as Posting (job id dedupe stops a second copy while one is queued/running; two jobs would only take turns on the run lock). Open/Posted refused.
- Commits: per step via module `commit()`; tests patch it (and `rollback_transaction`) so everything stays in the rolled-back test transaction. Verified after the run: no Work Order, Job Card, Stock Entry, Shift Run, BOM, test Employee or PSP item left on the dev site.

## Tests (tests/test_shift_close.py, 44)
Fixtures: ShiftRunFixtures + WorkOrderFixtures; foil item in Kg with stock, scrap item, BOM with Weigh and Pack on the test line, two Employees and operators, capacity planning ON (as on the dev site).
- Happy path, 1 item, 2 operators overlapping: WO Completed (qty 4, planned start = first carton), Job Card submitted/Completed with 2 logs (employees, times, 2 + 2), transfer 4.6 kg Stores->WIP, one Manufacture (raw 4.6 from WIP, FG 4 with rate, scrap 0.6 Scrap zero rate in FG wh), foil WIP 0, Serial Nos in FG, cartons Posted with the entry; run 4.6/4/0.6/1.15; one of each document.
- Spec example at engine level: 2 cartons x 500 kg, input 1150 -> output 1000, scrap 150, ratio 1.15, variance 0, scrap row 150. Also pure allocate/balance check.
- Scrap warehouse from Settings; no scrap row when input == output.
- Two items with a given allocation (WO/JC/transfer per item, operator without cartons of an item has no log); two items default split summing exactly; remainder to the largest (unit).
- Refusals create nothing and leave the run Open (no WO/JC/SE): zero and negative input, input below output, operator without Employee, carton without operator, BOM without the operation, operation on another workstation, no default BOM, station without a line, run without a line, not a stock item, carton item without serials, not enough foil, all problems named at once, wrong allocation (sum, unknown item, missing item, zero, bad JSON), posting off, non-manager (close and repost).
- Double close refused ("is Closed"/"is Posted"); job run twice -> still one of each document; Open run not posted by the job.
- Forced failure after the transfer: run Failed with the reason and item, rows keep WO/JC/transfer, cartons Awaiting, foil sits in WIP; Repost -> Closed, error cleared; job resumes: same WO/JC/transfer, one Manufacture, WIP 0, cartons Posted. Failure at the Job Card keeps the WO, repost reuses it.
- Deadlock once -> retried in the job, one of each document; lasting lock timeout -> Failed "busy", rows kept. Stale snapshot -> StaleShiftRun (retryable). Posting turned off before the job -> Failed, nothing created. Stuck Posting -> Repost re-queues as Posting and it posts.
- Closed run: carton void refused; Desk edit of input kg / allocation refused. Late carton time log clamped to the shift start.
- Two items overlapping in time on a line with production capacity 1: ERPNext refuses the second Job Card ("overlapping"); run Failed, cartons kept; after raising the Workstation capacity to 3, Repost posts.

## Concerns
1. ERPNext overlap rules: two items of one run packed at the same time on a line Workstation with production capacity 1 fail at the second Job Card (test documents it; fix = set the line Workstation's production capacity to the number of stations, e.g. 3, for Task 6 / README). One operator packing two items in interleaved times also clashes on the employee check (Job Card "Employee ... is already working"), which capacity does not fix; the run fails with ERPNext's message and a Repost cannot help until the data changes. Would need a smarter time split (e.g. non-overlapping per-item windows) if this happens on the floor.
2. Cancelling a shift's Manufacture entry in ERPNext: the existing `on_stock_entry_cancel` hook finds ONE carton by stock_entry and marks only that one Cancelled; the others stay Posted pointing at a cancelled entry, and the Shift Run row still names it. Not handled in Task 3 (needs a Shift Close aware cancel path).
3. Cartons are written Posted with one bulk `frappe.db.set_value` (no Carton save, so no version rows per carton; modified is bumped).
4. Time per operator is first-to-last carton (zero for a single carton); idle gaps count (spec risk 2).
5. The job runs ERPNext's whole chain per item; large runs (thousands of cartons) make one big serial bundle; not load-tested. Queue "long", timeout 3600 s.
6. Browser check not done (no desk UI in this task; Task 5). New Settings fields appear in the form under the shift section.
7. Pre-existing ruff F821 in shift_run.get_shift_for annotation (Task 1) left as is.

## Review round 1 (I-1..I-4 + minors): commit 53be007, full suite 473 OK, dev site clean

TDD: 16 new or changed tests written first; the run failed 16 of 60, each for the expected reason (for example, ERPNext lets a Job Card be cancelled, so our refusal was needed). Then fixed. Module: 60 OK.

- **I-1 Desk saves.** `ShiftRun.validate` reads the stored row with a lock and refuses ANY save once the run is not Open: "Shift Run X is <status>: it can no longer be changed". That includes an unchanged save, because a stale form writes its old item rows back. Line, shift and date can never change ("cannot be changed"; set_only_once was already there). This replaces the narrower input-kg guard. The engine writes only with db.set_value, so it is unaffected. Test: a stale copy saved while Posting (status moved without bumping modified, as a recorded step does) is refused, and the job then finishes with one of each document.
- **I-2 Allocation below an item's output.** A given allocation is refused when any item gets less than its net kg ("Item A gets 8 kg of input but packed 10 kg: give each item at least its output"), before anything is created. The default split is now each item's output plus a proportional share of the scrap. The remainder goes to the largest item; a negative remainder is taken from the largest scrap shares and never goes below 0, so no item gets less than its output. `allocate` also refuses input < output itself. Tests: the reviewer's example (unit level and at close, nothing created); a guarantee test over six awkward cases; B 0.5 kg for 1 kg refused. M-3 is folded in: an item whose cartons weigh 0 kg is refused at close.
- **I-3 Overlapping time.**
  - (a) Time logs are built per operator over the whole run (all Closed cartons of the run, locked): stretches of consecutive cartons of one item. Each stretch runs from its first carton to the operator's first carton of the next stretch; the last one ends at its last carton, but lasts at least 1 minute (capped at the shift end) so no zero-length log exists. A zero-length log would trip ERPNext's inclusive overlap query against an adjacent log. Times are clamped to the shift window as before. An operator can therefore have several logs on one Job Card, and they never overlap for an employee.
  - (b) At close, `items_at_once` computes the most items with a log open at the same moment, matching ERPNext's own query. The close is refused if that exceeds the line Workstation's production_capacity: "Set Production Capacity of workstation L to at least N ...".
  - DEVIATION from the brief: I count distinct ITEMS (Job Cards), not operators' logs. ERPNext's workstation check excludes logs of the same Job Card and merges per card, so two operators on one item at once are accepted with capacity 1. The spike and the happy-path test prove this. Counting operators would refuse the normal one-item, three-station case on the dev site (capacity 1).
  - (c) Neither cause can fail a run half-posted any more.
  - Tests: one operator switching A/B/A posts with capacity 1, with the expected logs; a single last carton gets 07:30-07:31; two items at once with capacity 1 are refused up front and nothing is created; with capacity 3 it posts.
  - M-4 is folded in: per-log quantities are rounded to the Job Card precision and the Work Order qty is their sum.
- **I-4 Cancelling the run's documents** (all handled, none refused except as listed):
  - Manufacture entry cancelled: `shift_close.on_stock_entry_cancel` runs first from `stock_posting.on_stock_entry_cancel`. It clears the row's stock_entry and resets ALL cartons of the entry to Awaiting Shift Close (run kept, stock_entry cleared, cancelled_stock_entry set, posted_at cleared, error noted). The run becomes Failed with "Manufacture entry X was cancelled by U: its cartons are Awaiting Shift Close again; Repost to rebuild it". Repost then makes only a new Manufacture entry on the same Work Order, Job Card and transfer, reusing the same serial numbers (test: same WO/JC/transfer, one live Manufacture, FG 4, WIP foil 0, Serial Nos back in FG, cartons Posted with the new entry).
  - Amending a run's cancelled entry is refused ("Repost Shift Run Y instead of amending it", via on_stock_entry_validate keyed on the Work Order recorded on a run row).
  - Material Transfer cancelled before its Manufacture exists: the row's transfer is cleared, the run Failed with "Material Transfer X was cancelled ...; Repost to move the foil again", and Repost recreates only the transfer (test).
  - REFUSED cases:
    - Cancelling a transfer whose Manufacture exists ("cancel Manufacture entry Z first"; new before_cancel hook; ERPNext would also refuse it with a negative-stock error).
    - Cancelling a run's Work Order or Job Card (new before_cancel hooks). Repost reuses them, and a clean rebuild of a new WO or JC under an existing transfer is not supported.
- **Minors done:**
  - M-1: `fail()` locks the run and only fails a Closed or Posting run (test).
  - M-2: the carton void guard reads the run status with for_update.
  - M-3, M-4: as above.
  - M-6: test that commit is called after each recorded field, in order.
  - M-7: a BOM with its own secondary items is refused (test).
  - Not done: M-5. Entries carry the job's posting date and time, so a run closed the next morning books on the next day. Back-dating to the shift end needs set_posting_time and triggers ERPNext reposts; left as a decision for the owner.

Concerns after this round:
- The capacity check covers this run's own Job Cards only. Job Cards made outside the app on the same Workstation at overlapping times can still make ERPNext refuse a step (run Failed with its message).
- Two cartons of different items by one operator in the same second produce a zero-length middle stretch. The capacity check counts that conservatively, so it may ask for capacity 2.
- M-5 posting date (above).

## Final review round (C-1, I-1..I-3 + minors): commit 797952f, full suite 539 OK on waorder.localhost with the demo data present (SR-2026-00001 Posted and S01 in Shift Close unchanged)

TDD: new tests were written first. test_shift_run had 3 failures and 1 error, for C-1 and I-1. The two site-data tests (I-3) passed once scoped. Then fixed. One round of the full suite found that my helper did not accept a child Document (not a mapping), and that test_totals_split_by_item used a non-serial Carton item on a Shift Close site. I fixed both (that test now uses a serial item, as I-1 intends), and the suite is green.

- **C-1:** `stock_posting.inherit_shift_close(station, row, item)`: when the station's Production Mode is Shift Close, a listed row left on Use Site Default (or blank), or an unlisted item, gets mode Shift Close. An explicit row mode wins, and only the mode is inherited, never the basis. It is used in:
  - `station_row` (every runtime caller: receive, make_entry, release, posting_summary)
  - `validate_station_items`
  - `station_shift_hint`
  - `PackStation.validate_stock_posting`, which now validates rows with the inherited mode and re-checks all rows when the station's mode changes. `PackStationItem.validate` is no longer called from the parent; it stays for standalone use.
  - The station field description is updated and `modified` bumped (migrated).
  - Tests, with the SITE default Receive Finished Goods:
    - a listed row on Use Site Default goes Awaiting, nothing is queued, and post_carton does not post it
    - an unlisted item does the same
    - an explicit Receive row on a Shift Close station is posted per carton
    - a Complete Work Order station still resolves listed and unlisted items to the site default and posts per carton
    - the station save, the row save and the settings check all use the inherited mode
- **I-1:** `item_posting_problem` returns "Item X has no serial numbers: Shift Close with the Carton basis makes each carton code its Serial No; enable stock tracking with serial numbers for it, or post it by Pack or Piece" for Shift Close + Carton + non-serial. So the station, row and settings saves refuse it up front. The close's duplicate check is removed (it now comes from the same function). Test included.
- **I-2:** README:
  - Line 54 now states the Shift Close inheritance exception.
  - The Shift close Setup now asks for a `long` queue worker (`bench worker` / `pilot start`) and serial numbers for Carton-basis items.
  - Added an "Item rows on a Shift Close station" paragraph and a posting-date paragraph (a Night run closed after midnight posts on the next day; Job Card logs keep the shift times).
  - Troubleshooting rows: run stays Closed (start a worker, Repost); per-carton posting of a Shift Close item (an explicit row mode); the serial-number message; entries dated the next day.
- **I-3:**
  - test_shift_run's Held test filters Shift Runs by its own line.
  - test_shift_desk's settings-hint test disables the other stations inside its own transaction (rolled back).
  - Nothing on the site was deleted or changed: SR-2026-00001 is still Posted and S01 is still Shift Close and enabled, with the same modified timestamps, before and after the suite.
- **Minors done:**
  - M-3: the close refuses an Operation "Weigh and Pack" that makes Job Cards by batch size.
  - M-7: the allocation field label is escaped in shift_run.js.
  - M-4 and M-5: one-line README limitations (old cartons after switching a station to Shift Close; void/receipt lock order).
- **Minors not done:** M-1 (chart rename, or storing the standard at close), M-2, M-6 (harmless as described), M-8 (performance note only).

Concerns: ruff reports three unused-variable warnings in tests that predate this round (test_shift_desk:418, test_shift_run:344 and :506); I left them. ruff format also reformatted some older lines in shift_run.py and test_shift_desk.py (style only).
