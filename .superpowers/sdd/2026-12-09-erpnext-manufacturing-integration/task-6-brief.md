### Task 6: Reports, number cards, charts

**Files:** Create under `ob_packstation/pack_station/report/` (`carton_register`, `station_health`, `posting_exceptions`, `label_exceptions`), `.../number_card/` (7 cards), `.../dashboard_chart/` (3 charts); Test: `ob_packstation/tests/test_reports.py`

**Interfaces:** Script reports with columns/filters per spec Section 8 (Carton Register filters: from/to date, station, item, operator, stock status, label status; Station Health: last_seen age, sync_pending, scale_state, printer_state, software_version, "online" within 5 minutes; Posting Exceptions: Failed and Held cartons with error and a Repost link; Label Exceptions: skipped labels with who and why). Number cards: cartons today, pieces today, cartons waiting to post, failed postings, held (no Work Order), stations seen in the last 5 minutes, labels skipped (30 days). Charts: cartons per day, cartons per station, pieces per item.

- [ ] **Step 1: Tests (red first):** each report returns correct rows/columns for seeded cartons and respects filters; roles: Pack Station User can run them, a plain user cannot; empty site returns empty not error; each number card function returns the right count; charts return series.
- [ ] **Step 2: Implement** reports (SQL via `frappe.qb`, parametrised), card and chart JSON; migrate. **Step 3: Verify** suite, ruff. **Step 4: Commit** `feat: pack station reports, cards and charts`.

