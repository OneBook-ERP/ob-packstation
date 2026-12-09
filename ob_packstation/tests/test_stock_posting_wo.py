from unittest.mock import patch

import frappe
from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from ob_packstation import stock_posting
from ob_packstation.stock_posting import (
	StaleWorkOrder,
	lock_work_order,
	mode_a_message,
	pick_work_order,
	pin_work_order,
	post_carton,
	repost_carton,
	sweep_pending,
)
from ob_packstation.tests.test_stock_posting import PostingFixtures

COMPLETE = "Complete Work Order"
RECEIVE = "Receive Finished Goods"
TRANSFERRED = "Material Transferred for Manufacture"


class WorkOrderFixtures(PostingFixtures):
	"""Mode A fixtures on top of PostingFixtures: Stores, WIP and FG warehouses, a raw material in
	stock, a submitted BOM for the serial item, known Manufacturing Settings; all rolled back."""

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.clear_document_cache, "Manufacturing Settings", "Manufacturing Settings")
		parent = frappe.db.get_value("Warehouse", {"company": self.company, "is_group": 1}, "name")
		self.stores = self.make_warehouse("PSP Stores", parent)
		self.wip = self.make_warehouse("PSP WIP", parent)
		self.fg = self.make_warehouse("PSP FG", parent)
		self.set_single("Stock Settings", allow_negative_stock=0)
		self.set_single(
			"Manufacturing Settings",
			make_serial_no_batch_from_work_order=0,
			overproduction_percentage_for_work_order=0,
			backflush_raw_materials_based_on="BOM",
			material_consumption=0,
		)
		self.raw = self.make_item("PSP-RM", rate=2)
		self.receive_stock(self.raw, self.stores, 100, rate=2)
		self.bom = self.make_bom(self.item, rm_qty=3)

	# -- fixtures ---------------------------------------------------------------

	def set_single(self, doctype, **values):
		frappe.db.set_single_value(doctype, values)
		frappe.db.value_cache.pop(doctype, None)
		frappe.clear_document_cache(doctype, doctype)

	def receive_stock(self, item, warehouse, qty, rate):
		entry = frappe.new_doc("Stock Entry")
		entry.purpose = "Material Receipt"
		entry.company = self.company
		entry.append("items", {"item_code": item, "t_warehouse": warehouse, "qty": qty, "basic_rate": rate})
		entry.set_stock_entry_type()
		entry.insert()
		entry.submit()

	def make_bom(self, item, rm_qty, backflush=None, operation=None):
		bom = frappe.get_doc(
			{
				"doctype": "BOM",
				"item": item,
				"company": self.company,
				"currency": frappe.db.get_value("Company", self.company, "default_currency"),
				"quantity": 1,
				"is_active": 1,
				"is_default": 1,
				"items": [{"item_code": self.raw, "qty": rm_qty, "rate": 2}],
			}
		)
		if backflush:
			bom.backflush_based_on = backflush
		if operation:
			bom.with_operations = 1
			bom.append("operations", operation)
		bom.insert()
		bom.submit()
		return bom.name

	def make_work_order(self, qty=10, item=None, bom=None, skip_transfer=1, submit=True):
		order = frappe.new_doc("Work Order")
		order.production_item = item or self.item
		order.bom_no = bom or self.bom
		order.company = self.company
		order.qty = qty
		order.skip_transfer = skip_transfer
		order.source_warehouse = self.stores
		order.wip_warehouse = self.wip
		order.fg_warehouse = self.fg
		order.planned_start_date = now_datetime()
		order.get_items_and_operations_from_bom()
		for row in order.required_items:
			row.source_warehouse = self.stores
		order.insert()
		if submit:
			order.submit()
		return order.name

	def enable_mode_a(self, **values):
		self.enable(default_mode=COMPLETE, **values)

	def produced(self, work_order):
		return frappe.db.get_value("Work Order", work_order, "produced_qty")

	def entry_of(self, code):
		return frappe.get_doc("Stock Entry", self.carton(code).stock_entry)

	def finished_row(self, entry):
		rows = [row for row in entry.items if row.is_finished_item]
		self.assertEqual(len(rows), 1)
		return rows[0]

	def raw_rows(self, entry):
		return [row for row in entry.items if row.s_warehouse]

	def manufacture_entries(self, work_order):
		return frappe.get_all(
			"Stock Entry",
			filters={"work_order": work_order, "purpose": "Manufacture", "docstatus": ["<", 2]},
			pluck="name",
		)

	def as_manager(self):
		manager = self.make_user("psp-manager@example.com")
		frappe.get_doc("User", manager).add_roles("Pack Station Manager")
		return manager

	def pack_item(self):
		"""A non-serial item packed 24 to a Pack (Pack basis) and its BOM."""
		item = self.make_item("PSP-PACK", rate=2, conversions=[("Pack", 24)])
		self.add_row(item, stock_basis="Pack")
		return item, self.make_bom(item, rm_qty=1)

	def pack_work_order(self, qty):
		"""The Pack item and one Work Order for it."""
		item, bom = self.pack_item()
		return item, self.make_work_order(qty=qty, item=item, bom=bom)

	def no_room(self, item, need, order, left):
		return (
			f"No open Work Order for item {item} has room for {need} "
			f"(oldest {order} has {left} left): raise it, create a new one or pin one"
		)


class TestWorkOrderPosting(WorkOrderFixtures, IntegrationTestCase):
	"""Mode A: a carton completes (part of) a Work Order with one Manufacture entry."""

	# -- completing a work order ------------------------------------------------------

	def test_a_carton_completes_the_oldest_open_work_order_with_its_serial(self):
		# skip_transfer: the raw material is backflushed from the source warehouse per BOM.
		older = self.make_work_order(qty=5)
		newer = self.make_work_order(qty=5)
		self.set_station_warehouse(self.station_warehouse)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
		self.assertEqual(carton.stock_mode_used, COMPLETE)
		self.assertEqual(carton.work_order, older)
		# The Work Order's FG warehouse wins over the station and site warehouses.
		self.assertEqual((carton.warehouse, carton.company), (self.fg, self.company))
		entry = self.entry_of(code)
		self.assertEqual((entry.purpose, entry.work_order, entry.docstatus), ("Manufacture", older, 1))
		self.assertEqual(entry.fg_completed_qty, 1)
		self.assertEqual(entry.owner, "Administrator")
		self.assertIn(code, entry.remarks)
		self.assertIn("PSP1", entry.remarks)
		finished = self.finished_row(entry)
		self.assertEqual(
			(finished.item_code, finished.transfer_qty, finished.t_warehouse), (self.item, 1, self.fg)
		)
		self.assertGreater(finished.basic_rate, 0)
		raw = self.raw_rows(entry)
		self.assertEqual(
			[(r.item_code, r.transfer_qty, r.s_warehouse) for r in raw], [(self.raw, 3, self.stores)]
		)
		self.assertEqual((self.produced(older), self.produced(newer)), (1, 0))
		serial = frappe.get_doc("Serial No", code)
		self.assertEqual((serial.item_code, serial.warehouse), (self.item, self.fg))

	def test_pick_work_order_skips_closed_finished_and_other_items(self):
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(), run_job=False)
		carton = self.carton(reply["carton_code"])
		self.assertIsNone(pick_work_order(carton))
		self.make_work_order(qty=1, submit=False)  # draft
		stopped = self.make_work_order(qty=1)
		frappe.db.set_value("Work Order", stopped, "status", "Stopped")
		done = self.make_work_order(qty=1)
		frappe.db.set_value("Work Order", done, {"produced_qty": 1, "status": "Completed"})
		other_item = self.make_item("PSP-OTHER", rate=1)
		self.make_work_order(qty=1, item=other_item, bom=self.make_bom(other_item, rm_qty=1))
		self.assertIsNone(pick_work_order(carton))
		open_order = self.make_work_order(qty=1)
		self.assertEqual(pick_work_order(carton), open_order)

	def test_a_pinned_work_order_wins_over_an_older_one(self):
		older = self.make_work_order(qty=5)
		newer = self.make_work_order(qty=5)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		self.assertEqual(pin_work_order(code, newer), "Pending")
		self.assertEqual(self.carton(code).work_order, newer)
		self.assertEqual(post_carton(code), "Posted")
		self.assertEqual(self.carton(code).work_order, newer)
		self.assertEqual((self.produced(older), self.produced(newer)), (0, 1))

	def test_a_pinned_work_order_that_closed_falls_back_to_the_oldest_open_one(self):
		pinned = self.make_work_order(qty=5)
		other = self.make_work_order(qty=5)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		pin_work_order(code, pinned)
		frappe.db.set_value("Work Order", pinned, "status", "Stopped")
		self.assertEqual(post_carton(code), "Posted")
		self.assertEqual(self.carton(code).work_order, other)

	def test_raw_material_already_transferred_to_wip_is_consumed_from_wip(self):
		bom = self.make_bom(self.item, rm_qty=3, backflush=TRANSFERRED)
		order = self.make_work_order(qty=2, bom=bom, skip_transfer=0)
		transfer = frappe.get_doc(make_stock_entry(order, "Material Transfer for Manufacture", 2))
		transfer.insert()
		transfer.submit()
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload())
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
		entry = self.entry_of(carton.name)
		self.assertEqual(
			[(r.item_code, r.transfer_qty, r.s_warehouse) for r in self.raw_rows(entry)],
			[(self.raw, 3, self.wip)],
		)
		self.assertEqual(self.produced(order), 1)
		# Only the Manufacture entry is the carton's: the transfer stays the Work Order's own.
		self.assertEqual(self.manufacture_entries(order), [entry.name])

	def test_without_the_transfer_to_wip_the_carton_fails_with_erpnexts_message(self):
		# BOM backflush from WIP, but nothing was transferred: ERPNext refuses the missing stock.
		order = self.make_work_order(qty=2, skip_transfer=0)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload())
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Failed")
		# ERPNext's own refusal, naming the item and the WIP warehouse.
		self.assertEqual(
			carton.stock_error,
			f"3.0 units of Item {self.raw} needed in Warehouse {self.wip} to complete this transaction.",
		)
		self.assertFalse(carton.stock_entry)
		self.assertEqual(self.manufacture_entries(order), [])
		self.assertEqual(self.produced(order), 0)
		self.assertFalse(frappe.db.exists("Serial No", carton.name))

	def test_transfer_backflush_without_any_transfer_fails_without_an_entry(self):
		bom = self.make_bom(self.item, rm_qty=3, backflush=TRANSFERRED)
		order = self.make_work_order(qty=2, bom=bom, skip_transfer=0)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload())
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Failed", carton.stock_error)
		# ERPNext's own refusal: nothing was transferred, so nothing can be consumed.
		self.assertIn("At least one raw material item must be present", carton.stock_error)
		self.assertEqual(self.manufacture_entries(order), [])
		self.assertEqual(self.produced(order), 0)

	def test_a_work_order_with_unfinished_job_cards_fails_with_erpnexts_message(self):
		self.set_single("Manufacturing Settings", disable_capacity_planning=1)
		workstation = frappe.get_doc({"doctype": "Workstation", "workstation_name": "PSP Press"}).insert()
		operation = frappe.get_doc(
			{"doctype": "Operation", "name": "PSP Moulding", "workstation": workstation.name}
		).insert()
		bom = self.make_bom(
			self.item,
			rm_qty=3,
			operation={"operation": operation.name, "workstation": workstation.name, "time_in_mins": 10},
		)
		order = self.make_work_order(qty=2, bom=bom)
		self.assertTrue(frappe.db.exists("Job Card", {"work_order": order}))
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload())
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Failed")
		self.assertIn("Operation PSP Moulding is not completed", carton.stock_error)
		self.assertIn("Job Card", carton.stock_error)
		self.assertEqual((self.manufacture_entries(order), self.produced(order)), ([], 0))

	# -- no work order, refusals and over-production -----------------------------------

	def test_without_an_open_work_order_the_carton_is_held_and_not_swept(self):
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, "Held")
		self.assertTrue(carton.stock_error.startswith("No Work Order"), carton.stock_error)
		self.assertFalse(carton.stock_entry)
		with patch("frappe.enqueue") as enqueue:
			self.assertEqual(sweep_pending(now=add_to_date(now_datetime(), days=1)), 0)
		enqueue.assert_not_called()
		order = self.make_work_order(qty=1)
		self.assertEqual(repost_carton(code), "Posted")
		self.assertEqual(self.carton(code).work_order, order)

	def test_pinning_a_held_carton_queues_it_again(self):
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		self.assertEqual(self.carton(code).stock_status, "Held")
		order = self.make_work_order(qty=1)
		callbacks = []
		with patch("ob_packstation.stock_posting.after_commit", side_effect=callbacks.append):
			self.assertEqual(pin_work_order(code, order), "Pending")
		carton = self.carton(code)
		self.assertEqual(
			(carton.stock_status, carton.stock_attempts, carton.work_order), ("Pending", 0, order)
		)
		self.assertEqual(len(callbacks), 1)
		with patch("frappe.enqueue", side_effect=lambda method, **kw: frappe.get_attr(method)(kw["code"])):
			callbacks[0]()
		self.assertEqual(self.carton(code).stock_status, "Posted")
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{"reference_doctype": "Carton", "reference_name": code, "content": ["like", f"%{order}%"]},
			)
		)

	def test_without_a_work_order_receive_as_finished_goods_posts_mode_b(self):
		self.enable_mode_a(if_no_work_order="Receive as finished goods")
		reply, _calls = self.receive(self.payload())
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
		self.assertEqual(carton.stock_mode_used, RECEIVE)
		self.assertFalse(carton.work_order)
		self.assertEqual(carton.warehouse, self.default_warehouse)
		self.assertEqual(self.entry_of(carton.name).purpose, "Material Receipt")

	def test_the_manufacturing_serial_switch_fails_the_carton_with_the_refusal(self):
		order = self.make_work_order(qty=5)
		self.enable_mode_a()
		self.set_single("Manufacturing Settings", make_serial_no_batch_from_work_order=1)
		reply, _calls = self.receive(self.payload())
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Failed")
		self.assertEqual(carton.stock_error, mode_a_message())
		self.assertFalse(carton.stock_entry)
		self.assertEqual(self.manufacture_entries(order), [])
		self.assertFalse(frappe.db.exists("Serial No", carton.name))

	def test_over_production_fails_with_no_room_and_reposts_once_the_order_is_raised(self):
		item, order = self.pack_work_order(qty=24)
		# Even with the Mode B fallback on: a Work Order is planned, so the carton is not received.
		self.enable_mode_a(if_no_work_order="Receive as finished goods")
		reply, _calls = self.receive(self.payload(item=item, packs=2))  # 48 Nos
		code = reply["carton_code"]
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, "Failed")
		self.assertEqual(carton.stock_error, self.no_room(item, 48, order, 24))
		self.assertFalse(carton.stock_entry)
		self.assertEqual((self.produced(order), self.manufacture_entries(order)), (0, []))
		# Raise the order: cancel it and submit an amendment for 48.
		original = frappe.get_doc("Work Order", order)
		original.cancel()
		raised = frappe.copy_doc(original)
		raised.amended_from = order
		raised.docstatus = 0
		raised.qty = 48
		raised.insert()
		raised.submit()
		self.assertEqual(repost_carton(code), "Posted")
		carton = self.carton(code)
		self.assertEqual(carton.work_order, raised.name)
		self.assertEqual(self.finished_row(self.entry_of(code)).transfer_qty, 48)
		self.assertEqual(self.produced(raised.name), 48)

	def test_over_production_within_erpnexts_allowance_posts(self):
		item, order = self.pack_work_order(qty=24)
		self.set_single("Manufacturing Settings", overproduction_percentage_for_work_order=100)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(item=item, packs=2))
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
		row = self.finished_row(self.entry_of(carton.name))
		self.assertEqual((row.transfer_qty, row.serial_no), (48, None))
		self.assertEqual(self.produced(order), 48)

	def test_a_newer_work_order_with_room_wins_over_an_older_one_without(self):
		item, bom = self.pack_item()
		older = self.make_work_order(qty=10, item=item, bom=bom)
		newer = self.make_work_order(qty=48, item=item, bom=bom)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(item=item, packs=2))  # 48 Nos
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
		self.assertEqual(carton.work_order, newer)
		self.assertEqual((self.produced(older), self.produced(newer)), (0, 48))

	def test_when_no_open_work_order_has_room_the_carton_fails_and_is_not_held(self):
		item, bom = self.pack_item()
		older = self.make_work_order(qty=10, item=item, bom=bom)
		self.make_work_order(qty=20, item=item, bom=bom)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(item=item, packs=1))  # 24 Nos
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Failed")
		self.assertEqual(carton.stock_error, self.no_room(item, 24, older, 10))
		self.assertFalse(carton.stock_entry)

	def test_draft_manufacture_entries_fill_a_work_order(self):
		item, bom = self.pack_item()
		first = self.make_work_order(qty=24, item=item, bom=bom)
		second = self.make_work_order(qty=24, item=item, bom=bom)
		self.enable_mode_a(auto_submit=0)
		one, _calls = self.receive(self.payload(item=item, packs=1))
		two, _calls = self.receive(self.payload(item=item, packs=1))
		self.assertEqual(self.carton(one["carton_code"]).stock_status, "Draft")
		carton = self.carton(two["carton_code"])
		self.assertEqual(carton.stock_status, "Draft", carton.stock_error)
		self.assertEqual((self.carton(one["carton_code"]).work_order, carton.work_order), (first, second))

	def test_a_carton_that_would_overshoot_what_is_already_made_fails(self):
		item, order = self.pack_work_order(qty=24)
		made = frappe.get_doc(make_stock_entry(order, "Manufacture", 23))
		made.insert()
		made.submit()
		self.assertEqual(self.produced(order), 23)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(item=item, packs=1))  # 24 Nos
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Failed")
		self.assertEqual(carton.stock_error, self.no_room(item, 24, order, 1))
		self.assertEqual((self.produced(order), self.manufacture_entries(order)), (23, [made.name]))

	def test_pin_refuses_a_work_order_without_room_and_a_stale_pin_falls_back(self):
		item, bom = self.pack_item()
		small = self.make_work_order(qty=10, item=item, bom=bom)
		roomy = self.make_work_order(qty=48, item=item, bom=bom)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(item=item, packs=1), run_job=False)  # 24 Nos
		code = reply["carton_code"]
		with self.assertRaisesRegex(
			frappe.ValidationError, f"Work Order {small} has 10 left; the carton needs 24"
		):
			pin_work_order(code, small)
		# A pin that has lost its room by posting time falls back to the picker.
		pin_work_order(code, roomy)
		frappe.db.set_value("Work Order", roomy, "produced_qty", 40)
		frappe.db.set_value("Work Order", small, "qty", 30)
		self.assertEqual(post_carton(code), "Posted")
		self.assertEqual(self.carton(code).work_order, small)

	# -- concurrency: a stale snapshot of the Work Order -------------------------------------

	def test_a_carton_that_saw_the_work_order_before_another_carton_committed_retries(self):
		# Work Order for 10 with a 10% allowance and 9 made; two cartons race for the 10th.
		# The second carton's transaction read the Work Order before the first committed; it must
		# not trust that view (REPEATABLE READ): it retries, and on the retry finds no room.
		self.set_single("Manufacturing Settings", overproduction_percentage_for_work_order=10)
		item = self.make_item("PSP-BOX", rate=2)
		self.add_row(item)
		order = self.make_work_order(qty=10, item=item, bom=self.make_bom(item, rm_qty=1))
		made = frappe.get_doc(make_stock_entry(order, "Manufacture", 9))
		made.insert()
		made.submit()
		self.enable_mode_a()
		first, _calls = self.receive(self.payload(item=item), run_job=False)
		second, _calls = self.receive(self.payload(item=item), run_job=False)
		before = stock_posting.work_order_snapshot(order)
		self.assertEqual(post_carton(first["carton_code"]), "Posted")
		self.assertEqual(self.produced(order), 10)
		# The second carton's view of the Work Order is the one from before the first committed.
		with patch("ob_packstation.stock_posting.work_order_snapshot", return_value=before):
			with patch("ob_packstation.stock_posting.pick_work_order", return_value=order):
				with self.assertRaises(StaleWorkOrder) as raised:
					post_carton(second["carton_code"])
		self.assertTrue(frappe.db.is_deadlocked(raised.exception))
		self.assertIsInstance(raised.exception, frappe.RetryBackgroundJobError)
		code = second["carton_code"]
		self.assertEqual(self.carton(code).stock_status, "Pending")  # untouched: the job retries
		# The retry (a fresh transaction) sees the 10 made: the Work Order is Completed, so the
		# 11th carton waits for a Work Order (Held) instead of overshooting.
		self.assertEqual(frappe.db.get_value("Work Order", order, "status"), "Completed")
		self.assertEqual(post_carton(code), "Held")
		self.assertTrue(self.carton(code).stock_error.startswith("No Work Order"))
		self.assertEqual(self.produced(order), 10)
		self.assertEqual(len(self.manufacture_entries(order)), 2)

	def test_deadlocks_and_lock_timeouts_are_handed_to_the_job_runner_for_a_retry(self):
		self.make_work_order(qty=5)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		for error in (frappe.QueryDeadlockError("1213"), frappe.QueryTimeoutError("1205")):
			with patch("ob_packstation.stock_posting.make_manufacture", side_effect=error):
				with self.assertRaises(frappe.RetryBackgroundJobError):
					post_carton(code)
			carton = self.carton(code)
			self.assertEqual((carton.stock_status, carton.stock_attempts), ("Pending", 0))

	# -- write-back and messages -------------------------------------------------------------

	def test_a_mode_b_posting_clears_a_work_order_left_on_the_carton(self):
		order = self.make_work_order(qty=5)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		self.assertEqual(self.carton(code).work_order, order)
		self.entry_of(code).cancel()
		self.enable(default_mode=RECEIVE)
		self.assertEqual(repost_carton(code), "Posted")
		carton = self.carton(code)
		self.assertEqual((carton.stock_mode_used, carton.work_order), (RECEIVE, None))

	def test_a_zero_cost_finished_good_names_its_raw_materials(self):
		free = self.make_item("PSP-FREE")
		entry = frappe.new_doc("Stock Entry")
		entry.purpose = "Material Receipt"
		entry.company = self.company
		entry.append(
			"items",
			{
				"item_code": free,
				"t_warehouse": self.stores,
				"qty": 10,
				"basic_rate": 0,
				"allow_zero_valuation_rate": 1,
			},
		)
		entry.set_stock_entry_type()
		entry.insert()
		entry.submit()
		item = self.make_item("PSP-ZERO-FG")
		self.add_row(item)
		bom = frappe.get_doc(
			{
				"doctype": "BOM",
				"item": item,
				"company": self.company,
				"currency": frappe.db.get_value("Company", self.company, "default_currency"),
				"quantity": 1,
				"items": [{"item_code": free, "qty": 1, "rate": 0}],
			}
		)
		bom.insert()
		bom.submit()
		self.make_work_order(qty=5, item=item, bom=bom.name)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(item=item))
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Failed")
		self.assertEqual(
			carton.stock_error,
			f"Finished good {item} would be valued at zero: its raw materials have no valuation rate",
		)

	# -- drafts, cancel and repost -------------------------------------------------------

	def test_a_cancelled_manufacture_reposts_into_a_new_entry_with_the_same_serial(self):
		order = self.make_work_order(qty=5)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		first = self.entry_of(code)
		first.cancel()
		carton = self.carton(code)
		self.assertEqual((carton.stock_status, carton.stock_entry), ("Cancelled", None))
		self.assertEqual(self.produced(order), 0)
		self.assertEqual(repost_carton(code), "Posted")
		second = self.entry_of(code)
		self.assertNotEqual(second.name, first.name)
		self.assertEqual(self.produced(order), 1)
		self.assertEqual(self.manufacture_entries(order), [second.name])
		self.assertEqual(frappe.db.get_value("Serial No", code, "warehouse"), self.fg)

	def test_without_auto_submit_the_draft_manufacture_blocks_a_second_entry(self):
		order = self.make_work_order(qty=5)
		self.enable_mode_a(auto_submit=0)
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		self.assertEqual(self.carton(code).stock_status, "Draft")
		self.assertEqual(post_carton(code), "Draft")
		self.assertEqual(len(self.manufacture_entries(order)), 1)
		self.entry_of(code).submit()
		self.assertEqual(self.carton(code).stock_status, "Posted")
		self.assertEqual(self.produced(order), 1)

	# -- pin_work_order ----------------------------------------------------------------

	def test_pin_refuses_a_work_order_that_does_not_fit_the_carton(self):
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		draft = self.make_work_order(qty=1, submit=False)
		with self.assertRaisesRegex(frappe.ValidationError, "not submitted"):
			pin_work_order(code, draft)
		other_item = self.make_item("PSP-OTHER", rate=1)
		other = self.make_work_order(qty=1, item=other_item, bom=self.make_bom(other_item, rm_qty=1))
		with self.assertRaisesRegex(frappe.ValidationError, other_item):
			pin_work_order(code, other)
		stopped = self.make_work_order(qty=1)
		frappe.db.set_value("Work Order", stopped, "status", "Stopped")
		with self.assertRaisesRegex(frappe.ValidationError, "not open"):
			pin_work_order(code, stopped)
		with self.assertRaises(frappe.ValidationError):
			pin_work_order(code, "MFG-WO-DOES-NOT-EXIST")
		self.assertFalse(self.carton(code).work_order)

	def test_pin_refuses_a_posted_carton_and_a_pack_station_user(self):
		order = self.make_work_order(qty=5)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		self.assertEqual(self.carton(code).stock_status, "Posted")
		other = self.make_work_order(qty=5)
		with self.assertRaisesRegex(frappe.ValidationError, "Pending, Held, Failed or Cancelled"):
			pin_work_order(code, other)
		self.assertEqual(self.carton(code).work_order, order)
		reply, _calls = self.receive(self.payload(), run_job=False)
		reader = self.make_user("psp-reader@example.com")
		frappe.get_doc("User", reader).add_roles("Pack Station User")
		frappe.set_user(reader)
		with self.assertRaises(frappe.PermissionError):
			pin_work_order(reply["carton_code"], other)

	def test_a_pack_station_manager_can_pin_but_not_edit_the_carton(self):
		order = self.make_work_order(qty=5)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		manager = self.as_manager()
		frappe.set_user(manager)
		self.assertFalse(frappe.has_permission("Carton", "write", code))
		self.assertEqual(pin_work_order(code, order), "Pending")
		frappe.set_user("Administrator")
		self.assertEqual(self.carton(code).work_order, order)
		# Who pinned it is on the carton (Frappe skips Version records while testing).
		comment = frappe.db.get_value(
			"Comment", {"reference_doctype": "Carton", "reference_name": code}, "content"
		)
		self.assertIn(order, comment)
		self.assertIn(manager, comment)

	def test_a_system_manager_without_the_pack_station_role_can_pin(self):
		order = self.make_work_order(qty=5)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		system_manager = self.make_user("psp-sysmgr@example.com")
		frappe.get_doc("User", system_manager).add_roles("System Manager")
		self.assertNotIn("Pack Station Manager", frappe.get_roles(system_manager))
		frappe.set_user(system_manager)
		self.assertEqual(pin_work_order(code, order), "Pending")
		frappe.set_user("Administrator")
		self.assertEqual(self.carton(code).work_order, order)

	def test_a_pin_on_a_carton_that_changed_since_the_snapshot_asks_to_pin_again(self):
		order = self.make_work_order(qty=5)
		self.enable_mode_a()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		before = self.carton(code)
		frappe.db.set_value("Carton", code, {"stock_status": "Failed", "stock_attempts": 1})
		with patch("ob_packstation.stock_posting.carton_snapshot", return_value=before):
			with self.assertRaisesRegex(
				frappe.ValidationError, "The carton changed while pinning - pin it again"
			):
				pin_work_order(code, order)
		self.assertFalse(self.carton(code).work_order)


class TestWorkOrderSnapshot(IntegrationTestCase):
	"""lock_work_order against a real second connection: a Work Order row committed by another
	connection after this transaction's snapshot is not trusted. Uses a throwaway raw row that
	only this test commits and deletes."""

	NAME = "PSP-SNAPSHOT-TEST"

	def connect(self):
		from frappe.database import get_db

		conf = frappe.conf
		other = get_db(
			socket=conf.db_socket,
			host=conf.db_host,
			port=conf.db_port,
			user=conf.db_user or conf.db_name,
			password=conf.db_password,
			cur_db_name=conf.db_name,
		)
		other.connect()
		return other

	def test_a_work_order_changed_by_another_connection_is_detected(self):
		other = self.connect()
		self.addCleanup(other.close)

		def drop():
			frappe.db.rollback()
			other.sql("delete from `tabWork Order` where name = %s", self.NAME)
			other.commit()

		self.addCleanup(drop)
		other.sql(
			"insert into `tabWork Order` (name, docstatus, status, qty, produced_qty, modified) "
			"values (%s, 1, 'In Process', 10, 9, '2026-01-01 00:00:00')",
			self.NAME,
		)
		other.commit()
		frappe.db.rollback()  # a fresh transaction, then fix its snapshot
		self.assertEqual(stock_posting.work_order_snapshot(self.NAME).produced_qty, 9)
		lock_work_order(self.NAME)  # unchanged since the snapshot: no error
		frappe.db.rollback()
		self.assertEqual(stock_posting.work_order_snapshot(self.NAME).produced_qty, 9)
		other.sql(
			"update `tabWork Order` set produced_qty = 10, modified = '2026-01-01 00:00:01' where name = %s",
			self.NAME,
		)
		other.commit()
		# The snapshot still says 9 (REPEATABLE READ); the locked row says 10.
		self.assertEqual(stock_posting.work_order_snapshot(self.NAME).produced_qty, 9)
		with self.assertRaises(StaleWorkOrder):
			lock_work_order(self.NAME)
