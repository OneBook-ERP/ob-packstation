import frappe
from erpnext.stock.doctype.batch.batch import get_batch_qty
from frappe.exceptions import ValidationError
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from ob_packstation.loading_slip import create_from_slip
from ob_packstation.roll_inward import confirm_roll, mark_missing
from ob_packstation.roll_receipt import make_receipt
from ob_packstation.tests import roll_setup
from ob_packstation.tests.roll_setup import slip_data
from ob_packstation.tests.site_settings import use_default_settings


class TestRollReceipt(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		use_default_settings(self)
		self.item = roll_setup.foil_item()
		self.supplier = roll_setup.foil_supplier()
		self.warehouse = roll_setup.store_warehouse()
		self.slip = create_from_slip(slip_data(), self.supplier, rate_per_kg=402.25)

	def confirm_both(self):
		confirm_roll(self.slip, "26KFO00001", "511.4", "509.9")
		return confirm_roll(self.slip, "26KFO00002", "560", "557.4")

	def slip_value(self, field):
		return frappe.db.get_value("Loading Slip", self.slip, field)

	def roll_status(self, batch="26KFO00001"):
		return frappe.db.get_value("Batch", batch, "roll_status")

	def test_the_last_confirm_books_one_receipt_at_supplier_net(self):
		name = self.confirm_both()["purchase_receipt"]
		receipt = frappe.get_doc("Purchase Receipt", name)
		self.assertEqual((receipt.docstatus, receipt.supplier_delivery_note), (1, "4000000001"))
		self.assertEqual(
			[(r.batch_no, r.qty, r.rate, r.warehouse) for r in receipt.items],
			[("26KFO00001", 509.0, 402.25, self.warehouse), ("26KFO00002", 557.4, 402.25, self.warehouse)],
		)
		self.assertEqual(make_receipt(self.slip), name)
		self.assertEqual(frappe.db.count("Purchase Receipt", {"supplier_delivery_note": "4000000001", "docstatus": 1}), 1)
		self.assertEqual(self.roll_status(), "In Store")
		self.assertEqual(self.slip_value("status"), "Received")

	def test_no_receipt_while_a_roll_is_expected(self):
		self.assertIsNone(confirm_roll(self.slip, "26KFO00001", "511.4", "509.9")["purchase_receipt"])
		with self.assertRaises(ValidationError):
			make_receipt(self.slip)

	def test_a_missing_roll_is_left_out(self):
		confirm_roll(self.slip, "26KFO00001", "511.4", "509.9")
		name = mark_missing(self.slip, "26KFO00002", "not on the truck")["purchase_receipt"]
		items = frappe.get_doc("Purchase Receipt", name).items
		self.assertEqual([r.batch_no for r in items], ["26KFO00001"])

	def test_a_receipt_that_cannot_be_made_keeps_the_rolls(self):
		frappe.db.set_value("Loading Slip", self.slip, "rate_per_kg", 0)
		result = self.confirm_both()
		self.assertIsNone(result["purchase_receipt"])
		self.assertIn("rate", result["receipt_error"].lower())
		self.assertEqual(self.slip_value("status"), "Receipt Failed")
		self.assertTrue(frappe.db.exists("Batch", "26KFO00002"))
		frappe.db.set_value("Loading Slip", self.slip, "rate_per_kg", 402.25)
		self.assertTrue(make_receipt(self.slip))
		self.assertEqual(self.slip_value("status"), "Received")
		self.assertFalse(self.slip_value("receipt_error"))

	def test_a_purchase_order_supplies_the_rate_and_links_the_rows(self):
		order = frappe.get_doc(
			{
				"doctype": "Purchase Order",
				"supplier": self.supplier,
				"company": roll_setup.company(),
				"schedule_date": add_days(today(), 7),
				"items": [{"item_code": self.item, "qty": 1100, "rate": 390, "warehouse": self.warehouse}],
			}
		).insert()
		order.submit()
		frappe.db.set_value("Loading Slip", self.slip, "purchase_order", order.name)
		receipt = frappe.get_doc("Purchase Receipt", self.confirm_both()["purchase_receipt"])
		self.assertEqual(
			{(r.rate, r.purchase_order, r.purchase_order_item) for r in receipt.items},
			{(390.0, order.name, order.items[0].name)},
		)

	def test_cancelling_the_receipt_reopens_the_slip(self):
		name = self.confirm_both()["purchase_receipt"]
		frappe.get_doc("Purchase Receipt", name).cancel()
		self.assertEqual((self.slip_value("status"), self.slip_value("purchase_receipt")), ("Receiving", None))
		self.assertFalse(self.roll_status())
		again = make_receipt(self.slip)
		self.assertNotEqual(again, name)
		self.assertEqual(self.roll_status(), "In Store")

	def test_a_pack_station_user_can_complete_a_receipt_without_buying_rights(self):
		frappe.set_user(roll_setup.user_with_role("Pack Station User"))
		result = self.confirm_both()
		self.assertIsNone(result["receipt_error"])
		self.assertTrue(result["purchase_receipt"])

	def receive_then_cancel(self):
		name = self.confirm_both()["purchase_receipt"]
		frappe.get_doc("Purchase Receipt", name).cancel()
		return name

	def amend(self, name):
		amended = frappe.copy_doc(frappe.get_doc("Purchase Receipt", name))
		amended.amended_from = name
		amended.docstatus = 0
		for row, batch in zip(amended.items, ("26KFO00001", "26KFO00002"), strict=True):
			row.update({"use_serial_batch_fields": 1, "batch_no": batch, "serial_and_batch_bundle": None})
		return amended.insert()

	def stock(self):
		return get_batch_qty("26KFO00001", self.warehouse)

	def test_an_amended_receipt_takes_the_slip_back(self):
		amended = self.amend(self.receive_then_cancel())
		amended.submit()
		self.assertEqual(
			(self.slip_value("status"), self.slip_value("purchase_receipt")), ("Received", amended.name)
		)
		self.assertEqual(self.roll_status(), "In Store")
		self.assertEqual(make_receipt(self.slip), amended.name)
		self.assertEqual(self.stock(), 509.0)

	def test_a_roll_cannot_be_received_twice_through_an_amendment(self):
		draft = self.amend(self.receive_then_cancel())
		make_receipt(self.slip)
		with self.assertRaises(ValidationError):
			draft.submit()

	def test_make_receipt_refuses_rolls_another_receipt_holds(self):
		amended = self.amend(self.receive_then_cancel())
		amended.submit()
		frappe.db.set_value("Loading Slip", self.slip, "purchase_receipt", None)
		with self.assertRaisesRegex(ValidationError, amended.name):
			make_receipt(self.slip)

	def test_a_return_of_a_received_roll_is_allowed(self):
		from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_return

		name = self.confirm_both()["purchase_receipt"]
		make_purchase_return(name).insert().submit()
		self.assertEqual(self.slip_value("purchase_receipt"), name)
