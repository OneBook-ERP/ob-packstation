"""The station's own shift: its closes are stored, and a box stays in the shift it was packed in."""

import frappe
from frappe.exceptions import PermissionError as FrappePermissionError
from frappe.tests import IntegrationTestCase

from ob_packstation.api import receive_shift_close, station_limits
from ob_packstation.tests.test_shift_run import ShiftRunFixtures

CLOSE = {
	"uid": "PSP1-1-x", "station_code": "PSP1", "shift_name": "Day", "shift_date": "2026-12-09",
	"started_at": "2026-12-09T03:30:00+00:00", "closed_at": "2026-12-09T14:40:00+00:00",
	"closed_by_id": "nobody", "closed_automatically": False,
	"boxes": 42, "packs": 420, "pieces": 420, "total_weight_grams": 210400,
}


class TestStationShift(ShiftRunFixtures, IntegrationTestCase):
	def post(self, **changes):
		frappe.set_user(self.user)
		try:
			return receive_shift_close({**CLOSE, **changes})
		finally:
			frappe.set_user("Administrator")

	def test_a_shift_close_is_stored_once(self):
		self.assertEqual(self.post(), {"uid": "PSP1-1-x"})
		self.post()
		rows = frappe.get_all(
			"Station Shift Close",
			fields=["station", "shift_name", "boxes", "total_weight_grams", "closed_by"],
		)
		self.assertEqual(
			rows,
			[{"station": self.station, "shift_name": "Day", "boxes": 42, "total_weight_grams": 210400,
			  "closed_by": None}],
		)

	def test_a_close_for_another_station_is_refused(self):
		with self.assertRaises(FrappePermissionError):
			self.post(station_code="X")

	def test_a_close_needs_its_shift_and_whole_counts(self):
		for changes in ({"shift_name": ""}, {"boxes": -1}, {"packs": "many"}, {"uid": None}):
			with self.assertRaises(frappe.ValidationError):
				self.post(**changes)

	def test_a_box_stays_in_the_shift_the_station_packed_it_in(self):
		# Closed at 14:10, after the clock moved to Evening, before anyone closed the Day shift.
		code, _ = self.receive_at(
			"2026-12-09 14:10:00", box_no=7, shift_name="Day", shift_date="2026-12-09"
		)
		carton = self.carton(code)
		self.assertEqual((carton.box_no, carton.station_shift), (7, "Day"))
		self.assertEqual(self.run_of(code).shift, "Day")

	def test_an_unknown_station_shift_name_falls_back_to_the_clock(self):
		code, _ = self.receive_at(
			"2026-12-09 14:10:00", box_no=1, shift_name="Morning", shift_date="2026-12-09"
		)
		self.assertEqual(self.run_of(code).shift, "Evening")

	def test_the_station_is_told_the_shift_names(self):
		limits = station_limits(frappe.get_doc("Pack Station", self.station))
		self.assertEqual([row["shift_name"] for row in limits["shifts"]], ["Day", "Evening", "Night"])
