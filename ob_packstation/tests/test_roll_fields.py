import frappe
from erpnext.stock.doctype.batch.batch import get_batch_qty
from frappe.exceptions import ValidationError
from frappe.tests import IntegrationTestCase

from ob_packstation.roll_fields import setup_roll_fields
from ob_packstation.roll_weights import claim_days, receipt_tolerance_kg
from ob_packstation.tests import roll_setup
from ob_packstation.tests.site_settings import use_default_settings


class TestRollFields(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		self.item = roll_setup.foil_item()
		self.supplier = roll_setup.foil_supplier()

	def new_batch(self, batch_id=None, **values):
		return frappe.get_doc(
			{
				"doctype": "Batch",
				"item": self.item,
				"batch_id": batch_id or f"T-{frappe.generate_hash(length=10)}",
				**values,
			}
		).insert()

	def test_batch_has_the_roll_fields(self):
		meta = frappe.get_meta("Batch")
		for field in ("roll_status", "supplier_net_kg", "our_net_kg", "receipt_variance_kg", "claim_by"):
			self.assertTrue(meta.has_field(field), field)

	def test_setup_is_idempotent(self):
		setup_roll_fields()
		setup_roll_fields()
		self.assertEqual(frappe.db.count("Custom Field", {"dt": "Batch", "fieldname": "our_net_kg"}), 1)

	def test_unsaved_settings_read_as_the_defaults(self):
		self.assertEqual((receipt_tolerance_kg(), claim_days()), (2.0, 3))

	def test_variance_flag_and_claim_date(self):
		batch = self.new_batch(supplier_net_kg=509, our_net_kg=509.9, received_on="2026-12-01 10:00:00")
		self.assertEqual((batch.receipt_variance_kg, batch.receipt_flagged), (0.9, 0))
		self.assertEqual(str(batch.claim_by), "2026-12-04")
		short = self.new_batch(supplier_net_kg=509, our_net_kg=505, received_on="2026-12-01 10:00:00")
		self.assertEqual((short.receipt_variance_kg, short.receipt_flagged), (-4.0, 1))

	def test_a_recorded_weight_needs_a_reason_to_change(self):
		batch = self.new_batch(supplier_net_kg=509, our_net_kg=509.9)
		batch.our_net_kg = 500
		with self.assertRaises(ValidationError):
			batch.save()
		batch.reload()
		batch.our_net_kg = 500
		batch.weight_change_reason = "re-weighed"
		batch.save()
		# the reason covers one change, not every later one
		batch.reload()
		batch.our_net_kg = 490
		with self.assertRaises(ValidationError):
			batch.save()

	def test_a_batch_received_by_id_holds_the_supplier_net(self):
		# the spike: a Batch made first, then received through a plain Purchase Receipt row
		warehouse = roll_setup.store_warehouse()
		batch = self.new_batch(batch_id="ROLL-TEST-0001")
		receipt = frappe.get_doc(
			{
				"doctype": "Purchase Receipt",
				"supplier": self.supplier,
				"company": roll_setup.company(),
				"items": [
					{
						"item_code": self.item,
						"qty": 509,
						"rate": 400,
						"warehouse": warehouse,
						"use_serial_batch_fields": 1,
						"batch_no": batch.name,
					}
				],
			}
		).insert()
		receipt.submit()
		self.assertEqual(get_batch_qty(batch.name, warehouse, self.item), 509)
