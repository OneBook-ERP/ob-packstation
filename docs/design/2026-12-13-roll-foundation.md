# Roll Foundation (Phase 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Receive supplier foil rolls by scan, record their weights, put them into ERPNext stock as Batches, and show which receipt differences can still be claimed.

**Architecture:** A new Loading Slip document holds the expected rolls, read from the supplier's PDF. Confirming a roll creates its ERPNext Batch with the weights on custom fields; when no roll is left pending, one Purchase Receipt books the supplier's net weight. A desk page does the scanning, a script report lists variances.

**Tech Stack:** Frappe 16.50, ERPNext 16.52.1, Python 3.14, pypdf (shipped with Frappe).

**Spec:** [2026-12-11-roll-based-production-design.md](2026-12-11-roll-based-production-design.md) sections 5.2, 5.3 and 6 (item 1). Requirements INW-1 to INW-6 and WGT-1 to WGT-3 in [../requirements/2026-12-11-roll-traceability-and-dispatch.md](../requirements/2026-12-11-roll-traceability-and-dispatch.md).

## Global Constraints

- App root: `/Users/harris/pilot/benches/ssie/apps/ob_packstation`. Paths below are relative to it; `PKG` means `ob_packstation/`.
- Work on branch `feat/roll-foundation`. End every commit message with the attribution lines the session gives.
- Test one module: `cd /Users/harris/pilot && uv run pilot -b ssie frappe --site waorder.localhost run-tests --module ob_packstation.tests.<module>`
- Migrate after DocType, patch or hook changes: `cd /Users/harris/pilot && uv run pilot -b ssie frappe --site waorder.localhost migrate`
- Tests run on the live dev site: every test registers `self.addCleanup(frappe.db.rollback)` and uses `tests/site_settings.use_default_settings`. Code under test must not call `frappe.db.commit`.
- Do not change ERPNext DocType files. Batch gets **Custom Fields** created by code. This revises decision 8 in `docs/context.md` ("No Custom Field or Property Setter is shipped"); Task 1 updates that row.
- Do not commit the customer's PDFs, names or GSTIN. Test fixtures are anonymised.
- Weights are kg with 3 decimals. The Purchase Receipt quantity is the **supplier net**.
- Defaults (calls, not client answers): receipt tolerance **2.0 kg**, claim window **3 days**, "unusual weight" above **5%** of supplier net.
- Roles: scan and confirm: `Pack Station User`, `Pack Station Manager`, `System Manager`. Import a slip, add a roll, mark missing, mark a claim: `Pack Station Manager`, `System Manager`.
- Store warehouse is the existing setting `foil_warehouse`; the receipt's company is that warehouse's company.
- Follow the app's style: tabs, ruff line length 110, `_()` for user text.

## Review Focus

1. The same slip uploaded twice, or a batch number already received: refused, no duplicate roll or Batch (Tasks 3, 4).
2. A PDF whose rows do not all parse (layout change, page break): the whole import is refused, never a shorter list (Task 2).
3. A double tap or two users confirming the same or the last roll: one Batch, one Purchase Receipt (Tasks 4, 5).
4. Mistyped weights (0, negative, comma decimal, net above gross, 51.14 for 511.4): refused, or an explicit confirmation (Task 4).
5. The Purchase Receipt fails (no rate, item not ready) or is later cancelled: roll confirmations survive and the receipt can be made again (Task 5).

## File structure

| File | Responsibility |
|---|---|
| `PKG/roll_fields.py` | Create the Batch custom fields. |
| `PKG/roll_weights.py` | Batch validation: variance, flag, claim date, guard on changing a recorded weight. |
| `PKG/roll_slip_parser.py` | Pure text parsing of the Jindal dispatch detail. No database. |
| `PKG/loading_slip.py` | Import a slip, match items, add a roll. |
| `PKG/roll_inward.py` | Scan, confirm, mark missing. |
| `PKG/roll_receipt.py` | Make the Purchase Receipt; handle its cancel. |
| `PKG/pack_station/doctype/loading_slip/`, `loading_slip_roll/` | The expected rolls. |
| `PKG/pack_station/page/roll_inward/` | Scanning screen. |
| `PKG/pack_station/report/roll_receipt_variance/` | Variance and claim list. |
| `PKG/tests/roll_setup.py` | Shared test data. |

---

### Task 1: Batch roll fields, settings, and the receipt spike

**Files:**
- Create: `PKG/roll_fields.py`, `PKG/roll_weights.py`, `PKG/patches/add_roll_fields.py`, `PKG/tests/roll_setup.py`, `PKG/tests/test_roll_fields.py`
- Modify: `PKG/hooks.py`, `PKG/patches.txt`, `PKG/pack_station/doctype/pack_station_settings/pack_station_settings.json`, `docs/context.md` (decision 8)

**Interfaces:**
- Produces: `roll_fields.setup_roll_fields() -> None` (idempotent, uses `frappe.custom.doctype.custom_field.custom_field.create_custom_fields`).
- Produces Batch fields: `roll_section` (Section Break), `roll_status` (Select: blank, `In Store`, `Issued`, `Consumed`, `Returned to Store`), `lot_no` (Data), `supplier_net_kg`, `supplier_gross_kg`, `our_gross_kg`, `our_net_kg`, `receipt_variance_kg` (Float, precision 3), `receipt_flagged` (Check), `received_on` (Datetime), `received_by` (Link User), `claim_by` (Date), `claim_reported_on` (Date), `weight_change_reason` (Small Text). All read-only except `claim_reported_on` and `weight_change_reason`.
- Produces: `roll_weights.validate_batch(doc, method=None)`, `roll_weights.receipt_tolerance_kg() -> float`, `roll_weights.claim_days() -> int`.
- Produces settings fields `receipt_tolerance_kg` (Float, default 2), `claim_days` (Int, default 3); a Single saved before they existed reads as 2.0 and 3.
- Produces test helpers in `roll_setup.py`: `foil_item(part_no="SEC-TEST-0320") -> str` (stock item, UOM Kg, `has_batch_no=1`, `create_new_batch=0`, with an Item Supplier row for `foil_supplier()` and that part number), `foil_supplier() -> str`, `store_warehouse() -> str` (sets `foil_warehouse` in settings), `enable_batches()` (sets Stock Settings `enable_serial_and_batch_no_for_item`).

- [ ] **Step 1: Create the branch and commit the approved documents**

```bash
cd /Users/harris/pilot/benches/ssie/apps/ob_packstation
git checkout -b feat/roll-foundation
git add README.md docs/open-points.md docs/requirements docs/design
git commit -m "docs: roll requirements, fit-gap, design and phase 1 plan"
```

Leave `.superpowers/sdd/2026-12-11-management-views/progress.md` unstaged.

- [ ] **Step 2: Write the failing tests** in `test_roll_fields.py`

```python
def test_batch_has_the_roll_fields(self):
	meta = frappe.get_meta("Batch")
	for field in ("roll_status", "supplier_net_kg", "our_net_kg", "receipt_variance_kg", "claim_by"):
		self.assertTrue(meta.has_field(field), field)

def test_setup_is_idempotent(self):
	setup_roll_fields(); setup_roll_fields()
	self.assertEqual(frappe.db.count("Custom Field", {"dt": "Batch", "fieldname": "our_net_kg"}), 1)

def test_variance_flag_and_claim_date(self):
	batch = new_batch(supplier_net_kg=509, our_net_kg=509.9, received_on="2026-12-01 10:00:00")
	self.assertEqual((batch.receipt_variance_kg, batch.receipt_flagged), (0.9, 0))
	self.assertEqual(str(batch.claim_by), "2026-12-04")
	short = new_batch(supplier_net_kg=509, our_net_kg=505, received_on="2026-12-01 10:00:00")
	self.assertEqual((short.receipt_variance_kg, short.receipt_flagged), (-4.0, 1))

def test_a_recorded_weight_needs_a_reason_to_change(self):
	batch = new_batch(supplier_net_kg=509, our_net_kg=509.9)
	batch.our_net_kg = 500
	with self.assertRaises(ValidationError):
		batch.save()
	batch.weight_change_reason = "re-weighed"
	batch.save()

def test_a_batch_received_by_id_holds_the_supplier_net(self):
	# the spike: a Batch made first, then received through a plain Purchase Receipt row
	batch = new_batch(batch_id="ROLL-TEST-0001")
	receipt = frappe.get_doc({"doctype": "Purchase Receipt", "supplier": self.supplier,
		"company": self.company, "items": [{"item_code": self.item, "qty": 509, "rate": 400,
		"warehouse": self.warehouse, "use_serial_batch_fields": 1, "batch_no": batch.name}]}).insert()
	receipt.submit()
	self.assertEqual(get_batch_qty(batch.name, self.warehouse, self.item), 509)
```

`new_batch(**values)` is a local helper that inserts a Batch for `self.item` with a generated `batch_id` unless given.

- [ ] **Step 3: Run** the module `test_roll_fields`. Expected: FAIL, `roll_fields` missing.
- [ ] **Step 4: Implement** the fields, the patch (`ob_packstation.patches.add_roll_fields` under `post_model_sync`), `after_install` and `after_migrate` hooks calling `setup_roll_fields`, the `Batch: validate` doc event, and the two settings. `claim_by` = date of `received_on` + `claim_days()`. The guard fires only when a previously non-zero weight field changes and `weight_change_reason` is unchanged or blank.
- [ ] **Step 5: Migrate, then run** `test_roll_fields` and `test_settings`. Expected: PASS.
  **Stop rule:** if only the spike test fails, ERPNext does not behave as the design assumes. Record the error and ask before changing the design.
- [ ] **Step 6: Update `docs/context.md` decision 8** to say the app ships Custom Fields on Batch (and why), then commit: `feat: roll fields on Batch and receipt settings`.

### Task 2: Slip parser

**Files:**
- Create: `PKG/roll_slip_parser.py`, `PKG/tests/fixtures/slips/two_specs.txt`, `PKG/tests/test_roll_slip_parser.py`

**Interfaces:**
- Produces: `class SlipError(frappe.ValidationError)`.
- Produces: `parse_jindal_slip(text: str) -> dict` with keys `slip_no` (str), `slip_date` ("YYYY-MM-DD"), `vehicle_no`, `dunnage_kg` (float), `rolls`: list of `{batch_no, section_code, description, supplier_net_kg, supplier_gross_kg}`.
- Produces: `read_pdf_text(content: bytes) -> str` (pypdf, pages joined with newlines; raises `SlipError` when nothing is extracted or the file is not a PDF).

- [ ] **Step 1: Write the fixture.** This is the layout pypdf returns for the real slips; the second specification group is added so both are covered.

```text
PRINT DATE: 30.11.2026
JINDAL ALUMINIUM LIMITED
ROLLING DIVISION
MATERIAL DISPATCH DETAIL
TEST BUYER
Vehicle No: TN00XX0000
Loading Slip No: 4000000001
Document Date: 28.11.2026
Sl No. Item Code & Description Batch No. Net Weight Grs Weight Length Pieces Heat No.
1 Characteristics: Alloy: 8006  Temper: H24  Thickness: 0.032  Width: 839.00
Core-Type: ALUMINIUM  Core-ID: 6"  Surface: BSB  Part-No:
Packing Type: HDPE + PALLET PACKING @ 0/-
93058006XXH24X0.0320X839.00 - 0.032 MM- Aluminium SRC Bare Foil
26KFO00001 590.600 590.800 0001
2 26KFO00002 557.400 557.600 0001
3 Characteristics: Alloy: 8006  Temper: H24  Thickness: 0.028  Width: 799.00
Core-Type: ALUMINIUM  Core-ID: 6"  Surface: BSB  Part-No:
93058006XXH24X0.0280X799.00 - 0.028 MM- Aluminium SRC Bare Foil
26KFO00003 446.200 446.400 0001
Subtotal 3 1,594.200 1,594.800 3 3
TOTAL
Dunnage Weight:            60.000 KG
Total Gross Weight:       1,654.800 KG
3 1,594.200 1,594.800 3 3
```

- [ ] **Step 2: Write the failing tests**

```python
def test_reads_header_and_rolls_with_their_specification(self):
	slip = parse_jindal_slip(FIXTURE)
	self.assertEqual((slip["slip_no"], slip["slip_date"], slip["vehicle_no"], slip["dunnage_kg"]),
		("4000000001", "2026-11-28", "TN00XX0000", 60.0))
	self.assertEqual([r["batch_no"] for r in slip["rolls"]], ["26KFO00001", "26KFO00002", "26KFO00003"])
	self.assertEqual(slip["rolls"][0]["section_code"], "93058006XXH24X0.0320X839.00")
	self.assertEqual(slip["rolls"][2]["section_code"], "93058006XXH24X0.0280X799.00")
	self.assertEqual((slip["rolls"][1]["supplier_net_kg"], slip["rolls"][1]["supplier_gross_kg"]), (557.4, 557.6))

def test_refuses_a_slip_whose_rows_do_not_match_its_subtotal(self):
	with self.assertRaises(SlipError):
		parse_jindal_slip(FIXTURE.replace("2 26KFO00002 557.400 557.600 0001\n", "2 26KFO00002 557.400\n"))

def test_refuses_text_without_slip_number_subtotal_or_rolls(self):
	for broken in ("", "hello", FIXTURE.replace("Loading Slip No:", "Ref:"), FIXTURE.replace("Subtotal", "Sum")):
		with self.assertRaises(SlipError):
			parse_jindal_slip(broken)

def test_refuses_a_batch_listed_twice(self):
	with self.assertRaises(SlipError):
		parse_jindal_slip(FIXTURE.replace("26KFO00002", "26KFO00001"))

def test_refuses_bytes_that_are_not_a_pdf(self):
	with self.assertRaises(SlipError):
		read_pdf_text(b"not a pdf")
```

- [ ] **Step 3: Run** `test_roll_slip_parser`. Expected: FAIL.
- [ ] **Step 4: Implement.** Line-by-line. A section line is `^(\S+X[\d.]+X[\d.]+)\s+-\s+(.+)$` and sets the current specification. A roll line is `^(?:\d+\s+)?([A-Z0-9-]{8,})\s+([\d,]+\.\d{3})\s+([\d,]+\.\d{3})\s+\d{4}$` (the first roll of a group has no serial number). Check count, net sum and gross sum against the `Subtotal` line (to 0.001).
- [ ] **Step 5: Run** the tests. Expected: PASS.
- [ ] **Step 6: Check the two real slips** in `~/Downloads` (not committed) through `read_pdf_text` and `parse_jindal_slip` in `frappe ... console`. Expected: `4026063293.PDF` gives 11 rolls, net 6108.600; `4026063314.PDF` gives 6 rolls, net 2690.200.
- [ ] **Step 7: Commit:** `feat: read the Jindal loading slip`.

### Task 3: Loading Slip documents and import

**Files:**
- Create: `PKG/pack_station/doctype/loading_slip/{__init__.py,loading_slip.json,loading_slip.py,loading_slip.js}`, `PKG/pack_station/doctype/loading_slip_roll/{__init__.py,loading_slip_roll.json,loading_slip_roll.py}`, `PKG/loading_slip.py`, `PKG/tests/test_loading_slip.py`
- Modify: `PKG/roll_fields.py` (add `loading_slip`, Link Loading Slip, to Batch)

**Interfaces:**
- Consumes: `parse_jindal_slip`, `read_pdf_text`, `SlipError`; test helpers from Task 1.
- Produces DocType **Loading Slip** (`LS-.YYYY.-.#####`, track changes): `supplier` (reqd), `slip_no` (reqd), `slip_date`, `vehicle_no`, `purchase_order`, `rate_per_kg`, `supplier_invoice_no`, `invoice_qty_kg`, `dunnage_kg`, `source_file` (Attach), `status` (`Expected`, `Receiving`, `Received`, `Receipt Failed`), `purchase_receipt`, `receipt_error`, `received_on`, `rolls`.
- Produces child **Loading Slip Roll**: `batch_no` (Data, reqd), `item` (Link Item, reqd), `section_code`, `description`, `supplier_net_kg`, `supplier_gross_kg`, `status` (`Expected`, `Received`, `Missing`), `added_manually` (Check), `note`. Measured weights live on the Batch only.
- Produces: `loading_slip.create_from_pdf(file_url: str, supplier: str, purchase_order: str | None = None, rate_per_kg: float | None = None) -> str` (whitelisted POST, managers); `loading_slip.create_from_slip(data: dict, supplier: str, **values) -> str`; `loading_slip.match_item(supplier: str, section_code: str) -> str | None` (Item Supplier `supplier_part_no`).
- Permissions: managers create, read, write, delete; `Pack Station User` read.

- [ ] **Step 1: Write the failing tests** (build `data` as dicts in the parser's shape)

```python
def test_import_creates_one_expected_row_per_roll_with_its_item(self):
	slip = frappe.get_doc("Loading Slip", create_from_slip(data(), self.supplier, rate_per_kg=402.25))
	self.assertEqual(slip.status, "Expected")
	self.assertEqual([(r.batch_no, r.item, r.status) for r in slip.rolls],
		[("26KFO00001", self.item, "Expected"), ("26KFO00002", self.item, "Expected")])

def test_the_same_slip_number_for_a_supplier_is_refused(self): ...   # second create_from_slip raises ValidationError
def test_a_batch_already_on_another_slip_is_refused(self): ...       # other slip_no, same batch_no raises
def test_a_batch_that_already_has_stock_is_refused(self): ...        # Batch received as in Task 1 spike
def test_unknown_section_codes_are_all_named_and_nothing_is_created(self):
	with self.assertRaisesRegex(ValidationError, "SEC-UNKNOWN"):
		create_from_slip(data(section_code="SEC-UNKNOWN"), self.supplier)
	self.assertEqual(frappe.db.count("Loading Slip", {"slip_no": "4000000001"}), 0)
def test_an_item_without_batch_tracking_is_refused(self): ...
def test_only_managers_may_import(self): ...                          # frappe.set_user a Pack Station User: PermissionError
def test_invoice_quantity_that_differs_from_the_slip_warns(self):    # message_log mentions both totals; save succeeds
	...
```

Write every `...` body as the comment states; no test stays empty.

- [ ] **Step 2: Run** `test_loading_slip`. Expected: FAIL.
- [ ] **Step 3: Implement.** Duplicate and item checks live in the controller `validate`, so a slip typed by hand in the desk (the no-PDF path, spec 5.2 item 3) gets the same guards. `loading_slip.js` adds an **Import PDF** button on a new form that attaches a file and calls `create_from_pdf`.
- [ ] **Step 4: Migrate, run** the tests. Expected: PASS.
- [ ] **Step 5: Commit:** `feat: loading slip with PDF import`.

### Task 4: Scan and confirm a roll

**Files:**
- Create: `PKG/roll_inward.py`, `PKG/tests/test_roll_inward.py`

**Interfaces:**
- Consumes: Loading Slip, Batch fields, `roll_weights.receipt_tolerance_kg`.
- Produces: `class UnusualWeight(frappe.ValidationError)`.
- Produces: `parse_kg(value: str | float) -> float` (refuses blank, non-number, a comma, 0 or less).
- Produces: `scan_roll(code: str) -> dict` (whitelisted): `loading_slip, batch_no, item, item_name, description, supplier, supplier_net_kg, status, pending, total`.
- Produces: `confirm_roll(loading_slip: str, batch_no: str, our_gross_kg, our_net_kg, lot_no: str | None = None, confirm_unusual: int = 0) -> dict` (whitelisted POST): `batch_no, variance_kg, flagged, pending, purchase_receipt, receipt_error`.
- Produces: `mark_missing(loading_slip: str, batch_no: str, reason: str) -> dict` (whitelisted POST, managers).
- Produces: `loading_slip.add_roll(loading_slip: str, batch_no: str, item: str, supplier_net_kg, reason: str) -> None` (whitelisted POST, managers; sets `added_manually`).

- [ ] **Step 1: Write the failing tests**

```python
def test_scan_finds_the_expected_roll_even_inside_a_longer_barcode(self):
	for code in ("26KFO00001", " 26kfo00001 ", "BDL:26KFO00001;WT:509"):
		self.assertEqual(scan_roll(code)["batch_no"], "26KFO00001")

def test_scan_of_an_unknown_roll_is_refused(self): ...   # "26KFO99999" and "" raise ValidationError

def test_confirm_creates_the_batch_with_both_weights(self):
	result = confirm_roll(self.slip, "26KFO00001", "511.400", "509.900", lot_no="LOT1")
	batch = frappe.get_doc("Batch", "26KFO00001")
	self.assertEqual((batch.supplier_net_kg, batch.our_gross_kg, batch.our_net_kg, batch.lot_no),
		(509.0, 511.4, 509.9, "LOT1"))
	self.assertEqual((result["variance_kg"], result["flagged"], result["pending"]), (0.9, 0, 1))
	self.assertEqual((batch.received_by, batch.loading_slip), (frappe.session.user, self.slip))

def test_bad_weights_are_refused(self):
	for gross, net in (("0", "0"), ("-1", "509"), ("511,4", "509"), ("abc", "509"), ("509", "511")):
		with self.assertRaises(ValidationError):
			confirm_roll(self.slip, "26KFO00001", gross, net)
	self.assertFalse(frappe.db.exists("Batch", "26KFO00001"))

def test_a_weight_far_from_the_supplier_needs_confirmation(self):
	with self.assertRaises(UnusualWeight):
		confirm_roll(self.slip, "26KFO00001", "52.0", "51.14")
	confirm_roll(self.slip, "26KFO00001", "52.0", "51.14", confirm_unusual=1)

def test_a_roll_is_confirmed_once(self): ...             # second confirm raises; one Batch
def test_mark_missing_needs_a_reason_and_a_manager(self): ...
def test_an_added_roll_is_marked_and_can_be_confirmed(self): ...
```

- [ ] **Step 2: Run** `test_roll_inward`. Expected: FAIL.
- [ ] **Step 3: Implement.** `confirm_roll` loads the slip with `frappe.get_doc(..., for_update=True)` before reading the row status, so a concurrent second confirm sees Received. A scan matches a `batch_no` exactly (trimmed, case-insensitive), else an expected batch number contained in the code; two contained matches are refused. Set the slip to `Receiving` and `received_on` on the first confirm. `purchase_receipt` and `receipt_error` are `None` until Task 5.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit:** `feat: receive a roll by scan with its weights`.

### Task 5: Purchase Receipt

**Files:**
- Create: `PKG/roll_receipt.py`, `PKG/tests/test_roll_receipt.py`
- Modify: `PKG/roll_inward.py`, `PKG/hooks.py` (Purchase Receipt `on_cancel`), `PKG/pack_station/doctype/loading_slip/loading_slip.js` (Make Receipt button)

**Interfaces:**
- Consumes: Task 4 functions, slip fields.
- Produces: `make_receipt(loading_slip: str) -> str` (whitelisted POST; any inward role). Returns the existing receipt if there is one; refuses while a roll is `Expected` or none is `Received`.
- Produces: `try_receipt(loading_slip: str) -> tuple[str | None, str | None]` `(receipt, error)`, used by `confirm_roll` and `mark_missing` when nothing is pending.
- Produces: `on_receipt_cancel(doc, method=None)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_last_confirm_books_one_receipt_at_supplier_net(self):
	confirm_roll(self.slip, "26KFO00001", "511.4", "509.9")
	name = confirm_roll(self.slip, "26KFO00002", "560", "557.4")["purchase_receipt"]
	receipt = frappe.get_doc("Purchase Receipt", name)
	self.assertEqual((receipt.docstatus, receipt.supplier_delivery_note), (1, "4000000001"))
	self.assertEqual([(r.batch_no, r.qty, r.rate) for r in receipt.items],
		[("26KFO00001", 509.0, 402.25), ("26KFO00002", 557.4, 402.25)])
	self.assertEqual(make_receipt(self.slip), name)
	self.assertEqual(frappe.db.get_value("Batch", "26KFO00001", "roll_status"), "In Store")
	self.assertEqual(frappe.db.get_value("Loading Slip", self.slip, "status"), "Received")

def test_a_missing_roll_is_left_out(self): ...            # confirm one, mark_missing the other: one item row
def test_a_receipt_that_cannot_be_made_keeps_the_rolls(self):
	frappe.db.set_value("Loading Slip", self.slip, "rate_per_kg", 0)
	... # confirm both: result has receipt_error naming the rate, slip "Receipt Failed", both Batches exist
	... # set the rate again: make_receipt succeeds
def test_a_purchase_order_supplies_the_rate_and_links_the_rows(self): ...
def test_cancelling_the_receipt_reopens_the_slip(self):
	...  # cancel: slip status "Receiving", purchase_receipt blank, roll_status blank; make_receipt makes a new one
def test_a_pack_station_user_can_complete_a_receipt_without_buying_rights(self): ...
```

Write every `...` body as the comment states.

- [ ] **Step 2: Run** `test_roll_receipt`. Expected: FAIL.
- [ ] **Step 3: Implement.** Lock the slip, check `purchase_receipt` is empty, then insert and submit one Purchase Receipt (one row per Received roll with `use_serial_batch_fields=1`) with `flags.ignore_permissions`, after the role check. Rate: the matching Purchase Order item's rate (and set `purchase_order`, `purchase_order_item`), else `rate_per_kg`; neither is an error. `try_receipt` wraps it in `frappe.db.savepoint` and records `receipt_error` with status `Receipt Failed`.
- [ ] **Step 4: Run** `test_roll_receipt` and `test_roll_inward`. Expected: PASS.
- [ ] **Step 5: Commit:** `feat: book received rolls with a Purchase Receipt`.

### Task 6: Roll Inward screen

**Files:**
- Create: `PKG/pack_station/page/roll_inward/{__init__.py,roll_inward.json,roll_inward.js}`
- Test: `PKG/tests/test_roll_inward.py` (add one test)

**Interfaces:**
- Consumes: `scan_roll`, `confirm_roll`, `mark_missing`, `loading_slip.add_roll`, `UnusualWeight`.
- Produces: desk page `roll-inward`, title "Roll Inward", roles as `floor_plan.json`.

- [ ] **Step 1: Write the failing test:** the page `roll-inward` exists and its roles are `Pack Station Manager`, `Pack Station User`, `System Manager`.
- [ ] **Step 2: Run it.** Expected: FAIL.
- [ ] **Step 3: Implement the page**, in the layout of `floor_plan.js`:

```text
[ Scan roll barcode.................... ]      (focused; Enter submits; USB scanners type then Enter)
26KFO27370   0.033 mm x 839 mm   Jindal        3 of 11 pending
Supplier net 509.000 kg
[ Our gross kg ]  [ Our net kg ]  [ Lot no (optional) ]
Difference +0.900 kg                            (green within tolerance, red beyond)
[ Confirm roll ]        Managers: [ Mark missing ] [ Add roll ]
```

Controls at least 48 px high. On `UnusualWeight`, ask "This differs from the supplier's weight by N kg. Save anyway?" and resend with `confirm_unusual=1`. Disable **Confirm roll** while a request is running. After a confirm, show the result (and the receipt name or its error), clear the form and refocus the scan box.

- [ ] **Step 4: Migrate, run** the test. Expected: PASS.
- [ ] **Step 5: Click through** on `http://<mac>:8102/desk/roll-inward` with a slip imported from the fixture's shape: scan, confirm, an unknown code, a mistyped weight, the last roll. Expected: each behaves as above and one Purchase Receipt appears.
- [ ] **Step 6: Commit:** `feat: Roll Inward screen`.

### Task 7: Variance list, claim reminder, navigation and documents

**Files:**
- Create: `PKG/pack_station/report/roll_receipt_variance/{__init__.py,roll_receipt_variance.json,roll_receipt_variance.py,roll_receipt_variance.js}`, `PKG/tests/test_roll_variance.py`
- Modify: `PKG/roll_fields.py` (claim Notification), `PKG/roll_inward.py`, `PKG/pack_station/workspace/packing/packing.json`, `PKG/pack_station/sidebar/packing/packing.json`, `PKG/tests/test_workspace.py`, `docs/architecture.md`, `docs/operations.md`

**Interfaces:**
- Consumes: Batch fields.
- Produces: report "Roll Receipt Variance" (filters `from_date`, `to_date`, `supplier`, `open_claims_only`); columns: batch, supplier, loading slip, received on, supplier net, our net, variance, flagged, claim by, days left, claim reported on.
- Produces: `roll_inward.mark_claim_reported(batch_no: str, reported_on: str | None = None) -> None` (whitelisted POST, managers).
- Produces: Notification "Roll Claim Window Closing" on Batch: Days Before `claim_by` by 1, channel System Notification, recipient role `Pack Station Manager`, condition `doc.receipt_flagged and not doc.claim_reported_on`; created if absent by `setup_roll_fields`.

- [ ] **Step 1: Write the failing tests**

```python
def test_report_lists_rolls_with_variance_and_days_left(self): ...   # 0.9 unflagged, -4.0 flagged, days_left from claim_by
def test_open_claims_only_leaves_flagged_unreported_rolls_in_window(self): ...
def test_marking_a_claim_reported_removes_it_from_open(self): ...
def test_the_claim_notification_exists_once(self): ...
```

Write each body as the comment or name states, with Batches built as in Task 1.

- [ ] **Step 2: Run** `test_roll_variance`. Expected: FAIL.
- [ ] **Step 3: Implement** the report (use the helpers in `reports.py` for roles and date ranges), the action, the Notification, and links for Roll Inward, Loading Slip and the report in the workspace and sidebar; extend the expected lists in `test_workspace.py`.
- [ ] **Step 4: Migrate, run the whole suite:** `... run-tests --app ob_packstation`. Expected: PASS.
- [ ] **Step 5: Update documents.** `architecture.md`: the two DocTypes, the Batch fields, the inward flow. `operations.md`: per foil specification create an Item (UOM Kg, batch tracking on, no automatic batch) with the supplier's section code as **Supplier Part No**; set the Foil Warehouse, tolerance and claim days; import a slip; receive; report claims.
- [ ] **Step 6: Commit:** `feat: receipt variance list and claim reminder`.
