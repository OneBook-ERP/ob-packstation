# Task 2 report: Shift Run doctype, carton assignment, live totals

Status: DONE_WITH_CONCERNS. Commit 8868ae2. Full suite 406 tests OK (372 existing + 34 new in tests/test_shift_run.py).

TDD: tests written first; first run failed at import (assign_to_shift_run missing). Later failures seen and fixed (child doctype .py missing, station lookup, run_key not set for runs created outside get_or_create_run, UniqueValidationError vs DuplicateEntryError).

## Built
- Doctypes Shift Run (autoname SR-.YYYY.-.#####, in_create so no New button), Shift Run Item, Shift Run Operator, with the plan's fields. Hidden unique `run_key` = "line|shift|date", set in validate so every creation path gets it.
- Perms: System Manager and Pack Station Manager read, write, report, export, print, no create, no delete; Pack Station User read.
- shift_run.py: assign_to_shift_run, refresh_totals, balance/apply_balance, get_or_create_run, find_run, shift_close_values, receive_into_run.
- Engine: make_entry intercepts Shift Close before basis validation and any posting, returns Awaiting values (or HoldCarton). api.receive_carton calls receive_into_run; if it returns True the carton is not enqueued. Works with posting off. Repost of a Held carton (after fixing the line) and "post existing" (Pending) go through the same branch.
- Carton: shift_run/late_for_shift added to fields the posting save may change and to the Desk-edit guard; on_update refreshes the run when status changes (void). carton.js colour for Awaiting.

## Decisions
- Concurrency: unique run_key. Insert inside a savepoint; on UniqueValidationError/DuplicateEntryError roll back to it and re-read with a LOCKING read (SELECT ... FOR UPDATE sees committed rows at REPEATABLE READ; a plain read would not).
- refresh_totals locks the run row, then aggregates cartons with locking reads (FOR UPDATE, indexed by Carton.shift_run), writes child rows and run values directly (no stale document save). Item rows keep allocation/WO/JC/SE; vanished items are zeroed, operator rows rebuilt.
- Late rule: matching run (closed_at's shift) not Open -> run of the current shift (created if absent) when Open, else the line's newest Open run, else Held "run is closed and the line has no open run". A carton for a shift with no run yet creates that run (not late).
- Balance: scrap = input - output, io_ratio = input/output, standard_ratio = item standards weighted by output kg, variance_kg = input - output*standard, variance_pct = variance_kg / (output*standard) * 100; all 0 until input_kg > 0.
- Operator rows use Carton.operator (packed by); closed_by ignored. net_kg = sum(total_weight_grams)/1000.

## Review Focus cases as tests
boundary minute (13:59:59 vs 14:00:00), across midnight (23:30, 00:30, 05:59:59 one Night run; 06:00 Day), late carton (flagged, current run, closed run untouched, not posted, no open run -> Held), two stations one line, two lines, no line (accepted, Held, no run), no shift / uncovered time (Held), concurrency (unique index refuses a twin; simulated lost race re-reads and returns the existing run).

## Concerns
- Concurrency is proven by the DB unique index plus a simulated lost race (patched lookup); there is no true two-connection test (tests roll back, so a second connection cannot see rows).
- Browser check not done: the Chrome pane is at the login page and I do not enter passwords. Form load (getdoc) is covered by a test; the user should open /app/shift-run once.
- refresh_totals is O(cartons in run) per receipt (locking aggregate); fine for hundreds to a few thousand per shift.
- "Delete none" read as: no delete and no create permission for anyone (runs are server-made). Task 5/3 may want create/delete for System Manager.
- Receive writes Held (not a failure) for any assignment error, including no shift covering the time.
- Run Desk save recomputes the balance only; child tables are read-only in the form but not enforced server-side (Task 5).

## Review round (3 Important + minors)
1. Late fallback: candidates re-read under a lock; the newest-open fallback is now a locking query filtered on status Open (current status, not snapshot); the current-shift run is locked by name and its status checked. If get_shift_for(now) fails the fallback still applies. Tests: closed-after-snapshot candidate (patched), no shift covers now -> newest open run, late to Posting/Posted/Failed run.
2. get_or_create_run: plain lookup (`lookup_run`), lock by name when found; insert when absent; on unique/duplicate roll back to savepoint and locking re-read; deadlocks propagate to the retry. Tests: run made by another path is reused; lost-race test now patches lookup_run.
3. `shift_run.release_shift_held_cartons(station=None)` whitelisted (POST, manager roles): locks each Held Shift Close carton (identified by Held + effective mode Shift Close, language independent), skips stations without a line, assigns the rest, works with posting off; returns released/skipped/still_held. Tests incl. permission.
Also: re-sent carton idempotent test.
Suite: 413 tests OK.
