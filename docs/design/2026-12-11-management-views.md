# Management Views Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox syntax.

**Goal:** Productivity (by station, by operator), downtime, day-end stock and a live floor plan, from data the stations already send.

**Architecture:** New fields on Pack Station / Pack Station Item / Pack Station Settings, one small new doctype (Station Status Log) written by the telemetry handler and a scheduled job, four script reports and one custom desk Page, all inside `ob_packstation` and linked from the existing "Packing" workspace and sidebar.

**Tech Stack:** Frappe 16.50 / ERPNext 16.52, Python, desk JS. App `/Users/harris/pilot/benches/ssie/apps/ob_packstation`. Tests: `cd /Users/harris/pilot && uv run pilot -b ssie frappe --site waorder.localhost run-tests --app ob_packstation [--module ob_packstation.tests.<m>]`; migrate: `uv run pilot -b ssie frappe --site waorder.localhost migrate`.

**Spec:** `/Users/harris/projects/frappe-box/docs/superpowers/specs/2026-12-11-management-views-design.md` (read it first; the numbered Decisions are binding).

## Global Constraints

- Tabs; commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`; do not push; tests roll back and leave no data on the dev site; the dev site keeps its demo data (Shift Run SR-2026-00001, station S01 in Shift Close mode, test operators) untouched: tests must pass WITH that data present (filter by the test's own records).
- Follow `ob_packstation/reports.py` exactly for role gating (REPORT_ROLES / MANAGER_ROLES), cell escaping, site-timezone "today", Autocomplete filter options.
- Standard JSON files: bump `modified` forward or migrate skips them. Workspace number-card/chart rows are labelled with the card/chart name. Sidebar/workspace/page slugs must not equal a doctype's route slug (add a test). Every new link goes in the "Packing" workspace and "Packing" sidebar.
- The existing tests (539) stay green. Telemetry is the station's existing config pull (`sync_pending`, `scale_state`, `printer_state`, `software_version` optional GET values); the station software must not need to change.
- Desk tasks end with the list of routes/cards for the controller to click-test in the browser (no logged-in browser for the implementer).

## Review Focus

- Active time: a single carton, two cartons exactly at the break gap, cartons across midnight, an operator on two stations, a carton without an operator (grouped as "No operator").
- Station Status Log: no duplicate open rows for the same (station, kind) when the telemetry arrives twice or concurrently; the scheduled job is idempotent; a station with no `last_seen` yet.
- Reports must not leak other roles' data (operator report manager-only) and must escape every string; empty ranges return empty rows, not errors.
- Day-End Stock as at a past date matches the stock ledger, not today's bin.

### Task 1: Data, Station Status Log, telemetry hook, scheduled job

**Files:** Modify Pack Station (json, py), Pack Station Item (json), Pack Station Settings (json/py); Create doctype `station_status_log`; modify the telemetry handler in `ob_packstation/api.py` (where `scale_state`/`printer_state` are stored) and `hooks.py` (scheduler_events cron every 5 minutes); tests `tests/test_status_log.py`.
**Interfaces:** Produces fields `target_pieces_per_hour` (Pack Station, Pack Station Item), `floor_x`, `floor_y` (Int, >= 0), `floor_zone` (Data) on Pack Station, `break_gap_minutes` (Int, default 30, 5 to 240, unset treated as 30 like `apply_defaults`) on Settings; doctype Station Status Log (station, status_kind Online/Offline/Scale/Printer, state, started_at indexed, ended_at, duration_minutes); `ob_packstation/status_log.py` with `record_state(station: str, kind: str, state: str | None, at: datetime | None = None) -> None` (closes the open row of that (station, kind) when the state changed and opens a new one; no-op when unchanged; safe under concurrency via row lock) and `mark_offline_stations() -> int` (scheduler entry: opens Offline for enabled stations whose last_seen is older than 5 minutes or never set... skip never-seen stations, closes Offline and opens Online when a station is back; idempotent).
- [ ] Failing tests first (unchanged state is a no-op; change closes the previous row with duration; two rapid identical calls make one row; offline sweep idempotent; telemetry call through the existing API path records Scale/Printer changes). Implement, migrate, full suite green, commit.

### Task 2: Productivity reports
**Files:** Create `ob_packstation/productivity.py` (pure functions `active_hours(timestamps, gap_minutes) -> float` and aggregation), reports `productivity_by_station` and `productivity_by_operator` (json/py/js), tests `tests/test_productivity.py`; update workspace/sidebar JSON.
**Interfaces:** `active_hours` per spec Decision 3 (sum of gaps <= gap, plus one average counted gap for the first carton; fewer than 2 cartons -> 0 and rate None). Reports per spec with filters date range, station, line, item (operator report: operator too), operator report manager roles only. Group per (day, key) before summing so a break between days is never counted.
- [ ] Failing tests with explicit numbers (e.g. cartons at 08:00, 08:10, 08:25, 09:40, 09:50 and gap 30 -> counted 10+15+10 plus first-average; the 75-minute gap is a break), target percent, no-target rows, no-operator grouping, role gate, escaping, midnight. Implement, migrate, suite green, commit. List routes to click-test.

### Task 3: Day-End Stock report and cards
**Files:** report `day_end_stock`, number cards "Cartons Awaiting Post Today"? (use existing cards where possible; add only "Finished Goods Boxes" if simple), tests, workspace/sidebar.
**Interfaces:** rows: section, item, warehouse, qty, uom; sections Finished goods, Raw material, Scrap (items from Pack Station Settings foil/scrap items and station items), plus a Cartons section (awaiting shift close, pending/held/failed postings) from Carton; stock as at the date via the stock ledger (`erpnext.stock.utils.get_stock_balance` or `get_stock_ledger_entries` up to the date); footer note about work in process.
- [ ] Failing tests (as-at-date differs from current bin after a later entry; unknown date; cartons counts), implement, migrate, suite, commit.

### Task 4: Downtime report
**Files:** report `station_downtime`, tests, workspace/sidebar.
**Interfaces:** reads Station Status Log within a date range clipping rows to the range (an open row counts to now); columns station, kind, state, from, to, minutes; totals per station; filters station, kind, date range.
- [ ] Failing tests (clipping, open rows, ranges, role gate, escaping), implement, suite, commit.

### Task 5: Floor plan page
**Files:** `ob_packstation/pack_station/page/floor_plan/` (json, py with whitelisted `get_floor_plan()`, js), tests, workspace + sidebar link, Pack Station form hint when no position.
**Interfaces:** `get_floor_plan() -> dict` (role-gated REPORT_ROLES; stations with state Online/Offline/Scale fault/Printer fault, operator now, cartons, pieces today in site timezone, percent of target, position, zone; unpositioned list); JS draws a CSS grid, refreshes every 30 s, tile click opens the Pack Station; text labels with colour.
- [ ] Failing tests for `get_floor_plan` (states, today boundaries, unpositioned, role gate, no data leak of disabled stations... disabled stations omitted), implement, page registered and added to the workspace/sidebar (slug test), suite, commit. List routes to click-test.

### Task 6: End-to-end on the dev site and docs
- [ ] Controller task: set positions and targets for S01 (and demo stations if created), generate demo cartons, click-test every report, card and the floor plan in Chrome, README section "Management views", final whole-branch review, fix wave.
