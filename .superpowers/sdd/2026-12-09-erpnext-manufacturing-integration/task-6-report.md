# Task 6 report: reports, number cards, charts

Status: DONE_WITH_CONCERNS (only minor ones, listed below)
Commit: 80f061a `feat: pack station reports, cards and charts` (BASE 63d0219). Not pushed.
Tests: 290 (268 + 22 new in `ob_packstation/tests/test_reports.py`). All green. `uvx ruff check .` is clean. Only the touched Python files were formatted.

## Test-first
- All 22 new tests were run before any implementation. First the module failed to import (`ob_packstation.reports` did not exist). Then, against an empty stub module, all 22 failed or errored for the expected reasons: report, card or chart missing; `ROW_LIMIT`, `stations_online` and `filter_options` missing; card folder missing. Every test started red.
- After the implementation all 22 passed on the first run. To make sure that was not luck, the card and chart tests assert exact changes (for example, Pieces today +84, Labels skipped +2). They also check the midnight boundaries, the 4- and 6-minute station cases, and that Voided cartons are excluded.

## How Frappe v16 ships these (checked against the source)
- `frappe/utils/dashboard.py::sync_dashboards` runs on every migrate (`migrate.py:185`). It imports `<module>/dashboard_chart/<name>/<name>.json` and `<module>/number_card/<name>/<name>.json` through `import_file_by_path`, which skips the file when the stored `modified` is not older than the file's. Number Card and Dashboard Chart are not in `model/sync.py IMPORTABLE_DOCTYPES`, and fixtures are not used. This mirrors ERPNext (`erpnext/manufacturing/number_card/*`, `erpnext/stock/dashboard_chart/*`): no `__init__.py`, `is_standard: 1`, `is_public: 1`, `module: "Pack Station"`.
- Reports go in `pack_station/report/<name>/{__init__.py,.py,.js,.json}`, synced by `model/sync.py` ("core","report"). They are `is_standard: "Yes"`, `report_type: "Script Report"` and `ref_doctype: "Carton"`, with Has Role rows for Pack Station Manager, Pack Station User and System Manager. `query_report.get_report_doc` checks `is_permitted()` (the Has Role rows) and `has_permission(ref_doctype, "report")`. Carton gives `report` to all three roles, so the ref_doctype is Carton for all four reports, Station Health included. With Pack Station as the ref_doctype, Pack Station Users would be locked out.
- Idempotency check on the dev site: two migrates gave 7 cards, 3 charts, 4 reports and 21 Has Role rows each time, with no duplicates. A test also re-imports every shipped file with `force=True` and checks the counts stay the same.

## What was built
- `ob_packstation/reports.py` holds the shared helpers:
  - `day_range` gives whole days in the site timezone as [from 00:00, to+1 00:00). It refuses a reversed range and anything over 366 days. The default ranges are 7 days for the Register and 30 days for Label Exceptions.
  - `cartons()` runs `frappe.qb.get_query("Carton", ..., ignore_permissions=False, limit=ROW_LIMIT+1)`. It is parameterised, applies the user's permissions, and stops at 5000 rows with a "Showing the first 5000 cartons" message.
  - Status filters are checked against their allowed values.
  - Whitelisted `stations_online()` (the Custom card) and `filter_options()` both use `frappe.only_for` with the three roles.
- Reports:
  - **Carton Register.** Filters: from/to date (required in the UI), station, item, operator, stock status, label status. Columns include carton, closed_at, station, item, operator, status, packs, pieces, weight, partial, label, stock status, stock entry and work order.
  - **Station Health.** One row per station: enabled, online (last_seen within 5 minutes, site timezone), last_seen, minutes since seen (None if the station was never seen), sync_pending, scale/printer state, software_version, cartons today (one grouped query on the closed_at index), and default item. The station cell shows a green or red pill.
  - **Posting Exceptions.** Failed and Held cartons with error, attempts, work order and last changed, plus a `repost` column. The JS shows a Repost button only to Pack Station Manager and System Manager. It confirms, then calls the existing `stock_posting.repost_carton`, which checks the role again on the server. There is no default date range, so an old unresolved failure stays visible. The stock_status index plus the row limit keep the query bounded, and an optional from/to range narrows it further.
  - **Label Exceptions.** Skipped labels in the range: who skipped (operator id and full name), the reason, who packed, item and reprints.
- Number cards:
  - Six are Document Type cards on Carton. Their filters_json use `Timespan` "today" or "last 30 days" (Frappe resolves these with `getdate()`, which is the site timezone) and are evaluated through `frappe.get_list`, so they respect permissions:
    - Cartons Today: Closed cartons.
    - Pieces Today: Sum of qty over Closed cartons.
    - Cartons Waiting to Post: stock_status Pending or Draft.
    - Failed Postings: stock_status Failed.
    - Held No Work Order: stock_status Held.
    - Labels Skipped 30 Days: Closed cartons with label Skipped.
  - One is a Custom card, **Stations Online**, with method `ob_packstation.reports.stations_online` and `document_type` Carton, so its visibility follows Carton read. It returns a route to Station Health.
  - The record names are slug-safe. The labels use the spec's wording, for example "Held (no Work Order)".
  - `show_percentage_stats` is 0, because the creation-based comparison means nothing for these cards.
- Charts (Bar, with the three roles):
  - Cartons per Day: Count timeseries on closed_at, Daily, Last Month, Closed cartons only.
  - Cartons per Station: Group By station, Count.
  - Pieces per Item: Group By item, Sum of qty.
  - The two Group By charts cover the last 30 days, Closed cartons only.
- Index: `Carton.closed_at` now has `search_index: 1` (carton.json `modified` was bumped). Migrate created `closed_at_index`. EXPLAIN of the Register query shows `range` on `closed_at_index`. stock_status, stock_entry and cancelled_stock_entry were already indexed.

## Dev site
- Migrated twice (clean). No server restart.
- Smoke-ran every report, chart and card as Administrator on the real data, then rolled back and cleared the chart caches. Register returned 17 rows, Station Health 1, both exception reports 0. The charts return series, for example S01: 17 cartons and Round 500ML: 1581 pieces.

## Concerns / decisions for the controller
1. **Filters are Autocomplete, not Link, for station, item and operator.** v16 `validate_filters_permissions` refuses a Link filter value unless the user has read or select on the linked doctype. Pack Station Users have no rows on Pack Station or Pack Operator: Task 1's test asserts this, and I kept it. They also usually have no Item permission. So the options come from the role-gated `filter_options()` (stations, the items on stations, and operators with their names). Trade-off: no link search on huge lists, and items that were never on a station are not offered. That is fine at this scale.
2. **"Waiting to post" counts Pending and Draft.** A Draft entry is not yet in stock. If the card should count only cartons queued for the job, drop "Draft" from its filter.
3. **Frappe caches chart data per chart, not per user** (`chart-data:<name>` in `cache_source`). A user with narrower Carton user-permissions could see a cached series computed for someone else until the next refresh. This is a Frappe behaviour that affects all charts. It does not matter today, because no Carton user permissions are used.
4. **"Labels skipped (30 days)" uses Frappe's `last 30 days`**, which runs from today-30 to today: 31 calendar days inclusive. The Label Exceptions report default is exactly 30 days. They can differ by one day at the edge.
5. **Station Health reads Pack Station without the doctype permission**, on purpose: the report's role gate is the permission. Its Station column is plain Data, so Pack Station Users are not offered links they cannot open.
6. Task 7 still has to place these cards, charts and reports on the workspace. The record names are: cards "Cartons Today", "Pieces Today", "Cartons Waiting to Post", "Failed Postings", "Held No Work Order", "Stations Online", "Labels Skipped 30 Days"; charts "Cartons per Day", "Cartons per Station", "Pieces per Item"; reports "Carton Register", "Station Health", "Posting Exceptions", "Label Exceptions".
7. The empty-site test deletes Carton, Pack Station and Pack Operator rows inside the rolled-back test transaction, with `frappe.db.commit` patched to fail. The dev site still has its 17 cartons afterwards (checked).

## Fix round 1

Commit: 3763844 `fix: cancel posting action, escaped report text and report edge cases`. This is a new commit on top of 80f061a, not pushed.
Tests: 306, all green. That is 290 + 16: 12 new in test_reports.py and 4 new in test_api.py. `uvx ruff check .` is clean. Only the touched files were formatted. The dev site was migrated once. It still has 7 cards, 3 charts, 4 reports and 21 Has Role rows, with no duplicates, and the card label is updated.

Test-first: every new test was red before the fix, except `test_names_cannot_carry_markup`. That test guards existing Frappe behaviour: `validate_name` already refuses `<` and `>` in carton, station and operator codes. The new test_reports.py tests were first red at import (`cancel_posting` did not exist). On the first run after the change, the specific assertions for the label, the chart text and the guards failed as expected. In test_api.py the version test failed on 6 subtests and the three skip-reason tests failed.

- **I1. Cancel posting.**
  - `stock_posting.cancel_posting(carton, reason)` accepts POST only and is limited to Pack Station Manager and System Manager.
  - It needs a reason (whitespace is collapsed).
  - It runs under `explain_retry`, takes the lock with `lock_carton`, and only accepts Failed, Held or Pending.
  - If the carton has a `stock_entry`, it is refused with "Carton X has Stock Entry Y; cancel that entry in ERPNext instead". It never touches an entry.
  - Through `record()` (the posting-flag path) it writes stock_status Cancelled and stock_error "Posting cancelled by <user> (was <status>): <reason>", and adds an escaped Info comment with the same text.
  - A Pending carton's queued job finds it Cancelled once it holds the lock and does nothing (`post_carton` only acts on Pending or Failed).
  - Repost revives the carton, since Cancelled with no entry was already repostable. A test covers this.
  - Posting Exceptions has a "Cancel posting" row button next to Repost. It opens a reason prompt, the carton code is escaped, and the report refreshes afterwards.
  - Tests cover: the User role is refused; the allowed method is POST only; Failed, Held and Pending become Cancelled with a comment naming the user and reason; the carton leaves the report and the Failed and Held cards; Posted, Draft, Not Applicable and Cancelled are refused; a linked entry is refused with its name in the message; blank and None reasons are refused; an unknown carton raises DoesNotExist.
- **I2. Markup injection.**
  - On read, `reports.escape_text` HTML-escapes every Data, Small Text and Text cell in all four reports. Link cells are left raw: Frappe renders them with innerText, and the names cannot hold `<` or `>`.
  - On write, `api.read_version` now also drops a value that contains `< > & " '` (control characters were already refused), using the existing drop-bad-value behaviour. `api.read_label` passes the skip reason through `plain_text`: tags are stripped, stray angle brackets removed and whitespace collapsed, so printable text such as "&" is kept. A reason that is only markup is refused with "A skipped label needs a reason". Both the `update_label` and `receive_carton` paths are tested.
  - The report test seeds `<img onerror>` raw into operator, skipped-by, skip reason, stock error and the three telemetry fields, then checks that no text cell contains `<` or `"`.
- **I3 and M4.**
  - The Posting Exceptions handlers now use `off("click.ob_repost").on(...)` and `off("click.ob_cancel_posting").on(...)`.
  - The script is wrapped in an IIFE, so loading it again does not redeclare its constants.
  - The Repost alert uses the returned status: Posted is green; Draft and Pending are blue; Held is orange and Failed is red, both showing the carton's escaped stock_error.
  - The buttons use the raw `data.carton` Link value, not the escaped text cell.
- **M1.** Label Exceptions now defaults to 31 days (JS -30), matching the card. The two Group By charts' empty-state text says "the last 31 days (today and the 30 days before)".
- **M2.** The card label is now "Cartons Waiting to Post (incl. drafts)".
- **M5.** `reports.parse_date` turns a zero date, text or an impossible date into "From/To Date <value> is not a valid date". The value is escaped in the message.
- **M7.**
  - Station Health: "online" now requires `enabled`. It fetches ROW_LIMIT+1 rows and returns "Showing the first N stations" as the report message, the same mechanism as the Carton reports, rather than a fake row. It reads `reports.ROW_LIMIT` at call time.
  - The Stations Online card also counts enabled stations only, to stay consistent.
- M3, M6 and M8 are parked as ruled.

Concerns:
- Escaped text cells mean a CSV or Excel export from these reports shows entities such as `&amp;` where the text had `&`. This is cosmetic.
- Skip reasons now have their whitespace collapsed, so newlines are lost. If a station resends an older stored reason that contained newlines, the same-outcome comparison treats it as a conflicting label outcome (noted for review, not silently changed). This is unlikely in practice.
