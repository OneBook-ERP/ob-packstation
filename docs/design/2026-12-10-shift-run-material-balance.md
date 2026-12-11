# Shift Run and Material Balance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Per-line, per-shift tally of weighed cartons that, when the supervisor enters the input kg, posts true Work Order, Job Card (one time log per operator), foil transfer and one Manufacture entry with scrap, and reports input, output, scrap and ratio.

**Architecture:** New `Shift Run` doctype in `ob_packstation`; cartons of stations in the new posting mode "Shift Close" are assigned to the open run for their line and wait as "Awaiting Shift Close"; a close action posts per item in a background job reusing the engine's lock, retry and idempotency patterns in `ob_packstation/stock_posting.py`.

**Tech Stack:** Frappe 16.50 / ERPNext 16.52 (India Compliance installed), Python, JS desk forms, script reports. App: `/Users/harris/pilot/benches/ssie/apps/ob_packstation`. Run tests: `cd /Users/harris/pilot && uv run pilot -b ssie frappe --site waorder.localhost run-tests --app ob_packstation [--module ob_packstation.tests.<m>]`.

**Spec:** `/Users/harris/projects/frappe-box/docs/superpowers/specs/2026-12-10-shift-run-material-balance-design.md` (includes the spike result: read it first).

## Global Constraints

- Tabs for indentation in Python; match existing style; commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Posting stays OFF by default; the existing modes (Receive Finished Goods, Complete Work Order) must keep working and their 356 tests must stay green.
- When building a Work Order through the API call `set_work_order_operations()` before insert; submit the Job Card before the Manufacture entry; Job Card completed quantities sum to at most the Work Order quantity; items need a GST HSN (6 or 8 digits; demo items use 761519).
- Scrap row in the Manufacture entry: `secondary_item_type = "Scrap"`, zero basic rate with `allow_zero_valuation_rate`.
- Sidebar and workspace: any new desk link goes in the existing "Packing" workspace and "Packing" sidebar; never name something with the slug of a doctype; workspace number-card rows are labelled with the card name; bump `modified` in changed standard JSON files (migrate skips them otherwise).
- Every desk-facing task ends with a browser check on `http://localhost:8102` (Chrome tools), clicking every new link, and saves no passwords anywhere. A task is not done without it.
- Dev site facts: company "Sri Poovathal Polychem Industry"; warehouses "Stores - SPPI", "Work In Progress - SPPI", "Finished Goods - SPPI"; Workstation "Press Line 1" (station S01 linked); Operation "Weigh and Pack"; items "Aluminium Foil Roll" (Kg), "Aluminium Scrap" (Kg); demo items "Round 500ML T/T", "Rect 750ML W/T", "Aluminium 750ML" are stock items with serial numbers (stock UOM Box); Employees HR-EMP-00001..00004 (Test Operator 1..4); Stock Settings serial switch is ON.

## Review Focus

- Late cartons (arrive after their run closed) attach to the line's open run and are flagged late; never lost, never double-posted.
- Close pressed twice / job retried after a failure in the middle: no second Work Order, Job Card or Stock Entry; each created document is recorded on the run before the next step.
- Input kg of zero or below output kg: refused with a clear message (negative scrap).
- A run with several items: allocation sums to input kg exactly; rounding remainder goes to the largest item.
- An operator without an Employee, a station without a line, or an item without a BOM carrying the operation: close refused up front, naming what is missing, before anything is created.
- A carton closed at exactly a shift boundary or across midnight lands in exactly one shift.

---

### Task 1: Settings, links, and the serial-per-carton proof

**Files:** Modify `ob_packstation/pack_station/doctype/pack_station_settings/pack_station_settings.json` (+ `.py`/`.js` if validation needed), `pack_station/doctype/pack_operator/pack_operator.json`, `pack_station/doctype/carton/carton.json`, `pack_station/doctype/pack_station/pack_station.json` and `pack_station_item.json` (the `production_mode` Select gets the option "Shift Close"); Create child doctypes `pack_shift` (shift_name Data, from_time Time, to_time Time) and `pack_item_standard` (item Link, ratio Float); tests `tests/test_shift_settings.py`; spike script (throwaway, deleted after) proving serial numbers per carton on one aggregate Manufacture entry.

**Interfaces:**
- Produces: Pack Station Settings fields `shifts` (table Pack Shift), `default_io_ratio` (Float, default 1.15, must be >= 1), `item_standards` (table Pack Item Standard), `scrap_item` (Link Item, default "Aluminium Scrap"), `scrap_warehouse` (Link Warehouse); `production_mode` option "Shift Close" (also `default_mode`); Pack Operator `employee` (Link Employee, optional); Carton `shift_run` (Link Shift Run, read-only, `late_for_shift` Check read-only), Carton `stock_status` option "Awaiting Shift Close"; helper `get_shift_for(dt: datetime) -> tuple[str, date]` returning (shift_name, shift_date) honouring midnight-crossing shifts (a 22:00-06:00 shift's date is the day it started), and `get_io_ratio(item: str) -> float`, both in `ob_packstation/shift_run.py` (new module).

- [ ] Step 1: failing tests: `get_shift_for` for a day shift, a night shift crossing midnight, exactly the boundary minute (belongs to the shift that starts then), no shift configured (raises a clear error); `get_io_ratio` item override beats default; settings validation (shifts must not overlap, ratio >= 1).
- [ ] Step 2: implement fields, child doctypes, helpers, migrate; tests green; existing suite green.
- [ ] Step 3: serial-per-carton spike script on the dev site inside a transaction that is rolled back: serial item, one Manufacture entry for 3 cartons with a Serial and Batch Bundle holding 3 serial numbers (carton codes); report what works and the exact API calls in the task report; delete the script.
- [ ] Step 4: commit.

### Task 2: Shift Run doctype, carton assignment, live totals

**Files:** Create `ob_packstation/pack_station/doctype/shift_run/` (json, py, js), `ob_packstation/shift_run.py` additions, `tests/test_shift_run.py`; Modify the carton receive path in `ob_packstation/api.py` (where a carton is accepted from a station) and `stock_posting.py` hook for the new mode.

**Interfaces:**
- Consumes: Task 1 helpers and fields.
- Produces: doctype `Shift Run` (naming `SR-.YYYY.-.#####`): `line` (Link Workstation), `shift`, `shift_date`, `status` (Open, Closed, Posting, Posted, Failed), `input_kg` (Float), computed `output_kg`, `scrap_kg`, `io_ratio`, `standard_ratio`, `variance_kg`, `variance_pct`, `cartons`, `pieces`, `error`; child tables `items` (Shift Run Item: item, cartons, pieces, net_kg, input_kg_allocated, work_order, job_card, stock_entry) and `operators` (Shift Run Operator: operator, employee, cartons, pieces, first_carton_at, last_carton_at); function `assign_to_shift_run(carton) -> str` (returns run name; creates/gets the open run for the carton's station line and `closed_at`; late rule: if the matching run is not Open, attach to the line's current Open run, else create one for the current shift, and set `late_for_shift`); `refresh_totals(run)`; unique (line, shift, shift_date) among non-late runs. A carton from a station in Shift Close mode gets `stock_status = "Awaiting Shift Close"` and its `shift_run`; stations without a line in Shift Close mode: the carton is accepted but marked Held with a clear `stock_error`.

- [ ] Step 1: failing tests: assignment creates one run per (line, shift, date) and reuses it; two stations on one line share a run; totals and per-operator rows update; late carton rule; a station without a line goes Held; concurrent assignment does not create two runs (row lock/unique).
- [ ] Step 2: implement; Step 3: tests and existing suite green; Step 4: commit.

### Task 3: Close engine

**Files:** Create `ob_packstation/shift_close.py`, `tests/test_shift_close.py` (real Work Orders/BOMs built in fixtures, like `WorkOrderFixtures`); Modify `shift_run.py` (whitelisted `close_shift_run(name, input_kg, allocation=None)` and `repost_shift_run(name)`), `hooks.py` if a scheduler/queue entry is needed.

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces: `close_shift_run(name: str, input_kg: float, allocation: str | None = None) -> dict` (Pack Station Manager roles; validates up front: input > 0 and >= output kg, every item has a BOM with operation "Weigh and Pack" on the run's line workstation, every operator in the run has an Employee, items stock-tracked; allocation JSON `{item: kg}` must sum to input_kg, default proportional to output kg with the remainder on the largest item; sets status Closed then enqueues `post_shift_run`); `post_shift_run(name)` per item: Work Order (qty = pieces in stock UOM terms the existing engine uses for the item's stock basis; `set_work_order_operations()`; planned start = first carton time), Job Card (time log per operator: first to last carton at that item, completed_qty = their quantity, employee from Pack Operator; if no cartons by an operator, none), submit Job Card, Material Transfer for Manufacture of the allocated foil kg (foil item from the BOM; source "Stores - SPPI"-style = the BOM raw warehouse or Settings default), Manufacture entry consuming the allocated actual kg, receiving the finished goods with serial numbers = carton codes (per Task 1 findings), scrap row = allocated kg minus the item's net kg if positive; marks cartons Posted with `stock_entry`; each document's name saved on the run item row and committed before the next step so a retry resumes; deadlock/stale guards as in the existing engine; failure sets the run Failed with `error`, cartons stay Awaiting Shift Close.

- [ ] Step 1: failing tests: happy path (2 operators, 1 item): Work Order Completed, Job Card submitted with 2 time logs and employees, WIP foil zero, finished goods quantity and serial numbers, scrap row, cartons Posted; two items with allocation; refusals (zero input, input below output, missing employee, missing BOM operation, no line) create nothing; retry after a forced failure after the transfer resumes without a second Work Order/Transfer; double press of close; Posting mode off.
- [ ] Step 2: implement; Step 3: green incl. existing suite; Step 4: commit.

### Task 4: Material Balance report, cards, chart, workspace

**Files:** Create report `ob_packstation/pack_station/report/material_balance/` (json, py, js), number cards "Open Shift Runs", "Awaiting Shift Close", "Scrap Percent Today"; chart "Input Output Ratio by Shift"; `tests/test_material_balance.py`; Modify the Packing workspace JSON (cards, chart, report link, Shift Run shortcut), the Packing sidebar JSON (Shift Runs, Material Balance), `ob_packstation/reports.py` (role gate), README.

**Interfaces:** Consumes Shift Run fields. Produces report "Material Balance": filters from/to date, line, item, shift; columns shift_run (Link), date, shift, line, item, input_kg, output_kg, scrap_kg, scrap_pct_of_input, ratio, standard, variance_kg, variance_pct; row flag when ratio > standard; footer note that scrap is input minus output and includes unpacked containers and rejects; escaping like the other reports.

- [ ] Step 1: failing tests (numbers from the spec example: 1150 in, 1000 out = ratio 1.15, scrap 150 = 13.04%; 1300 in = 1.30 flagged), role gate, escaping. Step 2: implement; Step 3: green; Step 4: browser check of workspace render, each new card click, report open from workspace and sidebar; Step 5: commit.

### Task 5: Supervisor desk experience

**Files:** `shift_run.js`, `shift_run.py`, `carton.js`, `carton_list.js`, `pack_station.js`, README.

- [ ] Shift Run form: live totals dashboard, an input kg field with an allocation table when several items, "Close shift" button (confirm dialog stating what will be created), Repost for Failed, error banner, links to the Work Order/Job Card/Stock Entry; read-only once Closed; Carton form banner for Awaiting Shift Close and late cartons; Shift Run list with status indicators and filters; Pack Station form hint when mode is Shift Close and no line is set.
- [ ] Browser check: open a run, enter input, see the allocation, close, see Posted and the links; screenshots saved to the app repo `docs/`.

### Task 6: End-to-end proof on the dev site and docs

- [ ] Using real hardware-shaped data on the dev site (S01 in Shift Close mode, BOMs for the three demo items with the foil quantities from the 1.15 ratio, stock of foil received, four test operators linked as Pack Operators with employees): create cartons by the station API as two operators, open the run in the browser, close with input kg, verify in the browser: Work Order Completed, Job Card with two employees, Stock Entry with serial numbers, foil WIP zero, Material Balance row and workspace cards. Fix whatever breaks. Update README "Shift close" section; final whole-branch review; push.
