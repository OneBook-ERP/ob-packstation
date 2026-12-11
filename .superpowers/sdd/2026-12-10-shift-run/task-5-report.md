# Task 5 report: supervisor desk experience

Status: DONE_WITH_CONCERNS. Tests: full suite 533 OK (495 existing + 38 new in tests/test_shift_desk.py). All JS passes node --check. Migrated, cache cleared. No browser check (no login).

TDD: test_shift_desk.py written first; first run failed at import (get_close_preview missing), after implementing 4 tests failed (test bugs: user creation while non-admin, string input_kg type, time_logs count, can_close on Open) and were fixed; then 38 OK.

## Server
- shift_close.close_plan (shared by close and preview, no writes, lock=False reads) ; shift_close.preview; shift_run.get_close_preview(name, input_kg, allocation) POST, managers only. Returns items (net kg, allocated, scrap, ratio vs standard, operators, time logs), allocation, default_allocation, problems, can_close, creates counts.
- close() refactored onto close_plan; all existing close tests still green (same messages).
- Open-run edit guard (ShiftRun.validate_open_edit): only input_kg and item input_kg_allocated may change; any tally, status, error, row add/remove/change refused.
- onload helpers in shift_run.py: desk_state (indicator, editable, can_close, can_repost, posting_enabled, error), shift_info (Carton), station_shift_hint, settings_shift_hint; wired into Shift Run, Carton, Pack Station, Pack Station Settings onload.
## Desk
- shift_run.js: totals headline with item/operator lines and links, input kg editable only Open, Close shift dialog (what is created, per-item allocation fields with live re-preview, problems in red disable the button), Repost, red error banner, status indicator, 5 s polling while Closed/Posting.
- shift_run_list.js indicators; list columns line, shift, shift_date, status, input/output/scrap kg, io_ratio; filters status, line, shift, date.
- carton.js banners (Awaiting Shift Close with run link, late); carton_list.js menu "Release held shift cartons"; pack_station.js and pack_station_settings.js hints (set_intro).
- README Shift close section rewritten (supervisor steps, capacity requirement).

## Concerns
1. JS untested in a browser; allocation dialog and polling are the riskiest bits.
2. Pack Station hint reflects saved state (computed on load), not unsaved edits.
3. Preview uses stored run totals (kept current by carton receipts); close refreshes them first.
4. Item allocation edits are only in the dialog, never saved on the form.
