# Task 2 report: Productivity reports

- `ob_packstation/productivity.py`: pure `active_hours(timestamps, gap_minutes)`, grouping per (day, key, item) before summing, target lookup (item row, then header target for the header item), whitelisted `filter_options` (REPORT_ROLES) and `operator_filter_options` (manager only).
- Reports "Productivity by Station" (REPORT_ROLES) and "Productivity by Operator" (Pack Station Manager, System Manager); json/py/js; % column red below 70.
- Workspace "Packing" card Reports (link_count 7) and sidebar Packing Reports group updated, `modified` bumped; no new names.
- Decisions: a day with a single carton adds pieces but not to the rate; two cartons further apart than the gap give 0 active hours (nothing to average); operator target = pieces-weighted mean of the stations' targets, blank if any station lacks one.
- Tests: tests/test_productivity.py (30), seen failing first (import error / report not found), then passing.
