# Operations guide

For the people who install, set up and run the app. The supervisor runbook (section 4) needs no technical background.

Terms are explained in [context.md](context.md). How things work inside is in [architecture.md](architecture.md). The detailed reference of every setting is in the [README](../README.md).

## 1. Installation

### 1.1 On a bench (development or self-hosted)

Needs Frappe 16 with ERPNext (the app declares `erpnext` as a required app) and Python 3.14 or newer. The development site uses Frappe 16.50, ERPNext 16.52.1 and India Compliance.

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app https://github.com/OneBook-ERP/ob-packstation.git --branch main
bench --site <site> install-app ob_packstation
bench --site <site> migrate
```

Migrate creates the roles, the Packing workspace, sidebar, rail entry, desktop icon, number cards, charts, reports and the Carton Label print format. Stock posting stays off until a manager turns it on.

Then make sure these run (on the development bench `pilot start` starts them together):

| Process | Why |
|---|---|
| Web server | The station API and the desk. |
| Background worker for the `default` and `long` queues (`bench worker`) | `default` posts cartons. `long` posts shift closes. Without a worker, cartons stay Pending and a closed run stays Closed. |
| Scheduler (`bench schedule`, and enabled on the site) | Runs the 5-minute sweeper (retries) and the Offline marker. Without it no Offline rows are written and failed cartons are not retried. |

### 1.2 On Onebook Cloud (production)

**Unconfirmed, and the biggest project risk:** the customer's Onebook Cloud plan may not allow a custom app or API users. Ask the host in writing before any pilot.

What is needed from the host:

| Need | Why |
|---|---|
| Permission to install a custom app from `OneBook-ERP/ob-packstation` (branch `main`), and to run `migrate` after each update | The whole server side is this app. |
| Ability to create API users (API key and secret) | One role-less API user per station. |
| Background workers for the `default` and `long` queues | Posting and shift close. |
| The scheduler running and enabled for the site | Retries and Offline detection. |
| A public HTTPS address the stations can reach | The station sends its token on every request. Use `https://` everywhere except a closed LAN demo. |
| Manufacturing, Stock and HR (Employee) modules available | Work Orders, Job Cards, Stock Entries, Serial Nos and Employees are used. |

If the host refuses the custom app: posting could use the standard ERPNext API, but reports, workspace, Shift Run and settings would need another route. This is open point A1 in [open-points.md](open-points.md).

## 2. First-time setup checklist

Do these in order. Tick each box.

### 2.1 ERPNext basics

- [ ] Company, warehouses and the default Work In Progress and Finished Goods warehouses exist.
- [ ] A foil raw-material item, kept in **Kg**, with stock in the foil warehouse (a Material Receipt or purchase). Unless negative stock is allowed, a shift close refuses when the foil warehouse holds less than the input.
- [ ] A **scrap item** (default name Aluminium Scrap) exists.
- [ ] Manufacturing Settings: "Make Serial No / Batch from Work Order" is **off**. On, it replaces the carton codes as serial numbers, and the app refuses to post serial items and Complete Work Order.
- [ ] An **Operation** named exactly **Weigh and Pack** exists, with "create job card based on batch size" **unticked** (shift close needs one Job Card per item).

### 2.2 Pack Station Settings

Open **Pack Station Settings** (Packing workspace).

- [ ] **Shifts**: name, from, to. Shifts must not overlap. One may cross midnight. The development site uses Morning 06:00 to 14:00, Evening 14:00 to 22:00, Night 22:00 to 06:00. The pilot values are to be confirmed with the customer.
- [ ] **Default Input to Output Ratio**: 1.15. Add **Item Standards** rows only for items with another standard.
- [ ] **Break Gap (minutes)**: 5 to 240, default 30. Used by productivity views.
- [ ] **Foil Warehouse**, **Work In Progress Warehouse**, **Finished Goods Warehouse**, **Scrap Item** (needed for Shift Close). **Scrap Warehouse** is optional: scrap goes to the finished goods warehouse when it is empty. A BOM's own warehouses, if set, win.
- [ ] **Default Mode**: Receive Finished Goods (default), Complete Work Order, or Shift Close. For the SPPI line, set the **station** to Shift Close.
- [ ] **Default Stock Basis**: Carton, unless you have a reason.
- [ ] **Posting User**: a user that may create the documents (default Administrator).
- [ ] **Max Attempts** (default 5), **Submit Stock Entries** (on), **If No Work Order** (Complete Work Order only).
- [ ] Press **Activate serial numbers** once (System Manager or Stock Manager). It switches on Stock Settings "Activate Serial / Batch No for Item". It becomes irreversible once items have serial numbers.
- [ ] Tick **Enable Stock Posting** last, then save. Saving checks every enabled station and item and lists all problems in one message.

### 2.3 Items

For each item a station packs:

- [ ] Stock item with a valid **HSN code** (India Compliance requires one; the demo items use 761519).
- [ ] Serial numbers enabled when the item posts by the Carton basis. Use **Enable stock tracking** on the Pack Station (a Pack Station Manager or System Manager). It is refused for an item with submitted history: use a new item code instead.
- [ ] A valuation rate, or "Allow Zero Valuation Rate" on the station for that item (not needed for Shift Close, where the value comes from the foil, which needs a valuation rate).
- [ ] If it posts by Pack or Piece: the UOMs named exactly `Pack` or `Piece`, in the item's UOM Conversion table.

### 2.4 BOMs (Shift Close)

For each item, a **default, active, submitted BOM** with:

- [ ] exactly one raw material, the foil, in Kg (the placeholder on the dev site is 11.5 kg per 1 Box; replace with real data),
- [ ] with operations ticked, and exactly one operation, **Weigh and Pack**, on the line's Workstation,
- [ ] no secondary items (the close books scrap itself),
- [ ] no process loss on Carton-basis items (untested).

### 2.5 Workstation (the line)

- [ ] One Workstation per press (for example Press Line 1).
- [ ] **Production Capacity at least the number of items packed at the same time in one shift.** Each item's Job Card occupies the workstation, and the close refuses otherwise, naming the number. The dev line is 3.

### 2.6 Operators

- [ ] An **Employee** for each person.
- [ ] A **Pack Operator** for each: Operator ID, full name, role (Operator or Supervisor), the Employee link, **All Stations** or the allowed stations.
- [ ] PINs: a System Manager presses **Set PIN** on the operator form (4 to 6 digits). Optionally **Set Badge** (8 to 64 printable characters). Never write PINs in documents, tickets or chat. Only hashes are stored.
- [ ] Hand each operator their PIN personally.

### 2.7 Stations

For each Pack Station:

- [ ] Station Code, default item, target weight and tolerance (grams), packs per carton, items per pack. Target Warehouse (Receive Finished Goods only).
- [ ] **Workstation** set to the line.
- [ ] **Production Mode**: Shift Close for the SPPI line.
- [ ] **Items** table: other items the operator may switch to, each with its own weighing settings.
- [ ] **Station API user**: create a user with **no roles**, generate its API key and secret, link it in `api_user` (unique per station). Put the key and secret on that station's configuration only. Never put a System Manager token on a Pi. To revoke a lost station, untick Enabled on the Pack Station or regenerate that user's secret.
- [ ] Floor position: **Floor X** and **Floor Y** counting from 1 (0 is unplaced), **Floor Zone** label. Each station its own cell.
- [ ] **Target Pieces per Hour** (and a target per item row, which wins for that item).
- [ ] On the Pi: `erp_url` is an `https://` address.

### 2.8 Final check

- [ ] The Pack Station form shows no hint about a missing line or floor position.
- [ ] A test carton from the station appears in the Carton list and, in Shift Close, in an Open Shift Run.
- [ ] The Floor Plan shows the station Online.
- [ ] The scheduler and a worker are running (see Troubleshooting).

## 3. Before a customer pilot

From [open-points.md](open-points.md), section C. Not all are done.

- [ ] Station S01 settings back to a real target (the dev site uses a test target and tolerance).
- [ ] Replace placeholder BOMs, shifts and targets with real data from the customer.
- [ ] Background workers (queue `long`) and the scheduler run in production.
- [ ] Workstation capacity checked against items packed at once.
- [ ] Floor positions set.
- [ ] Demo data cleaned (section 8).
- [ ] The station software on every Pi matches the current station build; a test with the real label roll.
- [ ] One supervised shift at the customer, then revisit the numbers.

## 4. Runbook for the supervisor

Needs the **Pack Station Manager** role.

### 4.1 During the shift

Nothing to do in the ERP. Open the **Packing** workspace to watch:

- **Floor Plan**: one tile per station: Online or Offline, scale or printer fault, operator now, cartons and pieces today, percent of target.
- **Shift Runs** list: the open run of the line, with live cartons, pieces and output kg per item and per operator.
- Number cards: Open Shift Runs, Awaiting Shift Close, Stations Online.

### 4.2 Closing a shift

1. Open **Shift Runs** and open the run (status Open).
2. After the shift, enter **Input kg**: the foil put into the line this shift.
3. Press **Close shift**. The form saves the input first.
4. The dialog lists exactly what will be created per item (a Work Order, a Job Card with its operators, a Material Transfer of the allocated foil, a Manufacture entry with the scrap). Anything that blocks the close is listed in red and the button stays off. With several items, each has an input kg. It starts as the item's output plus its share of the scrap. It may be changed, must add up to the input kg, and no item may be below its own output.
5. Press **Close shift** in the dialog. The run locks. The form follows the posting: Closed, then Posting, then Posted. Links to every Work Order, Job Card, Material Transfer and Manufacture entry appear.
6. Close before midnight if you want entries dated the shift's day. Entries post on the day the job runs.

Cartons that arrive after the close join the line's open run and are flagged late.

### 4.3 Reading the Material Balance

Open **Material Balance** (Packing workspace).

| Column | Meaning |
|---|---|
| Input | Kg of foil entered at close. |
| Output | Kg of the closed cartons. |
| Scrap | Input minus output. Includes containers not yet packed and rejects. |
| Scrap % | Scrap as a percent of input. |
| Ratio | Input divided by output. |
| Standard | The standard ratio (1.15 by default, or the item's own). |
| Variance | Input above (or below) what the standard allows for the output, in kg and percent. |
| Flag | Red when the ratio is above the standard. |

Only closed runs with an input are listed. Filters: dates (default last 7 days), line, shift, item. The standard is read when the report runs: changing it later changes how old runs are flagged. The workspace card **Scrap Percent Today** summarises the runs closed today.

### 4.4 A run that ends Failed

1. Open the run. A red banner shows the reason.
2. Fix the cause (for example: no BOM, an operator without an Employee, too little foil, workstation capacity too low, a setting missing). Everything already created is kept.
3. Press **Repost**. It carries on where it stopped and creates nothing twice. Repost also restarts a Closed or Posting run whose job was lost.
4. If the run stays Closed for more than five minutes (the form stops following it), no worker is running. Ask your administrator to start a worker for the `long` queue, then press Repost.

Do not cancel a run's Work Order or Job Card: it is refused, because Repost reuses them. To redo a Manufacture entry or the foil transfer, cancel it in ERPNext. The run turns Failed and its cartons go back to Awaiting Shift Close. Press Repost.

### 4.5 Cartons that could not join a run

Cartons whose station has no line, or for which no shift covers the time, are **Held**. After fixing the cause (set the Workstation, add the shift), use **Carton list > Menu > Release held shift cartons**.

## 5. Troubleshooting

| You see | Cause and fix |
|---|---|
| Station shows Offline on the Floor Plan | Not seen for 5 minutes. Check the Pi's power, network and `erp_url`. A brief gap (under about 10 minutes) may not be logged in Station Downtime. |
| No Offline rows ever appear | The scheduler is not running or not enabled for the site. |
| Station gets "No pack station is linked to this user" (403) | The API user is not set in `api_user` on an **enabled** Pack Station. |
| Carton refused: "Carton belongs to another pack station" | The `station_code` in the payload is not the calling station's code. |
| Carton refused: "Carton code ... is already in use" | A carton code that belongs to another station. |
| Station label update rejected on a new station with an old app | Old app lacks the method (HTTP 417 "Failed to get method"). Upgrade the ERPNext app first, then the stations. |
| Carton stays **Not Applicable** | Posting was off when it arrived. Turn posting on, then **Post existing cartons**. |
| Carton stays **Pending** | The job did not run: no worker, or no scheduler (the sweeper queues Pending cartons every 5 minutes). |
| **Held**, "No Work Order ..." (Complete Work Order) | Submit a Work Order for the item, then Repost or **Repost all** with Stock Status Held (Posting Exceptions report). Held cartons are never retried automatically. |
| Held shift carton ("has no line", "No shift covers ...") | Set the station's Workstation or add the shift, then **Release held shift cartons**. |
| Failed after Max Attempts | No longer retried. Fix the cause, then Repost (or Repost all with Stock Status Failed). |
| "Item has no valuation rate: X" | Give the item a valuation rate, or tick Allow Zero Valuation Rate on the station. Then Repost. |
| "Item X is not a stock item" | Use Enable stock tracking, then Repost. |
| "No target warehouse: ..." | Set Default Target Warehouse in Settings or Target Warehouse on the station. |
| "Missing UOM conversion Pack for item X" | Create the UOM and add it to the item's conversion table, or use the Carton basis. |
| "Serial tracking needs the Carton basis ..." | A serial item cannot post by Pack or Piece. |
| "Item X has no serial numbers: Shift Close with the Carton basis ..." | Enable stock tracking with serial numbers, or post the item by Pack or Piece. |
| "Turn off 'Make Serial No / Batch from Work Order' ..." | Switch it off in Manufacturing Settings. |
| "Item X has submitted ... history; use a new item code or clean up first" | ERPNext forbids the change on an item with submitted documents. Use a new item code. |
| Close blocked: "Set Production Capacity of workstation ... to at least N" | Raise the Workstation's capacity to N. |
| Close blocked: "Item X has no default BOM ..." or "BOM ... needs the operation Weigh and Pack ..." | Fix the BOM (section 2.4). |
| Close blocked: "The shift needs N kg of foil from W; only M kg is there" | Receive or transfer foil into the foil warehouse, then close. |
| Close blocked: "Operator X has no Employee" | Set the Employee on the Pack Operator. |
| Close blocked: "N cartons of item X have no operator" | The cartons were packed with no operator logged in. Operator is read-only on a carton, so it cannot be corrected there. **Unknown:** no supported fix exists in the code yet (supervised correction is planned for Phase 4). Make sure operator login is on at the station. |
| Close blocked: "Input N kg is less than the output M kg" | Re-check the input kg entered. |
| Run stays **Closed** or Posting | No worker for the `long` queue. Start one, then Repost. |
| Run **Failed** | Read the banner, fix the cause, Repost. |
| A Shift Close item's cartons are posted one by one | Its row on the station is set explicitly to Receive Finished Goods or Complete Work Order. Set it to Use Site Default or Shift Close. |
| Shift entries dated the day after the shift | The job ran after midnight (or a Repost later). Entries post on the day the job runs. |
| "... changed while posting - post it again" | Another posting touched the same carton or Work Order. Press the button again. |
| Station Health shows no backlog, device states or version | The station runs older software. |
| Floor Plan: station missing from the grid | Floor X or Floor Y is 0. It is listed under Unplaced stations. Set both from 1. |
| Printer shows Online "Printer not tested yet" | Normal after the station service starts. A Bluetooth printer is only looked for on the first print or Test. |

## 6. Running the tests

```bash
cd <pilot> && uv run pilot -b ssie frappe --site waorder.localhost run-tests --app ob_packstation
```

`<pilot>` is the pilot project folder that owns the bench (`/Users/harris/pilot` on the development Mac). Run them on the development site only, never against a production site.

Tests are in `ob_packstation/ob_packstation/tests/`. They cover the API, DocTypes, settings, shift settings, Shift Run, shift close, shift desk, stock posting (including Work Orders and end-to-end posting), material balance, status log, productivity, reports, Day-End Stock, downtime, Floor Plan, workspace, install, operators, cache isolation, enable tracking and repost all.

Linting uses `pre-commit` (ruff, eslint, prettier, pyupgrade): `pre-commit install` inside the app folder.

## 7. Upgrading

1. Take a backup of the site.
2. Pull the new app version and run `bench --site <site> migrate`. Migrate installs or updates the roles, workspace, sidebar, rail entry, cards, charts, reports and the print format.
3. Restart web, workers and the scheduler.
4. **Upgrade the ERPNext app before the stations.** A new station on an old app can call a method the old app lacks (HTTP 417 "Failed to get method"). Label outcomes are then marked rejected on the station and not resent.
5. A newer station sends telemetry (`sync_pending`, `scale_state`, `printer_state`, `software_version`) on the config pull. An older app ignores values it does not name, and the config still returns.
6. Check the Packing workspace and run one test carton.

Switching a station to Shift Close later: old Not Applicable, Pending or Failed cartons of that station that are posted afterwards join a run by their own closed time, and may open runs for past shifts that then need closing.

## 8. Demo data to clean before a pilot

The development site holds demo and test data. From [open-points.md](open-points.md), section E:

- Shift Run `SR-2026-00001` (posted) and demo cartons named `S01-DEMO-*`.
- Work Orders `MFG-WO-2026-00001` and `00002`, Job Cards `PO-JOB00001` and `00002`, Stock Entries `MAT-STE-00001` to `00005`, the 2000 kg foil receipt.
- Test Employees `HR-EMP-00001` to `00004` and Pack Operators `OP1` to `OP4` (and their PINs, which are test values).
- The demo shifts, foil and scrap items, BOMs for the two demo items (Round 500ML T/T, Rect 750ML W/T), 17 older real test cartons (Not Applicable).
- The Workstation Press Line 1 (capacity 3).
- The three demo items, made stock items with serial numbers, and the Stock Settings serial switch **on**. The switch cannot be turned off once items have serial numbers, so a clean pilot is best done on a fresh site or with new item codes.
- Pack Station Settings with posting on.

Cartons cannot be deleted by any role, so a site that must be cleared of test cartons needs a fresh site or a database-level cleanup done by an administrator. **Unverified:** no supported cleanup procedure is documented in the code.
