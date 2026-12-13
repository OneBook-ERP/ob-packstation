import frappe
from frappe.exceptions import ValidationError
from frappe.tests import IntegrationTestCase

from ob_packstation.loading_slip import create_from_slip
from ob_packstation.tests import roll_setup
from ob_packstation.tests.roll_setup import slip_data
from ob_packstation.tests.site_settings import use_default_settings


class TestLoadingSlip(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		use_default_settings(self)
		self.item = roll_setup.foil_item()
		self.supplier = roll_setup.foil_supplier()

	def create(self, data=None, **values):
		return frappe.get_doc(
			"Loading Slip", create_from_slip(data or slip_data(), self.supplier, **values)
		)

	def assert_nothing_created(self, data):
		with self.assertRaises(ValidationError):
			create_from_slip(data, self.supplier)
		self.assertFalse(frappe.db.exists("Loading Slip", {"slip_no": data["slip_no"]}))

	def test_import_creates_one_expected_row_per_roll_with_its_item(self):
		slip = self.create(rate_per_kg=402.25)
		self.assertEqual(slip.status, "Expected")
		self.assertEqual(
			[(r.batch_no, r.item, r.status) for r in slip.rolls],
			[("26KFO00001", self.item, "Expected"), ("26KFO00002", self.item, "Expected")],
		)
		self.assertEqual(slip.rolls[1].supplier_net_kg, 557.4)

	def test_the_same_slip_number_for_a_supplier_is_refused(self):
		self.create()
		with self.assertRaises(ValidationError):
			create_from_slip(slip_data(batches=("26KFO00009",)), self.supplier)

	def test_a_batch_already_on_another_slip_is_refused(self):
		self.create()
		self.assert_nothing_created(slip_data("4000000002", batches=("26kfo00001",)))

	def test_a_batch_that_already_exists_is_refused(self):
		frappe.get_doc({"doctype": "Batch", "item": self.item, "batch_id": "26KFO00001"}).insert()
		self.assert_nothing_created(slip_data())

	def test_unknown_section_codes_are_all_named_and_nothing_is_created(self):
		data = slip_data(section_code="SEC-UNKNOWN")
		data["rolls"][1]["section_code"] = "SEC-OTHER"
		with self.assertRaisesRegex(ValidationError, "SEC-OTHER.*SEC-UNKNOWN"):
			create_from_slip(data, self.supplier)
		self.assertFalse(frappe.db.exists("Loading Slip", {"slip_no": data["slip_no"]}))

	def test_a_disabled_item_is_not_matched(self):
		frappe.db.set_value("Item", self.item, "disabled", 1)
		self.assert_nothing_created(slip_data())

	def test_an_item_without_batch_tracking_is_refused(self):
		frappe.db.set_value("Item", self.item, "has_batch_no", 0)
		self.assert_nothing_created(slip_data())

	def test_a_received_row_cannot_be_rewritten_or_removed(self):
		slip = self.create()
		frappe.db.set_value("Loading Slip Roll", slip.rolls[0].name, "status", "Received")
		slip.reload()
		slip.rolls[0].supplier_net_kg = 1
		with self.assertRaises(ValidationError):
			slip.save()
		slip.reload()
		slip.rolls.pop(0)
		with self.assertRaises(ValidationError):
			slip.save()
		with self.assertRaises(ValidationError):
			frappe.delete_doc("Loading Slip", slip.name)

	def test_only_managers_may_import(self):
		frappe.set_user(roll_setup.user_with_role("Pack Station User"))
		with self.assertRaises(frappe.PermissionError):
			create_from_slip(slip_data(), self.supplier)

	def test_invoice_quantity_that_differs_from_the_slip_warns(self):
		slip = self.create()
		frappe.clear_messages()
		slip.invoice_qty_kg = 1000
		slip.save()
		warning = " ".join(str(m) for m in frappe.message_log)
		self.assertIn("1000", warning)
		self.assertIn("1066.4", warning)
