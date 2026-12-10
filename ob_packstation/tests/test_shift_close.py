import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, get_datetime

from ob_packstation import shift_close
from ob_packstation.shift_close import StaleShiftRun, allocate, lock_run, post_shift_run
from ob_packstation.shift_run import balance, close_shift_run, repost_shift_run
from ob_packstation.tests.test_shift_run import SHIFT_CLOSE, ShiftRunFixtures
from ob_packstation.tests.test_stock_posting_wo import WorkOrderFixtures

OPERATION = "Weigh and Pack"
AWAITING = "Awaiting Shift Close"
JOB = "ob_packstation.shift_close.post_shift_run"


class ShiftCloseFixtures(ShiftRunFixtures, WorkOrderFixtures):
	"""A line, shifts, foil in Kg in the foil warehouse, a BOM with Weigh and Pack on the line for the
	serial item, two operators with Employees, and the shift warehouses in Pack Station Settings.
	Everything is rolled back; the posting job's commits are replaced by nothing (see post)."""

	def setUp(self):
		super().setUp()
		self.set_single("Manufacturing Settings", disable_capacity_planning=0)
		if not frappe.db.exists("Operation", OPERATION):
			frappe.get_doc({"doctype": "Operation", "name": OPERATION}).insert()
		self.foil = self.make_item("PSP-FOIL", rate=200, stock_uom="Kg")
		self.receive_stock(self.foil, self.stores, 5000, rate=200)
		self.scrap = self.make_item("PSP-SCRAP", stock_uom="Kg")
		self.shift_bom = self.make_shift_bom(self.item, foil_qty=1.15)
		self.employees = [self.make_employee(f"PSP Op {n}") for n in (1, 2)]
		self.operators = [self.make_operator(f"SC-OP-{n}") for n in (1, 2)]
		for operator, employee in zip(self.operators, self.employees, strict=True):
			frappe.db.set_value("Pack Operator", operator, "employee", employee)
		self.enable(
			default_mode=SHIFT_CLOSE,
			foil_warehouse=self.stores,
			wip_warehouse=self.wip,
			fg_warehouse=self.fg,
			scrap_item=self.scrap,
		)

	# -- fixtures ---------------------------------------------------------------

	def make_employee(self, name):
		return (
			frappe.get_doc(
				{
					"doctype": "Employee",
					"first_name": name,
					"gender": "Male",
					"date_of_birth": "1990-01-01",
					"date_of_joining": "2020-01-01",
					"company": self.company,
					"status": "Active",
				}
			)
			.insert()
			.name
		)

	def make_shift_bom(self, item, foil_qty, operation=OPERATION, workstation=None, raw=None):
		bom = frappe.get_doc(
			{
				"doctype": "BOM",
				"item": item,
				"company": self.company,
				"currency": frappe.db.get_value("Company", self.company, "default_currency"),
				"quantity": 1,
				"is_active": 1,
				"is_default": 1,
				"items": raw or [{"item_code": self.foil, "qty": foil_qty, "rate": 200}],
			}
		)
		if operation:
			bom.with_operations = 1
			bom.append(
				"operations",
				{"operation": operation, "workstation": workstation or self.line, "time_in_mins": 1},
			)
		bom.insert()
		bom.submit()
		return bom.name

	def carton_at(self, closed_at, operator=None, item=None, kg_per_pack=0.5, packs=2):
		grams = int(kg_per_pack * 1000)
		code, _calls = self.receive_at(
			closed_at,
			item=item or self.item,
			operator_id=operator or self.operators[0],
			pack_count=packs,
			qty=packs * 24,
			total_weight_grams=grams * packs,
			target_weight_grams=grams,
			packs=[{"sequence": n + 1, "weight_grams": grams} for n in range(packs)],
		)
		return code

	def run_name(self, code):
		return self.carton(code).shift_run

	def close(self, run, input_kg, allocation=None):
		"""Close as the supervisor would; the queued job is captured, not run."""
		callbacks = []
		with patch("ob_packstation.stock_posting.after_commit", side_effect=callbacks.append):
			reply = close_shift_run(run, input_kg, allocation)
		self.assertEqual(len(callbacks), 1)
		with patch("frappe.enqueue") as enqueue:
			callbacks[0]()
		self.assertEqual(enqueue.call_args.args[0], JOB)
		self.assertEqual(enqueue.call_args.kwargs["name"], run)
		return reply

	def post(self, run):
		"""Run the posting job inside the test transaction: commits do nothing and a full rollback
		goes back to the step's savepoint instead."""
		with (
			patch("ob_packstation.shift_close.commit"),
			patch(
				"ob_packstation.shift_close.rollback_transaction",
				side_effect=lambda: frappe.db.rollback(save_point=shift_close.STEP),
			),
		):
			return post_shift_run(run)

	def close_and_post(self, run, input_kg, allocation=None):
		self.close(run, input_kg, allocation)
		return self.post(run)

	def run_doc(self, run):
		return frappe.get_doc("Shift Run", run)

	def row_of(self, run, item=None):
		rows = [row for row in self.run_doc(run).items if row.item == (item or self.item)]
		self.assertEqual(len(rows), 1)
		return rows[0]

	def bin_qty(self, item, warehouse):
		return flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty"))

	def documents(self, item=None):
		"""Every Work Order, Job Card and Stock Entry made for the item (not cancelled)."""
		item = item or self.item
		orders = frappe.get_all(
			"Work Order", filters={"production_item": item, "docstatus": ["<", 2]}, pluck="name"
		)
		return {
			"work_orders": orders,
			"job_cards": frappe.get_all(
				"Job Card",
				filters={"work_order": ["in", orders or [""]], "docstatus": ["<", 2]},
				pluck="name",
			),
			"transfers": frappe.get_all(
				"Stock Entry",
				filters={
					"work_order": ["in", orders or [""]],
					"purpose": "Material Transfer for Manufacture",
					"docstatus": ["<", 2],
				},
				pluck="name",
			),
			"manufactures": frappe.get_all(
				"Stock Entry",
				filters={
					"work_order": ["in", orders or [""]],
					"purpose": "Manufacture",
					"docstatus": ["<", 2],
				},
				pluck="name",
			),
		}

	def assert_nothing_created(self, run, item=None):
		self.assertEqual(
			self.documents(item), {"work_orders": [], "job_cards": [], "transfers": [], "manufactures": []}
		)
		self.assertEqual(frappe.db.get_value("Shift Run", run, "status"), "Open")

	def two_operator_run(self):
		"""Four 1 kg cartons: operator 1 at 08:00 and 08:30, operator 2 at 08:10 and 09:00 (overlapping)."""
		first, second = self.operators
		codes = [
			self.carton_at("2026-12-09 08:00:00", first),
			self.carton_at("2026-12-09 08:10:00", second),
			self.carton_at("2026-12-09 08:30:00", first),
			self.carton_at("2026-12-09 09:00:00", second),
		]
		return self.run_name(codes[0]), codes


class TestAllocation(IntegrationTestCase):
	def test_default_split_is_proportional_and_sums_exactly(self):
		self.assertEqual(allocate(4.6, {"A": 3.0, "B": 1.0}), {"A": 3.45, "B": 1.15})

	def test_the_rounding_remainder_goes_to_the_largest_item(self):
		shares = allocate(3.002, {"A": 1.0, "B": 1.0, "C": 1.001})
		self.assertEqual(shares, {"A": 1.0, "B": 1.0, "C": 1.002})
		self.assertAlmostEqual(sum(shares.values()), 3.002, places=9)

	def test_the_default_split_never_gives_an_item_less_than_its_output(self):
		cases = [
			(3.002, {"A": 1.0, "B": 1.0, "C": 1.0}),
			(4.002, {"A": 1.0, "B": 1.0, "C": 1.0, "D": 1.0}),
			(4.0, {"A": 1.0, "B": 1.0, "C": 1.0, "D": 1.0}),
			(10.001, {"A": 3.333, "B": 3.333, "C": 3.334}),
			(1150, {"A": 600.5, "B": 399.5}),
			(7.777, {"A": 0.001, "B": 7.0, "C": 0.003}),
		]
		for input_kg, kg in cases:
			shares = allocate(input_kg, kg)
			self.assertAlmostEqual(sum(shares.values()), input_kg, places=9, msg=(input_kg, kg, shares))
			for item, out in kg.items():
				self.assertGreaterEqual(shares[item], out, (input_kg, kg, shares))

	def test_an_allocation_below_an_items_output_is_refused(self):
		kg = {"A": 10.0, "B": 10.0}
		with self.assertRaisesRegex(frappe.ValidationError, "Item A gets 8 kg of input but packed 10 kg"):
			allocate(22, kg, {"A": 8, "B": 14})
		with self.assertRaisesRegex(frappe.ValidationError, "less than the output"):
			allocate(19, kg)

	def test_a_given_split_must_add_up_to_the_input(self):
		kg = {"A": 3.0, "B": 1.0}
		self.assertEqual(allocate(5, kg, json.dumps({"A": 3.5, "B": 1.5})), {"A": 3.5, "B": 1.5})
		self.assertEqual(allocate(5, kg, {"A": "4", "B": 1}), {"A": 4.0, "B": 1.0})
		with self.assertRaisesRegex(frappe.ValidationError, "adds up to 4.9 kg, not the input 5 kg"):
			allocate(5, kg, {"A": 3.5, "B": 1.4})
		with self.assertRaisesRegex(frappe.ValidationError, "C is not in this shift run"):
			allocate(5, kg, {"A": 3.5, "B": 1.0, "C": 0.5})
		with self.assertRaisesRegex(frappe.ValidationError, "no input kg for B"):
			allocate(5, kg, {"A": 5})
		with self.assertRaisesRegex(frappe.ValidationError, "B must be more than 0"):
			allocate(5, kg, {"A": 5, "B": 0})
		with self.assertRaisesRegex(frappe.ValidationError, "Item B gets 0.5 kg of input but packed 1 kg"):
			allocate(5, kg, {"A": 4.5, "B": 0.5})
		with self.assertRaisesRegex(frappe.ValidationError, "not a valid allocation"):
			allocate(5, kg, "[1, 2]")

	def test_the_spec_example(self):
		self.assertEqual(allocate(1150, {"A": 1000}), {"A": 1150})
		values = balance(1150, {"A": 1000})
		self.assertEqual((values["io_ratio"], values["scrap_kg"]), (1.15, 150))


class TestShiftClose(ShiftCloseFixtures, IntegrationTestCase):
	# -- the happy path ------------------------------------------------------------------

	def test_close_posts_work_order_job_card_transfer_and_one_manufacture_with_scrap(self):
		run, codes = self.two_operator_run()
		stores_before = self.bin_qty(self.foil, self.stores)
		reply = self.close(run, 4.6)
		self.assertEqual(reply["status"], "Closed")
		self.assertEqual(reply["allocation"], {self.item: 4.6})
		self.assertEqual(self.run_doc(run).status, "Closed")
		self.assertEqual(self.post(run), "Posted")

		doc = self.run_doc(run)
		self.assertEqual((doc.status, doc.error), ("Posted", None))
		self.assertEqual((doc.input_kg, doc.output_kg, doc.scrap_kg, doc.io_ratio), (4.6, 4.0, 0.6, 1.15))
		row = self.row_of(run)
		self.assertEqual(row.input_kg_allocated, 4.6)
		made = self.documents()
		self.assertEqual(made["work_orders"], [row.work_order])
		self.assertEqual(made["job_cards"], [row.job_card])
		self.assertEqual(made["transfers"], [row.material_transfer])
		self.assertEqual(made["manufactures"], [row.stock_entry])

		order = frappe.get_doc("Work Order", row.work_order)
		self.assertEqual((order.docstatus, order.status), (1, "Completed"))
		# Carton basis: one stock unit per carton, as the per-carton engine posts it.
		self.assertEqual((order.qty, order.produced_qty), (4, 4))
		self.assertEqual(order.bom_no, self.shift_bom)
		self.assertEqual(get_datetime(order.planned_start_date), get_datetime("2026-12-09 08:00:00"))
		self.assertEqual(
			(order.source_warehouse, order.wip_warehouse, order.fg_warehouse),
			(self.stores, self.wip, self.fg),
		)

		card = frappe.get_doc("Job Card", row.job_card)
		self.assertEqual((card.docstatus, card.status, card.workstation), (1, "Completed", self.line))
		logs = sorted(
			(log.employee, str(log.from_time), str(log.to_time), log.completed_qty) for log in card.time_logs
		)
		self.assertEqual(
			logs,
			sorted(
				[
					(self.employees[0], "2026-12-09 08:00:00", "2026-12-09 08:30:00", 2),
					(self.employees[1], "2026-12-09 08:10:00", "2026-12-09 09:00:00", 2),
				]
			),
		)

		transfer = frappe.get_doc("Stock Entry", row.material_transfer)
		self.assertEqual(transfer.docstatus, 1)
		self.assertEqual(
			[(r.item_code, r.transfer_qty, r.s_warehouse, r.t_warehouse) for r in transfer.items],
			[(self.foil, 4.6, self.stores, self.wip)],
		)

		entry = frappe.get_doc("Stock Entry", row.stock_entry)
		self.assertEqual((entry.purpose, entry.docstatus, entry.work_order), ("Manufacture", 1, order.name))
		self.assertIn(run, entry.remarks)
		raw = [r for r in entry.items if r.s_warehouse]
		self.assertEqual(
			[(r.item_code, r.transfer_qty, r.s_warehouse) for r in raw], [(self.foil, 4.6, self.wip)]
		)
		finished = [r for r in entry.items if r.is_finished_item]
		self.assertEqual(len(finished), 1)
		self.assertEqual(
			(finished[0].item_code, finished[0].transfer_qty, finished[0].t_warehouse),
			(self.item, 4, self.fg),
		)
		self.assertGreater(finished[0].basic_rate, 0)
		scrap = [r for r in entry.items if r.get("secondary_item_type") == "Scrap"]
		self.assertEqual(len(scrap), 1)
		self.assertEqual(
			(scrap[0].item_code, scrap[0].transfer_qty, scrap[0].basic_rate), (self.scrap, 0.6, 0)
		)
		self.assertEqual(scrap[0].t_warehouse, self.fg)  # no scrap warehouse set: the FG warehouse
		self.assertTrue(scrap[0].allow_zero_valuation_rate)

		# Foil: 4.6 kg left the foil warehouse; none is left in WIP.
		self.assertAlmostEqual(stores_before - self.bin_qty(self.foil, self.stores), 4.6)
		self.assertEqual(self.bin_qty(self.foil, self.wip), 0)
		self.assertEqual(self.bin_qty(self.item, self.fg), 4)
		self.assertAlmostEqual(self.bin_qty(self.scrap, self.fg), 0.6)
		for code in codes:
			carton = self.carton(code)
			self.assertEqual(
				(carton.stock_status, carton.stock_entry, carton.stock_mode_used, carton.work_order),
				("Posted", entry.name, SHIFT_CLOSE, order.name),
			)
			self.assertEqual((carton.warehouse, carton.company), (self.fg, self.company))
			self.assertTrue(carton.stock_posted_at)
			serial = frappe.get_doc("Serial No", code)
			self.assertEqual((serial.item_code, serial.warehouse), (self.item, self.fg))

	def test_the_spec_example_1150_in_1000_out(self):
		run = self.run_name(self.carton_at("2026-12-09 08:00:00", kg_per_pack=250))
		self.carton_at("2026-12-09 08:30:00", self.operators[1], kg_per_pack=250)
		self.assertEqual(self.close_and_post(run, 1150), "Posted")
		doc = self.run_doc(run)
		self.assertEqual(
			(doc.output_kg, doc.scrap_kg, doc.io_ratio, doc.standard_ratio), (1000, 150, 1.15, 1.15)
		)
		self.assertEqual((doc.variance_kg, doc.variance_pct), (0, 0))
		entry = frappe.get_doc("Stock Entry", self.row_of(run).stock_entry)
		scrap = [r for r in entry.items if r.get("secondary_item_type") == "Scrap"]
		self.assertEqual([r.transfer_qty for r in scrap], [150])

	def test_the_scrap_warehouse_from_the_settings_is_used(self):
		settings = frappe.get_doc("Pack Station Settings")
		settings.scrap_warehouse = self.stores
		settings.save()
		run, _codes = self.two_operator_run()
		self.assertEqual(self.close_and_post(run, 5), "Posted")
		entry = frappe.get_doc("Stock Entry", self.row_of(run).stock_entry)
		scrap = [r for r in entry.items if r.get("secondary_item_type") == "Scrap"]
		self.assertEqual([(r.transfer_qty, r.t_warehouse) for r in scrap], [(1, self.stores)])

	def test_no_scrap_row_when_the_input_equals_the_output(self):
		run, _codes = self.two_operator_run()
		self.assertEqual(self.close_and_post(run, 4), "Posted")
		entry = frappe.get_doc("Stock Entry", self.row_of(run).stock_entry)
		self.assertEqual([r for r in entry.items if r.get("secondary_item_type") == "Scrap"], [])

	def test_two_items_with_a_given_allocation(self):
		other = self.make_item("PSP-SERIAL-2", serial=1, rate=10)
		self.add_row(other)
		self.make_shift_bom(other, foil_qty=1.15)
		first, second = self.operators
		run = self.run_name(self.carton_at("2026-12-09 07:00:00", first))
		self.carton_at("2026-12-09 07:30:00", second)
		self.carton_at("2026-12-09 10:00:00", first, item=other)
		reply = self.close(run, 3.5, json.dumps({self.item: 2.2, other: 1.3}))
		self.assertEqual(reply["allocation"], {self.item: 2.2, other: 1.3})
		self.assertEqual(self.post(run), "Posted")
		for item, kg, qty in ((self.item, 2.2, 2), (other, 1.3, 1)):
			row = self.row_of(run, item)
			self.assertEqual(row.input_kg_allocated, kg)
			self.assertEqual(frappe.db.get_value("Work Order", row.work_order, "produced_qty"), qty)
			transfer = frappe.get_doc("Stock Entry", row.material_transfer)
			self.assertEqual([r.transfer_qty for r in transfer.items], [kg])
			card = frappe.get_doc("Job Card", row.job_card)
			self.assertEqual(sum(log.completed_qty for log in card.time_logs), qty)
		# Operator 2 packed only the first item: no time log on the second item's Job Card.
		card = frappe.get_doc("Job Card", self.row_of(run, other).job_card)
		self.assertEqual([log.employee for log in card.time_logs], [self.employees[0]])
		self.assertEqual(self.bin_qty(self.foil, self.wip), 0)

	def test_two_items_by_default_split_the_input_by_output_weight(self):
		other = self.make_item("PSP-SERIAL-2", serial=1, rate=10)
		self.add_row(other)
		self.make_shift_bom(other, foil_qty=1.15)
		run = self.run_name(self.carton_at("2026-12-09 07:00:00"))
		self.carton_at("2026-12-09 07:10:00")
		self.carton_at("2026-12-09 07:20:00")
		self.carton_at("2026-12-09 10:00:00", item=other)
		reply = self.close(run, 4.601)
		# 3 kg and 1 kg of output: 3.451 (3.45075 rounded) and 1.150 (1.15025): the remainder 0 kg.
		self.assertEqual(reply["allocation"], {self.item: 3.451, other: 1.15})
		self.assertEqual(self.post(run), "Posted")
		self.assertEqual(
			self.row_of(run).input_kg_allocated + self.row_of(run, other).input_kg_allocated, 4.601
		)

	def test_quantities_follow_the_stock_basis_of_the_item(self):
		"""A Pack basis item: the Work Order and the Job Card count packs in stock UOM (24 Nos a
		pack), the quantity the per-carton engine would post for the same cartons; no serial numbers."""
		item = self.make_item("PSP-PACK-SC", rate=2, conversions=[("Pack", 24)])
		self.add_row(item, stock_basis="Pack")
		self.make_shift_bom(item, foil_qty=0.02)
		run = self.run_name(self.carton_at("2026-12-09 07:00:00", item=item))
		self.carton_at("2026-12-09 07:30:00", self.operators[1], item=item)
		self.assertEqual(self.close_and_post(run, 2.3), "Posted")
		row = self.row_of(run, item)
		self.assertEqual(frappe.db.get_value("Work Order", row.work_order, "qty"), 96)
		card = frappe.get_doc("Job Card", row.job_card)
		self.assertEqual(sorted(log.completed_qty for log in card.time_logs), [48, 48])
		finished = [r for r in frappe.get_doc("Stock Entry", row.stock_entry).items if r.is_finished_item]
		self.assertEqual((finished[0].transfer_qty, finished[0].serial_no), (96, None))

	def test_the_job_is_run_as_the_posting_user(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		self.post(run)
		row = self.row_of(run)
		for doctype, name in (
			("Work Order", row.work_order),
			("Job Card", row.job_card),
			("Stock Entry", row.material_transfer),
			("Stock Entry", row.stock_entry),
		):
			self.assertEqual(frappe.db.get_value(doctype, name, "owner"), "Administrator")
		self.assertEqual(frappe.session.user, "Administrator")

	def test_a_supervisor_closes(self):
		run, _codes = self.two_operator_run()
		manager = self.as_manager()
		frappe.set_user(manager)
		self.assertEqual(self.close(run, 4.6)["status"], "Closed")

	# -- refusals: nothing is created ------------------------------------------------------

	def assert_refused(self, run, message, input_kg=4.6, allocation=None):
		with patch("ob_packstation.stock_posting.after_commit") as queued:
			with self.assertRaisesRegex(frappe.ValidationError, message):
				close_shift_run(run, input_kg, allocation)
		queued.assert_not_called()
		self.assert_nothing_created(run)
		self.assertFalse(frappe.db.get_value("Shift Run", run, "input_kg"))

	def test_zero_or_negative_input_is_refused(self):
		run, _codes = self.two_operator_run()
		self.assert_refused(run, "Enter the input kg", input_kg=0)
		self.assert_refused(run, "Enter the input kg", input_kg=-3)

	def test_input_below_the_output_is_refused(self):
		run, _codes = self.two_operator_run()
		self.assert_refused(
			run, "Input 3.9 kg is less than the output 4 kg: scrap cannot be negative", input_kg=3.9
		)

	def test_an_operator_without_an_employee_is_refused_by_name(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_value("Pack Operator", self.operators[1], "employee", None)
		self.assert_refused(run, f"Operator {self.operators[1]} has no Employee")

	def test_a_carton_without_an_operator_is_refused(self):
		run = self.run_name(self.carton_at("2026-12-09 07:00:00"))
		code = self.carton_at("2026-12-09 07:10:00")
		frappe.db.set_value("Carton", code, "operator", None)
		self.assert_refused(run, f"1 carton of item {self.item} has no operator")

	def test_an_item_without_a_bom_carrying_the_operation_is_refused(self):
		run, _codes = self.two_operator_run()
		bom = self.make_shift_bom(self.item, foil_qty=1.15, operation=None)
		self.assert_refused(
			run, f"BOM {bom} of item {self.item} needs the operation {OPERATION} on workstation {self.line}"
		)

	def test_a_bom_operation_on_another_workstation_is_refused(self):
		run, _codes = self.two_operator_run()
		self.make_shift_bom(self.item, foil_qty=1.15, workstation=self.make_line("PSP Line 2"))
		self.assert_refused(run, f"needs the operation {OPERATION} on workstation {self.line}")

	def test_an_item_without_a_bom_is_refused(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_value("BOM", {"item": self.item}, "is_default", 0)
		frappe.db.set_value("Item", self.item, "default_bom", None)
		self.assert_refused(run, f"Item {self.item} has no default BOM")

	def test_a_station_without_a_line_is_refused(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_value("Pack Station", self.station, "workstation", None)
		self.assert_refused(run, "Station PSP1 has no line")

	def test_a_run_without_a_line_is_refused(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_value("Shift Run", run, "line", None)
		self.assert_refused(run, f"Shift Run {run} has no line")

	def test_an_item_that_is_not_a_stock_item_is_refused(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_value("Item", self.item, "is_stock_item", 0)
		self.assert_refused(run, f"Item {self.item} is not a stock item")

	def test_a_carton_item_without_serial_numbers_is_refused(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_value("Item", self.item, "has_serial_no", 0)
		self.assert_refused(run, f"Item {self.item} has no serial numbers")

	def test_not_enough_foil_is_refused(self):
		run, _codes = self.two_operator_run()
		self.assert_refused(run, f"needs 5100 kg of {self.foil} from {self.stores}", input_kg=5100)

	def test_every_problem_is_named_at_once(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_value("Pack Operator", self.operators[0], "employee", None)
		frappe.db.set_value("Pack Operator", self.operators[1], "employee", None)
		with self.assertRaises(frappe.ValidationError) as raised:
			close_shift_run(run, 4.6)
		for operator in self.operators:
			self.assertIn(f"Operator {operator} has no Employee", str(raised.exception))
		self.assert_nothing_created(run)

	def test_a_wrong_allocation_is_refused(self):
		run, _codes = self.two_operator_run()
		self.assert_refused(
			run, "adds up to 4 kg, not the input 4.6 kg", allocation=json.dumps({self.item: 4})
		)

	def test_posting_off_refuses_the_close(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_single_value("Pack Station Settings", "enable_stock_posting", 0)
		self.assert_refused(run, "Stock posting is turned off")

	def test_only_managers_close(self):
		run, _codes = self.two_operator_run()
		frappe.set_user(self.user)
		with self.assertRaises(frappe.PermissionError):
			close_shift_run(run, 4.6)
		with self.assertRaises(frappe.PermissionError):
			repost_shift_run(run)
		frappe.set_user("Administrator")
		self.assert_nothing_created(run)

	# -- the status machine, double presses, retries -------------------------------------------

	def test_close_pressed_twice_is_refused_and_posts_once(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		with self.assertRaisesRegex(
			frappe.ValidationError, f"Shift Run {run} is Closed: only an Open run can be closed"
		):
			close_shift_run(run, 4.6)
		self.assertEqual(self.post(run), "Posted")
		with self.assertRaisesRegex(frappe.ValidationError, "is Posted"):
			close_shift_run(run, 4.6)
		# The job running again (a duplicate queue entry) changes nothing.
		self.assertEqual(self.post(run), "Posted")
		made = self.documents()
		self.assertEqual([len(names) for names in made.values()], [1, 1, 1, 1])

	def test_an_open_run_is_not_posted_by_the_job(self):
		run, _codes = self.two_operator_run()
		self.assertEqual(self.post(run), "Open")
		self.assert_nothing_created(run)

	def test_a_failure_after_the_transfer_fails_the_run_and_repost_resumes(self):
		run, codes = self.two_operator_run()
		self.close(run, 4.6)
		with patch(
			"ob_packstation.shift_close.make_manufacture", side_effect=frappe.ValidationError("Press jammed")
		):
			self.assertEqual(self.post(run), "Failed")
		doc = self.run_doc(run)
		self.assertEqual(doc.status, "Failed")
		self.assertIn("Press jammed", doc.error)
		self.assertIn(self.item, doc.error)
		row = self.row_of(run)
		self.assertTrue(row.work_order and row.job_card and row.material_transfer)
		self.assertFalse(row.stock_entry)
		for code in codes:
			self.assertEqual(
				(self.carton(code).stock_status, self.carton(code).stock_entry), (AWAITING, None)
			)
		self.assertEqual(self.bin_qty(self.foil, self.wip), 4.6)

		callbacks = []
		with patch("ob_packstation.stock_posting.after_commit", side_effect=callbacks.append):
			self.assertEqual(repost_shift_run(run), "Closed")
		self.assertEqual(len(callbacks), 1)
		self.assertIsNone(frappe.db.get_value("Shift Run", run, "error"))
		self.assertEqual(self.post(run), "Posted")
		made = self.documents()
		self.assertEqual(made["work_orders"], [row.work_order])
		self.assertEqual(made["job_cards"], [row.job_card])
		self.assertEqual(made["transfers"], [row.material_transfer])
		self.assertEqual(len(made["manufactures"]), 1)
		self.assertEqual(self.bin_qty(self.foil, self.wip), 0)
		self.assertEqual(self.carton(codes[0]).stock_status, "Posted")

	def test_a_failure_at_the_job_card_keeps_the_work_order(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		with patch("ob_packstation.shift_close.submit_job_card", side_effect=frappe.ValidationError("No")):
			self.assertEqual(self.post(run), "Failed")
		row = self.row_of(run)
		self.assertTrue(row.work_order)
		self.assertFalse(row.job_card or row.material_transfer or row.stock_entry)
		repost_shift_run(run)
		self.assertEqual(self.post(run), "Posted")
		self.assertEqual(self.documents()["work_orders"], [row.work_order])

	def test_repost_queues_a_stuck_posting_run_again_as_it_is(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		frappe.db.set_value("Shift Run", run, "status", "Posting")  # its worker stopped
		with patch("ob_packstation.stock_posting.after_commit") as queued:
			self.assertEqual(repost_shift_run(run), "Posting")
		queued.assert_called_once()
		self.assertEqual(self.post(run), "Posted")

	def two_items(self):
		other = self.make_item("PSP-SERIAL-2", serial=1, rate=10)
		self.add_row(other)
		self.make_shift_bom(other, foil_qty=1.15)
		return other

	def logs_of(self, run, item=None):
		card = frappe.get_doc("Job Card", self.row_of(run, item).job_card)
		return sorted(
			(log.employee, str(log.from_time), str(log.to_time), log.completed_qty) for log in card.time_logs
		)

	def test_one_operator_switching_items_gets_time_logs_that_do_not_overlap(self):
		other = self.two_items()
		first = self.operators[0]
		run = self.run_name(self.carton_at("2026-12-09 07:00:00", first))
		self.carton_at("2026-12-09 07:30:00", first)
		self.carton_at("2026-12-09 08:00:00", first, item=other)
		self.carton_at("2026-12-09 08:30:00", first, item=other)
		self.carton_at("2026-12-09 09:00:00", first)
		self.carton_at("2026-12-09 09:30:00", first)
		self.assertEqual(frappe.db.get_value("Workstation", self.line, "production_capacity"), 1)
		self.assertEqual(self.close_and_post(run, 6.9), "Posted", self.run_doc(run).error)
		employee = self.employees[0]
		# Each stretch of one item runs to the operator's first carton of the next item.
		self.assertEqual(
			self.logs_of(run),
			[
				(employee, "2026-12-09 07:00:00", "2026-12-09 08:00:00", 2),
				(employee, "2026-12-09 09:00:00", "2026-12-09 09:30:00", 2),
			],
		)
		self.assertEqual(
			self.logs_of(run, other), [(employee, "2026-12-09 08:00:00", "2026-12-09 09:00:00", 2)]
		)

	def test_a_single_last_carton_gets_a_one_minute_log(self):
		run = self.run_name(self.carton_at("2026-12-09 07:00:00"))
		self.carton_at("2026-12-09 07:30:00", self.operators[1])
		self.assertEqual(self.close_and_post(run, 2.3), "Posted")
		self.assertIn((self.employees[1], "2026-12-09 07:30:00", "2026-12-09 07:31:00", 1), self.logs_of(run))

	def test_two_items_at_once_over_the_line_capacity_are_refused_up_front(self):
		other = self.two_items()
		first, second = self.operators
		run = self.run_name(self.carton_at("2026-12-09 07:00:00", first))
		self.carton_at("2026-12-09 08:00:00", first)
		self.carton_at("2026-12-09 07:30:00", second, item=other)
		self.carton_at("2026-12-09 08:30:00", second, item=other)
		self.assert_refused(
			run,
			f"Set Production Capacity of workstation {self.line} to at least 2",
			input_kg=4.6,
		)
		self.assert_nothing_created(run, other)

	def test_two_items_at_once_post_when_the_line_capacity_allows(self):
		other = self.two_items()
		first, second = self.operators
		run = self.run_name(self.carton_at("2026-12-09 07:00:00", first))
		self.carton_at("2026-12-09 08:00:00", first)
		late_item = self.carton_at("2026-12-09 07:30:00", second, item=other)
		self.carton_at("2026-12-09 08:30:00", second, item=other)
		frappe.db.set_value("Workstation", self.line, "production_capacity", 3)
		frappe.clear_document_cache("Workstation", self.line)
		self.assertEqual(self.close_and_post(run, 4.6), "Posted", self.run_doc(run).error)
		self.assertEqual(self.carton(late_item).stock_status, "Posted")

	def test_an_empty_allocation_means_the_default_split(self):
		self.assertEqual(allocate(4.6, {"A": 3.0, "B": 1.0}, "{}"), {"A": 3.45, "B": 1.15})
		self.assertEqual(allocate(4.6, {"A": 3.0, "B": 1.0}, ""), {"A": 3.45, "B": 1.15})

	def test_repost_is_only_for_failed_or_stuck_closed_runs(self):
		run, _codes = self.two_operator_run()
		with self.assertRaisesRegex(frappe.ValidationError, "is Open"):
			repost_shift_run(run)
		self.close_and_post(run, 4.6)
		with self.assertRaisesRegex(frappe.ValidationError, "is Posted"):
			repost_shift_run(run)

	def test_a_deadlock_is_retried_and_resumes(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		real = shift_close.make_manufacture
		calls = []

		def flaky(*args, **kwargs):
			calls.append(1)
			if len(calls) == 1:
				raise frappe.QueryDeadlockError("1213")
			return real(*args, **kwargs)

		with patch("ob_packstation.shift_close.make_manufacture", side_effect=flaky):
			self.assertEqual(self.post(run), "Posted")
		self.assertEqual(len(calls), 2)
		self.assertEqual([len(names) for names in self.documents().values()], [1, 1, 1, 1])

	def test_a_lasting_lock_conflict_fails_the_run_for_a_repost(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		with patch(
			"ob_packstation.shift_close.make_manufacture", side_effect=frappe.QueryTimeoutError("1205")
		):
			self.assertEqual(self.post(run), "Failed")
		self.assertIn("busy", self.run_doc(run).error)
		self.assertTrue(self.row_of(run).material_transfer)

	def test_a_run_changed_since_the_snapshot_is_stale(self):
		run, _codes = self.two_operator_run()
		before = frappe.db.get_value("Shift Run", run, shift_close.RUN_STATE, as_dict=True)
		frappe.db.set_value("Shift Run", run, "status", "Closed")
		with patch("ob_packstation.shift_close.run_snapshot", return_value=before):
			with self.assertRaises(StaleShiftRun) as raised:
				lock_run(run)
		self.assertTrue(shift_close.is_retryable(raised.exception))

	def test_posting_turned_off_before_the_job_fails_the_run(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		frappe.db.set_single_value("Pack Station Settings", "enable_stock_posting", 0)
		self.assertEqual(self.post(run), "Failed")
		self.assertIn("Stock posting is turned off", self.run_doc(run).error)
		self.assert_nothing_created_for_posting(run)

	def assert_nothing_created_for_posting(self, run):
		self.assertEqual([len(names) for names in self.documents().values()], [0, 0, 0, 0])

	# -- the run and its cartons are fixed once closed ------------------------------------------

	def test_a_carton_of_a_closed_run_cannot_be_voided(self):
		run, codes = self.two_operator_run()
		self.close(run, 4.6)
		carton = self.carton(codes[0])
		carton.status = "Voided"
		with self.assertRaisesRegex(frappe.ValidationError, f"Shift Run {run}, which is Closed"):
			carton.save()

	def test_a_closed_run_cannot_be_saved(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		doc = self.run_doc(run)
		doc.input_kg = 9
		with self.assertRaisesRegex(frappe.ValidationError, "is Closed: it can no longer be changed"):
			doc.save()
		doc.reload()
		doc.items[0].input_kg_allocated = 9
		with self.assertRaisesRegex(frappe.ValidationError, "is Closed: it can no longer be changed"):
			doc.save()
		doc.reload()
		with self.assertRaisesRegex(frappe.ValidationError, "is Closed: it can no longer be changed"):
			doc.save()  # even unchanged: a stale form would write its old item rows back

	def test_a_stale_save_while_posting_is_refused_and_the_engine_goes_on(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		with patch("ob_packstation.shift_close.make_transfer", side_effect=frappe.ValidationError("Later")):
			self.post(run)
		repost_shift_run(run)
		stale = self.run_doc(run)  # the form opened now: rows without the transfer
		# The job moves on without changing the run's modified (as when it records a document).
		frappe.db.set_value("Shift Run", run, "status", "Posting", update_modified=False)
		with self.assertRaisesRegex(frappe.ValidationError, "is Posting: it can no longer be changed"):
			stale.save()
		self.assertTrue(self.row_of(run).work_order)
		self.assertEqual(self.post(run), "Posted")
		self.assertEqual([len(names) for names in self.documents().values()], [1, 1, 1, 1])

	def test_the_line_shift_and_date_of_a_run_are_fixed(self):
		run, _codes = self.two_operator_run()
		doc = self.run_doc(run)
		doc.shift_date = "2026-12-01"
		with self.assertRaises(frappe.ValidationError):
			doc.save()
		doc.reload()
		doc.line = self.make_line("PSP Line 9")
		with self.assertRaises(frappe.ValidationError):
			doc.save()
		doc.reload()
		doc.input_kg = 5  # an Open run still takes the supervisor's input
		doc.save()

	def test_an_item_with_no_weighed_output_is_refused(self):
		run = self.run_name(self.carton_at("2026-12-09 07:00:00"))
		self.carton_at("2026-12-09 07:10:00", item=None, kg_per_pack=0)
		frappe.db.sql("update `tabCarton` set total_weight_grams = 0 where shift_run = %s", run)
		self.assert_refused(run, f"Item {self.item} has no weighed output")

	def test_an_allocation_below_an_items_output_creates_nothing(self):
		other = self.two_items()
		run = self.run_name(self.carton_at("2026-12-09 07:00:00", kg_per_pack=5))
		self.carton_at("2026-12-09 10:00:00", item=other, kg_per_pack=5)
		self.assert_refused(
			run,
			f"Item {self.item} gets 8 kg of input but packed 10 kg",
			input_kg=22,
			allocation=json.dumps({self.item: 8, other: 14}),
		)
		self.assert_nothing_created(run, other)

	def test_a_bom_with_its_own_scrap_items_is_refused(self):
		run, _codes = self.two_operator_run()
		frappe.get_doc(
			{
				"doctype": "BOM Secondary Item",
				"parent": self.shift_bom,
				"parenttype": "BOM",
				"parentfield": "secondary_items",
				"secondary_item_type": "Scrap",
				"item_code": self.scrap,
				"qty": 0.1,
				"stock_qty": 0.1,
				"uom": "Kg",
				"stock_uom": "Kg",
				"conversion_factor": 1,
			}
		).db_insert()
		self.assert_refused(run, f"BOM {self.shift_bom} of item {self.item} has its own secondary items")

	def test_each_recorded_document_is_committed_before_the_next_step(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		seen = []

		def commit():
			row = frappe.db.get_value(
				"Shift Run Item", {"parent": run}, list(shift_close.STEPS), as_dict=True
			)
			seen.append(
				(
					frappe.db.get_value("Shift Run", run, "status"),
					tuple(field for field in shift_close.STEPS if row[field]),
				)
			)

		with (
			patch("ob_packstation.shift_close.commit", side_effect=commit),
			patch("ob_packstation.shift_close.rollback_transaction"),
		):
			self.assertEqual(post_shift_run(run), "Posted")
		steps = shift_close.STEPS
		self.assertEqual(
			seen,
			[
				("Posting", ()),
				("Posting", steps[:1]),
				("Posting", steps[:2]),
				("Posting", steps[:3]),
				("Posting", steps),
				("Posted", steps),
			],
		)

	def test_fail_leaves_a_run_that_is_no_longer_posting_alone(self):
		run, _codes = self.two_operator_run()
		self.close_and_post(run, 4.6)
		with patch("ob_packstation.shift_close.commit"):
			self.assertEqual(shift_close.fail(run, "busy"), "Posted")
		self.assertEqual((self.run_doc(run).status, self.run_doc(run).error), ("Posted", None))

	# -- cancelling the shift's documents in ERPNext ------------------------------------------

	def test_cancelling_the_manufacture_entry_puts_the_cartons_back_and_repost_rebuilds_it(self):
		run, codes = self.two_operator_run()
		self.close_and_post(run, 4.6)
		row = self.row_of(run)
		first = frappe.get_doc("Stock Entry", row.stock_entry)
		first.cancel()
		doc = self.run_doc(run)
		self.assertEqual(doc.status, "Failed")
		self.assertIn(f"Manufacture entry {first.name} was cancelled", doc.error)
		self.assertIn("Repost", doc.error)
		row = self.row_of(run)
		self.assertFalse(row.stock_entry)
		self.assertTrue(row.work_order and row.job_card and row.material_transfer)
		for code in codes:
			carton = self.carton(code)
			self.assertEqual(
				(carton.stock_status, carton.stock_entry, carton.cancelled_stock_entry, carton.shift_run),
				(AWAITING, None, first.name, run),
			)
			self.assertFalse(carton.stock_posted_at)
		self.assertEqual(self.bin_qty(self.item, self.fg), 0)
		self.assertAlmostEqual(self.bin_qty(self.foil, self.wip), 4.6)
		with self.assertRaisesRegex(frappe.ValidationError, f"Repost Shift Run {run}"):
			amended = frappe.copy_doc(first)
			amended.amended_from = first.name
			amended.docstatus = 0
			amended.insert()

		repost_shift_run(run)
		self.assertEqual(self.post(run), "Posted", self.run_doc(run).error)
		made = self.documents()
		self.assertEqual(made["work_orders"], [row.work_order])
		self.assertEqual(made["job_cards"], [row.job_card])
		self.assertEqual(made["transfers"], [row.material_transfer])
		self.assertEqual(len(made["manufactures"]), 1)
		second = self.row_of(run).stock_entry
		self.assertNotEqual(second, first.name)
		self.assertEqual(self.bin_qty(self.item, self.fg), 4)
		self.assertEqual(self.bin_qty(self.foil, self.wip), 0)
		for code in codes:
			self.assertEqual(
				(self.carton(code).stock_status, self.carton(code).stock_entry), ("Posted", second)
			)
			self.assertEqual(frappe.db.get_value("Serial No", code, "warehouse"), self.fg)

	def test_cancelling_the_transfer_before_the_manufacture_and_repost_moves_the_foil_again(self):
		run, codes = self.two_operator_run()
		self.close(run, 4.6)
		with patch(
			"ob_packstation.shift_close.make_manufacture", side_effect=frappe.ValidationError("Later")
		):
			self.assertEqual(self.post(run), "Failed")
		row = self.row_of(run)
		frappe.get_doc("Stock Entry", row.material_transfer).cancel()
		doc = self.run_doc(run)
		self.assertEqual(doc.status, "Failed")
		self.assertIn(f"Material Transfer {row.material_transfer} was cancelled", doc.error)
		self.assertFalse(self.row_of(run).material_transfer)
		self.assertEqual(self.bin_qty(self.foil, self.wip), 0)
		repost_shift_run(run)
		self.assertEqual(self.post(run), "Posted", self.run_doc(run).error)
		made = self.documents()
		self.assertEqual(made["work_orders"], [row.work_order])
		self.assertEqual(made["job_cards"], [row.job_card])
		self.assertEqual(len(made["transfers"]), 1)
		self.assertNotEqual(made["transfers"][0], row.material_transfer)
		self.assertEqual(self.bin_qty(self.foil, self.wip), 0)
		self.assertEqual(self.carton(codes[0]).stock_status, "Posted")

	def test_cancelling_a_transfer_already_consumed_is_refused(self):
		run, _codes = self.two_operator_run()
		self.close_and_post(run, 4.6)
		row = self.row_of(run)
		with self.assertRaisesRegex(
			frappe.ValidationError, f"cancel Manufacture entry {row.stock_entry} first"
		):
			frappe.get_doc("Stock Entry", row.material_transfer).cancel()

	def test_the_work_order_and_job_card_of_a_run_cannot_be_cancelled(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		with patch("ob_packstation.shift_close.make_transfer", side_effect=frappe.ValidationError("Later")):
			self.assertEqual(self.post(run), "Failed")
		row = self.row_of(run)
		with self.assertRaisesRegex(frappe.ValidationError, f"belongs to Shift Run {run}"):
			frappe.get_doc("Job Card", row.job_card).cancel()
		with self.assertRaisesRegex(frappe.ValidationError, f"belongs to Shift Run {run}"):
			frappe.get_doc("Work Order", row.work_order).cancel()

	def test_a_late_carton_logs_time_inside_the_run_shift(self):
		"""A carton closed in an earlier shift but attached late to this run: its time log starts
		at this run's shift start, so it cannot overlap the earlier run's Job Card."""
		run = self.run_name(self.carton_at("2026-12-09 15:00:00"))  # Evening run
		late = self.carton_at("2026-12-09 15:30:00", self.operators[1])
		frappe.db.set_value("Carton", late, "closed_at", "2026-12-09 13:00:00")  # closed in the Day shift
		self.assertEqual(self.close_and_post(run, 2.3), "Posted")
		card = frappe.get_doc("Job Card", self.row_of(run).job_card)
		logs = {log.employee: (str(log.from_time), str(log.to_time)) for log in card.time_logs}
		self.assertEqual(logs[self.employees[1]], ("2026-12-09 14:00:00", "2026-12-09 14:01:00"))
