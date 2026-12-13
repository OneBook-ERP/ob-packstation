# Architecture

For engineers. Every statement here was checked against the code on `main` (2026-12-11). Module paths are relative to `ob_packstation/ob_packstation/`.

## 1. Code map

| File | Role |
|---|---|
| `hooks.py` | Document event hooks and the 5-minute scheduler job list. |
| `api.py` | The station API and the operator credential methods. |
| `credentials.py` | PBKDF2 hashing for PINs and badges; PIN and badge format checks. |
| `stock_posting.py` | Posting settings, effective mode and basis, the per-carton posting engine, Repost, Cancel posting, pin Work Order, Repost all, Post existing cartons, enable stock tracking, Stock Entry event handlers. |
| `item_standards.py` | Per-item packing weight, box tolerance and hold times with the site defaults, their ranges, and the check of a box tolerance against every station's target and tolerance. |
| `shift_run.py` | Shifts, ratios, break gap, assignment of cartons to Shift Runs, live totals, desk state, close and repost entry points. |
| `shift_close.py` | The close engine: preview, plan, allocation, background posting, cancel guards. |
| `status_log.py` | Station Status Log writer and the Offline sweeper. |
| `reports.py` | Shared helpers for the script reports (roles, date ranges, row limits, escaping). |
| `productivity.py`, `material_balance.py`, `day_end_stock.py`, `downtime.py` | Logic of the management reports. |
| `pack_station/` | The Frappe module: DocTypes, reports, number cards, charts, page, workspace, sidebar, print format. |
| `patches/` | Post-model-sync patches (quantities, roles, sidebar rename). |
| `desktop_icon/`, `dock/` | The Pack Station icon and the ERPNext rail entry. |

## 2. DocType map

Naming and tracking: a "Tracked" DocType keeps a version history.

### Main DocTypes

| DocType | Purpose | Key fields | Notes |
|---|---|---|---|
| **Carton** | One closed carton. The proof record. | `carton_code` (the name), `station`, `item`, `status` (Closed or Voided), `operator`, `closed_by`, `pack_count`, `packs_per_carton`, `items_per_pack`, `qty`, `total_weight_grams` (the net: sum of the packs), the Box section (`box_weighed`, `packing_weight_grams`, `box_tolerance_grams`, `expected_gross_grams`, `gross_weight_grams`, `box_override`, `override_reason`, `override_supervisor`), `target_weight_grams`, `tolerance_grams`, `is_partial`, `closed_at`, `received_at`, `item_differs_from_station`, `review_note`, label fields (`label_status` Pending/Printed/Skipped, `label_printed_at`, `label_skipped_by`, `label_skip_reason`, `reprint_count`), stock fields (`stock_status`, `stock_entry`, `cancelled_stock_entry`, `stock_mode_used`, `stock_error`, `stock_posted_at`, `stock_attempts`, `company`, `warehouse`, `work_order`, `batch_no`), `shift_run`, `late_for_shift`, child table `packs`. | Tracked. Weighing fields are immutable after insert. Stock fields are written only by the posting engines. No role has delete. |
| **Pack Station** | A weighing station. Named by `station_code`. | `item` (default item), `target_weight_grams`, `tolerance_grams`, `packs_per_carton`, `items_per_pack`, `workstation` (the line), `target_warehouse`, `production_mode`, `stock_basis`, `allow_zero_valuation_rate`, `items` (Pack Station Item), `api_user`, `enabled`, telemetry (`last_seen`, `sync_pending`, `scale_state`, `printer_state`, `software_version`), `target_pieces_per_hour`, `floor_x`, `floor_y`, `floor_zone`. | Tracked. Station code cannot change. |
| **Pack Operator** | A person who packs. Named by `operator_id`. | `full_name`, `role` (Operator or Supervisor), `enabled`, `all_stations`, `stations`, `employee`, credential fields (`pin_hash`, `pin_salt`, `pin_iterations`, `badge_hash`, and flags `pin_set`, `badge_set` with change times). | Tracked. Never deleted: untick Enabled. Hashes are written only by Set PIN and Set Badge. |
| **Pack Station Settings** (single) | Site configuration. | `enable_stock_posting`, `default_mode`, `default_stock_basis`, `default_target_warehouse`, `auto_submit`, `if_no_work_order`, `posting_user`, `max_attempts`, `shifts`, `break_gap_minutes`, `default_io_ratio`, `item_standards`, `default_pack_hold_seconds`, `default_box_hold_seconds`, `scrap_item`, `scrap_warehouse`, `foil_warehouse`, `wip_warehouse`, `fg_warehouse`. | Tracked. Validated on save (shifts, ratios, break gap, the item-standard range checks for packing weight, box tolerance and holds, and a cross-check of every enabled station and item when posting rules or standards change). |
| **Shift Run** | The tally of one line for one shift and date. Named `SR-.YYYY.-.#####`. | `line` (Workstation), `shift`, `shift_date`, `status`, `closed_at`, `run_key` (unique), `input_kg`, `output_kg`, `scrap_kg`, `io_ratio`, `standard_ratio`, `variance_kg`, `variance_pct`, `cartons`, `pieces`, `error`, tables `items` and `operators`. | Tracked. While Open, a desk save may change only `input_kg` and each item's `input_kg_allocated`. Once closed, no save. |
| **Station Status Log** | History of Online, Offline, Scale and Printer states. | `station`, `status_kind`, `state`, `started_at`, `ended_at`, `duration_minutes`. | Written only by the system. One open row (no `ended_at`) per station and kind. |

### Child tables

| DocType | Parent | Fields |
|---|---|---|
| Carton Pack | Carton | `sequence`, `weight_grams`, `weighed_at` |
| Pack Station Item | Pack Station | `item`, weighing settings, `enabled`, `production_mode`, `stock_basis`, `allow_zero_valuation_rate`, `target_pieces_per_hour`, button Enable stock tracking |
| Pack Operator Station | Pack Operator | `station` |
| Pack Shift | Pack Station Settings | `shift_name`, `from_time`, `to_time` |
| Pack Item Standard | Pack Station Settings | `item`, `ratio` (blank or 0: the default ratio), `packing_weight_grams`, `box_tolerance_grams`, `pack_hold_seconds`, `box_hold_seconds` |
| Shift Run Item | Shift Run | `item`, `cartons`, `pieces`, `net_kg`, `input_kg_allocated`, and the documents the close made: `work_order`, `job_card`, `material_transfer`, `stock_entry` |
| Shift Run Operator | Shift Run | `operator`, `employee`, `cartons`, `pieces`, `first_carton_at`, `last_carton_at` |

### Relations to ERPNext

```mermaid
erDiagram
    "Pack Station" ||--o{ Carton : sends
    "Pack Station" }o--|| Workstation : "line"
    "Pack Station" }o--|| User : "api_user"
    "Pack Operator" ||--o{ Carton : "packs / closes"
    "Pack Operator" }o--o| Employee : "employee"
    "Shift Run" ||--o{ Carton : tallies
    "Shift Run" }o--|| Workstation : "line"
    "Shift Run" ||--o{ "Shift Run Item" : has
    "Shift Run Item" }o--o| "Work Order" : made
    "Shift Run Item" }o--o| "Job Card" : made
    "Shift Run Item" }o--o| "Stock Entry" : "transfer, manufacture"
    Carton }o--o| "Stock Entry" : posted_by
    Carton }o--o| "Serial No" : "same name"
```

## 3. Engines

### 3.1 Receiving a carton (`api.receive_carton`)

1. Resolve the calling station from the session user. Validate the payload. Check the station code and the item.
2. If the code is new: insert the Carton (status Closed, stock status Not Applicable, review note if anything looks odd). A concurrent duplicate insert is caught and treated as already stored.
3. `shift_run.receive_into_run(code)`: if the carton's effective mode is Shift Close, assign it to a Shift Run (see 3.2) and return. Otherwise `stock_posting.enqueue_posting(code)`.
4. `enqueue_posting` does nothing when posting is off. Otherwise it sets Stock Status Pending and, after the request commits, enqueues `post_carton` on the `default` queue with job id `ob_packstation_post_carton::<code>` (deduplicated). Any queue error is logged and leaves the carton Pending for the sweeper.
5. Update `last_seen` on the station and note contact in the status log.

**Box fields.** The station weighs the closed box (for an item whose Box Tolerance is above 0) and sends the result with the carton. `receive_carton` reads it in `read_box`:

- Missing keys (an older station) or `box_weighed` false: stored as not box weighed, `gross_weight_grams` = `total_weight_grams` (set in `Carton.validate_box`), the packing weight and tolerance as sent.
- Refused (ValidationError, the station quarantines the carton): `box_weighed` or `box_override` that is not true or false, a number key that is not a number, `box_weighed` true with a gross not above 0, an override without a reason, a reason or supervisor that is not text.
- Stored and noted for review, never refused (the carton is proof): an expected gross that is not net plus packing, a weighed box outside its window without an override, an `override_supervisor` that is not a Pack Operator (kept out of the link), `box_override` sent for a box not weighed (ignored).
- The reply carries `box_weighed`, the stored value.
- All Box fields are read-only and immutable after insert. The patch `set_carton_gross_weights` set the gross to the net on cartons received before the upgrade.

`total_weight_grams` stays the net. Shift Run `net_kg`, Material Balance, Productivity (net kg) and the Floor Plan read `total_weight_grams` (`shift_run.py` sums it into the item's `net_kg`, which Material Balance reads; `productivity.py` and `floor_plan.py` read it directly), so packing material is never counted as aluminium output. The Carton Label print format and `lookup_carton` show the gross.

### 3.2 `assign_to_shift_run(carton)`

- The line is the station's Workstation. No Workstation: a ValidationError, so the carton is Held with the reason.
- `get_shift_for(closed_at)` finds the shift. A shift that crosses midnight is dated the day it started. The boundary minute belongs to the shift that starts then. No shift covers the time: Held.
- `get_or_create_run(line, shift, date)` uses the unique `run_key` (`line|shift|date`). Lookup takes no lock (a locking read of a missing key would take a gap lock and two first cartons would deadlock). On a missing run it inserts inside a savepoint. If another process created it meanwhile, the unique key refuses the insert, the loser rolls back to the savepoint and takes the winner's run with a locking re-read.
- If that run is no longer Open, the carton is late: it goes to the line's run for the current shift if Open, else the line's newest Open run, and `late_for_shift` is set. With no open run at all: Held.
- `refresh_totals(run)` locks the run, recounts closed cartons per item and operator with locking reads, rewrites the item and operator rows (keeping the document names a close recorded) and recomputes the balance.
- Result: Stock Status Awaiting Shift Close, `shift_run` set.

### 3.3 Closing a shift (`shift_close`)

Entry: `shift_run.close_shift_run(name, input_kg, allocation)`, POST, Pack Station Manager or System Manager.

**Close (synchronous, in the request):**

1. Refuse unless stock posting is on and the run is Open. Lock the run. `input_kg` must be above 0.
2. `refresh_totals`, then `close_plan`. It returns every problem at once: input below output, no cartons, an item with 0 kg, split invalid, per item (no stock item, no default BOM with exactly the operation Weigh and Pack on the line, BOM with secondary items, not exactly one raw material, foil not in Kg, scrap item missing, a warehouse missing, carton without operator, operator without Employee, basis problems), workstation production capacity too low, foil short in the foil warehouse (unless negative stock is allowed). Any problem: nothing is changed, the run stays Open.
3. Write each item's allocated input kg, set the run Closed with `input_kg` and `closed_at`, comment on the run, queue the posting job.

**Allocation:** by default each item gets its output kg plus a share of the scrap in proportion to its output kg; the rounding remainder goes to the item with most output. A supervisor split must name every item, give each at least its output, and add up to the input.

**Posting job (`post_shift_run`, queue `long`, timeout 3600 s, job id `ob_packstation_post_shift_run::<run>`, deduplicated):**

For each item row with cartons, in order, the next missing step is made. Each step creates exactly one document, stores its name on the Shift Run Item row, and commits before the next step:

| Step | Field recorded | What is made |
|---|---|---|
| 1 | `work_order` | A Work Order for the item, quantity from the cartons (Job Card logs when all cartons have operators), planned from the first log time, foil from the foil warehouse, WIP and FG warehouses; inserted and submitted so ERPNext makes the Job Card. |
| 2 | `job_card` | The Work Order's single Job Card with one time log per operator stretch (employee, from, to, completed qty), submitted. ERPNext refuses a Manufacture entry before this. |
| 3 | `material_transfer` | A Material Transfer for Manufacture of the item's allocated foil kg, foil warehouse to WIP. |
| 4 | `stock_entry` | One Manufacture entry: foil row at the allocated kg from WIP, finished goods with the carton codes as Serial Nos (when the item is serial tracked), and a scrap row (allocated kg minus net kg) at zero rate with `secondary_item_type` Scrap. The item's cartons become Posted with this entry, Work Order, warehouse and company. |

Run status: Closed, then Posting once the job starts, then Posted when every item has all four documents. On any non-retryable error the run is Failed with `error` set (first 1000 characters), everything already made is kept. Posting runs as the Posting User from settings (default Administrator).

Time logs (`time_segments`): per operator, consecutive cartons of one item form a stretch from the first carton to the operator's first carton of the next stretch; the last stretch ends at the last carton, at least 1 minute long. Times are clamped to the shift window. A late carton counts from its run's shift start.

**Repost (`repost_shift_run`):** allowed on Failed, Closed or Posting runs. Sets the status back to Closed (or leaves Posting), clears `error`, queues the job. The job resumes after the last recorded document, so nothing is made twice.

**Preview (`get_close_preview`):** the same plan without creating anything; powers the supervisor's dialog.

### 3.4 Per-carton posting (`post_carton`)

Used by Receive Finished Goods and Complete Work Order. A carton of a Shift Close item is routed to the Shift Run instead (`make_entry` calls `shift_close_values`).

1. Lock the Carton row (`lock_carton`). Skip unless posting is on, there is no Stock Entry and the status is Pending or Failed. A Failed carton at Max Attempts is left alone.
2. A voided carton becomes Not Applicable ("voided before it was posted").
3. Inside a savepoint, as the Posting User, `make_entry`:

| Mode | Result |
|---|---|
| Receive Finished Goods | One Material Receipt into the station's Target Warehouse (else the site default). Quantity per stock basis. Serial No = carton code when the basis is Carton and the item has serial numbers. Value: the rate ERPNext resolves; a zero rate fails the carton unless Allow Zero Valuation Rate is set for that item. |
| Complete Work Order | A Manufacture entry from ERPNext's own Work Order builder. Work Order: the pinned one if it still has room, else the oldest submitted Work Order for the item and company that is Not Started or In Process, does not track semi-finished goods and has room. Room follows ERPNext's checks (quantity, over-production allowance, process loss, draft Manufacture entries). No open Work Order: the carton is Held, or received as in the row above if If No Work Order is Receive as finished goods. Open Work Orders but none with room: Failed. Requires Manufacturing Settings "Make Serial No / Batch from Work Order" off. |
| Shift Close | See 3.2 and 3.3. |

4. With Submit Stock Entries off the entry stays a draft and the carton is Draft. Submitting the draft in ERPNext turns the carton Posted (document event).
5. Any error other than a retryable one rolls back to the savepoint and records Failed (or Held for a HoldCarton) with the text and `stock_attempts + 1`. The carton itself is always kept.

### 3.5 Sweeper and retries

`stock_posting.sweep_pending` runs every 5 minutes. It queues Pending cartons without a Stock Entry (oldest received first, at most 500) and Failed cartons below Max Attempts once `5 minutes x attempts` have passed since the carton last changed. Held and Cancelled cartons are never swept.

### 3.6 Manager actions on cartons

| Action | Method | Effect |
|---|---|---|
| Repost | `repost_carton` | Failed, Held or Cancelled and no Stock Entry: set Pending, attempts 0, post now. |
| Repost all | `repost_all` | Held or Failed cartons matching filters, at most 200 per call, oldest first: set Pending and queue. Skips cartons with an entry. |
| Cancel posting | `cancel_posting` | Failed, Held or Pending carton with no entry becomes Cancelled, reason required. Never touches a Stock Entry. |
| Pin Work Order | `pin_work_order` | API only. Pending, Held, Failed or Cancelled carton: set the Work Order to use. Held goes back to Pending and is queued. |
| Post existing cartons | `post_existing_cartons` | Closed, Not Applicable cartons are queued, oldest first, at most 500 per call. |
| Release held shift cartons | `release_shift_held_cartons` | Held cartons of Shift Close stations are assigned to their runs again, at most 500. |
| Enable stock tracking | `enable_stock_tracking` | Makes a packed item a stock item, with serial numbers when it posts by Carton. Refused for an item with submitted history. |
| Activate serial numbers | `activate_serial_batch_setting` | Switches on Stock Settings serial option (System Manager or Stock Manager, needs confirm). |

### 3.7 Status machines

**Carton `stock_status`**

```mermaid
stateDiagram-v2
    [*] --> NotApplicable: carton stored, posting off
    [*] --> Pending: posting on
    [*] --> AwaitingShiftClose: Shift Close mode
    NotApplicable --> Pending: Post existing cartons
    Pending --> Posted: entry submitted
    Pending --> Draft: Submit Stock Entries off
    Draft --> Posted: draft submitted in ERPNext
    Draft --> Pending: draft deleted
    Pending --> Failed: error
    Failed --> Pending: sweeper retry or Repost
    Pending --> Held: no open Work Order
    Held --> Pending: Repost, Repost all, pin
    Pending --> NotApplicable: carton voided
    Failed --> Cancelled: Cancel posting
    Held --> Cancelled: Cancel posting
    Pending --> Cancelled: Cancel posting
    Posted --> Cancelled: entry cancelled in ERPNext
    Cancelled --> Pending: Repost
    AwaitingShiftClose --> Posted: Manufacture entry made
    AwaitingShiftClose --> Held: cannot be assigned to a run
    Held --> AwaitingShiftClose: Release held shift cartons
    Posted --> AwaitingShiftClose: run's Manufacture entry cancelled
```

Posting error on a Shift Close carton assignment gives Held (no line, no shift, no open run). The diagram shows the transitions the code makes; it is not a full formal table.

**Carton on the station** (not in the ERP): a carton on the Pi has the statuses open, weighing (the closed box waits on the scale), closed and voided. Only a closed carton is sent, so the ERP's Carton status stays Closed (or Voided) and a carton waiting for its box is not visible in ERPNext. See the station repository's architecture page.

**Shift Run `status`**

```mermaid
stateDiagram-v2
    [*] --> Open: first carton of line, shift, date
    Open --> Closed: Close shift (input kg entered)
    Closed --> Posting: job starts
    Posting --> Posted: all items have four documents
    Posting --> Failed: error
    Closed --> Failed: error before the job posts
    Posted --> Failed: Manufacture entry or transfer cancelled
    Failed --> Closed: Repost
```

### 3.8 Idempotency and locking

| Mechanism | Where | Why |
|---|---|---|
| Unique `carton_code` as the document name | Carton | A resent carton cannot create a second record. |
| Unique `run_key` | Shift Run | One run per line, shift and date, even under concurrent first cartons. |
| Row locks (`SELECT ... FOR UPDATE`) | Carton, Work Order, Shift Run and its item rows | Serialise concurrent posting, close and receive. |
| Snapshot comparison (`StaleCarton`, `StaleWorkOrder`, `StaleShiftRun`) | `lock_carton`, `lock_work_order`, `lock_run` | MariaDB runs at REPEATABLE READ. A plain read before a lock fixes the snapshot, so a row committed by another process would be invisible. The locked row is compared with the snapshot. A difference raises an error with code 1020 so the job runner rolls back and runs the step again in a fresh transaction. |
| Fixed lock order: Carton, then Work Order, then ERPNext's rows. Shift Run: run, item rows, cartons, ERPNext rows. | Engines | Avoid deadlocks. |
| Savepoints | Posting, assignment | A failed carton posting rolls back only its own work and records Failed. |
| One document per step, recorded and committed before the next | Shift close | Resume after a crash without duplicates. |
| `job_id` with `deduplicate=True` | Both enqueue calls | A job already queued or running is not queued twice. |
| Enqueue after commit | `after_commit` | The worker never sees a carton the request has not committed. A queue error is logged and the sweeper covers it. |
| Deadlock or lock timeout retries | `is_retryable`, 3 attempts in a shift close job | Not the carton's or run's fault, so nothing is recorded as failed. |

### 3.9 Cancel handling (document events in `hooks.py`)

| Event | Handler | Effect |
|---|---|---|
| Stock Entry `on_submit` | `on_stock_entry_submit` | A carton's draft entry (or an amendment of its cancelled entry) submitted: carton Posted. |
| Stock Entry `after_insert` | `on_stock_entry_after_insert` | An amendment of a carton's cancelled entry becomes its entry (Draft). |
| Stock Entry `validate` | `on_stock_entry_validate` | Refuses amending a cancelled entry when the carton already has another entry, and refuses amending a Shift Run's entry (Repost the run instead). |
| Stock Entry `before_cancel` | `shift_close.before_stock_entry_cancel` | A run's Material Transfer cannot be cancelled while its Manufacture entry exists. |
| Stock Entry `on_cancel` | `on_stock_entry_cancel` | Per-carton entry: carton Cancelled, entry unlinked (kept as `cancelled_stock_entry`), can be reposted. Run entry: the run forgets the document, fails with a message, and a cancelled Manufacture entry returns its cartons to Awaiting Shift Close. Repost rebuilds it for the same Work Order and Job Card. |
| Stock Entry `on_trash` | `on_stock_entry_trash` | Deleting a carton's draft entry returns the carton to Pending (Failed when posting is off). |
| Work Order and Job Card `before_cancel` | `shift_close.before_work_order_cancel`, `before_job_card_cancel` | A Work Order or Job Card made by a Shift Run cannot be cancelled, because Repost reuses them. |

A carton that has been posted cannot be voided from the desk. To undo, cancel its Stock Entry in ERPNext. A carton in a closed Shift Run cannot be voided or restored.

### 3.10 Item standards (`item_standards.py`)

Per item, from the Pack Item Standard row of Pack Station Settings (site-wide, not per station): packing weight (0 to 20000 g), box tolerance (0, or 10 to 2000 g), pack hold (1 to 60 s), box hold (1 to 30 s). Zero or blank holds resolve to the site defaults `default_pack_hold_seconds` (10) and `default_box_hold_seconds` (3), which are themselves 1 to 60 and 1 to 30; a Single saved before the fields existed reads as 10 and 3. A box tolerance must stay below the lightest accepted pack (target minus tolerance) on the default item and every enabled item row of every enabled station that packs the item; this is checked when Pack Station Settings or a Pack Station is saved (the Station is checked against the stored tolerances, a disabled station is skipped). A box tolerance of 0 means box weigh is off for the item. There is no site default for the packing weight or box tolerance. `get_station_config` returns the resolved four values on the top level and in every entry of `items`.

## 4. Station status and offline detection

- Each config pull calls `note_contact` and records the sent Scale and Printer states with `record_state`. A printer reporting `searching` is logged as `untested`.
- `mark_offline_stations` (scheduler, every 5 minutes) sets every enabled station not seen for more than 5 minutes Offline from its last contact and closes its device rows. A station heard from again is set Online and its device rows reopen from the stored states. Stations that never called are skipped.

## 5. Reports, cards, charts and pages

All are in module Pack Station and in the Packing workspace.

### Script reports

| Report | Reference DocType | Roles |
|---|---|---|
| Carton Register | Carton | Pack Station Manager, Pack Station User, System Manager |
| Posting Exceptions | Carton | same three |
| Label Exceptions | Carton | same three |
| Station Health | Carton | same three |
| Material Balance | Shift Run | same three |
| Productivity by Station | Carton | same three |
| Productivity by Operator | Carton | Pack Station Manager, System Manager (it names people) |
| Day-End Stock | Carton | same three |
| Station Downtime | Station Status Log | same three |

Reports show at most 5000 rows. Productivity and the Floor Plan read at most 200,000 cartons, newest first, and say so when older ones were left out.

The Carton Register shows Net (g) (`total_weight_grams`), Gross (g), Box Weighed, Box Override, Override Reason and Override By, and has a filter **Overridden boxes only** (box override = 1) beside the date range, station, item, operator, stock status and label status filters.

### Number cards (10)

Cartons Today, Pieces Today, Cartons Waiting to Post (Pending and Draft), Failed Postings, Held (no Work Order), Stations Online (method `reports.stations_online`), Labels Skipped 30 Days, Open Shift Runs, Awaiting Shift Close, Scrap Percent Today (method `material_balance.scrap_percent_today`).

### Charts (4)

Cartons per Day (count by `closed_at`, daily), Cartons per Station, Pieces per Item, Input Output Ratio by Shift (group by shift on Shift Run).

### Pages and workspace

| Item | Detail |
|---|---|
| Floor Plan page (`floor-plan`) | Roles: Pack Station User, Pack Station Manager, System Manager. `get_floor_plan` returns placed stations and the unplaced list. Refreshed every 30 seconds in the browser. |
| Workspace **Packing** | Ten cards, four charts, ten shortcuts, links to the nine reports, the Pack Station DocTypes, the Floor Plan and five ERPNext DocTypes (Work Order, BOM, Stock Entry, Serial No, Item). Public, restricted to the three roles. |
| Sidebar **Packing** | The same links. |
| Desktop icon **Pack Station** | Link to the Packing workspace sidebar, for icon-grid sites. |
| Dock entry | Mounted on the `erpnext` rail as "Pack Station" (`mount_on` is `erpnext`). |
| Print format | Carton Label. |

## 6. Scheduler jobs

Declared in `hooks.py`, cron `*/5 * * * *`:

| Job | What it does |
|---|---|
| `stock_posting.sweep_pending` | Queue Pending cartons and due Failed cartons. |
| `status_log.mark_offline_stations` | Write Offline rows for quiet stations. |

Queues in use: `default` (per-carton posting), `long` (shift close posting). The scheduler and workers must run in production.

## 7. Roles and permissions

| Capability | Station API user | Pack Station User | Pack Station Manager | System Manager |
|---|---|---|---|---|
| Call the station API | Yes (its own station only) | No | No | No |
| Read Carton, Shift Run, Station Status Log | Through the API only | Read | Read, export | Read, write, export |
| Delete Carton | No | No | No | No |
| Edit Pack Station, Pack Operator, Pack Station Settings | No | No | Yes (not credentials) | Yes |
| Set PIN, Set Badge | No | No | No | Yes |
| Open the nine reports and the Floor Plan | No | All except Productivity by Operator | All | All |
| Repost, Repost all, Cancel posting, pin Work Order, Post existing cartons, Enable stock tracking | No | No | Yes | Yes |
| Close shift, Repost a run, Release held shift cartons | No | No | Yes | Yes |
| Activate serial numbers (Stock Settings) | No | No | No | Yes (also Stock Manager) |

Notes:

- The station API user is a normal Frappe user with no roles. Its methods find the Pack Station whose `api_user` is the session user and write with their own permission bypass.
- The roles Pack Station Manager and Pack Station User are created by the patch `create_roles`. Their permissions live in the DocType and report JSON files.
- Pack Station Manager has no write on Carton and no Item write: the actions above write through their own checks.
- Posting runs as the **Posting User** from Pack Station Settings (default Administrator). It needs Work Order read and Stock Entry create and submit, Shift Close also makes Work Orders, Job Cards and Stock Entries as this user, so it needs rights for those as well (not verified for a non-Administrator user).

## 8. Data flow: a carton arrives

```mermaid
sequenceDiagram
    participant Pi as Station (Pi)
    participant API as api.receive_carton
    participant DB as Database
    participant Q as Queue (default)
    participant W as Worker
    participant ERP as ERPNext

    Pi->>API: POST carton JSON
    API->>API: find station, validate payload
    API->>DB: insert Carton (Closed, Not Applicable)
    alt station effective mode is Shift Close
        API->>DB: assign to Shift Run, Awaiting Shift Close, refresh totals
    else posting on
        API->>DB: Stock Status Pending
        API-->>Q: enqueue post_carton after commit
    end
    API-->>Pi: created, carton_code, label_status
    Q->>W: post_carton(code)
    W->>DB: lock Carton, re-check entry
    W->>ERP: Material Receipt or Manufacture entry
    W->>DB: Carton Posted (or Failed or Held with the reason)
```

## 9. Data flow: a shift close

```mermaid
sequenceDiagram
    participant S as Supervisor
    participant UI as Shift Run form
    participant SV as shift_close.close
    participant Q as Queue (long)
    participant W as post_shift_run
    participant ERP as ERPNext

    S->>UI: enter Input kg, press Close shift
    UI->>SV: get_close_preview (no changes)
    SV-->>UI: what will be made, problems
    S->>UI: confirm
    UI->>SV: close_shift_run(name, input_kg, allocation)
    SV->>SV: lock run, refresh totals, close_plan (all checks)
    SV->>SV: run Closed, allocated kg stored
    SV-->>Q: enqueue post_shift_run after commit
    Q->>W: post_shift_run(name)
    loop each item, each step, commit after each
        W->>ERP: Work Order (submit)
        W->>ERP: Job Card with operator time logs (submit)
        W->>ERP: Material Transfer for Manufacture (foil kg)
        W->>ERP: Manufacture entry (foil, finished goods with serials, scrap)
        W->>SV: record document name on Shift Run Item
    end
    W->>SV: run Posted (or Failed with reason, Repost resumes)
```

## 10. Roll inward

Foil is received roll by roll. A roll is an ERPNext **Batch** named by the supplier's batch number. Design: [`design/2026-12-13-roll-foundation.md`](design/2026-12-13-roll-foundation.md).

| Piece | What it does |
|---|---|
| **Loading Slip** (child **Loading Slip Roll**) | The rolls a supplier says are on a truck, typed in or imported from the dispatch-detail PDF (`roll_slip_parser.py`, `loading_slip.py`). Items are matched by the supplier's section code (Item Supplier, Supplier Part No) |
| Custom Fields on **Batch** (`roll_fields.py`) | Supplier and our weights, variance, flag, claim date, who received it and roll status. `roll_weights.py` computes them and refuses to rewrite a recorded weight without a reason |
| **Roll Inward** page (`roll_inward.py`) | Scan, type our gross and net, confirm: creates the Batch. A manager can mark a roll missing or add one that is not on the slip |
| `roll_receipt.py` | When no roll is still expected, books one Purchase Receipt at the **supplier's net**, as the Posting User. A failure is kept on the slip (status Receipt Failed) and **Make Receipt** retries. Cancelling the receipt reopens the slip; submitting its amendment (or any receipt of these rolls) links that one to the slip, and a second receipt for the same batches is refused |
| **Roll Receipt Variance** report, notification "Roll Claim Window Closing" | Our weight against the supplier's; the reminder goes to Pack Station Managers a day before `claim_by` |

```
PDF or typing -> Loading Slip (Expected) -> scan + weigh each roll -> Batch (Receiving)
              -> last roll -> Purchase Receipt (Received) -> Batch roll_status In Store
```

