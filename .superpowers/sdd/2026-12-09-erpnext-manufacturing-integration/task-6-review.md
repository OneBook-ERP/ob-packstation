# Task 6 review: reports, number cards, charts (63d0219..80f061a)

Reviewer: read-only. Nothing was changed on the dev site.

## Verification run
- App suite: `uv run pilot -b ssie frappe --site waorder.localhost run-tests --app ob_packstation` gave **290 tests, OK** (268 + 22 new).
- `uvx ruff check .`: **All checks passed**.
- `git status` is clean after the suite. The force re-import test did not rewrite any shipped JSON.
- Commit 80f061a has one task commit with the plan's trailer. It is not pushed.

## Verdicts
- **Spec compliance: PASS WITH ONE GAP.** Everything in the brief is delivered: 4 reports with the listed filters and columns, 7 cards, 3 charts, the roles, and the closed_at index. One gap: spec Section 8 (binding under the plan) lists Posting Exceptions "actions Repost, **Cancel**". The brief narrowed this to Repost, and no Cancel action exists anywhere. See I1. This needs a controller ruling, not necessarily a code change.
- **Code quality: APPROVE WITH FIXES.** 0 Critical, 3 Important, 8 Minor.

## Checked and found sound
- **SQL.** All Carton access goes through `frappe.qb.get_query(..., filters=[[col, op, value]])` or plain qb expressions, so filter values are bound parameters. Field lists are static. The status filters are checked against allow-lists (`choice`). No f-string or `.format` reaches SQL. The `label()` f-string only builds display text.
- **Bounds.** `day_range` refuses a reversed range or one over 366 days. `ROW_LIMIT+1` detects truncation and the report shows a message. Posting Exceptions has no default range, but the stock_status index bounds it. Station Health is capped at 5000 stations.
- **Empty data.** Every report, card and chart returns empty or 0 with no tables populated. This is tested inside the rollback with `commit` patched to fail.
- **Timezone.** `nowdate()`, `getdate()` and `now_datetime()` all resolve in the System Settings timezone (`utils/data.py:372,428,127`). Carton `closed_at` and Pack Station `last_seen` are written in that same timezone (`api.to_system_datetime`, `touch_station`). The card `Timespan` filters go through `get_timespan_date_range` (`getdate()`) and `_apply_datetime_field_filter_conversion` in `database/query.py:590-605`, which expands to whole datetime days. The test covers the midnight ±30 s boundary.
- **Performance.** `closed_at_index` backs the Register range, the Label Exceptions range, the `cartons_today` group-by, the Timespan cards and the charts. Stock_status cards and Posting Exceptions use the existing stock_status index. With ORDER BY closed_at DESC and LIMIT 5001 over an indexed range, this is fine at tens of thousands of cartons.
- **Report permissions.** `ref_doctype` is Carton and there are Has Role rows for Manager, User and System Manager. `get_report_doc` checks both. A plain user is refused on all 4 reports, `stations_online` and `filter_options` (tested). Carton queries use `ignore_permissions=False`.
- **Station Health data.** It reads Pack Station with permissions bypassed (the qb `get_query` default is `ignore_permissions=True`), but only through the role-gated `execute`. The columns contain no api user, keys, PIN or badge hashes, only station code, enabled, item, last_seen, telemetry and today's count.
- **filter_options.** It is gated by `only_for(REPORT_ROLES)` and returns only station names, item code/item_name for station items, and operator id/full_name. No hashes, roles, station assignments or enabled flags. Operator full names already appear through the Carton operator ids. Acceptable.
- **Stations Online freshness.** The station's `SyncWorker.run_forever(interval_s=10.0)` (`frappe-box/station/src/packstation/sync.py:253-278`) pulls config every 10 s. `receive_carton`, `update_label`, `update_reprint` and `get_station_operators` also call `touch_station`. So a healthy station refreshes `last_seen` about 30 times inside the 5-minute window, and healthy stations show online. Card and report use the same `online_since()`.
- **Cards and charts.** The filters_json values are right:
  - Failed: `stock_status = Failed`.
  - Held: `= Held`.
  - Waiting: `in [Pending, Draft]`.
  - Today, Pieces and Labels Skipped also filter `status = Closed`.
  - The Custom card has `document_type` Carton, so Number Card `has_permission` and the query conditions follow Carton read.
  - Cards and charts are standard and public in module Pack Station, imported by `sync_dashboards` on migrate.
  - The no-duplicate force re-import test checks the counts by module.
- **Autocomplete instead of Link (question 4).** Acceptable. v16 `validate_filters_permissions` would refuse Link values for users without Pack Station or Pack Operator read, and Task 1 deliberately withholds that read. The values still go server-side as bound parameters, so free text is harmless. Trade-off: there is no server-side search, and items that were never on a station are missing from the list, but a user can still type the code.
- **Tests (22).** They are meaningful. Exact deltas are asserted for cards and charts, including midnight boundaries, 4/6-minute stations, Voided exclusion, the 45-day exclusion, the row-limit message, reversed and overlong ranges, bad statuses, role gating and the empty site. Isolation: rollback cleanup, chart cache keys deleted, user reset, and `use_default_settings`. Small gap: no test covers chart access for a plain user (see M6).

## Findings

### Critical
None.

### Important

**I1. Spec gap: Posting Exceptions has no "Cancel" action** (spec Section 8, binding).
- The spec lists "Failed and Held with actions Repost, Cancel". The brief says only "a Repost link", and no cancel or stop-posting endpoint exists in `stock_posting.py`.
- A Failed or Held carton has no entry to cancel, so the most plausible meaning is "give up posting this carton", for example setting it to Not Applicable or a Cancelled-equivalent with a note.
- Controller: either rule that the brief's narrowing stands (and record it in the spec as deferred), or add a Manager-only whitelisted `cancel_posting(code)` with a row button. Without one of these, a permanently unpostable Held carton stays in the report and in the "Held" card forever.

**I2. Stored HTML or script injection in report cells.** frappe-datatable puts the formatted value into `innerHTML` (`frappe-datatable/src/cellmanager.js:671,934`), and the `Data` and `Text`/`Small Text` formatters do not escape (`formatters.js:36-48,257-275`). Several new columns show station-originated free text that was written with `frappe.db.set_value`, which skips Frappe's save-time XSS sanitising:
- `label_skip_reason`: the station operator types it. Label Exceptions shows it as Small Text, and it is only stripped on write (`api.read_label`).
- `software_version`: station telemetry. Station Health shows it as Data. `read_version` only requires `isprintable()` and at most 64 characters, so `<img src=x onerror=...>` gets through.
- `stock_error` (Posting Exceptions) is lower risk, because it comes from server exception text, but ERPNext messages can echo names.

A compromised station key, or a mischievous operator, can therefore run script in a Pack Station Manager's or System Manager's desk session. The Carton form's read-only display may already have had this problem, but these reports collect it on manager-facing pages.

Fix: escape on read (`frappe.utils.escape_html` on those columns in `execute`) and preferably also on write (escape or strip tags in `read_version` and `read_label`). Add a test that a `<script>` or `<img onerror>` value comes back escaped.

**I3. The Repost click handler stacks up on every report load** (`posting_exceptions.js` onload). `frappe.query_report` is a singleton that reuses `this.page` across navigation, and `refresh_report` calls `report_settings.onload` each time the report is (re)entered (`query_report.js:161-180,469-479`). `report.page.wrapper.on("click", ".ob-repost", ...)` is never unbound. After Posting Exceptions → another report → Posting Exceptions, one click opens two confirms and sends two repost calls. The server refuses the second, so the data is safe, but the manager sees a stacked dialog and an error toast. Fix: use a namespaced `off("click.ob_repost").on("click.ob_repost", ".ob-repost", ...)`.

### Minor

- **M1. Labels Skipped window is off by one.** Frappe's `last 30 days` covers today-30..today, which is 31 calendar days (`utils/data.py:921`). The Label Exceptions default is 30 days (`DEFAULT_DAYS = 30`, JS `-29`). Recommend making the report default match the card (JS `-30`, `DEFAULT_DAYS = 31`) rather than writing a custom card. The same applies to the two Group By charts, whose `empty_state_message` says "last 30 days".
- **M2. "Cartons waiting to post" counts Pending + Draft.** A Draft already has a Stock Entry. It is waiting for a human to submit it, not for the job. Recommend either keeping Pending only (the queue) or relabelling to "Cartons not yet in stock" or "Waiting to post (incl. drafts)" so a non-zero Draft count is not mistaken for a stuck queue. Controller's call; the spec does not define it.
- **M3. Link columns users cannot open.** Item (Register, Station Health default item, Label and Posting Exceptions), Stock Entry and Work Order are Link columns. Pack Station Users usually lack read on these, so the links lead to a permission error. Station and Operator were deliberately made Data, so this is inconsistent. Use Data for User-facing columns, or accept it.
- **M4. The Repost alert is always green.** `r.message` may be "Failed" or "Held" after a repost. Choose the indicator from the result.
- **M5. Invalid date values.** `getdate("0000-00-00")` returns None, and `from_date > to_date` then raises a TypeError, which shows as a 500 instead of a message. This edge case is only reachable through the API.
- **M6. Chart data cache (Frappe behaviour).**
  - `cache_source` keys on the chart name only and loads the chart with `frappe.get_doc`, with no permission check (`utils/dashboard.py:14-36`).
  - Any logged-in desk user calling `frappe.desk.doctype.dashboard_chart.dashboard_chart.get(chart_name="Cartons per Day")` without `refresh` receives the last cached series, even with no Carton read. The data is aggregate counts and pieces per item only.
  - Workspace widgets always fetch with `refresh=1` (`chart_widget.js:226`), so the per-user permission concern does not affect normal display.
  - Note it in the README. No app change is needed.
- **M7. Station Health: smaller gaps.**
  - It truncates silently at 5000 stations. This is unrealistic, but no truncation message is shown, unlike the Carton reports.
  - "Online" ignores `enabled`.
  - The Stations Online card counts disabled stations too. Only a station that still calls in can count, so this is harmless.
- **M8. Posting Exceptions date window.** A one-sided range (from only) silently ends at today, and a from-date more than 366 days back is refused. Fine, but the label could say so.

## Responses to the report's concerns
1. Autocomplete: accepted (see above).
2. Pending+Draft: see M2.
3. Chart cache: real, but it is Frappe-wide and display always refreshes. See M6.
4. Off by one: see M1. Align the report default to 31 days.
5. Station Health bypassing the Pack Station permission: acceptable. The role gate is the permission and no sensitive columns are exposed. Note I2 for `software_version`.
6. Task 7 names: recorded correctly.
7. Empty-site test isolation: verified sound.
