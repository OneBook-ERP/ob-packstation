# Roll-based production: design

Date: 2026-12-11. Status: approved by the user on 2026-12-13. Requirements: [../requirements/2026-12-11-roll-traceability-and-dispatch.md](../requirements/2026-12-11-roll-traceability-and-dispatch.md). Fit-gap: [../requirements/2026-12-11-fit-gap.md](../requirements/2026-12-11-fit-gap.md).

## 1. Intent and why

The client thinks in rolls. A roll of foil arrives with a supplier barcode, is weighed, goes on a press, makes boxes, and ends as a core plus scrap. His paper sheet reconciles exactly one roll. The first build used the shift as its spine (Shift Run, Shift Close), which is the wrong way round for him: a roll crosses shifts and days, and his question is "what did this roll give me", not "what did this shift give me".

This design makes **the roll the unit of production**. One roll is one run, and the run closes when the roll ends, whatever the shift. The shift survives only as a reporting cut: what each shift did, and what it handed over.

The second aim is to stop fighting ERPNext. Last time we rebuilt much of what ERPNext already has. This time the roll is an ERPNext Batch, issue and receipt are ERPNext stock documents, and the custom app holds only what ERPNext lacks.

## 2. Goals, non-goals, anti-goals

**Goals**
- Scan-based inward of supplier rolls with the supplier barcode as the roll's identity.
- All the weights per roll kept apart: supplier net, our gross, our net, core, usable foil.
- Two-scan issue of a roll to a machine against a Work Order.
- A Roll Run per roll that reconciles input, output, scrap and scrap percentage, like the paper sheet.
- One unbroken trail from supplier batch to carton serial to customer dispatch.
- Dispatch by scan against a Sales Order, and a supervisor OTP exception when there is none.
- A shift handover view that reports each shift's work and what is passed on.

**Non-goals**
- Plastic containers and lids (same pattern expected, not designed here).
- Live finished-goods stock during a run: cartons become stock when the roll run closes.
- Reading Jindal data from anything but the loading slip PDF (no supplier portal or API).
- Replacing the Pi station software. The station keeps weighing, printing and syncing.

**Anti-goals**
- Any figure that differs between our roll records and ERPNext's stock and batch reports.
- A roll record that can be edited to hide a weight difference. Weights are captured once and corrections leave a trace.
- Making operators type what a scan can supply.
- Changing ERPNext core DocTypes.

## 3. Constraints

- The ERPNext side stays a custom Frappe app on Frappe 16.50 / ERPNext 16.52. Target is Onebook Cloud, which may not allow custom apps (open point A1). This design adds several documents (Roll Run, Loading Slip, Shift Handover, OTP), so it does not remove that risk. Standard ERPNext carries the stock and traceability, which keeps a fallback possible (stock and batches work without the app), but the screens, reconciliation and OTP need the app. If custom apps are refused, the approach changes, so this must be confirmed before building past phase 1.
- The stations stay offline-first and keep their API. Cartons already carry a unique code and are never edited.
- The roll barcode format is not yet known (requirement question 1). The design treats the supplier batch number (for example `26KFO27370`) as the roll's ID and the barcode as a way to enter it.
- No production data exists yet (all data on the dev site is demo data), so retiring old structures needs no migration.

## 4. Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A** | Native-first with a thin custom layer. **Chosen by the user.** | Most reuse and best traceability; ERPNext stock reports stay true; smallest risk on Onebook Cloud. Needs careful design up front. |
| B | Own roll doctypes, stock posted in summary. | Fast to build, but duplicates ERPNext and drifts from its reports. The first build's mistake in a new form. |
| C | Keep Shift Run and attach rolls to it. | Least rework, but a roll that crosses shifts has to be split. The wrong spine stays. |

## 5. Design

### 5.1 Building blocks

| Concept | ERPNext object | Custom app adds |
|---|---|---|
| Roll | **Batch** (batch ID = supplier batch number), one Item per foil specification | Weight and supplier fields on Batch, roll status |
| Roll receipt | **Purchase Receipt** with a Serial and Batch Bundle, against the PO | Inward screen, loading slip match |
| Expected rolls | none | **Loading Slip** (new) with one row per expected roll |
| Machine | **Workstation** (existing line) | Printable code per machine |
| Roll on a machine | none | **Roll Run** (new) |
| Issue to machine | **Work Order** plus **Stock Entry** (Material Transfer for Manufacture) | Roll Issue screen |
| Output | **Carton** (existing), tallied to the run | Carton links to the Roll Run, not a Shift Run |
| Close | **Stock Entry** (Manufacture), scrap and core entries | Reconciliation, close action |
| Customer unit | **Serial No** = carton code (existing) | none |
| Dispatch | **Delivery Note** with scan | Exception OTP |
| Handover | none | **Shift Handover** (new) |

### 5.2 Inward

1. **Loading Slip** (new doctype). Created by uploading the Jindal PDF: the app reads vehicle, slip number, date, specification, and each roll's batch, net weight, gross weight; and the dunnage weight. The user checks and confirms. Linked to the PO and, later, to the invoice by vehicle number.
2. **Roll Inward** (new screen). Scan a roll: the screen shows the expected roll (spec, supplier net). The user enters our gross and our net from the scale. The screen shows the difference and flags it beyond the tolerance. Confirm creates the Batch (if not yet created from the slip) and records the weights on it.
3. A roll with no loading slip (another supplier, or an unreadable PDF) goes through the same screen on a supervisor-approved manual path: the batch ID is scanned or typed, the specification is chosen, and the Batch is created from there. The slip stays the normal route, not a requirement.
4. When all rolls of a slip are confirmed, one **Purchase Receipt** is made, one bundle row per roll batch. A roll not on the slip, or already received, is stopped.
5. **Variance list and claim deadline.** A report lists receipt variances per consignment and the date the supplier's three-day claim window closes, with a reminder (standard Notification) before it lapses.

*My call:* the Purchase Receipt quantity is the supplier net, which is what the invoice bills. Our measured net is stored beside it. This keeps the receipt equal to the invoice. The client may want the opposite (question A2 in section 8).

### 5.3 Roll weights (custom fields on Batch)

`supplier_net_kg`, `supplier_gross_kg`, `our_gross_kg`, `our_net_kg`, `receipt_variance_kg` (calculated), `core_kg` (entered at run close), `usable_kg` (our net minus core), `lot_no`, `supplier`, `loading_slip`. Weight fields are set once; a later change needs a reason and is recorded in the Batch's version history.

### 5.4 Issue to a machine

**Roll Issue** (new screen): scan the roll, then scan the machine. The system checks the roll is received, not issued, and matches the Work Order item's raw material specification. Then it:

1. creates the **Roll Run** (status Running) for that roll on that line,
2. creates and submits the **Work Order** for the finished item, with the roll as its only raw material, and
3. makes the **Material Transfer for Manufacture** of the roll's full Batch quantity, from store to the line's WIP warehouse.

**Which product.** The screen asks for the finished item (default: the last one used on that line). It lists only finished items whose default BOM uses this roll's foil item, which is also the specification check. The roll's Item is the specification (one Item per thickness and width).

**Quantities.** The whole Batch quantity is issued, because the core is part of the physical roll and the stock figure is the supplier net. Section 5.5 shows the figures through to close.

One roll is active per line at any time. Starting another roll on the same line is refused until the first is closed or marked changed over (see 5.5).

*My call, with a risk:* the Work Order is created at issue, with its raw-material row set to the roll's Batch kg and its quantity estimated from the Batch kg and the standard ratio. This matches the client's "giving the material as a work order". The risk is that ERPNext limits transfer and production against the Work Order quantity. A short spike on the dev site must show that the estimated quantity can be corrected at close. **Fallback:** create the Work Order at close with the actual quantity, as the first build does. Only this step changes; the rest of the design stands.

### 5.5 Roll Run

A new document, one per roll on one line. It is the single owner of the reconciliation.

| Field group | Contents |
|---|---|
| Identity | Roll (Batch), line (Workstation), Work Order, start and end time, operator, supervisor, verified by |
| Input | Usable kg (from the Batch) |
| Output (calculated live) | Boxes and pieces by class (90, 95, 100 pcs), box weight, total box weight, from the cartons tallied to this run |
| Close entry | Loose packets (count, kg), loose pieces (kg), cup waste (kg), core weight (kg), any returned roll remainder (kg) |
| Result | Total output kg, process scrap kg, scrap percentage = scrap / usable x 100, variance against the item's standard |

**Which cartons belong to a run.** A carton belongs to the run active on its station's line when the carton closes. At a roll change the operator marks "roll change", which closes the current run's output window; stations finish and close their open carton first, so no carton mixes rolls. A carton that closes when no run is active is Held until the supervisor assigns it.

**Close** (a supervisor action, after the operator enters the close entry):
1. Checks: run Running, loose and core entries present, sign-offs recorded (a standard **Workflow**: operator, supervisor, verifier).
2. Makes one **Manufacture** entry that consumes the issued Batch kg from WIP and balances exactly: finished goods received with the carton codes as Serial Nos, a **Core** row (the core weight, so it can be returned to the supplier), and a scrap row at zero rate for the rest. A part-used roll sends its remainder back to store by transfer first.
4. Sets the run Closed and the Work Order complete; cartons become Posted.

**Worked example** (the sample sheet, with the supplier net as book quantity):

| Step | kg | Where |
|---|---|---|
| Purchase Receipt, supplier net | 509.000 | Batch quantity and stock |
| Our net, measured | 509.900 | Batch field only. Receipt variance +0.900 |
| Issued to WIP (whole Batch) | 509.000 | Material Transfer |
| Finished goods (boxes and loose) | 436.015 | Manufacture, received |
| Core | 4.400 | Manufacture, received as Core item |
| Scrap row | 68.585 | Manufacture, zero rate: 509.000 - 436.015 - 4.400 |
| **Roll Run scrap** (the paper sheet) | 69.485 | Our net - core - output = 509.900 - 4.400 - 436.015. Scrap % = 69.485 / 505.5 = 13.74 |

The two scrap figures differ by exactly the receipt variance (0.900). The Roll Run shows both, labelled, so ERPNext stock stays equal to the invoice and the client still sees his own number. If the book quantity is our net instead (A2), the variance is zero in stock and the two figures match. Cup waste is part of process scrap and is shown as its own line within it.

Posting runs as a background job, one document per step, each recorded before the next, so a retry resumes and never duplicates. The first build's close engine already does this and is the model to follow.

### 5.6 Shift handover

Shift is no longer a closing unit. **Shift Handover** (new, small) is made by the outgoing supervisor at the end of a shift for one line:

- an automatic snapshot: rolls started and closed in the shift, boxes and kg produced by the shift (cartons by time), the roll still running with its usable kg, output so far, and scrap so far;
- free text for the incoming shift;
- acknowledged by the incoming supervisor.

Productivity, Station Downtime and Floor Plan keep working and cut by shift times. Material Balance is rebuilt on the Roll Run.

### 5.7 Traceability

Roll (Batch) to carton (Serial No) is held by the Manufacture entry. ERPNext's **Serial No and Batch Traceability** report is built to follow it: its source reads Manufacture entries to find the raw-material batches behind a finished serial (backward) and the Delivery Notes a serial or batch reached (forward). This is a source reading, not a test. The carton also carries its Roll Run, which gives a second route (carton to Roll Run to Batch) if the report falls short. A spike confirms the report returns the roll for a carton and the customer for a roll, and a screen link from the roll opens it.

### 5.8 Dispatch and the OTP exception

- Normal: a **Delivery Note** against a Sales Order, serial codes scanned in. ERPNext refuses a serial already delivered.
- Exception: a supervisor requests an OTP for one customer, one item and a quantity. The OTP is sent to a number the settings name (via the existing WhatsApp app if usable), is valid for a short time, and works once. A Delivery Note without a Sales Order is allowed only if it carries a valid OTP and does not exceed the authorised quantity. Each use is logged (approver, dispatcher, customer, item, quantity, time, reason).
- An **Unregularised Dispatches** list shows exception deliveries with no Sales Order or invoice linked, oldest first.

The customer-level and site-level "Sales Order required" settings stay on. The OTP is the only path around them, enforced in a Delivery Note validation hook.

### 5.9 What happens to the first build

| Part | Decision |
|---|---|
| Station software, API, carton sync, labels, operator login | Keep. The carton gets a Roll Run link instead of a Shift Run link. |
| Pack Station, Pack Operator, Station Status Log, Floor Plan, Productivity, Downtime | Keep. Shifts remain as a reporting cut. |
| Shift Run, Shift Close engine, Material Balance by shift | Retire. Replaced by Roll Run and the new Material Balance. No migration needed (demo data only). |
| Per-carton posting modes (Receive Finished Goods, Complete Work Order) | Leave untouched for other items. A Pack Station's Shift Close mode becomes **Roll Run**; stations on Roll Run never use the other modes, so nothing posts twice. |
| Settings: shifts, standard ratio, foil, scrap and WIP warehouses | Keep, and add core item and warehouse, receipt tolerance. |

## 6. Delivery order

1. **Roll foundation:** custom fields on Batch, Loading Slip import, Roll Inward, Purchase Receipt, variance list.
2. **Issue and run:** Roll Issue, Roll Run, carton attachment, close and reconciliation. Includes the Work Order spike.
3. **Handover and reports:** Shift Handover, Material Balance, retire Shift Run.
4. **Dispatch:** serial scan Delivery Note, OTP exception, Unregularised list.

Each phase is usable on its own, and phase 1 can go to the customer before the rest.

## 7. Left to the builder

Exact screen layouts; PDF parsing method for the loading slip; field names beyond those above; how the OTP message is sent; report layouts; the choice of Workflow roles.

## 8. Open decisions for the client

- **A2** Book quantity: supplier net or our net (my call is supplier net).
- **A3** Receipt tolerance that raises a flag.
- **A4** Whether cartons of a still-running roll may be dispatched (default: no, only after the run closes).
- **A5** OTP: who approves, delivery channel, quantity limit, expiry, deadline to regularise.
- **A6** *Answered 2026-12-11:* the client sells the **Box**, and a box contains x packs. So the finished Item's stock unit is Box, the Work Order and Sales Order quantity are in boxes, and each box carries one serial code (the label code). Still open: the value of x; whether the station's scale weighs a pack or a whole box (the sheet shows a box of 4.41 kg and a pack of about 441 g, and the station was configured on an inferred 4.5 kg pack and 10-pack carton); and what 90, 95 and 100 pcs mean (pieces per pack?).
- **A8** Can one roll feed more than one machine or cavity, and what is "Cavity A"? The design assumes one roll, one line, one active run per line (requirement questions 7 and 9).
- **A9** Is Onebook Cloud's permission for a custom app settled, and what is the fallback? (open point A1)
- **A7** Roll change: whether the station can be told to close its open carton at a roll change.

The remaining open questions of the requirements document stay open and are listed there.
