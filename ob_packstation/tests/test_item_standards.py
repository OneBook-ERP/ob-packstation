import frappe
from frappe.exceptions import ValidationError
from frappe.tests import IntegrationTestCase

from ob_packstation.item_standards import box_tolerance_problem, weighing_standards
from ob_packstation.shift_run import get_io_ratio
from ob_packstation.tests.site_settings import SETTINGS, use_default_settings


class TestItemStandards(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		self.item, self.other = frappe.get_all("Item", limit=2, pluck="name")
		self.station = frappe.get_doc(
			{
				"doctype": "Pack Station",
				"station_code": "TIS1",
				"item": self.item,
				"target_weight_grams": 1000,
				"tolerance_grams": 20,
				"packs_per_carton": 2,
				"items_per_pack": 24,
			}
		).insert()

	def save_settings(self, rows=(), **values):
		settings = frappe.get_doc(SETTINGS)
		settings.set("item_standards", [])
		for row in rows:
			settings.append("item_standards", {"item": self.item, **row})
		settings.update(values)
		settings.save()
		return settings

	def test_an_item_without_a_standard_gets_box_weigh_off_and_the_site_hold_defaults(self):
		self.assertEqual(
			weighing_standards([self.item]),
			{
				self.item: {
					"packing_weight_grams": 0,
					"box_tolerance_grams": 0,
					"pack_hold_seconds": 10,
					"box_hold_seconds": 3,
				}
			},
		)

	def test_blank_holds_on_a_standard_fall_back_to_the_site_defaults(self):
		self.save_settings(
			[
				{"pack_hold_seconds": 0, "box_hold_seconds": 0},
				{"item": self.other, "pack_hold_seconds": 12, "box_hold_seconds": 2},
			],
			default_pack_hold_seconds=8,
			default_box_hold_seconds=4,
		)
		found = weighing_standards([self.item, self.other])
		self.assertEqual((found[self.item]["pack_hold_seconds"], found[self.item]["box_hold_seconds"]), (8, 4))
		self.assertEqual(
			(found[self.other]["pack_hold_seconds"], found[self.other]["box_hold_seconds"]), (12, 2)
		)

	def test_unset_site_defaults_read_as_ten_and_three(self):
		for field in ("default_pack_hold_seconds", "default_box_hold_seconds"):
			frappe.db.set_single_value(SETTINGS, field, None)
		found = weighing_standards([self.item])[self.item]
		self.assertEqual((found["pack_hold_seconds"], found["box_hold_seconds"]), (10, 3))

	def test_hold_limits_are_enforced(self):
		with self.assertRaises(ValidationError):
			self.save_settings([{"pack_hold_seconds": 61}])
		with self.assertRaises(ValidationError):
			self.save_settings([{"box_hold_seconds": 31}])
		self.save_settings([{"pack_hold_seconds": 0, "box_hold_seconds": 0}])
		self.save_settings([{"pack_hold_seconds": 60, "box_hold_seconds": 30}])
		with self.assertRaises(ValidationError):
			self.save_settings(default_pack_hold_seconds=61)
		with self.assertRaises(ValidationError):
			self.save_settings(default_box_hold_seconds=31)

	def test_packing_weight_out_of_range_is_refused(self):
		for weight in (-1, 20001):
			with self.assertRaises(ValidationError):
				self.save_settings([{"packing_weight_grams": weight}])
		self.save_settings([{"packing_weight_grams": 20000}])

	def test_box_tolerance_between_one_and_nine_grams_is_refused(self):
		with self.assertRaises(ValidationError):
			self.save_settings([{"box_tolerance_grams": 5}])
		with self.assertRaises(ValidationError):
			self.save_settings([{"box_tolerance_grams": 2001}])
		self.save_settings([{"box_tolerance_grams": 0}])
		self.save_settings([{"box_tolerance_grams": 10}])

	def test_box_tolerance_problem_names_the_limit(self):
		self.assertIsNone(box_tolerance_problem(0, 1000, 20))
		self.assertIsNone(box_tolerance_problem(979, 1000, 20))
		self.assertIn("980", box_tolerance_problem(980, 1000, 20))

	def test_box_tolerance_must_be_below_the_lightest_accepted_pack_on_every_station(self):
		with self.assertRaises(ValidationError):
			self.save_settings([{"box_tolerance_grams": 980}])
		self.save_settings([{"box_tolerance_grams": 979}])
		# A Pack Station save is checked against the stored standards too.
		station = frappe.get_doc("Pack Station", self.station.name)
		station.tolerance_grams = 30
		with self.assertRaises(ValidationError):
			station.save()
		station.reload()
		station.tolerance_grams = 20
		station.save()

	def test_a_station_row_is_checked_and_disabled_ones_are_skipped(self):
		station = frappe.get_doc("Pack Station", self.station.name)
		station.append(
			"items",
			{
				"item": self.other,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"items_per_pack": 24,
				"packs_per_carton": 2,
				"enabled": 0,
			},
		)
		station.save()
		rows = [{"item": self.other, "box_tolerance_grams": 495}]
		self.save_settings(rows)
		station.reload()
		station.items[0].enabled = 1
		with self.assertRaises(ValidationError):
			station.save()
		station.reload()
		station.items[0].enabled = 0
		station.save()

	def test_a_disabled_station_is_skipped(self):
		frappe.db.set_value("Pack Station", self.station.name, "enabled", 0)
		self.save_settings([{"box_tolerance_grams": 980}])

	def test_ratio_may_be_blank_and_then_follows_the_default_ratio(self):
		self.save_settings([{"ratio": 0}])
		self.assertEqual(get_io_ratio(self.item), 1.15)
		self.save_settings([{"ratio": 1.3}])
		self.assertEqual(get_io_ratio(self.item), 1.3)
		with self.assertRaises(ValidationError):
			self.save_settings([{"ratio": 0.5}])
