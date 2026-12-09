"""End-to-end stock posting: cartons arrive through receive_carton (as the station sends them),
the posting job runs inline, and the result is checked where a person would look in ERPNext:
Stock Entries, Serial Nos, the Work Order, Posting Exceptions and the workspace number cards.

Everything (items, warehouses, BOM, Work Orders, stock, settings) is created inside the test
transaction and rolled back."""

import frappe
from frappe.desk.doctype.number_card.number_card import get_result
from frappe.desk.query_report import run
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from ob_packstation.stock_posting import cancel_posting, post_carton, repost_carton
from ob_packstation.tests.test_stock_posting import PostingFixtures
from ob_packstation.tests.test_stock_posting_wo import WorkOrderFixtures

RECEIVE = "Receive Finished Goods"
COMPLETE = "Complete Work Order"
CARDS = {
	"Cartons Today": "today",
	"Pieces Today": "pieces",
	"Cartons Waiting to Post": "waiting",
	"Failed Postings": "failed",
	"Held No Work Order": "held",
}


class EndToEnd:
	"""Helpers shared by the scenarios: cartons closed now, and what the desk shows."""

	def today_payload(self, **kwargs):
		payload = self.payload(**kwargs)
		payload["closed_at"] = now_datetime().strftime("%Y-%m-%d %H:%M:%S")
		return payload

	def receipts(self):
		"""Stock Entries made for this test's station (by their remarks), any docstatus."""
		return frappe.get_all(
			"Stock Entry",
			filters={"remarks": ["like", "Pack Station carton % from station PSP1"]},
			fields=["name", "docstatus", "purpose"],
		)

	def posting_exceptions(self):
		result = run("Posting Exceptions", filters={"station": self.station}, ignore_prepared_report=True)
		return {row["carton"]: row for row in result["result"]}

	def as_role(self, email, role):
		user = self.make_user(email)
		frappe.get_doc("User", user).add_roles(role)
		return user

	def cards(self):
		"""Each number card's value as the desk computes it (Number Card get_result on the card's
		own filters, through frappe.get_list) for a Pack Station User."""
		frappe.set_user(self.card_user)
		try:
			values = {}
			for name in CARDS:
				card = frappe.get_doc("Number Card", name)
				values[name] = get_result(card.as_dict(), card.filters_json)
			return values
		finally:
			frappe.set_user("Administrator")


class TestEndToEndReceive(EndToEnd, PostingFixtures, IntegrationTestCase):
	"""Mode B (Receive Finished Goods) with posting on."""

	def setUp(self):
		super().setUp()
		self.card_user = self.as_role("psp-e2e-cards@example.com", "Pack Station User")

	def test_ten_cartons_make_ten_receipts_and_ten_serials_and_a_resend_makes_nothing(self):
		self.enable()
		self.set_station_warehouse(self.station_warehouse)
		payloads = [self.today_payload() for _ in range(10)]
		codes = []
		for payload in payloads:
			reply, calls = self.receive(payload)
			self.assertTrue(reply["created"])
			self.assertEqual(len(calls), 1)
			codes.append(reply["carton_code"])
		receipts = self.receipts()
		self.assertEqual(len(receipts), 10)
		self.assertEqual({(row.purpose, row.docstatus) for row in receipts}, {("Material Receipt", 1)})
		for code in codes:
			carton = self.carton(code)
			self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
			self.assertEqual(carton.stock_mode_used, RECEIVE)
			self.assertIn(carton.stock_entry, {row.name for row in receipts})
			serial = frappe.get_doc("Serial No", code)
			self.assertEqual((serial.item_code, serial.warehouse), (self.item, self.station_warehouse))
		self.assertEqual(frappe.db.count("Serial No", {"item_code": self.item}), 10)
		# The station resends every carton (a lost reply): nothing new is created or queued.
		for payload in payloads:
			reply, calls = self.receive(payload)
			self.assertFalse(reply["created"])
			self.assertEqual(calls, [])
		self.assertEqual(len(self.receipts()), 10)
		self.assertEqual(frappe.db.count("Serial No", {"item_code": self.item}), 10)
		self.assertEqual(frappe.db.count("Carton", {"station": self.station}), 10)

	def test_a_failing_carton_is_listed_in_posting_exceptions_and_leaves_it_once_reposted(self):
		item = self.make_item("PSP-ZERO")  # no valuation rate
		self.add_row(item)  # and no allow-zero flag
		self.enable()
		reply, _calls = self.receive(self.today_payload(item=item))
		code = reply["carton_code"]
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, "Failed")
		self.assertEqual(carton.stock_error, f"Item has no valuation rate: {item}")
		self.assertEqual(self.receipts(), [])
		listed = self.posting_exceptions()
		self.assertEqual(set(listed), {code})
		self.assertEqual(listed[code]["stock_error"], f"Item has no valuation rate: {item}")
		self.assertEqual(listed[code]["stock_attempts"], 1)
		# The fix: allow a zero rate for this item on the station (the demo setting).
		station = frappe.get_doc("Pack Station", self.station)
		station.items[0].allow_zero_valuation_rate = 1
		station.save()
		manager = self.as_role("psp-e2e-manager@example.com", "Pack Station Manager")
		frappe.set_user(manager)
		try:
			self.assertEqual(repost_carton(code), "Posted")
		finally:
			frappe.set_user("Administrator")
		carton = self.carton(code)
		self.assertEqual((carton.stock_status, carton.stock_error), ("Posted", None))
		receipts = self.receipts()
		self.assertEqual([(row.name, row.docstatus) for row in receipts], [(carton.stock_entry, 1)])
		self.assertEqual(self.posting_exceptions(), {})
		# A second Repost is refused: a carton never gets a second entry.
		with self.assertRaises(frappe.ValidationError):
			repost_carton(code)
		self.assertEqual(len(self.receipts()), 1)

	def test_the_number_cards_follow_each_state(self):
		frappe.db.set_single_value("Manufacturing Settings", "make_serial_no_batch_from_work_order", 0)
		frappe.clear_document_cache("Manufacturing Settings", "Manufacturing Settings")
		zero = self.make_item("PSP-ZERO")
		self.add_row(zero)
		unplanned = self.make_item("PSP-NO-WO", rate=4)
		self.add_row(unplanned, production_mode=COMPLETE)
		self.enable()
		before = self.cards()

		def delta(**expected):
			after = self.cards()
			self.assertEqual(
				{name: after[name] - before[name] for name in CARDS},
				{name: expected.get(key, 0) for name, key in CARDS.items()},
			)

		waiting = self.receive(self.today_payload(), run_job=False)[0]["carton_code"]
		posted = self.receive(self.today_payload())[0]["carton_code"]
		failed = self.receive(self.today_payload(item=zero))[0]["carton_code"]
		held = self.receive(self.today_payload(item=unplanned))[0]["carton_code"]
		self.assertEqual(
			[self.carton(code).stock_status for code in (waiting, posted, failed, held)],
			["Pending", "Posted", "Failed", "Held"],
		)
		delta(today=4, pieces=4 * 48, waiting=1, failed=1, held=1)
		# A draft counts as waiting too (auto_submit off).
		self.enable(auto_submit=0)
		draft = self.receive(self.today_payload())[0]["carton_code"]
		self.assertEqual(self.carton(draft).stock_status, "Draft")
		delta(today=5, pieces=5 * 48, waiting=2, failed=1, held=1)
		# Work everything off: submit the draft, post the pending one, fix and repost the failed
		# one, and give up on the held one.
		frappe.get_doc("Stock Entry", self.carton(draft).stock_entry).submit()
		self.enable(auto_submit=1)
		self.assertEqual(post_carton(waiting), "Posted")
		station = frappe.get_doc("Pack Station", self.station)
		next(row for row in station.items if row.item == zero).allow_zero_valuation_rate = 1
		station.save()
		self.assertEqual(repost_carton(failed), "Posted")
		self.assertEqual(cancel_posting(held, "No production planned for this item"), "Cancelled")
		delta(today=5, pieces=5 * 48)


class TestEndToEndWorkOrder(EndToEnd, WorkOrderFixtures, IntegrationTestCase):
	"""Mode A (Complete Work Order) against a submitted Work Order with a BOM: skip transfer, raw
	material backflushed from the source warehouse (100 in stock, 3 per finished good)."""

	def setUp(self):
		super().setUp()
		self.card_user = self.as_role("psp-e2e-cards@example.com", "Pack Station User")

	def stock(self, item, warehouse):
		return frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty") or 0

	def test_cartons_complete_a_work_order_with_their_serials_and_stop_at_its_quantity(self):
		order = self.make_work_order(qty=3)
		self.enable_mode_a()
		before = self.cards()
		codes = [self.receive(self.today_payload())[0]["carton_code"] for _ in range(3)]
		for code in codes:
			carton = self.carton(code)
			self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
			self.assertEqual((carton.stock_mode_used, carton.work_order), (COMPLETE, order))
			entry = self.entry_of(code)
			self.assertEqual((entry.purpose, entry.work_order, entry.docstatus), ("Manufacture", order, 1))
			self.assertEqual(self.finished_row(entry).serial_no, code)
			serial = frappe.get_doc("Serial No", code)
			self.assertEqual((serial.item_code, serial.warehouse), (self.item, self.fg))
		work_order = frappe.get_doc("Work Order", order)
		self.assertEqual((work_order.produced_qty, work_order.status), (3, "Completed"))
		self.assertEqual(self.stock(self.item, self.fg), 3)
		self.assertEqual(self.stock(self.raw, self.stores), 100 - 3 * 3)
		# The Work Order is complete, so it is no longer open: the next carton has no Work Order
		# and is Held (never posted past the Work Order's quantity).
		extra = self.receive(self.today_payload())[0]["carton_code"]
		carton = self.carton(extra)
		self.assertEqual(carton.stock_status, "Held")
		self.assertTrue(carton.stock_error.startswith("No Work Order"), carton.stock_error)
		self.assertFalse(carton.stock_entry)
		self.assertFalse(frappe.db.exists("Serial No", extra))
		self.assertEqual(self.produced(order), 3)
		self.assertEqual(len(self.manufacture_entries(order)), 3)
		self.assertIn(extra, self.posting_exceptions())
		after = self.cards()
		self.assertEqual(after["Cartons Today"] - before["Cartons Today"], 4)
		self.assertEqual(after["Held No Work Order"] - before["Held No Work Order"], 1)

	def test_an_open_work_order_without_room_for_the_next_carton_fails_it(self):
		# Pack basis (24 Nos per Pack, 2 packs per carton = 48 Nos): 120 takes two cartons, and
		# the third would overshoot it, so it fails with the no-room message and no entry.
		item, order = self.pack_work_order(qty=120)
		self.enable_mode_a()
		codes = [self.receive(self.today_payload(item=item))[0]["carton_code"] for _ in range(3)]
		statuses = [self.carton(code).stock_status for code in codes]
		self.assertEqual(statuses, ["Posted", "Posted", "Failed"], self.carton(codes[2]).stock_error)
		self.assertEqual(self.produced(order), 96)
		self.assertEqual(self.carton(codes[2]).stock_error, self.no_room(item, 48, order, 24))
		self.assertFalse(self.carton(codes[2]).stock_entry)
		self.assertEqual(len(self.manufacture_entries(order)), 2)
		self.assertIn(codes[2], self.posting_exceptions())
