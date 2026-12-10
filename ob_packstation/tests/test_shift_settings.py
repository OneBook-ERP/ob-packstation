from datetime import datetime

import frappe
from frappe.tests import IntegrationTestCase

from ob_packstation.shift_run import get_io_ratio, get_scrap_item, get_shift_for
from ob_packstation.tests.site_settings import use_default_settings

DAY = {"shift_name": "Day", "from_time": "06:00:00", "to_time": "14:00:00"}
EVENING = {"shift_name": "Evening", "from_time": "14:00:00", "to_time": "22:00:00"}
NIGHT = {"shift_name": "Night", "from_time": "22:00:00", "to_time": "06:00:00"}


class TestShiftSettings(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)

	def save_settings(self, shifts=(), **values):
		settings = frappe.get_doc("Pack Station Settings")
		settings.set("shifts", [])
		for shift in shifts:
			settings.append("shifts", shift)
		settings.update(values)
		settings.save()
		return settings

	def test_new_fields_and_options(self):
		meta = frappe.get_meta("Pack Station Settings")
		self.assertEqual(meta.get_field("shifts").options, "Pack Shift")
		self.assertEqual(meta.get_field("item_standards").options, "Pack Item Standard")
		self.assertEqual(meta.get_field("scrap_item").default, "Aluminium Scrap")
		self.assertEqual(frappe.get_doc("Pack Station Settings").default_io_ratio, 1.15)
		self.assertIn("Shift Close", meta.get_field("default_mode").options.split("\n"))
		for doctype in ("Pack Station", "Pack Station Item"):
			options = frappe.get_meta(doctype).get_field("production_mode").options
			self.assertIn("Shift Close", options.split("\n"))
		self.assertIn(
			"Awaiting Shift Close", frappe.get_meta("Carton").get_field("stock_status").options.split("\n")
		)
		self.assertEqual(frappe.get_meta("Carton").get_field("shift_run").fieldtype, "Link")
		self.assertTrue(frappe.get_meta("Carton").get_field("late_for_shift").read_only)
		self.assertEqual(frappe.get_meta("Pack Operator").get_field("employee").options, "Employee")

	def test_day_shift(self):
		self.save_settings([DAY, EVENING, NIGHT])
		self.assertEqual(get_shift_for(datetime(2026, 12, 10, 9, 30)), ("Day", datetime(2026, 12, 10).date()))

	def test_night_shift_date_is_the_day_it_started(self):
		self.save_settings([DAY, EVENING, NIGHT])
		start = datetime(2026, 12, 10).date()
		self.assertEqual(get_shift_for(datetime(2026, 12, 10, 23, 15)), ("Night", start))
		self.assertEqual(get_shift_for(datetime(2026, 12, 11, 0, 0)), ("Night", start))
		self.assertEqual(get_shift_for(datetime(2026, 12, 11, 5, 59, 59)), ("Night", start))

	def test_boundary_belongs_to_the_shift_that_starts_then(self):
		self.save_settings([DAY, EVENING, NIGHT])
		d = datetime(2026, 12, 10).date()
		self.assertEqual(get_shift_for(datetime(2026, 12, 10, 14, 0))[0], "Evening")
		self.assertEqual(get_shift_for(datetime(2026, 12, 10, 13, 59, 59))[0], "Day")
		self.assertEqual(get_shift_for(datetime(2026, 12, 10, 6, 0)), ("Day", d))
		self.assertEqual(get_shift_for(datetime(2026, 12, 10, 22, 0)), ("Night", d))

	def test_no_shift_configured_or_not_covered(self):
		self.save_settings([])
		with self.assertRaises(frappe.ValidationError) as ctx:
			get_shift_for(datetime(2026, 12, 10, 9, 0))
		self.assertIn("No shift", str(ctx.exception))
		self.save_settings([DAY])
		with self.assertRaises(frappe.ValidationError):
			get_shift_for(datetime(2026, 12, 10, 20, 0))

	def test_overlapping_shifts_refused(self):
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.save_settings([DAY, {"shift_name": "Mid", "from_time": "13:00:00", "to_time": "15:00:00"}])
		self.assertIn("overlap", str(ctx.exception).lower())
		with self.assertRaises(frappe.ValidationError):
			self.save_settings([NIGHT, {"shift_name": "Early", "from_time": "05:00:00", "to_time": "07:00:00"}])

	def test_touching_shifts_are_fine_and_zero_length_refused(self):
		self.save_settings([DAY, EVENING, NIGHT])
		with self.assertRaises(frappe.ValidationError):
			self.save_settings([{"shift_name": "Nothing", "from_time": "08:00:00", "to_time": "08:00:00"}])

	def test_duplicate_shift_name_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.save_settings([DAY, dict(EVENING, shift_name="Day")])

	def test_ratio_must_be_at_least_one(self):
		with self.assertRaises(frappe.ValidationError):
			self.save_settings(default_io_ratio=0.9)
		with self.assertRaises(frappe.ValidationError):
			self.save_settings(item_standards=[{"item": "Round 500ML T/T", "ratio": 0.5}])
		self.save_settings(default_io_ratio=1)

	def test_item_override_beats_default(self):
		self.save_settings(
			default_io_ratio=1.2, item_standards=[{"item": "Round 500ML T/T", "ratio": 1.1}]
		)
		self.assertEqual(get_io_ratio("Round 500ML T/T"), 1.1)
		self.assertEqual(get_io_ratio("Rect 750ML W/T"), 1.2)

	def test_default_ratio_when_settings_never_saved(self):
		self.assertEqual(get_io_ratio("Anything"), 1.15)

	def test_duplicate_item_standard_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.save_settings(
				item_standards=[
					{"item": "Round 500ML T/T", "ratio": 1.1},
					{"item": "Round 500ML T/T", "ratio": 1.2},
				]
			)

	def drop_stored(self, *fields):
		frappe.db.delete("Singles", {"doctype": "Pack Station Settings", "field": ["in", fields]})
		frappe.db.value_cache.pop("Pack Station Settings", None)

	def test_settings_saved_before_the_new_fields_still_save_and_get_defaults(self):
		self.save_settings(default_io_ratio=1.3, scrap_item="Aluminium Scrap")
		self.drop_stored("default_io_ratio", "scrap_item")
		loaded = frappe.get_doc("Pack Station Settings")
		loaded.save()
		self.assertEqual(frappe.get_doc("Pack Station Settings").default_io_ratio, 1.15)
		self.drop_stored("default_io_ratio", "scrap_item")
		self.assertEqual(get_io_ratio("Anything"), 1.15)
		self.assertEqual(get_scrap_item(), "Aluminium Scrap")

	def test_entered_zero_ratio_is_still_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.save_settings(default_io_ratio=0)

	def test_overlap_opposite_order_and_containment(self):
		with self.assertRaises(frappe.ValidationError):
			self.save_settings([{"shift_name": "Mid", "from_time": "13:00:00", "to_time": "15:00:00"}, DAY])
		with self.assertRaises(frappe.ValidationError):
			self.save_settings([{"shift_name": "Inner", "from_time": "08:00:00", "to_time": "10:00:00"}, DAY])
		with self.assertRaises(frappe.ValidationError):
			self.save_settings([DAY, {"shift_name": "Inner", "from_time": "08:00:00", "to_time": "10:00:00"}])
		with self.assertRaises(frappe.ValidationError):
			self.save_settings([{"shift_name": "Inner", "from_time": "23:00:00", "to_time": "01:00:00"}, NIGHT])

	def test_item_override_of_exactly_one(self):
		self.save_settings(item_standards=[{"item": "Round 500ML T/T", "ratio": 1}])
		self.assertEqual(get_io_ratio("Round 500ML T/T"), 1.0)
