import frappe
from frappe.desk.query_report import run
from frappe.exceptions import ValidationError
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, now_datetime, today

from ob_packstation.roll_fields import CLAIM_NOTIFICATION, setup_roll_fields
from ob_packstation.roll_inward import mark_claim_reported
from ob_packstation.tests import roll_setup
from ob_packstation.tests.site_settings import use_default_settings

REPORT = "Roll Receipt Variance"


class TestRollVariance(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		use_default_settings(self)
		self.item = roll_setup.foil_item()
		self.supplier = roll_setup.foil_supplier()
		self.ok = self.new_batch(509.9)
		self.short = self.new_batch(505)

	def new_batch(self, ours, received_on=None):
		return frappe.get_doc(
			{
				"doctype": "Batch",
				"item": self.item,
				"batch_id": f"T-{frappe.generate_hash(length=10)}",
				"supplier": self.supplier,
				"supplier_net_kg": 509,
				"our_net_kg": ours,
				"received_on": received_on or now_datetime(),
			}
		).insert()

	def rows(self, **filters):
		"""This test's rows by batch (the site may hold other rolls)."""
		result = run(REPORT, filters={"supplier": self.supplier, **filters})["result"]
		mine = {self.ok.name, self.short.name, *self.extra}
		return {row["batch"]: row for row in result if row["batch"] in mine}

	extra = ()

	def test_report_lists_rolls_with_variance_and_days_left(self):
		rows = self.rows()
		self.assertEqual(
			(rows[self.ok.name]["variance_kg"], rows[self.ok.name]["flagged"]), (0.9, 0)
		)
		short = rows[self.short.name]
		self.assertEqual(
			(short["supplier_net_kg"], short["our_net_kg"], short["variance_kg"], short["flagged"]),
			(509.0, 505.0, -4.0, 1),
		)
		self.assertEqual((str(short["claim_by"]), short["days_left"]), (add_days(today(), 3), 3))

	def test_open_claims_only_leaves_flagged_unreported_rolls_in_window(self):
		late = self.new_batch(505, received_on=add_days(now_datetime(), -10))
		self.extra = (late.name,)
		self.assertIn(late.name, self.rows())
		self.assertEqual(set(self.rows(open_claims_only=1)), {self.short.name})

	def test_marking_a_claim_reported_removes_it_from_open(self):
		frappe.set_user(roll_setup.user_with_role("Pack Station User"))
		with self.assertRaises(frappe.PermissionError):
			mark_claim_reported(self.short.name)
		frappe.set_user("Administrator")
		with self.assertRaises(ValidationError):
			mark_claim_reported(self.short.name, add_days(today(), 1))
		mark_claim_reported(self.short.name)
		self.assertEqual(self.rows(open_claims_only=1), {})
		self.assertEqual(str(self.rows()[self.short.name]["claim_reported_on"]), today())

	def test_a_pack_station_user_can_run_the_report(self):
		frappe.set_user(roll_setup.user_with_role("Pack Station User"))
		self.assertIn(self.short.name, self.rows())

	def test_the_claim_notification_exists_once(self):
		setup_roll_fields()
		setup_roll_fields()
		self.assertEqual(frappe.db.count("Notification", {"name": CLAIM_NOTIFICATION}), 1)
		alert = frappe.get_doc("Notification", CLAIM_NOTIFICATION)
		self.assertEqual(
			(alert.document_type, alert.event, alert.date_changed, alert.days_in_advance, alert.channel),
			("Batch", "Days Before", "claim_by", 1, "System Notification"),
		)
		self.assertEqual([row.receiver_by_role for row in alert.recipients], ["Pack Station Manager"])

	def test_the_reminder_picks_the_flagged_roll_a_day_before_the_window_closes(self):
		due = self.new_batch(505, received_on=add_days(now_datetime(), -2))
		fine = self.new_batch(509.5, received_on=add_days(now_datetime(), -2))
		picked = lambda: {d.name for d in frappe.get_doc("Notification", CLAIM_NOTIFICATION).get_documents_for_today()}
		self.assertIn(due.name, picked())
		self.assertNotIn(fine.name, picked())
		mark_claim_reported(due.name)
		self.assertNotIn(due.name, picked())
