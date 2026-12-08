import frappe
from frappe.exceptions import DuplicateEntryError, ValidationError
from frappe.tests import IntegrationTestCase


class TestDoctypes(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.item = frappe.get_all("Item", limit=1, pluck="name")[0]
		self.station = frappe.get_doc(
			{
				"doctype": "Pack Station",
				"station_code": "T1",
				"item": self.item,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 12,
				"enabled": 1,
			}
		).insert()

	def make_carton(self, carton_code, weights, **overrides):
		carton = frappe.get_doc(
			{
				"doctype": "Carton",
				"carton_code": carton_code,
				"station": self.station.name,
				"item": self.item,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"pack_count": len(weights),
				"total_weight_grams": sum(weights),
				"status": "Closed",
				"packs": [
					{"sequence": index + 1, "weight_grams": weight}
					for index, weight in enumerate(weights)
				],
			}
		)
		carton.update(overrides)
		return carton

	def test_carton_code_is_unique(self):
		self.make_carton("T1-0001", [500, 501]).insert()
		with self.assertRaises(DuplicateEntryError):
			self.make_carton("T1-0001", [500]).insert()

	def test_carton_name_is_carton_code(self):
		carton = self.make_carton("T1-0002", [500]).insert()
		self.assertEqual(carton.name, "T1-0002")

	def test_carton_totals_match_packs(self):
		carton = self.make_carton("T1-0003", [500, 502, 499]).insert()
		self.assertEqual(carton.total_weight_grams, 1501)
		self.assertEqual(carton.pack_count, 3)

	def test_mismatched_total_is_rejected(self):
		with self.assertRaises(ValidationError):
			self.make_carton("T1-0004", [500, 502], total_weight_grams=999).insert()

	def test_mismatched_pack_count_is_rejected(self):
		with self.assertRaises(ValidationError):
			self.make_carton("T1-0005", [500, 502], pack_count=5).insert()
