# Task 2 review (commit 8868ae2)

Tests: test_shift_run 34/34 OK (run by reviewer).

## Verdict 1: SPEC COMPLIANCE - Compliant (with the findings below)
Fields, child tables, naming, assign_to_shift_run, refresh_totals, Shift Close interception in make_entry (before basis validation, so the per-carton engine never posts), no-line => Held with message, late rule, unique run_key, perms all match Task 2. Perms (no create/delete for anyone) is a defensible reading.

## Verdict 2: CODE QUALITY - Approve with fixes (no Critical; 2 Important)

### Critical
None.

### Important
1. shift_run.py:175-189 open_run_for_late_carton: the fallback "newest Open run" is picked with a plain get_all (REPEATABLE READ snapshot), then find_run_by_name() locks it but never re-checks status. If the supervisor committed Close on that run after this transaction's snapshot, the late carton is attached to a Closed/Posting run (refresh_totals then edits a closed run; the carton is Awaiting in a run that will not post it) - violates "late never lost / closed run untouched". Fix: read the candidate with a locking query filtered on status (or re-check `status == Open` after the lock and loop/hold).
2. shift_run.py:139-160 get_or_create_run: find_run is a `SELECT ... FOR UPDATE` on a missing key, which takes a gap lock at REPEATABLE READ. Two stations' first cartons of a shift both pass it, both then INSERT and deadlock (insert-intention vs the other's gap lock) instead of one hitting the unique key; the victim gets a retryable deadlock error (re-raised by receive_into_run), so no data is lost only if the station retries the 5xx. The "lost race" test patches find_run and so does not exercise this path. Consider insert-first (catch duplicate, then locking re-read) or accept and document/verify station retry.
3. A Held Shift Close carton (e.g. station had no line) cannot be released while posting is OFF (default): repost_carton refuses at stock_posting.py:~860 ("posting is turned off"), and a station re-send of the same code is a no-op (created=False). The carton stays out of the run, so output is understated and scrap overstated, silently. Either allow repost for Shift Close mode regardless of posting_enabled, or surface Held count on the run.

### Minor
- shift_run.py:175-181: a late carton arriving at a time no shift covers "now" raises before the "newest Open run" fallback is tried, so it is Held instead of attached.
- refresh_totals (shift_run.py:289-): `FOR UPDATE` over every carton of the run on each receipt serialises a run and locks the run's cartons; Carton.on_update (carton.py:62) locks carton then run while receipts lock run then cartons -> possible deadlock on void (user retries). Also refresh on void/restore changes totals of a Closed/Posted run; Task 3 must guard.
- Operator rows are deleted and re-inserted on each receipt (new row names, extra writes); update in place would be gentler.
- Tests: no test for a re-sent carton code (idempotent receive: no second assignment/count) or a late carton to a Posting/Posted/Failed run; behaviour is correct by code (api.py: assignment only when `created`) but unasserted. No test for the existing-carton migration case (non-Shift-Close cartons untouched).
- receive_into_run does an extra get_doc + station lookups for every received carton in every mode (small cost, behaviour unchanged for other modes).
- Mode resolution is identical to make_entry (same station_row/effective_mode), including "Use Site Default": OK.
