# Task 4 report: Material Balance report, cards, chart, workspace

Status: DONE_WITH_CONCERNS. Full suite 495 tests OK (473 existing + 20 new in tests/test_material_balance.py + 2 new workspace tests).

TDD: tests/test_material_balance.py written first; first run failed at import (no material_balance module), then at the missing closed_at column until migrate; implemented; green.

## Built
- ob_packstation/material_balance.py: execute (report), filter_options (lines, shifts, items; role-gated), scrap_percent_today (number card method). Report folder pack_station/report/material_balance (json, py wrapper, js). ref_doctype Shift Run, roles = REPORT_ROLES (Pack Station User may run it).
- Rows: one per item of each Closed/Posting/Posted/Failed run with input_kg > 0, shift_date in range (default last 7 days), filters line/shift/item. Item row: input = input_kg_allocated, output = net_kg, ratio = input/output, standard = get_io_ratio(item), variance vs standard, plus a column "Above Standard" (Check) set when ratio > standard; JS formatter colours ratio and variance red. Run with no recorded allocation falls back to a split by output kg. Footer message: scrap is input minus output, includes containers not yet packed and rejects (plus a truncation note past 5000 runs). Data cells escaped via escape_text.
- Number cards: Open Shift Runs (Document Type, Shift Run, status Open), Awaiting Shift Close (Carton, stock_status = Awaiting Shift Close), Scrap Percent Today (Custom, routes to query-report Material Balance).
- Chart "Input Output Ratio by Shift": standard Group By chart on Shift Run, grouped by shift name, Average of io_ratio, closed statuses and io_ratio > 0, shift_date last 30 days. Chosen because Group By/Average is supported natively (no custom source); it is an average per shift name (Day/Night), not a per-run series.
- Workspace Packing: 3 cards + 1 chart (blocks and child rows labelled with the name), Material Balance link in Reports (count 5), Shift Run link in Pack Station card (count 5), Shift Runs shortcut. Sidebar: Shift Runs (after Cartons), Material Balance (in Reports). Names unchanged. modified bumped to 2026-12-10 21:30:00 in all changed JSON. README: ten cards, four charts, Material Balance, new "Shift close" section.

## Change outside the plan (needs a look)
- Shift Run had no close timestamp, so "runs closed today" was not computable. Added read-only Datetime field closed_at to Shift Run (doctype json, modified bumped) and set it in shift_close.close() together with status Closed. Runs closed before this change have no closed_at and are not counted.

## Test changes
- test_reports.py: counts/folder checks now include the shift records. test_workspace.py: CARDS (10), CHARTS (4), REPORTS (5), SHORTCUTS (+Shift Run), number-card row count, sidebar links, user sees Shift Run shortcut; new tests: shift links in workspace and sidebar, no sidebar report/workspace slug collides with a doctype route.

## Concerns
- Escaping test sets the shift via db.set_value because the form strips tags on save.
- Scrap Percent Today and the chart use the stored run fields (scrap_kg, io_ratio) not the report's per-item numbers; identical for single-item runs.
- Chart is average by shift name, unweighted by kg.
- Browser check not done (not allowed); see click list below.
- Tests for "today" depend on the clock; run near midnight (shift_date vs closed_at day) could in theory straddle days.
