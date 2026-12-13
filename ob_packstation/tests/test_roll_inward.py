from unittest.mock import patch

import frappe
from frappe.exceptions import ValidationError
from frappe.tests import IntegrationTestCase

from ob_packstation.loading_slip import add_roll, create_from_slip
from ob_packstation.roll_inward import UnusualWeight, confirm_roll, mark_missing, scan_roll
from ob_packstation.tests import roll_setup
from ob_packstation.tests.roll_setup import slip_data
from ob_packstation.tests.site_settings import use_default_settings


class TestRollInward(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		use_default_settings(self)
		self.item = roll_setup.foil_item()
		self.supplier = roll_setup.foil_supplier()
		self.warehouse = roll_setup.store_warehouse()
		self.slip = create_from_slip(slip_data(), self.supplier, rate_per_kg=402.25)

	def status(self, batch_no):
		return frappe.db.get_value("Loading Slip Roll", {"parent": self.slip, "batch_no": batch_no}, "status")

	def test_scan_finds_the_expected_roll_even_inside_a_longer_barcode(self):
		for code in ("26KFO00001", " 26kfo00001 ", "BDL:26KFO00001;WT:509"):
			found = scan_roll(code)
			self.assertEqual((found["batch_no"], found["loading_slip"]), ("26KFO00001", self.slip))
		self.assertEqual((found["supplier_net_kg"], found["pending"], found["total"]), (509.0, 2, 2))

	def test_scan_of_an_unknown_or_ambiguous_code_is_refused(self):
		for code in ("26KFO99999", "", "   ", "26KFO00001 26KFO00002"):
			with self.assertRaises(ValidationError):
				scan_roll(code)

	def test_confirm_creates_the_batch_with_both_weights(self):
		result = confirm_roll(self.slip, "26KFO00001", "511.400", "509.900", lot_no="LOT1")
		batch = frappe.get_doc("Batch", "26KFO00001")
		self.assertEqual(
			(batch.supplier_net_kg, batch.our_gross_kg, batch.our_net_kg, batch.lot_no, batch.supplier),
			(509.0, 511.4, 509.9, "LOT1", self.supplier),
		)
		self.assertEqual((result["variance_kg"], result["flagged"], result["pending"]), (0.9, 0, 1))
		self.assertEqual((batch.received_by, batch.loading_slip), (frappe.session.user, self.slip))
		self.assertEqual(self.status("26KFO00001"), "Received")
		status, received_on = frappe.db.get_value("Loading Slip", self.slip, ["status", "received_on"])
		self.assertEqual(status, "Receiving")
		self.assertTrue(received_on)

	def test_bad_weights_are_refused(self):
		for gross, net in (
			("0", "0"),
			("-1", "509"),
			("511,4", "509"),
			("abc", "509"),
			("", "509"),
			("nan", "509"),
			("509", "511"),
		):
			with self.assertRaises(ValidationError, msg=f"{gross} / {net}"):
				confirm_roll(self.slip, "26KFO00001", gross, net)
		self.assertFalse(frappe.db.exists("Batch", "26KFO00001"))

	def test_a_weight_far_from_the_supplier_needs_confirmation(self):
		with self.assertRaises(UnusualWeight):
			confirm_roll(self.slip, "26KFO00001", "52.0", "51.14")
		self.assertFalse(frappe.db.exists("Batch", "26KFO00001"))
		result = confirm_roll(self.slip, "26KFO00001", "52.0", "51.14", confirm_unusual=1)
		self.assertEqual(result["flagged"], 1)

	def test_a_roll_is_confirmed_once(self):
		confirm_roll(self.slip, "26KFO00001", "511.4", "509.9")
		with self.assertRaises(ValidationError):
			confirm_roll(self.slip, "26KFO00001", "511.4", "509.9")
		self.assertEqual(scan_roll("26KFO00001")["status"], "Received")

	def test_a_user_without_a_pack_station_role_cannot_receive(self):
		frappe.set_user(roll_setup.user_with_role("Stock User"))
		for call in (lambda: scan_roll("26KFO00001"), lambda: confirm_roll(self.slip, "26KFO00001", 511, 509)):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_mark_missing_needs_a_reason_and_a_manager(self):
		with self.assertRaises(ValidationError):
			mark_missing(self.slip, "26KFO00002", "  ")
		frappe.set_user(roll_setup.user_with_role("Pack Station User"))
		with self.assertRaises(frappe.PermissionError):
			mark_missing(self.slip, "26KFO00002", "not on the truck")
		frappe.set_user("Administrator")
		self.assertEqual(mark_missing(self.slip, "26KFO00002", "not on the truck")["pending"], 1)
		self.assertEqual(self.status("26KFO00002"), "Missing")
		with self.assertRaises(ValidationError):
			confirm_roll(self.slip, "26KFO00002", "560", "557.4")

	def test_an_added_roll_is_marked_and_can_be_confirmed(self):
		with self.assertRaises(ValidationError):
			add_roll(self.slip, "26KFO00003", self.item, "446.2", "")
		add_roll(self.slip, "26KFO00003", self.item, "446.2", "on the truck, not on the slip")
		row = frappe.db.get_value(
			"Loading Slip Roll", {"parent": self.slip, "batch_no": "26KFO00003"}, ["added_manually", "note"]
		)
		self.assertEqual(row, (1, "on the truck, not on the slip"))
		self.assertEqual(confirm_roll(self.slip, "26KFO00003", "448", "446.2")["pending"], 2)

	def test_the_screen_is_open_to_the_receiving_roles(self):
		page = frappe.get_doc("Page", "roll-inward")
		self.assertEqual(
			{row.role for row in page.roles}, {"Pack Station Manager", "Pack Station User", "System Manager"}
		)

	def test_a_floor_user_gets_the_tolerance_with_the_scan(self):
		frappe.set_user(roll_setup.user_with_role("Pack Station User"))
		self.assertEqual(scan_roll("26KFO00001")["tolerance_kg"], 2.0)

	def test_the_last_roll_is_counted_from_the_locked_slip(self):
		# A plain count can read a snapshot taken before another user's confirm committed.
		confirm_roll(self.slip, "26KFO00001", "511.4", "509.9")
		with patch("ob_packstation.roll_inward.pending", return_value=1):
			result = confirm_roll(self.slip, "26KFO00002", "560", "557.4")
		self.assertEqual(result["pending"], 0)
		self.assertTrue(result["purchase_receipt"])

	def test_a_missing_roll_can_arrive_on_a_later_slip(self):
		mark_missing(self.slip, "26KFO00002", "not on the truck")
		later = create_from_slip(
			slip_data(slip_no="4000000002", batches=("26KFO00002",)), self.supplier, rate_per_kg=402.25
		)
		self.assertEqual(scan_roll("26KFO00002")["loading_slip"], later)
		self.assertEqual(confirm_roll(later, "26KFO00002", "511.4", "509.9")["pending"], 0)
