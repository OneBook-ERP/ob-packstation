# Requirements: roll traceability, reconciliation and controlled dispatch

Status: draft for review with the customer. Written 2026-12-11 from the client call of that day and from the customer's own paper records. Nothing here is built yet. Every requirement carries its source, so you can tell what the client said from what we inferred.

Source tags: **Call** (the client call, 2026-12-11), **Doc** (a customer or supplier document listed in section 2), **Inferred** (our reading, to be confirmed).

## 1. Purpose and scope

The client makes aluminium containers, plastic containers, lids and other packaging. The first automation targets aluminium containers, then plastic. Two things are already built and shown to the client:

- WhatsApp sales orders are parsed into structured Sales Orders (the WA Order app).
- Weigh-and-pack stations record every pack and carton, print a label with a unique code, and post stock to ERPNext (this app, see [../architecture.md](../architecture.md)).

This document adds the part in between and after: **raw-material rolls from the supplier, their weight reconciliation against output, one unbroken barcode trail to the customer, and a controlled way to dispatch without a Sales Order.**

In scope: aluminium foil rolls (Jindal and other suppliers), inward receipt, issue to a machine, roll-level input/output/scrap, serial traceability, dispatch against a Sales Order, supervisor OTP exception.
Not in scope here: plastic containers and lids (same pattern expected, not analysed), supplier payments, GST filing.

## 2. Sources read

| Source | What it is |
|---|---|
| Client call, 2026-12-11 | The owner's spoken description of the flow. The transcript has dictation repeats; the meaning was reconstructed. |
| Loading slips 4026063293 and 4026063314 | Jindal "Material Dispatch Detail": one line per roll with batch number, net and gross weight, plus dunnage weight. |
| Tax invoices 2603004731 and 2603004732 | Jindal invoices for the same two consignments (PO 134). |
| Photo of a roll label | Jindal label with batch, section, weight, lot, 1D barcode and QR code, and two handwritten weights. |
| Photo of a handwritten roll run sheet, 9/12/26, Night shift | The customer's current paper reconciliation for one roll. This is the process to automate. |

A further file attached to the request (`Unconfirmed 892758.crdownload`) does not exist on disk and was not read.

## 3. The business flow

```mermaid
flowchart LR
    A[Jindal ships rolls<br/>loading slip + invoice] --> B[Inward: scan roll barcode,<br/>weigh, receive to store]
    B --> C[Store: roll in warehouse]
    C --> D[Issue: scan roll,<br/>scan machine]
    D --> E[Press consumes roll<br/>output weighed at stations]
    E --> F[Roll run closes:<br/>input, output, core, scrap]
    E --> G[Own serial barcode on<br/>each box/carton]
    G --> H[Dispatch against Sales Order<br/>or supervisor OTP]
    F -. core returned .-> A
```

## 4. What the documents show

**Supplier paperwork.** Each loading slip lists one line per roll: batch number (for example `26KFO29104`), net weight, gross weight, pieces (always 1), and one dunnage (pallet and packing) weight for the load. The invoice carries only the total quantity, not the batches. The slip has no invoice number and the invoice has no slip number; the only shared key is the vehicle number.

| Consignment | Slip | Invoice | Vehicle | Rolls | Spec | Net kg |
|---|---|---|---|---|---|---|
| 1 | 4026063293 | 2603004731 | TN57BP1802 | 11 | 0.032 mm x 839 mm | 6,108.600 |
| 2 | 4026063314 | 2603004732 | TN64M2511 | 6 | 0.028 mm x 799 mm | 2,690.200 |

Both invoices bill the slip's total net weight at the same rate per kg, under PO 134 and one acceptance order. Slip gross minus net is 0.2 kg per roll. Jindal's terms on the invoice give the buyer **three days from receipt** to report a shortage or rejection in writing.

**Roll label.** Shows the same batch number (`BDL`, here `26KFO27370`), section code (alloy 8006, temper H24, thickness 0.0330, width 839), weight 509 kg, a customer lot number, a 1D barcode and a QR code. Someone has written two extra weights by hand: 511.400 and 509.900. Specs vary between consignments (0.028, 0.032, 0.033 mm; 799 and 839 mm), so a roll's specification must travel with the roll.

**Roll run sheet.** One sheet per roll, filled by hand, signed by operator and supervisor, with a "Verified" line (blank on the sample).

| Line on the sheet | Value | Meaning (our reading) |
|---|---|---|
| Our Gross Weight | 511.400 kg | Roll weighed on arrival with packing |
| Company Net Weight | 509 kg | Supplier's declared net |
| Our Net Weight | 509.900 kg | Our measured net |
| Difference | 0.9 kg | Our net minus supplier net |
| Core Wt | 4.400 kg | Aluminium core, returned to the supplier |
| (Net - Core) Weight | 505.5 kg | Foil actually available to the press |
| Produced box, 100 pcs | 98 boxes at 4.41 kg, total 432.18 kg | 78 and 20 boxes, both dated 10/12; packet weights 441, 443, 442, 440, 439 |
| Loose packet | 8 packets, 3.528 kg | 8 x 0.441 kg |
| Loose packet and pieces weight | 3.835 kg | Loose packets plus loose pieces (0.307 kg by subtraction) |
| Total box weight | 436.015 kg | 432.18 + 3.835 |
| Scrap weight | 69.485 kg | 505.5 - 436.015 |
| Scrap percentage | 13.74 | Scrap / (Net - Core) x 100, as printed on the sheet |
| Cup waste | 0.433 (unit unclear) | Recorded separately |
| Header | 9/12/26, Night, Cavity A | Date, shift, machine or cavity |

The arithmetic on the sheet is consistent. It equals about 1.159 kg of foil per kg packed, close to the app's standard of 1.15.

## 5. Weight vocabulary

The client uses several weights for one roll. The system must keep them apart and never overwrite one with another.

| Name | Where it comes from |
|---|---|
| Supplier net | Slip, invoice and label |
| Supplier gross | Slip (net plus 0.2 kg here) |
| Our gross | Our scale, roll as received |
| Our net | Our scale, packing removed |
| Core | Weighed once the foil is gone |
| Usable foil | Our net minus core; the figure scrap is measured against |
| Output | Sum of weighed packs, boxes, loose packets and pieces |
| Process scrap | Usable foil minus output |

## 6. Requirements

Status column: **New** = not in the app today; **Built** = exists; **Partial** = exists in another form.

### 6.1 Inward (INW)

| ID | Requirement | Source | Status |
|---|---|---|---|
| INW-1 | The supplier's roll barcode (the batch number on the Jindal label) is the roll's primary identifier. Scanning it identifies the roll everywhere in the system. | Call, Doc | New |
| INW-2 | Inward is a scan: the user scans the roll barcode and confirms, and the system receives the quantity into the warehouse. No other typing is needed for a normal roll. | Call | New |
| INW-3 | Scanning a roll shows its supplier or brand, material specification (alloy, temper, thickness, width, surface, core type) and lot number. All later records link to it. | Call, Doc | New |
| INW-4 | The supplier's loading slip can be loaded into the system before the truck arrives, so the expected rolls exist. Scanning ticks them off. Rolls missing from the truck, or on the truck but not on the slip, are flagged. | Doc, Inferred | New |
| INW-5 | A received consignment is linked to its PO, loading slip and tax invoice, so supplier quantity and billed quantity can be checked against what was received. The vehicle number is the only shared key between slip and invoice. | Doc, Inferred | New |
| INW-6 | A roll cannot be received twice, and a barcode that matches no expected roll is stopped for a decision. | Inferred | New |

### 6.2 Weights and core (WGT)

| ID | Requirement | Source | Status |
|---|---|---|---|
| WGT-1 | At receipt the system records our gross weight and our net weight beside the supplier's net, for every roll. | Call, Doc | New |
| WGT-2 | The difference (our net minus supplier net) is calculated per roll and per consignment, and flagged beyond a tolerance. | Call, Doc | New |
| WGT-3 | A shortage or rejection must be reported to the supplier within three days of receipt. The system lists variances still open and the date each claim lapses. | Doc | New |
| WGT-4 | The core weight is recorded per roll. Usable foil (our net minus core) is the input figure used for scrap. | Call, Doc | New |
| WGT-5 | The core is reusable scrap that goes back to the supplier. Cores are counted in stock, and the return (date, count, weight) is recorded. Core, process scrap and receipt variance are reported as three separate things. | Call | New |

### 6.3 Store and issue to machine (ISS)

| ID | Requirement | Source | Status |
|---|---|---|---|
| ISS-1 | A roll has a visible status: Expected, Received, In Store, Issued, Consumed, and (if part used) Returned to Store. | Inferred | New |
| ISS-2 | A production screen issues material in two scans: the roll, then the machine. | Call | New |
| ISS-3 | Every machine can be scanned (a printed code per machine). A machine corresponds to the press line (ERPNext Workstation) the stations already use. | Call | Partial |
| ISS-4 | The issue is made against a Work Order for the product being made, and records the roll's weights as the input. | Call | New |
| ISS-5 | The screen refuses a roll that is not received, already issued, or of a specification that does not match the Work Order's raw material. | Inferred | New |
| ISS-6 | The system always knows which roll is on each line right now. | Inferred | New |

### 6.4 Roll run and reconciliation (RUN)

| ID | Requirement | Source | Status |
|---|---|---|---|
| RUN-1 | Each roll has one run record: machine, start, end, operator, supervisor and verifier, with the shifts it spanned. | Doc | New |
| RUN-2 | Everything the stations weigh while the roll is on the line is attributed to that roll: boxes by piece class (90, 95 or 100 pcs), per-box weight, total box weight. | Call, Doc | Partial (cartons are tallied per shift, not per roll) |
| RUN-3 | At the end of the run, loose packets and loose pieces and their weights are entered. | Doc | New |
| RUN-4 | The system calculates total output, process scrap (usable foil minus output) and scrap percentage (scrap divided by usable foil times 100), as the sheet does today. | Call, Doc | Partial (per shift today) |
| RUN-5 | Cup waste is recorded as its own figure. Whether it counts inside scrap is to be settled (question 8). | Doc | New |
| RUN-6 | A roll run can cross shifts and days (the sample roll started the night of 9/12 and boxes were counted on 10/12). Reports are available by roll and by shift. | Doc | New |
| RUN-7 | A roll not fully used is closed with its remaining weight and can go back to store. | Inferred | New |
| RUN-8 | Scrap percentage is compared with a standard per item and flagged when worse. The existing 1.15 input-to-output standard is the starting point. | Doc, Built | Partial |
| RUN-9 | A run closes only after operator, supervisor and verifier sign-off, as on the paper sheet. | Doc | New |

### 6.5 Barcodes and traceability (TRC)

| ID | Requirement | Source | Status |
|---|---|---|---|
| TRC-1 | Two identity layers: the supplier's barcode for the raw roll, then our own barcodes from the first converted product onwards. | Call | Partial |
| TRC-2 | Each finished unit gets a unique serial barcode that does not change until customer dispatch. | Call | Partial (the carton code does this up to the warehouse) |
| TRC-3 | From any carton or serial code, the system shows the roll or rolls it came from, with supplier batch, lot, invoice and PO. | Call | New |
| TRC-4 | From a roll or supplier batch, the system lists every carton made from it and every customer it was dispatched to. | Inferred | New |

### 6.6 Dispatch (DSP)

| ID | Requirement | Source | Status |
|---|---|---|---|
| DSP-1 | Dispatch is done by scanning the serial barcodes of the cartons against a Sales Order (including those made by the WhatsApp order flow). | Call, Inferred | New |
| DSP-2 | A carton can be dispatched once only. Quantity beyond the order is refused unless the OTP exception applies. | Inferred | New |
| DSP-3 | Dispatch posts a native ERPNext Delivery Note with the serial numbers, so TRC-3 and TRC-4 work end to end. | Inferred | New |

### 6.7 Dispatch without a Sales Order (OTP)

| ID | Requirement | Source | Status |
|---|---|---|---|
| OTP-1 | A customer may need goods immediately, with no time to raise a Sales Order. A supervisor can authorise a dispatch outside the standard flow. | Call | New |
| OTP-2 | Authorisation is an OTP given by the supervisor, and it covers a stated quantity. | Call | New |
| OTP-3 | The OTP is single-use, expires, and is bound to the customer, item and quantity it was issued for. | Inferred | New |
| OTP-4 | Each use is logged: approver, dispatcher, customer, item, quantity, time, reason. | Inferred | New |
| OTP-5 | Such dispatches appear on an "unregularised" list until a Sales Order or invoice is linked. | Inferred | New |

### 6.8 Constraints (NFR)

| ID | Requirement | Source |
|---|---|---|
| NFR-1 | Use native ERPNext records (Batch, Serial No, Purchase Receipt, Stock Entry, Work Order, Delivery Note). Do not change ERPNext core DocTypes. | Existing decision 8 |
| NFR-2 | The weigh-and-pack stations and Shift Close keep working as they do now. | Inferred |
| NFR-3 | Inward, issue and dispatch must be usable by floor staff by scanning, with large touch targets and no keyboard in the normal path. | Inferred |
| NFR-4 | Every receipt, issue, weight, override and OTP is traceable to a user and a time. | Inferred |

## 7. Effect on existing decisions

- [context.md](../context.md) lists **roll-level tracking as a non-goal** and takes input as one number per shift. This document reverses that. The sheet and the call both show the client reconciles per roll.
- [open-points.md](../open-points.md) A7 ("roll weights, level 2: build or not?") now has an answer: build.
- Today the supervisor types the input kg at Shift Close. With roll issue and core weights, the input can be derived from the rolls on the line. How to split a roll that crosses shifts is a design question for the specification (RUN-6).
- The Shift Run, Work Order, Job Card and Manufacture posting engines are the likely base for the roll run. That is a design choice, not decided here.

## 8. Open questions

1. **What do the Jindal barcode and QR code actually contain?** Only the batch number, or more? A real scan settles this (INW-1, INW-3).
2. **Which weight is the book quantity?** Supplier net (what is billed) or our measured net. Today the sample is 0.9 kg heavier than billed.
3. **What tolerance** on the receipt difference triggers a flag (WGT-2)?
4. **What exactly is removed between our gross and our net?** The slip says 0.2 kg per roll between gross and net, the sheet shows 1.5 kg between 511.4 and 509.9.
5. **When is the core weighed** (at inward, or after the roll is used up)? The sheet shows it in the run sheet.
6. **Vocabulary.** The sheet's "box" is 4.41 kg (10 packets of about 441 g, 100 pcs each, our inference), which resembles the station's 4.5 kg "pack", not its carton. Which unit does the client call a box, a packet, a pack and a carton? What do the 90, 95 and 100 pcs columns mean?
7. **What is "Cavity A"?** A machine, a die cavity or a line? Does one roll serve one machine only?
8. **Is cup waste part of scrap or separate?** The unit on the sheet is unclear, and the "loose pieces" line was not legible.
9. **Partial rolls.** Can a roll come off the machine half used and return to store?
10. **Specs and items.** Rolls come in several thicknesses and widths. Does each spec become its own stock item, and does each finished product list one spec?
11. **OTP details.** Who may approve? How is the OTP delivered (the supervisor's phone, the screen)? What quantity limit and expiry? By when must the order be regularised?
12. **Supplier data.** Loading slips arrive as PDF. Can the supplier send them in a structured form, or do we read the PDF?
13. **Devices and connectivity.** Which scanners (USB, phone camera, handheld) and is the store floor online at all times?
14. **Other suppliers.** Do they label rolls with their own barcodes in other formats?
15. **Lids and plastic.** Do they follow the same flow?
