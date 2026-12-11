# Management views: productivity, downtime, day-end stock, floor plan

Status: draft, built on the user's go-ahead of 2026-12-11. Calls I made where the user did not answer are marked **[my call]**. App: `ob_packstation` (ERPNext 16.52, dev site `waorder.localhost`).

## Intent

The customer wants to see: how each of 35 stations is doing, what the productivity is, which operators work
efficiently and which less so, how the floor looks, and the closing stock at the end of the day. Phase 1
and 2 made the data trustworthy (weighed cartons with station, operator and time; Shift Runs; stock
posted at shift close). This phase turns it into views a manager reads without opening lists.

## Goals

- **Productivity by Station** and **by Operator**: pieces and net kg per hour of active time, against a
  target, for a date range, with the item mix visible.
- **Downtime**: when each station was offline, or had a scale or printer fault, and for how long.
- **Day-End Stock**: finished goods, raw material and scrap per warehouse at a date, cartons packed but not yet
  posted (awaiting shift close), and a plain note that work in process before the packing table is not captured.
- **Floor plan**: a live page with a tile per station at its place on the floor, coloured by state, with today's output.

## Non-goals

- Operator ranking as a leaderboard. Operator figures are shown against target and by item mix, manager-only.
- Press OEE, Job Cards for the press, roll-level tracking.
- Editing the layout with drag and drop (a position is two numbers on the station form in this version).

## Decisions

1. Operators are linked to Employees (done in the Shift Run work: `Pack Operator.employee`).
2. **[my call]** Productivity is *pieces per active hour against a target in pieces per hour*. The target is
   set per station and item (a new field on the existing Pack Station Item row, and on the station header for
   its default item). A station or item with no target shows the rate and no percentage.
3. **[my call]** Active time: for one operator (or station) and one day, sort the closed times of their
   cartons; a gap between two cartons longer than the **break gap** (default 30 minutes, a setting on Pack
   Station Settings) is a break and not counted; a gap at or below it is counted. Active hours = the sum of the
   counted gaps plus one average gap for the first carton. A single carton has no active time and no rate.
4. **[my call]** Downtime comes from a new small doctype, **Station Status Log**, written when a station's online
   state, scale state or printer state changes. "Offline" has no event, so a scheduled job (every 5 minutes)
   writes an Offline entry for stations not seen for more than 5 minutes (the same rule as the Stations Online
   card) and an Online entry when they return.
5. **[my call]** The floor plan is a custom desk Page (a doctype cannot draw a layout). Each Pack Station gets
   `floor_x`, `floor_y` (grid cells, integers) and `floor_zone` (text). A station without a position is listed
   below the grid. The page refreshes every 30 seconds and is manager/user read-only.
6. Output is measured from **Carton** (closed cartons: station, item, operator, qty, weight, closed_at), not
   from stock postings, so it works in every posting mode.

## Approaches considered

| Option | Verdict |
|---|---|
| Script reports + one custom Page (chosen) | Same pattern as the existing reports; the Page is the only new UI |
| Frappe Dashboards/Number Cards only | Cannot compute active time or draw a layout |
| External BI | Adds a system the customer would have to run |

## Data

- `Pack Station Item`: `target_pieces_per_hour` (Float). `Pack Station`: `target_pieces_per_hour` (for the header
  item), `floor_x`, `floor_y`, `floor_zone`.
- `Pack Station Settings`: `break_gap_minutes` (Int, default 30, 5 to 240).
- `Station Status Log` (new, not submittable): station (Link), status_kind (Select: Online, Offline, Scale, Printer),
  state (Data: for Scale/Printer the reported state), started_at (Datetime, indexed), ended_at (Datetime),
  duration_minutes (computed when closed). Written by the telemetry handler and the scheduled job; one open row per
  (station, kind); read-only for everyone; system-written only.

## Reports

- **Productivity by Station**: filters date range, station, line, item. Columns: station, item, cartons, pieces,
  net kg, active hours, pieces/hour, target/hour, % of target.
- **Productivity by Operator**: same shape per operator (Pack Operator name and employee), manager roles only.
- **Downtime**: station, kind, state, from, to, minutes; totals per station and per kind.
- **Day-End Stock**: filter date (default today), company. Sections as rows: finished goods by item and warehouse
  (Bin or stock ledger as at the date), raw material, scrap, plus cartons awaiting shift close and cartons not yet
  posted, with the footer note about work in process.
- All: role-gated like the existing reports, every cell escaped, site timezone for "today".

## Floor plan page

Route `/desk/floor-plan` (check: the slug must not equal a doctype's), page name "floor-plan". A grid from the
stations' `floor_x`/`floor_y`; a tile shows station code, zone, state (Online, Offline, Scale fault, Printer fault),
operator now (last carton operator today), cartons and pieces today, percent of target. Colour from state with a text
label (never colour alone). Clicking a tile opens the Pack Station form. Add it to the Packing workspace and sidebar.

## Risks

1. Active-time rules are conventions; the numbers are indicative and the report says how they are computed.
2. The scheduled job needs the Frappe scheduler running (the dev site has no workers: see the README); without it
   Offline entries are not written (the Online card still works).
3. A custom Page is code to maintain and Frappe 16's route and shell handling already caught us once: every link is
   click-tested in the browser.

## Build order

1. Data fields, Station Status Log, telemetry hook, scheduler job, settings.
2. Productivity by Station and by Operator reports.
3. Day-End Stock report and workspace cards.
4. Downtime report.
5. Floor plan page, workspace and sidebar.
6. End-to-end on the dev site with demo data, browser click-through of everything, README.
