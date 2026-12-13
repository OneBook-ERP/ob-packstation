## What this app is

`ob_packstation` is the ERPNext side of a weigh-and-pack station project for SPPI, an aluminium-container maker. Raspberry Pi stations on the factory floor weigh packs of containers and close cartons. This app receives those cartons, keeps the station, operator and shift records, posts stock to ERPNext, and gives managers reports, number cards, a Packing workspace and a Floor Plan. The station software lives in a separate repository (`OneBook-ERP/packstation-pi`).

The production process is continuous: one press feeds three weighing stations, output is counted by weight, and the foil put into the line is only known when the shift ends. So the app tallies cartons during a shift and, when the supervisor enters the input kg, creates the ERPNext Work Orders, Job Cards and stock entries with the true numbers ("Shift Close").

## Documentation

| Document | What it is for |
|---|---|
| [docs/context.md](docs/context.md) | Why the project exists, the customer process, goals, key decisions, glossary, and the station API contract. Start here. |
| [docs/architecture.md](docs/architecture.md) | DocTypes, the posting and shift-close engines, status machines, locking, reports, scheduler jobs, roles, data flow diagrams. |
| [docs/operations.md](docs/operations.md) | Installation, first-time setup checklist, the supervisor's shift runbook, troubleshooting, tests, upgrades, demo data to clean. |
| [docs/branding.md](docs/branding.md) | What is branded and how to brand ERPNext and this app's workspace icon. |
| [docs/open-points.md](docs/open-points.md) | Open decisions, customer data needed, pilot checklist, known limitations (snapshot of 2026-12-11). |
| [docs/requirements/2026-12-11-roll-traceability-and-dispatch.md](docs/requirements/2026-12-11-roll-traceability-and-dispatch.md) | Requirements from the 2026-12-11 client call: supplier rolls, weight reconciliation, serial traceability, dispatch and OTP exception. Draft, not built. |
| [docs/design/README.md](docs/design/README.md) | The design specifications and implementation plans each phase was built from. |

The sections below are the detailed reference for posting, shift close and the management views.

### Pack Station

Weigh and pack station

### Installation

You can install this app using the [bench](https://github.com/frappe/bench) CLI:

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch main
bench install-app ob_packstation
```

### Station API user

Each pack station posts cartons as its own API user, linked on the Pack Station record (`api_user`, unique per station).
Create that user with no roles at all: the API only needs the session user to match an enabled Pack Station, and it writes with its own permission bypass, so it can read and change nothing else in ERPNext.
Never copy a System Manager token onto the station Raspberry Pis: 35 stations would then hold full admin access, and a lost SD card would hand out the whole site.
Revoke a lost station by disabling its Pack Station record or regenerating that user's API secret.
Set `erp_url` in the station config to an `https://` address everywhere except the closed LAN demo, because the token is sent on every request and the operator list carries the PIN and badge hashes.

Cartons are the proof record: weights, counts, item and times are read-only, cannot be deleted by any role, and every desk change to a Pack Station or Carton is tracked in its version history.

### Pack Operators

A Pack Operator (Operator or Supervisor) logs in at a station by tapping their name and entering a 4 to 6 digit PIN, or by scanning their ID badge.
Set the PIN and badge with **Set PIN** / **Set Badge** on the operator form (System Manager only, `set_pin` / `set_badge`, POST only); only salted PBKDF2-SHA256 hashes (200,000 iterations) are stored, never the PIN or the badge code, and the hashes are hidden fields no role can read in the desk. A badge code is 8 to 64 printable characters and belongs to one operator. The badge salt is one per site, derived from the site's encryption key and then stored.
Untick **All Stations** to list the stations an operator may use. Operators cannot be deleted: untick **Enabled**; stations drop them at their next config pull.
Stations fetch their operators with `get_station_operators` (station API user only, POST only), cache them and check PINs offline. Each Carton records who packed it (`operator`, logged in when it opened) and who closed it (`closed_by`); both are read-only. An operator id the ERP does not know is left out of the link and noted for review, never refused.
A short PIN can be brute-forced from its hash by anyone holding a station's database: treat a lost station like a lost key and change the PINs of its operators.

### Stock posting

With stock posting on, every carton a station sends becomes finished-goods stock in ERPNext: one Stock Entry per carton and, for serial items, one Serial No named by the carton code (the code printed on the label).
Posting happens afterwards on the server, in a background job. The station syncs cartons exactly as before, and a posting error never refuses or slows a carton: the carton is always stored, and its **Stock Status** shows what happened.

#### The two modes

| Mode | What one carton makes | Use it when |
|---|---|---|
| **Receive Finished Goods** (default) | A submitted **Material Receipt** into the target warehouse, valued at the item's valuation rate. | You do not plan production in ERPNext, or you only want finished stock counted. No BOM or Work Order is needed. |
| **Complete Work Order** | A submitted **Manufacture** entry against a Work Order, built with ERPNext's own Work Order builder: raw materials are consumed per the Work Order (backflush or transfer for manufacture), the finished good goes to the Work Order's FG warehouse, and the Work Order's produced quantity goes up. | Planners create BOMs and Work Orders, and you want raw-material consumption and Work Order progress from the packing line. |

Complete Work Order, in detail:
- The carton uses the Work Order pinned on it, if that one still has room; otherwise the **oldest** submitted Work Order for the item and company that is Not Started or In Process, does not track semi-finished goods, and has room for the carton. Room follows ERPNext's own checks: quantity, the Manufacturing Settings over-production allowance, process loss and draft Manufacture entries.
- **No open Work Order at all:** the carton is **Held** ("No Work Order ..."), or received as finished goods (a Material Receipt) when **If No Work Order** is "Receive as finished goods".
- **Open Work Orders, but none has room:** the carton is **Failed** with "No open Work Order for item X has room for N (oldest W has R left): raise it, create a new one or pin one". It is never received instead, because production was planned.
- A completed Work Order is no longer open. The next carton of that item is Held (or received, per If No Work Order); it never posts past the Work Order's quantity.
- ERPNext's own refusals (missing raw material, nothing transferred to WIP, Job Cards not completed) fail the carton with ERPNext's text.
- The mode needs Manufacturing Settings "Make Serial No / Batch from Work Order" **off**: on, it would replace the carton codes as serial numbers. Settings and the posting job refuse Complete Work Order while it is on.
- Pinning a Work Order: a Pack Station Manager or System Manager calls `ob_packstation.stock_posting.pin_work_order(carton, work_order)` (POST). There is no desk button for it yet. A Held carton goes back to Pending and is queued; a Failed or Cancelled carton uses the pin on its next retry or Repost.

The mode is a site default, and can be overridden per item: on a Pack Station's **Other Items** row, and for the station's own default item on the Pack Station's Stock section (**Production Mode**, **Stock Basis**, **Allow Zero Valuation Rate**). "Use Site Default" follows Pack Station Settings, with one exception: on a station whose Production Mode is **Shift Close**, listed items left on "Use Site Default", and items the station does not list, are Shift Close too (Shift Close is the line's mode). An item row set explicitly to another mode keeps it.

#### Pack Station Settings

| Field | Default | Meaning |
|---|---|---|
| Enable Stock Posting | off | Off: cartons are recorded only (Stock Status "Not Applicable"). |
| Default Mode | Receive Finished Goods | See above. |
| Default Stock Basis | Carton | What one carton posts (below). |
| Default Target Warehouse | empty | Receive Finished Goods only. A Pack Station's **Target Warehouse** overrides it. Complete Work Order always uses the Work Order's FG warehouse. With neither, the carton fails: "No target warehouse: set one on Pack Station X or in Pack Station Settings". |
| Submit Stock Entries | on | Off: each entry is left as a draft (carton Stock Status "Draft"). Submitting the draft in ERPNext turns the carton Posted. |
| If No Work Order | Hold for review | Complete Work Order only: Hold for review, or Receive as finished goods. |
| Posting User | Administrator | Entries are made as this user. It needs Work Order read and Stock Entry create and submit. |
| Max Attempts | 5 | Automatic retries of a failed posting before it waits for a manager's Repost. At least 1. |

When posting is turned on, or the default mode or basis changes, saving the settings checks every enabled station and item against them (missing UOM conversions, serial items with a Pack or Piece basis, the Manufacturing serial switch) and names every problem in one message. A Pack Station is checked the same way when its items or overrides change.

#### Stock basis, units and serial numbers

- **Carton** (default): one carton is 1 unit of the item's stock UOM (for example 1 Box). A partial carton also posts 1; its real piece count stays on the Carton.
- **Pack**: the carton's pack count, in a UOM named exactly **`Pack`**.
- **Piece**: the carton's piece count, in a UOM named exactly **`Piece`**.
- For Pack and Piece, the UOM must exist and be in the item's (or its template's) UOM Conversion table. ERPNext's global fallback to 1 is not used: a missing row is refused ("Missing UOM conversion Pack for item X"). If the stock UOM must be a whole number, the conversion must give a whole number.
- **One Serial No per carton:** when the basis is Carton and the item has serial numbers, the carton code becomes the Serial No, created by ERPNext's Serial and Batch Bundle on submit. The Serial No shows the receipt or Manufacture entry, and the carton code on the label finds it.
- Serial numbers need the Carton basis. A serial item cannot post by Pack or Piece: a serial number is one unit. Pack and Piece items post by quantity without serials; the Stock Entry remarks ("Pack Station carton X from station Y") and the Carton's Stock Entry link are the trace.
- **Valuation:** the item's valuation rate is used. If it is zero, the carton fails with "Item has no valuation rate: X", unless **Allow Zero Valuation Rate** is ticked for that item on the station. In Complete Work Order the finished good's value comes from its raw materials ("Finished good X would be valued at zero: its raw materials have no valuation rate"). The app invents no cost. Note that ERPNext resolves the rate itself: when the item has no stock in the warehouse yet, ERPNext may use the item's Valuation Rate, its Standard Rate, or a buying Item Price. The zero-cost refusal applies only when the rate ERPNext resolved is 0, so check those fields before go-live.

#### Roles

| Role | May |
|---|---|
| Pack Station Manager | Edit Pack Station Settings, Pack Stations and Pack Operators (not their PIN or badge). Read and export cartons. Repost, Repost all, Cancel posting, Post existing cartons, pin a Work Order, Enable stock tracking. Has no write on Carton and no Item write: the actions write through their own checks. |
| Pack Station User | Read cartons, the workspace, cards, charts and all four reports. |
| System Manager | Everything above, including every Pack Station Manager action (Repost, Repost all, Cancel posting, Post existing cartons, pin a Work Order, Enable stock tracking). **Credentials stay System Manager only:** Set PIN and Set Badge on a Pack Operator. |
| System Manager or Stock Manager | Switch on the Stock Settings serial setting (below). |

Nobody can delete a Carton. The station API user stays role-less (see "Station API user").

#### Enabling stock tracking on items

Cartons post only for stock items. For each item a station packs:

1. **Serial switch (once per site).** ERPNext needs Stock Settings "Activate Serial / Batch No for Item" before any item can have serial numbers. A System Manager or Stock Manager presses **Pack Station Settings > Stock > Activate serial numbers**, and confirms. It is site-wide. Switching it on alone can still be undone. It becomes **irreversible** as soon as step 2 gives the first item serial numbers, before any stock is posted: ERPNext refuses to switch it off while any item has serial (or batch) tracking, or any submitted Serial and Batch Bundle exists. Who switched it on, and when, is recorded as a comment on Pack Station Settings.
2. **Enable stock tracking.** A Pack Station Manager or System Manager presses **Stock > Enable stock tracking** on the Pack Station (for its default item) or the button on an Other Items row (save the station first). Only these roles see the buttons. The item becomes a stock item. It also gets serial numbers when the serial switch is on and every station that lists it posts it by Carton; otherwise the reply says why not. The change goes through the Item document (ERPNext's validation, version history) and leaves a comment on the Item. An item already tracked is left alone, and an item no station lists is refused.
3. **Items with history are refused.** ERPNext does not allow these changes on an item with submitted documents. The action uses ERPNext's own list (Sales and Purchase Orders, Work Orders, BOMs, invoices, delivery notes, receipts, Stock Entries and so on, depending on the field) plus any stock ledger entry, and refuses with "Item X has submitted <DocType> history; use a new item code or clean up first (<DocType> <name>)". Drafts do not block. **What to do:** create a new item code for the packed product and put that on the station, or clean up the history in ERPNext first. The app never removes history and never removes serial numbers from an item.

#### Work Orders with operations (Job Cards)

A Work Order whose BOM has operations needs its Job Cards to report completed quantity before ERPNext accepts a Manufacture entry. Until they do, every carton against it fails with ERPNext's message ("Operation ... is not completed ..."). This version does not update Job Cards; that is phase 2. Because the oldest Work Order with room is picked, such a Work Order holds up the item's cartons until its Job Cards are completed, or a manager pins another Work Order. Use Work Orders without operations for packing in this version. Work Orders that track semi-finished goods are never picked.

#### Stock Status of a carton

| Status | Meaning |
|---|---|
| Not Applicable | Posting was off when the carton arrived, or the carton was voided before it posted. |
| Pending | Queued; the job (or the sweeper) will post it. |
| Draft | Entry created but not submitted (Submit Stock Entries off). Counts as waiting. |
| Posted | Entry submitted. |
| Failed | The posting raised an error, shown in Stock Error. Retried automatically (below). |
| Held | Complete Work Order found no open Work Order. **A person must act:** create and submit a Work Order, then Repost, or **Repost all** for every Held carton at once (or pin it). **Held cartons are never swept or retried automatically.** |
| Cancelled | Its Stock Entry was cancelled in ERPNext, or a manager pressed Cancel posting. It can be reposted. |

- **Retries:** a scheduled sweeper runs every 5 minutes (the site scheduler and a background worker must run). It queues Pending cartons, and Failed cartons below Max Attempts once 5 minutes × attempts have passed since the carton last changed.
- **One entry per carton:** the job locks the Carton, re-checks its Stock Entry link (drafts count), and creates the entry in the same transaction as the link. A resent carton, a second job or a Repost cannot make a second entry.
- **Corrections:** a posted carton cannot be voided. To undo, cancel its Stock Entry in ERPNext. The carton becomes Cancelled (the Serial No is kept and reused by a repost), and can then be reposted. Deleting a carton's draft entry returns the carton to Pending, and the sweeper makes a new draft.
- The Carton form shows the Stock section, a headline with the mode and basis that apply, links to the Stock Entry, Work Order and Serial No, and a **Repost** button (Failed, Held or Cancelled with no entry; managers only).

#### Packing workspace, reports, cards and charts

- The workspace is named **Packing** (`/desk/packing`): the name "Pack Station" would take the Pack Station list's URL.
- **Apps-mode sites:** open it from the **Pack Station** entry on the ERPNext rail. **Icon-grid sites** (Desktop Settings set to desktop icons) also get a **Pack Station** desktop icon, imported on migrate, and may show a generated "Packing" icon too.
- It shows ten number cards, four charts, shortcuts (a user sees only those they may read) and links to the reports, the Pack Station doctypes and ERPNext's Work Order, BOM, Stock Entry, Serial No and Item. The module sidebar has the same links.
- **Number cards:** Cartons today; Pieces today; Cartons Waiting to Post (incl. drafts), which counts Pending and Draft; Failed postings; Held (no Work Order); Stations seen in the last 5 minutes; Labels skipped (30 days); Open Shift Runs; Awaiting Shift Close (cartons waiting for their run to close); Scrap Percent Today (scrap as a percent of input over the runs closed today, opens Material Balance).
- **Charts:** Cartons per Day (last month), Cartons per Station, and Pieces per Item (both over today and the 30 days before). All count Closed cartons only. **Input Output Ratio by Shift** shows the average input to output ratio of each shift name over the last 31 days (closed runs only).
- **Reports:**
  - **Carton Register:** cartons by closed date (default the last 7 days), station, item, operator, stock status and label status.
  - **Station Health:** one row per station with online (enabled and seen in the last 5 minutes), last seen, sync backlog, scale and printer state, software version, and cartons today.
  - **Posting Exceptions:** Failed and Held cartons with the error and attempts, and no date limit by default, so an old failure stays listed. Managers get two row buttons:
    - **Repost** posts the carton again now.
    - **Cancel posting** asks for a reason, and makes a Failed, Held or Pending carton Cancelled. It never touches a Stock Entry: a carton that has one is refused ("cancel that entry in ERPNext instead"). Repost brings the carton back later.
  - **Repost all** (page button, managers): with Stock Status set to Held or Failed, it requeues every matching carton under the current station, item and date filters. Each carton is set Pending with 0 attempts and queued; the job posts it. It runs at most 200 cartons per click and says when more match. Cartons with a Stock Entry are skipped, and a carton already Pending is not queued again. This is the recovery action after a Work Order ran out overnight: submit the next Work Order, then Repost all Held. Nothing does this automatically: Held is never swept, and no Work Order event releases cartons.
  - **Material Balance:** one row per item of each closed Shift Run (Closed, Posting, Posted or Failed, with an input kg): input, output, scrap, scrap % of input, input to output ratio, standard, variance, and a flag (red) when the ratio is above the standard. Filters: dates (default the last 7 days), line, shift, item. Scrap is input minus output, so it includes containers not yet packed and rejects.
  - **Label Exceptions:** skipped labels (default the last 31 days) with who skipped them and why.
  - Reports show at most 5000 rows and say so.
- The Carton list shows the stock status as its indicator, and the label status.

#### Shift close

For stations whose posting mode is **Shift Close**, a carton is not posted when it is weighed. It joins the **Shift Run** of its line, shift and date (one run per line, shift and day, made on the first carton) and waits as **Awaiting Shift Close**. The **Shift Runs** list (`/desk/shift-run`) shows each run's cartons, pieces and live output kg.

Setup (once): run a background worker for the `long` queue (`bench worker`, or `pilot start` for the bench): the close posts in a background job, and without a worker the run stays **Closed**; turn on stock posting in Pack Station Settings; set the shifts and the foil, work in progress and finished goods warehouses; give each station a **Workstation** (its production line; the Pack Station form warns when it is missing); give each Pack Operator an **Employee**; make every item tracked with **serial numbers** when it posts by the Carton basis (each carton code becomes its Serial No; Pack and Piece items have none); make for every item a default BOM with one raw material (the foil, in Kg) and the single operation **Weigh and Pack** on the line's Workstation. **The line Workstation's Production Capacity must be at least the number of items packed at the same time in one shift** (each item's Job Card occupies the workstation; the close refuses, naming the number, otherwise).

What the supervisor does (needs the **Pack Station Manager** role):

1. Open the run (Shift Runs list, status Open). The top of the form shows the live totals: cartons, pieces and output kg, per item and per operator. The form is read-only apart from **Input kg**.
2. After the shift enter the **Input kg** (foil put into the line) and press **Close shift**. The form saves the input first.
3. The dialog lists exactly what will be created (per item: a Work Order, a Job Card with its operators, a Material Transfer of the allocated foil, a Manufacture entry with the scrap) and lists anything that blocks the close in red (no BOM or operation, operator without Employee, not enough foil, too little workstation capacity, input below the output, and so on): the button stays off until they are fixed. With several items the dialog has an input kg for each; it starts as each item's output plus its share of the scrap, may be changed, and must add up to the input kg and give no item less than its output.
4. **Close shift** locks the run and posts in a background job; the form follows it (Closed, Posting, then Posted) and shows links to each Work Order, Job Card, Material Transfer and Manufacture entry.
5. A run that ends **Failed** shows the reason in a red banner. Everything already created is kept. Fix the cause and press **Repost**: it carries on where it stopped and nothing is created twice. Repost also restarts a Closed or Posting run whose job was lost.
6. A carton that arrives after its run closed joins the line's open run and is flagged late (the Carton form says so).
Item rows on a Shift Close station: an item listed on the station with Production Mode "Use Site Default", or an item the station does not list, is Shift Close too; only a row set explicitly to Receive Finished Goods or Complete Work Order is posted carton by carton.

**Posting date:** the Work Order, the Material Transfer and the Manufacture entry carry the date and time the job runs, not the shift's. A Night run closed after midnight, or a Repost days later, posts on that day; the Job Card's time logs keep the shift's times.

7. Cartons that could not be given a run (station without a line, no shift covering the time) are **Held**. After fixing the cause use **Carton list > Menu > Release held shift cartons**.
8. **Material Balance** (workspace and sidebar) reports input, output, scrap and ratio per shift and item.

#### Management views

Four reports and one page for supervisors and managers. They are in the **Packing** workspace and its sidebar (the Floor Plan link follows Shift Runs).

| View | Route | Who can open it |
|---|---|---|
| **Floor Plan** (page) | `/desk/floor-plan` | Pack Station User, Pack Station Manager, System Manager |
| **Productivity by Station** | `/desk/query-report/Productivity by Station` | Pack Station User, Pack Station Manager, System Manager |
| **Productivity by Operator** | `/desk/query-report/Productivity by Operator` | Pack Station Manager, System Manager only (it names people) |
| **Day-End Stock** | `/desk/query-report/Day-End Stock` | Pack Station User, Pack Station Manager, System Manager |
| **Station Downtime** | `/desk/query-report/Station Downtime` | Pack Station User, Pack Station Manager, System Manager |

**Setup:**
- On each Pack Station, section "Output and Floor": **Floor X** and **Floor Y** are the station's cell on the floor grid, counting from 1 (column, row). **0 means not placed**: the station is then listed under "Unplaced stations" below the grid, and the form shows a hint. Two stations on the same cell overlap, so give each its own cell. **Floor Zone** is a free label shown on the tile.
- **Target Pieces per Hour** on the station header is the target of its default item; each item row has its own target, which wins for that item. Empty or 0 means no target: no percent is shown.
- **Pack Station Settings > Break Gap (minutes)**: 5 to 240, default 30.

**Active time (productivity and the Floor Plan percent):** active time is a convention worked out from the cartons' closed times, not a clock. For one station (or operator) and one calendar day (site timezone) all its cartons, of every item, are put on one timeline. A gap between two cartons of at most the break gap counts as work; a longer gap is a break and does not count. The first carton of the day counts as one average counted gap. Each counted gap goes to the item of the carton that ends it, so the item rows add up to the station's time and switching between items never counts the same minutes twice. A day with a single carton adds pieces but no time and is left out of pieces per hour; the first carton after a break gets no time. **The figures are indicative**, for comparing stations and days, not for pay. The reports and the Floor Plan read at most 200,000 cartons, the newest first, and say so when older ones were left out (narrow the dates or filters).

**Floor Plan:** one tile per enabled, placed station, refreshed every 30 seconds: state, operator now (of the station's latest carton today), cartons and pieces today, and percent of target today. State order: **Offline** (not seen for 5 minutes) > **Scale fault** > **Printer fault** > **Online**. connected and simulated are healthy, and an empty device state (older station software) counts as healthy. A printer reporting **searching** is shown as Online with "Printer not tested yet": a Bluetooth printer is only looked for on the first print or Test after the station service starts, so this is not a fault. A scale reporting searching is a fault; not_found and error are faults for both.

**Station Status Log and Station Downtime:**
- The station's config pull writes **Station Status Log** rows: Online, and every Scale and Printer state change. A printer's searching is logged as **untested**.
- **Offline** rows are written by a scheduled job every 5 minutes (a station not seen for more than 5 minutes goes Offline from its last contact). **The scheduler and a worker must both run** (`bench schedule` and `bench worker`, or `pilot start`, and the scheduler enabled on the site): without them no Offline rows are written. A gap shorter than one sweep (about 5 to 10 minutes) is missed.
- While a station is Offline its Scale and Printer rows are closed; they open again from the last reported states when it comes back, so a station switched off for the night does not count device downtime.
- **Station Downtime** shows Offline, Scale and Printer rows cut to the chosen days (default the last 7); an open row counts until now. Healthy states (connected, simulated) and an untested printer are not downtime, and a Scale or Printer state that lasted under a minute is left out (states pass briefly after every restart). Offline counts every hour the station is off, nights and weekends included.
- **The Total row of a station may double count:** it adds the minutes of the kinds, which can overlap in time (a scale fault while offline), so it is not the time the station was unusable.

**Day-End Stock:** finished goods, raw material (the raw materials of the default BOMs of the stations' items) and scrap per warehouse from the stock ledger as at the end of the chosen date, plus carton counts. **The carton counts (Awaiting Shift Close, Pending, Held, Failed) are as of now, whatever the date**, and are not filtered by company; Packed on the date counts the cartons closed that day. **Work in process before the packing table is not captured.**

#### Post existing cartons

Cartons received while posting was off stay **Not Applicable**: turning posting on does not post them. To post them, a manager turns posting on and saves, then presses **Pack Station Settings > Post existing cartons**. The Carton list menu has the same item, which opens Settings.
- Optional filters: a closed-date range (at most a year) and a station.
- It queues Closed, Not Applicable cartons, oldest first, at most 500 per run. Run it again while it says more cartons match.
- It does not touch Held, Failed or Cancelled cartons; use Repost or Repost all for those.

#### Upgrading

Upgrade the ERPNext app (`bench migrate`) **before** the stations.
- **A new station with an older app:** the station's telemetry (below) is harmless. Frappe drops query values a method does not name, and the config still returns.
- **The general rule still applies:** a station can call a method an older app lacks. Frappe answers an unknown method with **417** "Failed to get method", not 404. For label outcomes (`update_label`) the station then marks them rejected and does not resend them; the station runbook has the recovery.
- Migrate installs the roles, workspace, sidebar, rail entry, cards, charts, reports and the Carton Label print format. Posting stays off until a manager turns it on.

#### Station telemetry

On each config pull a station may send `sync_pending` (cartons waiting to sync), `scale_state`, `printer_state` (connected, searching, not_found, error or simulated) and `software_version`.
- They are stored read-only on the Pack Station ("Station" section) and shown in Station Health.
- Bad values are dropped and never fail the pull. A value not sent leaves the stored one unchanged.
- Older stations send nothing, so these columns stay empty.

#### Known limitations

- **Cancelling a non-serial carton twice:** only the carton's last cancelled entry is tracked. Take a carton that was cancelled (E1), reposted (E2), and cancelled again. An amendment of E1 is then no longer tied to the carton: the carton still reads Cancelled, and a Repost can receive it a second time. For a serial carton ERPNext's own serial checks should refuse the second receipt of the same Serial No (not tested for this case); a Pack or Piece (non-serial) carton has no such guard. Do not amend a carton's older cancelled entries; use Repost.
- **Amending a cancelled entry:** amending the carton's last cancelled entry links the amendment to the carton. The amendment is refused once the carton has another entry. Older cancelled entries are not covered (above).
- **Submit Stock Entries off:** two jobs running at the same moment can each create a draft for the last room on a Work Order. No stock posts wrongly, because ERPNext refuses the extra draft at submit; delete it.
- **Work Orders that belong to a Production Plan:** ERPNext locks the plan row before the Work Order, and the posting job locks the Work Order first. A carton posting and a desk Manufacture or cancel on the same Work Order can therefore deadlock. The job retries; the desk user sees an error and tries again. No data is harmed.
- **Posting date:** entries carry the date the job runs, not the carton's closed time. A carton closed just before midnight, a repost days later, or Post existing cartons posts on the day it runs.
- **Job Cards:** see "Work Orders with operations" above.
- **Switching a station to Shift Close:** old Not Applicable, Pending or Failed cartons of that station that are posted later (Post existing cartons, the sweeper, Repost) join a run by their own closed time, which may open runs for past shifts that then need closing.
- **Voiding a carton while a carton of the same run is received** locks the two in opposite order and can deadlock; the loser is told to try again (the station resends by itself).
- **Pinning a Work Order:** an API only, no desk button yet.
- **BOM process loss:** ERPNext lowers the finished quantity of a Manufacture entry by the BOM's process loss. With the Carton basis (quantity 1) that gives a fraction, and the carton is expected to fail with ERPNext's message. This is not tested; use BOMs without process loss for Carton-basis items.
- **A carton's cancelled Stock Entry cannot be deleted:** the carton keeps a link to it (Cancelled Stock Entry), so Frappe's link check refuses the delete. This is harmless; the entry stays cancelled.

#### Troubleshooting

| You see | Cause and fix |
|---|---|
| Carton stays **Not Applicable** | Posting was off when it arrived. Turn posting on, then **Post existing cartons**. |
| Carton stays **Pending** | The job did not run. Check that the site scheduler and a background worker are running; the sweeper queues Pending cartons every 5 minutes. |
| "Item has no valuation rate: X" | Give the item a valuation rate, or tick Allow Zero Valuation Rate for it on the station. Then Repost. |
| "Item X is not a stock item" | Enable stock tracking for the item (see above). Then Repost. |
| "No target warehouse: ..." | Set Default Target Warehouse in Settings, or Target Warehouse on the station. |
| "Missing UOM conversion Pack for item X" | Create the UOM `Pack` or `Piece` and add it to the item's UOM Conversion table, or use the Carton basis. |
| "Serial tracking needs the Carton basis ..." | A serial item cannot post by Pack or Piece. Use the Carton basis, or a non-serial item. |
| **Held**, "No Work Order: ..." | Create and submit a Work Order for the item, then Repost, or Repost all with Stock Status Held in Posting Exceptions (or pin it). Held cartons are not retried by themselves. |
| "No open Work Order for item X has room for N ..." | Raise the Work Order, create a new one, or pin one with room. The sweeper retries Failed cartons. |
| "Operation ... is not completed ..." | The Work Order has operations: complete its Job Cards, or pin a Work Order without operations. |
| "... units of Item ... needed in Warehouse ..." | Raw material is missing in the source or WIP warehouse. Receive or transfer it, then Repost. |
| "Turn off 'Make Serial No / Batch from Work Order' ..." | Switch that off in Manufacturing Settings to use Complete Work Order. |
| "No serial numbers: a System Manager or Stock Manager must first turn on ..." | Activate serial numbers in Pack Station Settings, then press Enable stock tracking again. |
| "Item X has submitted ... history; use a new item code or clean up first" | Use a new item code for the packed product (see above). |
| "... changed while posting - post it again" | Another posting or a desk change touched the carton or Work Order at the same moment. Press the button again. |
| Failed after Max Attempts | It is no longer retried. Fix the cause, then Repost (or Repost all with Stock Status Failed). |
| **Shift Run stays Closed** (the form stops following it after 5 minutes) | No background worker runs the `long` queue. Start one (`bench worker` / `pilot start`), then press **Repost** on the run. |
| A Shift Close item's cartons are **Posted** one by one | Its row on the station is set explicitly to Receive Finished Goods or Complete Work Order. Set it to Use Site Default or Shift Close. |
| "Item X has no serial numbers: Shift Close with the Carton basis ..." | Enable stock tracking with serial numbers for the item (before it has stock history), or post it by Pack or Piece. |
| Shift entries are dated the day after the shift | The close job ran after midnight (or a Repost later): entries post on the day the job runs. Close the shift before midnight to keep the date. |
| Station Health shows no backlog, device states or version | The station runs older software; telemetry appears after it is upgraded. |

### Contributing

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/ob_packstation
pre-commit install
```

Pre-commit is configured to use the following tools for checking and formatting your code:

- ruff
- eslint
- prettier
- pyupgrade

### License

mit
