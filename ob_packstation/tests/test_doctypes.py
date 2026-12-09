import frappe
from frappe.exceptions import DuplicateEntryError, ValidationError
from frappe.tests import IntegrationTestCase

from ob_packstation.tests.site_settings import use_default_settings


class TestDoctypes(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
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
					{"sequence": index + 1, "weight_grams": weight} for index, weight in enumerate(weights)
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
		for field, value in (
			("packs_per_carton", 0),
			("target_weight_grams", 0),
			("tolerance_grams", -1),
			("items_per_pack", 0),
			("items_per_pack", -5),
		):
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
		for field, value in (
			("target_weight_grams", 400),
			("is_partial", 1),
			("item", self.item + "x"),
			("station", "T2"),
		):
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
		for field in (
			"carton_code",
			"station",
			"item",
			"pack_count",
			"total_weight_grams",
			"target_weight_grams",
			"tolerance_grams",
			"is_partial",
			"closed_at",
			"received_at",
			"reprint_count",
			"packs",
			"items_per_pack",
			"qty",
		):
			self.assertTrue(meta.get_field(field).read_only, field)
		self.assertTrue(meta.track_changes)
		self.assertTrue(frappe.get_meta("Pack Station").track_changes)
		for field in ("sequence", "weight_grams", "weighed_at"):
			self.assertTrue(frappe.get_meta("Carton Pack").get_field(field).read_only, field)

	def test_station_items_per_pack_defaults_to_one(self):
		self.assertEqual(self.station.items_per_pack, 1)
		self.assertEqual(frappe.get_meta("Pack Station").get_field("items_per_pack").default, "1")

	def test_carton_quantity_defaults_to_packs_times_items_per_pack(self):
		carton = self.make_carton("T1-0010", [500] * 10, items_per_pack=100).insert()
		self.assertEqual(carton.qty, 1000)
		self.assertEqual(self.make_carton("T1-0011", [500] * 3).insert().qty, 3)

	def test_carton_quantity_must_match_packs_times_items_per_pack(self):
		with self.assertRaises(ValidationError):
			self.make_carton("T1-0012", [500] * 3, items_per_pack=100, qty=301).insert()
		with self.assertRaises(ValidationError):
			self.make_carton("T1-0013", [500] * 3, items_per_pack=0, qty=0).insert()

	def test_desk_save_cannot_change_quantity_or_items_per_pack(self):
		self.make_carton("T1-0014", [500] * 3, items_per_pack=100).insert()
		for changes in ({"qty": 400}, {"items_per_pack": 50, "qty": 150}):
			carton = frappe.get_doc("Carton", "T1-0014")
			carton.update(changes)
			with self.assertRaises(ValidationError):
				carton.save()
		self.assertEqual(frappe.db.get_value("Carton", "T1-0014", ["items_per_pack", "qty"]), (100, 300))

	def test_migration_fills_items_per_pack_and_quantity_of_old_records(self):
		from ob_packstation.patches.set_carton_quantities import execute

		self.make_carton("T1-0015", [500] * 4).insert()
		frappe.db.sql("update `tabCarton` set items_per_pack = 0, qty = 0 where name = 'T1-0015'")
		frappe.db.sql("update `tabPack Station` set items_per_pack = 0 where name = 'T1'")
		execute()
		self.assertEqual(frappe.db.get_value("Carton", "T1-0015", ["items_per_pack", "qty"]), (1, 4))
		self.assertEqual(frappe.db.get_value("Pack Station", "T1", "items_per_pack"), 1)
		carton = frappe.get_doc("Carton", "T1-0015")
		carton.status = "Voided"
		carton.save()

	def station_with_row(self, **values):
		row = {
			"item": self.other_item(),
			"target_weight_grams": 4500,
			"tolerance_grams": 100,
			"packs_per_carton": 6,
			"items_per_pack": 24,
		}
		row.update(values)
		station = frappe.get_doc("Pack Station", "T1")
		station.append("items", row)
		return station

	def other_item(self, index=0):
		return frappe.get_all("Item", filters={"name": ["!=", self.item]}, limit=index + 1, pluck="name")[
			index
		]

	def test_station_items_are_a_child_table_of_item_settings(self):
		station = self.station_with_row()
		station.save()
		station.reload()
		self.assertEqual(len(station.items), 1)
		row = station.items[0]
		self.assertEqual(
			(row.target_weight_grams, row.tolerance_grams, row.packs_per_carton, row.items_per_pack),
			(4500, 100, 6, 24),
		)
		self.assertEqual(row.enabled, 1)
		meta = frappe.get_meta("Pack Station Item")
		self.assertTrue(meta.istable)
		self.assertEqual(meta.get_field("item").options, "Item")
		self.assertEqual(frappe.get_meta("Pack Station").get_field("items").options, "Pack Station Item")

	def test_station_item_rows_are_validated_like_the_station_settings(self):
		for values in (
			{"target_weight_grams": 0},
			{"target_weight_grams": -5},
			{"tolerance_grams": 0},
			{"tolerance_grams": -1},
			{"tolerance_grams": 4500},
			{"tolerance_grams": 5000},
			{"items_per_pack": 0},
			{"packs_per_carton": 0},
			{"packs_per_carton": -2},
		):
			with self.assertRaises(ValidationError, msg=str(values)):
				self.station_with_row(**values).save()
			self.assertFalse(frappe.get_all("Pack Station Item", filters={"parent": "T1"}))

	def test_an_item_is_listed_once_per_station(self):
		station = self.station_with_row()
		station.append("items", dict(station.items[0].as_dict(), name=None, idx=None))
		with self.assertRaises(ValidationError):
			station.save()
		with self.assertRaises(ValidationError):
			self.station_with_row(item=self.item).save()

	def test_a_station_item_must_exist(self):
		with self.assertRaises(ValidationError):
			self.station_with_row(item="NO-SUCH-ITEM-T16").save()

	def test_the_same_item_may_be_listed_on_two_stations(self):
		self.station_with_row().save()
		second = frappe.get_doc(
			{
				"doctype": "Pack Station",
				"station_code": "T4",
				"item": self.item,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 12,
				"items": [
					{
						"item": self.other_item(),
						"target_weight_grams": 400,
						"tolerance_grams": 5,
						"packs_per_carton": 8,
						"items_per_pack": 1,
					}
				],
			}
		).insert()
		self.assertEqual(len(second.items), 1)

	def test_default_item_tolerance_is_validated_like_the_rows(self):
		for tolerance in (0, 500, 600):
			self.station.reload()
			self.station.tolerance_grams = tolerance
			with self.assertRaises(ValidationError, msg=str(tolerance)):
				self.station.save()
		self.station.reload()
		self.station.tolerance_grams = 499
		self.station.save()

	def test_label_and_snapshot_fields_are_read_only(self):
		meta = frappe.get_meta("Carton")
		for field in (
			"label_status",
			"label_printed_at",
			"label_skipped_by",
			"label_skip_reason",
			"packs_per_carton",
		):
			self.assertTrue(meta.get_field(field).read_only, field)
		self.assertEqual(
			meta.get_field("label_status").options.split("\n"), ["Pending", "Printed", "Skipped"]
		)
		self.assertEqual(meta.get_field("label_skipped_by").options, "Pack Operator")

	def test_new_carton_label_defaults_to_pending(self):
		self.assertEqual(self.make_carton("T1-0020", [500]).insert().label_status, "Pending")

	def test_desk_save_cannot_change_a_recorded_label_or_the_snapshot(self):
		self.make_carton(
			"T1-0021",
			[500],
			label_status="Printed",
			label_printed_at="2026-12-08 10:00:00",
			packs_per_carton=12,
		).insert()
		for field, value in (
			("label_status", "Skipped"),
			("label_status", "Pending"),
			("label_printed_at", "2026-12-08 11:00:00"),
			("label_skip_reason", "changed"),
			("packs_per_carton", 6),
		):
			carton = frappe.get_doc("Carton", "T1-0021")
			carton.set(field, value)
			with self.assertRaises(ValidationError, msg=field):
				carton.save()
