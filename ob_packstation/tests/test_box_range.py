"""A fixed box limit: a minimum and a maximum box weight per item."""

import frappe
from frappe.tests import IntegrationTestCase

from ob_packstation.api import box_notes, item_config
from ob_packstation.item_standards import weighing_standards
from ob_packstation.tests import test_item_standards as base


class TestBoxRange(IntegrationTestCase):
	setUp = base.TestItemStandards.setUp
	save_settings = base.TestItemStandards.save_settings

	def test_the_limits_are_sent_with_the_item_only_when_set(self):
		self.save_settings([{"box_min_weight_grams": 5000, "box_max_weight_grams": 5500}])
		found = weighing_standards([self.item, self.other])

		self.assertEqual(found[self.item]["box_min_weight_grams"], 5000)
		self.assertEqual(found[self.item]["box_max_weight_grams"], 5500)
		self.assertNotIn("box_max_weight_grams", found[self.other])

	def test_half_or_reversed_limits_are_refused(self):
		for low, high in ((5000, 0), (0, 5500), (5500, 5000), (5000, 5000)):
			with self.assertRaises(frappe.ValidationError, msg=f"{low}-{high}"):
				self.save_settings([{"box_min_weight_grams": low, "box_max_weight_grams": high}])

	def test_a_box_is_judged_against_its_limits(self):
		box = {"gross_weight_grams": 5000, "expected_gross_grams": 5092, "packing_weight_grams": 700,
			"box_tolerance_grams": 0}
		limits = {"box_min_weight_grams": 5000, "box_max_weight_grams": 5500}

		self.assertEqual(box_notes(box, 4392, False, limits), [])
		notes = box_notes({**box, "gross_weight_grams": 5600}, 4392, False, limits)
		self.assertEqual(len(notes), 1)
		self.assertIn("5500", notes[0])

	def pack_config(self, low, high):
		self.save_settings([{"pack_min_weight_grams": low, "pack_max_weight_grams": high}])
		return item_config(self.station, weighing_standards([self.item]))

	def test_pack_limits_are_sent_as_the_target_and_tolerance(self):
		for low, high, target, tolerance in ((435, 445, 440, 5), (435, 450, 442, 8), (1000, 1030, 1015, 15)):
			config = self.pack_config(low, high)

			self.assertEqual((config["target_weight_grams"], config["tolerance_grams"]), (target, tolerance))
			self.assertNotIn("pack_min_weight_grams", config)

	def test_without_pack_limits_the_station_target_stands(self):
		config = self.pack_config(0, 0)

		self.assertEqual((config["target_weight_grams"], config["tolerance_grams"]), (1000, 20))

	def test_half_or_reversed_pack_limits_are_refused(self):
		for low, high in ((435, 0), (0, 445), (445, 435), (440, 440)):
			with self.assertRaises(frappe.ValidationError, msg=f"{low}-{high}"):
				self.pack_config(low, high)
