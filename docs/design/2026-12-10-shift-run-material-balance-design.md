# Shift Run and Material Balance: design

Status: draft for approval. Date: 2026-12-10. App: `ob_packstation` (ERPNext 16.52, dev site `waorder.localhost`).

## Intent

The customer runs a continuous process: one press feeds three weighing stations. Nobody knows today's
output in advance, and the input (kg of foil) is known only when the shift ends. Operators weigh pressed
containers into cartons all shift (about 102 containers per kg). Management wants, per shift: input kg,
output kg, scrap, and the input to output ratio against the market standard of 1.15 to 1 (by weight);
plus operator time and output per shift in ERPNext's own Job Card.

ERPNext assumes a planned quantity first (Work Order, then material issue, then Job Card). The floor works
the other way round. So the floor records what happens as it happens, and one **close step** turns that
into proper ERPNext records using the true numbers.

## Decisions already made by the customer (2026-12-10)

1. One press, three weighing stations: the unit is the **line** (the press), not the station.
2. The closing unit is the **shift**.
3. The **supervisor enters the input kg** when the shift ends.
4. The ratio is **by weight**.

## Goals

- A **Shift Run** per line per shift tallies cartons, pieces, net kg and operators while the shift runs.
- At close the supervisor enters input kg; the system creates, with true quantities: a Work Order per item,
  its Job Card with one time log per operator, the material transfer of the actual foil, and one
  Manufacture entry that consumes the actual foil, receives the finished goods and books the scrap.
- A **Material Balance** report and workspace cards: input, output, scrap, ratio, standard, variance, by
  shift, line, item and day.
- Native ERPNext records, so ERPNext's own production, stock and Job Card reports are true.

## Non-goals

- Job Cards for the press itself, machine OEE, downtime logging at the press (phase 2).
- Roll-level tracking (roll start and end weights). The input is one number per shift (per item split below).
- Live finished-goods stock during the shift. Cartons show as "awaiting shift close" until close.
- Forecasting or planning.

## Anti-goals

- Making operators enter a target or a planned quantity.
- A scrap figure that blames the packing operator. Scrap belongs to the line and shift.
- Silent estimates: any figure that is derived (pieces from weight, scrap as input minus output) is labelled so.

## Approaches considered

| Option | Idea | Verdict |
|---|---|---|
| 1. Open-ended Work Order | A made-up daily quantity, closed at night | Rejected: material must be issued up front; consumption follows the BOM, not actual |
| **2. Retrospective close** | Tally during the shift; at close create the Work Order, Job Card, transfer and Manufacture entry with true numbers | **Chosen**: native records, true numbers |
| 3. No Work Order or Job Card | Own shift record plus plain stock entries | Fallback only: operator time would not appear in ERPNext manufacturing screens |

## Spike result (run 2026-12-10 on the dev site, rolled back)

All of these worked on ERPNext 16.52 with India Compliance installed:
- A Work Order created and submitted after the fact with the actual quantity (2000 pcs) and a BOM that has one
  operation. Its Job Card is created automatically on submit.
- The Job Card accepted two operators with overlapping time logs (900 and 1100 pieces) and submitted
  (status Completed). No manufacturing setting needed changing.
- A Material Transfer for Manufacture with the supervisor's actual kg (25 kg against the BOM's 23 kg).
- One Manufacture entry for the whole shift (2000 pcs) that consumed the actual 25 kg (edited from 23)
  and carried a scrap row for the item with `secondary_item_type = "Scrap"`. The Work Order became
  Completed; WIP foil left was 0.
- ERPNext refuses the Manufacture entry while the Job Card is not completed (`OperationsNotCompleteError`),
  so the Job Card must be submitted first. The code must also call `set_work_order_operations()` when it
  builds the Work Order through the API, or the Work Order has no operations and no Job Card.
- A Job Card quantity above the Work Order operation quantity is refused, so completed quantities must
  sum to at most the Work Order quantity.
- Items need a GST HSN code (India Compliance); the demo items use 761519.

Not yet proven (first task of the build): attaching one Serial No per carton to the finished-goods row of
that single Manufacture entry (needs the Stock Settings serial switch and a serial-tracked item).

## Design

### Data

- **Pack Station Settings** gets: a `Pack Shift` table (name, from time, to time; a shift may cross
  midnight), a default input to output ratio (1.15), an `Item Standard` table (item, ratio override), and a
  third posting mode **Shift Close** next to Receive Finished Goods and Complete Work Order.
- **Pack Station** already has a `workstation` link: it becomes the **line**. Stations on the same press share
  the same Workstation. A station without one cannot use Shift Close.
- **Pack Operator** gets an `employee` link (required to close a shift that the operator worked).
- **Carton** gets a `shift_run` link and a new `stock_status` value **Awaiting Shift Close**.
- **Shift Run** (new doctype): line (Workstation), shift, shift date, status (Open, Closed, Posting, Posted,
  Failed), `input_kg` (supervisor), computed output kg, scrap kg, ratio, standard, variance; child tables
  by item (item, cartons, pieces, net kg, allocated input kg, Work Order, Job Card, Stock Entry) and by
  operator (operator, employee, cartons, pieces, first and last carton time); counters; error text.

### Flow

1. A carton arrives from a station in Shift Close mode: the server assigns it to the open Shift Run for that
   line and that closed time (creating the run if needed) and marks it Awaiting Shift Close.
2. During the shift the run shows live totals: cartons, pieces, net kg, per operator.
3. After the shift the supervisor (Pack Station Manager) opens the run and enters `input_kg`. The system
   splits it over the items by output weight; the supervisor may adjust the split (sum must equal the total).
4. **Close shift** locks the run and posts in the background, per item: Work Order (quantity = the item's
   pieces or stock basis quantity), Job Card (one time log per operator from first to last carton, completed
   quantity = that operator's pieces), submit, Material Transfer for Manufacture of the allocated kg,
   Manufacture entry consuming the actual kg and receiving the cartons, scrap row = input minus output kg.
5. Cartons become Posted with their Stock Entry. A failure leaves the run Failed with the error; Repost
   retries and is idempotent (each created document is recorded on the run before the next step).
6. A carton that arrives after its run closed attaches to the line's current open run and is marked late.

### Reports and desk

- **Material Balance** (script report): shift, line, item, input kg, output kg, scrap kg, scrap % of input,
  ratio, standard, variance in kg and %; filter by date range, line, item, shift; flags runs above the
  standard. Footer note: scrap is input minus output and includes unpacked containers and rejects.
- Workspace: number cards (open shift runs, awaiting-close cartons, scrap % today) and a chart (ratio by
  shift); links in the Packing workspace and sidebar. Every link and card is click-tested in the browser.

## Constraints

- Frappe 16.50 route rules: the Packing sidebar name must not collide with a doctype route; workspace
  number-card rows must be labelled with the card name.
- Reuse the posting engine's patterns: row locks, `StaleCarton` and similar guards, retry on deadlock,
  `get_settings()` reads the database, posting off by default.
- Scrap is derived, not measured; pieces are derived from weight. Both are labelled as such.

## Risks

1. Serial per carton on one aggregate Manufacture entry is unproven.
2. Time per operator is derived from cartons (first to last), not from login events; idle gaps inflate it.
   Station session events would fix this (a later task).
3. Stock only moves at close; if the customer wants live finished stock this needs a light receipt plus true-up.
4. Cartons crossing a shift boundary, and stations that sync late, rely on the closed time and the late rule.

## Build order

1. Spike the serial-per-carton case; settings, Pack Operator employee link, carton fields.
2. Shift Run doctype, carton assignment, live totals.
3. Close engine with idempotency and retry; tests with real Work Orders.
4. Material Balance report, cards, chart, workspace and sidebar links.
5. Desk UX for the supervisor (input entry, split, close, messages) and the Carton banner.
6. End-to-end test and browser click-through of every path; docs.

## Left to the builder

Field labels and exact layout, the number of retries, the late-carton wording, and the report's column order.
