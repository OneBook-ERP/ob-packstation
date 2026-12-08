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

	def test_station_needs_positive_pack_target_and_count(self):
		for field, value in (("packs_per_carton", 0), ("target_weight_grams", 0), ("tolerance_grams", -1)):
			self.station.reload()
			self.station.set(field, value)
			with self.assertRaises(ValidationError):
				self.station.save()

	def test_station_code_cannot_change(self):
		station = frappe.get_doc("Pack Station", "T1")
		station.station_code = "T9"
		with self.assertRaises(ValidationError):
			station.save()

	def test_api_user_is_unique_across_stations(self):
		self.station.api_user = "Administrator"
		self.station.save()
		duplicate = frappe.get_doc(
			{
				"doctype": "Pack Station",
				"station_code": "T2",
				"item": self.item,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 12,
				"api_user": "Administrator",
			}
		)
		with self.assertRaises(ValidationError):
			duplicate.insert()

	def test_stations_without_api_user_can_coexist(self):
		second = frappe.get_doc(
			{
				"doctype": "Pack Station",
				"station_code": "T3",
				"item": self.item,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 12,
			}
		)
		second.insert()
		self.assertTrue(frappe.db.exists("Pack Station", "T3"))

	def test_carton_needs_contiguous_sequences(self):
		carton = self.make_carton("T1-0006", [500, 502])
		carton.packs[1].sequence = 4
		with self.assertRaises(ValidationError):
			carton.insert()

	def test_desk_save_cannot_change_a_pack_weight_consistently(self):
		self.make_carton("T1-0007", [500, 502]).insert()
		carton = frappe.get_doc("Carton", "T1-0007")
		carton.packs[0].weight_grams = 600
		carton.total_weight_grams = 1102
		with self.assertRaises(ValidationError):
			carton.save()
		self.assertEqual(frappe.db.get_value("Carton", "T1-0007", "total_weight_grams"), 1002)

	def test_desk_save_cannot_change_proof_fields(self):
		self.make_carton("T1-0008", [500, 502]).insert()
		for field, value in (("target_weight_grams", 400), ("is_partial", 1), ("item", self.item + "x"), ("station", "T2")):
			carton = frappe.get_doc("Carton", "T1-0008")
			carton.set(field, value)
			with self.assertRaises(ValidationError):
				carton.save()

	def test_desk_save_can_still_void_a_carton(self):
		self.make_carton("T1-0009", [500]).insert()
		carton = frappe.get_doc("Carton", "T1-0009")
		carton.status = "Voided"
		carton.save()
		self.assertEqual(frappe.db.get_value("Carton", "T1-0009", "status"), "Voided")

	def test_no_role_can_delete_carton_or_station(self):
		for doctype in ("Carton", "Pack Station"):
			self.assertFalse([row for row in frappe.get_meta(doctype).permissions if row.delete])

	def test_proof_fields_are_read_only_and_tracked(self):
		meta = frappe.get_meta("Carton")
		for field in ("carton_code", "station", "item", "pack_count", "total_weight_grams", "target_weight_grams",
			"tolerance_grams", "is_partial", "closed_at", "received_at", "reprint_count", "packs"):
			self.assertTrue(meta.get_field(field).read_only, field)
		self.assertTrue(meta.track_changes)
		self.assertTrue(frappe.get_meta("Pack Station").track_changes)
		for field in ("sequence", "weight_grams", "weighed_at"):
			self.assertTrue(frappe.get_meta("Carton Pack").get_field(field).read_only, field)
