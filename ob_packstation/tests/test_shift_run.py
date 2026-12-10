from unittest.mock import patch

import frappe
from frappe.exceptions import UniqueValidationError
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from ob_packstation import shift_run
from ob_packstation.shift_run import assign_to_shift_run, get_shift_for, refresh_totals
from ob_packstation.stock_posting import post_carton, repost_carton
from ob_packstation.tests.test_stock_posting import PostingFixtures

SHIFT_CLOSE = "Shift Close"
AWAITING = "Awaiting Shift Close"
SHIFTS = [
	{"shift_name": "Day", "from_time": "06:00:00", "to_time": "14:00:00"},
	{"shift_name": "Evening", "from_time": "14:00:00", "to_time": "22:00:00"},
	{"shift_name": "Night", "from_time": "22:00:00", "to_time": "06:00:00"},
]


class ShiftRunFixtures(PostingFixtures):
	"""PostingFixtures plus a line (Workstation), shifts around the clock and Shift Close as the site mode."""

	def setUp(self):
		super().setUp()
		self.line = self.make_line("PSP Line 1")
		frappe.db.set_value("Pack Station", self.station, "workstation", self.line)
		self.settings_with_shifts(default_mode=SHIFT_CLOSE)

	def make_line(self, name):
		return frappe.get_doc({"doctype": "Workstation", "workstation_name": name}).insert().name

	def settings_with_shifts(self, shifts=SHIFTS, **values):
		settings = frappe.get_doc("Pack Station Settings")
		settings.set("shifts", [])
		for shift in shifts:
			settings.append("shifts", shift)
		settings.update(values)
		settings.save()

	def make_operator(self, operator_id):
		return (
			frappe.get_doc({"doctype": "Pack Operator", "operator_id": operator_id, "full_name": operator_id})
			.insert()
			.name
		)

	def receive_at(self, closed_at, station="PSP1", user=None, **extra):
		payload = {**self.payload(), "station_code": station, "closed_at": closed_at, **extra}
		saved = self.user
		self.user = user or self.user
		try:
			reply, calls = self.receive(payload)
		finally:
			self.user = saved
		return reply["carton_code"], calls

	def run_of(self, code):
		return frappe.get_doc("Shift Run", self.carton(code).shift_run)

	def runs(self):
		return frappe.get_all("Shift Run", filters={"line": self.line}, pluck="name")


class TestShiftRunAssignment(ShiftRunFixtures, IntegrationTestCase):
	def test_carton_from_a_shift_close_station_is_assigned_and_never_posted(self):
		self.enable()
		code, calls = self.receive_at("2026-12-09 10:30:00")
		self.assertEqual(calls, [])
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, AWAITING)
		self.assertFalse(carton.stock_entry)
		self.assertFalse(carton.late_for_shift)
		self.assertEqual(self.entries(code), [])
		run = frappe.get_doc("Shift Run", carton.shift_run)
		self.assertRegex(run.name, r"^SR-\d{4}-\d{5}$")
		self.assertEqual(
			(run.line, run.shift, str(run.shift_date), run.status), (self.line, "Day", "2026-12-09", "Open")
		)

	def test_assignment_does_not_need_posting_to_be_on(self):
		code, calls = self.receive_at("2026-12-09 10:30:00")
		self.assertEqual(calls, [])
		self.assertEqual(self.carton(code).stock_status, AWAITING)
		self.assertTrue(self.carton(code).shift_run)

	def test_a_station_set_to_receive_is_not_touched(self):
		self.enable()
		frappe.db.set_value("Pack Station", self.station, "production_mode", "Receive Finished Goods")
		code, calls = self.receive_at("2026-12-09 10:30:00")
		self.assertEqual(len(calls), 1)
		self.assertEqual(self.carton(code).stock_status, "Posted")
		self.assertFalse(self.carton(code).shift_run)

	def test_a_station_set_to_shift_close_overrides_the_site_mode(self):
		self.enable(default_mode="Receive Finished Goods")
		frappe.db.set_value("Pack Station", self.station, "production_mode", SHIFT_CLOSE)
		code, calls = self.receive_at("2026-12-09 10:30:00")
		self.assertEqual(calls, [])
		self.assertEqual(self.carton(code).stock_status, AWAITING)

	def test_the_engine_never_posts_a_shift_close_carton(self):
		"""A carton marked Pending by some other path (post existing cartons, a repost) is intercepted."""
		self.enable()
		code, _ = self.receive_at("2026-12-09 10:30:00")
		frappe.db.set_value("Carton", code, {"stock_status": "Pending", "shift_run": None})
		self.assertEqual(post_carton(code), AWAITING)
		self.assertEqual(self.entries(code), [])
		self.assertTrue(self.carton(code).shift_run)

	def test_one_run_per_line_shift_and_date_and_it_is_reused(self):
		first, _ = self.receive_at("2026-12-09 07:00:00")
		second, _ = self.receive_at("2026-12-09 13:59:59")
		self.assertEqual(self.carton(first).shift_run, self.carton(second).shift_run)
		self.assertEqual(len(self.runs()), 1)

	def test_two_stations_on_one_line_share_a_run(self):
		other_user = self.make_user("psp-station2@example.com")
		self.make_station("PSP2", self.item, other_user)
		frappe.db.set_value("Pack Station", "PSP2", "workstation", self.line)
		first, _ = self.receive_at("2026-12-09 08:00:00")
		second, _ = self.receive_at("2026-12-09 08:05:00", station="PSP2", user=other_user)
		self.assertEqual(self.carton(first).shift_run, self.carton(second).shift_run)
		self.assertEqual(self.run_of(first).cartons, 2)

	def test_two_lines_get_two_runs(self):
		other_user = self.make_user("psp-station2@example.com")
		self.make_station("PSP2", self.item, other_user)
		frappe.db.set_value("Pack Station", "PSP2", "workstation", self.make_line("PSP Line 2"))
		first, _ = self.receive_at("2026-12-09 08:00:00")
		second, _ = self.receive_at("2026-12-09 08:05:00", station="PSP2", user=other_user)
		self.assertNotEqual(self.carton(first).shift_run, self.carton(second).shift_run)

	def test_the_boundary_minute_belongs_to_the_shift_that_starts_then(self):
		before, _ = self.receive_at("2026-12-09 13:59:59")
		at, _ = self.receive_at("2026-12-09 14:00:00")
		self.assertEqual(self.run_of(before).shift, "Day")
		self.assertEqual(self.run_of(at).shift, "Evening")
		self.assertNotEqual(self.carton(before).shift_run, self.carton(at).shift_run)

	def test_a_night_shift_across_midnight_is_one_run_dated_the_day_it_started(self):
		evening, _ = self.receive_at("2026-12-09 23:30:00")
		after, _ = self.receive_at("2026-12-10 00:30:00")
		edge, _ = self.receive_at("2026-12-10 05:59:59")
		morning, _ = self.receive_at("2026-12-10 06:00:00")
		self.assertEqual(self.carton(evening).shift_run, self.carton(after).shift_run)
		self.assertEqual(self.carton(evening).shift_run, self.carton(edge).shift_run)
		run = self.run_of(evening)
		self.assertEqual((run.shift, str(run.shift_date)), ("Night", "2026-12-09"))
		self.assertEqual(run.cartons, 3)
		self.assertEqual(self.run_of(morning).shift, "Day")
		self.assertEqual(str(self.run_of(morning).shift_date), "2026-12-10")

	def test_totals_per_item_and_per_operator(self):
		first, second = self.make_operator("SR-OP-1"), self.make_operator("SR-OP-2")
		frappe.db.set_value("Pack Operator", second, "employee", None)
		self.receive_at("2026-12-09 08:00:00", operator_id=first)
		self.receive_at("2026-12-09 08:10:00", operator_id=first)
		self.receive_at("2026-12-09 09:00:00", operator_id=second)
		code, _ = self.receive_at("2026-12-09 09:30:00", operator_id=second)
		run = self.run_of(code)
		self.assertEqual((run.cartons, run.pieces), (4, 4 * 48))
		self.assertAlmostEqual(run.output_kg, 4.0)
		self.assertEqual(len(run.items), 1)
		row = run.items[0]
		self.assertEqual((row.item, row.cartons, row.pieces), (self.item, 4, 192))
		self.assertAlmostEqual(row.net_kg, 4.0)
		rows = {row.operator: row for row in run.operators}
		self.assertEqual(set(rows), {first, second})
		self.assertEqual((rows[first].cartons, rows[first].pieces), (2, 96))
		self.assertEqual(str(rows[first].first_carton_at), "2026-12-09 08:00:00")
		self.assertEqual(str(rows[first].last_carton_at), "2026-12-09 08:10:00")
		self.assertEqual((rows[second].cartons, rows[second].pieces), (2, 96))

	def test_totals_split_by_item(self):
		# Serial: Shift Close with the Carton basis needs serial numbers.
		other = self.make_item("PSP-OTHER", serial=1, rate=1)
		self.add_row(other)
		self.receive_at("2026-12-09 08:00:00")
		self.receive_at("2026-12-09 08:01:00")
		code, _ = self.receive_at("2026-12-09 08:02:00", item=other)
		run = self.run_of(code)
		self.assertEqual({row.item: row.cartons for row in run.items}, {self.item: 2, other: 1})
		self.assertEqual(run.cartons, 3)

	def test_a_voided_carton_leaves_the_totals(self):
		first, _ = self.receive_at("2026-12-09 08:00:00")
		second, _ = self.receive_at("2026-12-09 08:01:00")
		frappe.db.set_value("Carton", second, "status", "Voided")
		run = frappe.get_doc("Shift Run", self.carton(first).shift_run)
		refresh_totals(run.name)
		run.reload()
		self.assertEqual((run.cartons, run.pieces), (1, 48))
		self.assertEqual(run.items[0].cartons, 1)

	def test_voiding_a_carton_through_the_document_updates_the_run(self):
		first, _ = self.receive_at("2026-12-09 08:00:00")
		second, _ = self.receive_at("2026-12-09 08:01:00")
		carton = self.carton(second)
		carton.status = "Voided"
		carton.save()
		self.assertEqual(self.run_of(first).cartons, 1)

	def test_refresh_keeps_what_the_close_recorded_on_an_item_row(self):
		code, _ = self.receive_at("2026-12-09 08:00:00")
		run = self.run_of(code)
		frappe.db.set_value("Shift Run Item", run.items[0].name, "work_order", None)
		frappe.db.set_value("Shift Run Item", run.items[0].name, "input_kg_allocated", 1.5)
		refresh_totals(run.name)
		run.reload()
		self.assertEqual(run.items[0].input_kg_allocated, 1.5)
		self.assertEqual(len(run.items), 1)

	def test_input_kg_gives_scrap_ratio_and_variance(self):
		code, _ = self.receive_at("2026-12-09 08:00:00")
		run = self.run_of(code)
		run.input_kg = 1.3
		run.save()
		run.reload()
		self.assertAlmostEqual(run.output_kg, 1.0)
		self.assertAlmostEqual(run.scrap_kg, 0.3)
		self.assertAlmostEqual(run.io_ratio, 1.3)
		self.assertAlmostEqual(run.standard_ratio, 1.15)
		self.assertAlmostEqual(run.variance_kg, 0.15)
		self.assertAlmostEqual(run.variance_pct, 13.043, places=2)

	def test_no_input_means_no_ratio_yet(self):
		code, _ = self.receive_at("2026-12-09 08:00:00")
		run = self.run_of(code)
		self.assertEqual((run.scrap_kg, run.io_ratio, run.variance_kg, run.variance_pct), (0, 0, 0, 0))
		self.assertAlmostEqual(run.standard_ratio, 1.15)


class TestShiftRunLateAndHeld(ShiftRunFixtures, IntegrationTestCase):
	def close(self, run):
		frappe.db.set_value("Shift Run", run, "status", "Closed")

	def test_a_late_carton_attaches_to_the_current_open_run_and_is_flagged(self):
		on_time, _ = self.receive_at("2026-12-09 08:00:00")
		old = self.carton(on_time).shift_run
		self.close(old)
		late, _ = self.receive_at("2026-12-09 08:30:00")
		carton = self.carton(late)
		self.assertNotEqual(carton.shift_run, old)
		self.assertTrue(carton.late_for_shift)
		self.assertEqual(carton.stock_status, AWAITING)
		current = frappe.get_doc("Shift Run", carton.shift_run)
		self.assertEqual(current.status, "Open")
		self.assertEqual((current.shift, current.shift_date), get_shift_for(now_datetime()))
		self.assertEqual(current.cartons, 1)
		# The closed run is untouched.
		self.assertEqual(frappe.db.get_value("Shift Run", old, "cartons"), 1)
		self.assertEqual(frappe.db.get_value("Shift Run", old, "status"), "Closed")

	def test_late_cartons_share_the_one_current_run(self):
		on_time, _ = self.receive_at("2026-12-09 08:00:00")
		self.close(self.carton(on_time).shift_run)
		first, _ = self.receive_at("2026-12-09 08:30:00")
		second, _ = self.receive_at("2026-12-09 09:30:00")
		self.assertEqual(self.carton(first).shift_run, self.carton(second).shift_run)
		self.assertEqual(self.run_of(first).cartons, 2)
		self.assertEqual(len(self.runs()), 2)

	def test_a_carton_of_the_current_shift_is_not_late(self):
		now = now_datetime().strftime("%Y-%m-%d %H:%M:%S")
		code, _ = self.receive_at(now)
		self.assertFalse(self.carton(code).late_for_shift)

	def test_a_late_carton_is_not_posted_twice(self):
		self.enable()
		on_time, _ = self.receive_at("2026-12-09 08:00:00")
		self.close(self.carton(on_time).shift_run)
		late, calls = self.receive_at("2026-12-09 08:30:00")
		self.assertEqual(calls, [])
		self.assertEqual(post_carton(late), AWAITING)
		self.assertEqual(self.entries(late), [])
		again = frappe.get_doc("Shift Run", self.carton(late).shift_run)
		self.assertEqual(again.cartons, 1)

	def test_a_late_carton_with_no_open_run_anywhere_is_held(self):
		on_time, _ = self.receive_at("2026-12-09 08:00:00")
		self.close(self.carton(on_time).shift_run)
		now_shift, now_date = get_shift_for(now_datetime())
		# The current shift's run exists and is closed too.
		closed = frappe.get_doc(
			{"doctype": "Shift Run", "line": self.line, "shift": now_shift, "shift_date": now_date}
		).insert(ignore_permissions=True)
		self.close(closed.name)
		late, _ = self.receive_at("2026-12-09 08:30:00")
		carton = self.carton(late)
		self.assertEqual(carton.stock_status, "Held")
		self.assertIn("closed", carton.stock_error)
		self.assertFalse(carton.shift_run)

	def test_a_station_without_a_line_is_accepted_and_held(self):
		frappe.db.set_value("Pack Station", self.station, "workstation", None)
		code, calls = self.receive_at("2026-12-09 08:00:00")
		self.assertEqual(calls, [])
		carton = self.carton(code)
		self.assertEqual(carton.status, "Closed")
		self.assertEqual(carton.stock_status, "Held")
		self.assertIn("line", carton.stock_error)
		self.assertIn("PSP1", carton.stock_error)
		self.assertFalse(carton.shift_run)
		self.assertEqual(frappe.get_all("Shift Run", filters={"line": self.line}), [])

	def test_a_held_carton_is_assigned_when_a_manager_reposts_it_with_a_line(self):
		self.enable()
		frappe.db.set_value("Pack Station", self.station, "workstation", None)
		code, _ = self.receive_at("2026-12-09 08:00:00")
		self.assertEqual(self.carton(code).stock_status, "Held")
		frappe.db.set_value("Pack Station", self.station, "workstation", self.line)
		self.assertEqual(repost_carton(code), AWAITING)
		carton = self.carton(code)
		self.assertTrue(carton.shift_run)
		self.assertFalse(carton.stock_error)
		self.assertEqual(self.run_of(code).cartons, 1)

	def test_no_shift_set_up_holds_the_carton_with_the_reason(self):
		self.settings_with_shifts(shifts=[])
		code, _ = self.receive_at("2026-12-09 08:00:00")
		carton = self.carton(code)
		self.assertEqual(carton.status, "Closed")
		self.assertEqual(carton.stock_status, "Held")
		self.assertIn("No shift", carton.stock_error)

	def test_a_time_no_shift_covers_holds_the_carton(self):
		self.settings_with_shifts(shifts=[SHIFTS[0]])
		code, _ = self.receive_at("2026-12-09 20:00:00")
		self.assertEqual(self.carton(code).stock_status, "Held")
		self.assertIn("No shift covers", self.carton(code).stock_error)

	def test_the_carton_is_stored_even_when_assignment_blows_up(self):
		with patch.object(shift_run, "assign_to_shift_run", side_effect=frappe.ValidationError("boom")):
			code, _ = self.receive_at("2026-12-09 08:00:00")
		carton = self.carton(code)
		self.assertEqual((carton.status, carton.stock_status), ("Closed", "Held"))
		self.assertIn("boom", carton.stock_error)


class TestShiftRunMore(ShiftRunFixtures, IntegrationTestCase):
	def test_a_resent_carton_is_not_counted_or_assigned_again(self):
		payload = {**self.payload(), "closed_at": "2026-12-09 08:00:00"}
		first, _ = self.receive(payload)
		run = self.carton(payload["carton_code"]).shift_run
		again, _ = self.receive(payload)
		self.assertFalse(again["created"])
		self.assertEqual(self.carton(payload["carton_code"]).shift_run, run)
		self.assertEqual(frappe.get_doc("Shift Run", run).cartons, 1)
		self.assertEqual(len(self.runs()), 1)

	def test_a_late_carton_goes_past_a_posting_or_posted_run(self):
		for index, status in enumerate(("Posting", "Posted", "Failed")):
			on_time, _ = self.receive_at(f"2026-12-0{index + 1} 08:00:00")
			old = self.carton(on_time).shift_run
			frappe.db.set_value("Shift Run", old, "status", status)
			late, _ = self.receive_at(f"2026-12-0{index + 1} 08:30:00")
			carton = self.carton(late)
			self.assertTrue(carton.late_for_shift)
			self.assertNotEqual(carton.shift_run, old)
			self.assertEqual(frappe.db.get_value("Shift Run", old, "cartons"), 1)
			self.assertEqual(frappe.db.get_value("Shift Run", old, "status"), status)

	def test_a_late_carton_uses_the_newest_open_run_when_no_shift_covers_now(self):
		open_run = frappe.get_doc(
			{"doctype": "Shift Run", "line": self.line, "shift": "Day", "shift_date": "2026-12-08"}
		).insert(ignore_permissions=True)
		on_time, _ = self.receive_at("2026-12-09 08:00:00")
		frappe.db.set_value("Shift Run", self.carton(on_time).shift_run, "status", "Closed")
		self.settings_with_shifts(shifts=[SHIFTS[0]])
		now = now_datetime().replace(hour=20, minute=0, second=0, microsecond=0)
		with patch.object(shift_run, "now_datetime", return_value=now):
			late, _ = self.receive_at("2026-12-09 08:30:00")
		self.assertEqual(self.carton(late).shift_run, open_run.name)
		self.assertTrue(self.carton(late).late_for_shift)

	def test_a_run_closed_after_the_snapshot_does_not_take_a_late_carton(self):
		"""The candidate looks Open in the snapshot but is Closed under the lock."""
		on_time, _ = self.receive_at("2026-12-09 08:00:00")
		frappe.db.set_value("Shift Run", self.carton(on_time).shift_run, "status", "Closed")
		now_shift, now_date = get_shift_for(now_datetime())
		current = frappe.get_doc(
			{"doctype": "Shift Run", "line": self.line, "shift": now_shift, "shift_date": now_date}
		).insert(ignore_permissions=True)
		real = shift_run.find_run_by_name

		def closed_meanwhile(name):
			frappe.db.set_value("Shift Run", name, "status", "Closed")
			return real(name)

		with patch.object(shift_run, "find_run_by_name", side_effect=closed_meanwhile):
			late, _ = self.receive_at("2026-12-09 08:30:00")
		self.assertEqual(self.carton(late).stock_status, "Held")
		self.assertFalse(self.carton(late).shift_run)
		self.assertEqual(frappe.db.get_value("Shift Run", current.name, "cartons"), 0)

	def test_release_assigns_held_cartons_once_the_line_is_set_with_posting_off(self):
		frappe.db.set_value("Pack Station", self.station, "workstation", None)
		code, _ = self.receive_at("2026-12-09 08:00:00")
		self.assertEqual(self.carton(code).stock_status, "Held")
		# Still no line: skipped.
		self.assertEqual(
			shift_run.release_shift_held_cartons(self.station), {"released": 0, "skipped": 1, "still_held": 0}
		)
		self.assertEqual(self.carton(code).stock_status, "Held")
		frappe.db.set_value("Pack Station", self.station, "workstation", self.line)
		result = shift_run.release_shift_held_cartons()
		self.assertEqual(result, {"released": 1, "skipped": 0, "still_held": 0})
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, AWAITING)
		self.assertFalse(carton.stock_error)
		self.assertEqual(self.run_of(code).cartons, 1)
		self.assertEqual(shift_run.release_shift_held_cartons()["released"], 0)

	def test_release_is_for_managers(self):
		frappe.set_user("psp-station@example.com")
		try:
			with self.assertRaises(frappe.PermissionError):
				shift_run.release_shift_held_cartons()
		finally:
			frappe.set_user("Administrator")


class TestShiftRunConcurrency(ShiftRunFixtures, IntegrationTestCase):
	def make_carton(self):
		code, _ = self.receive_at("2026-12-09 08:00:00")
		return code

	def test_the_database_refuses_a_second_run_for_the_same_line_shift_and_date(self):
		code = self.make_carton()
		run = self.run_of(code)
		frappe.db.savepoint("dup")
		with self.assertRaises(UniqueValidationError):
			frappe.get_doc(
				{
					"doctype": "Shift Run",
					"line": run.line,
					"shift": run.shift,
					"shift_date": run.shift_date,
				}
			).insert(ignore_permissions=True)
		frappe.db.rollback(save_point="dup")

	def test_a_lost_race_rereads_the_run_the_other_process_created(self):
		"""Another process inserts the run between our lookup and our insert: the unique key refuses
		the second insert and the code re-reads (with a locking read, which sees committed rows at
		REPEATABLE READ) instead of creating a twin."""
		first = self.make_carton()
		existing = self.carton(first).shift_run
		second_code, _ = self.receive_at("2026-12-09 09:00:00")
		carton = self.carton(second_code)
		frappe.db.set_value("Carton", second_code, "shift_run", None)
		carton.reload()
		real = shift_run.lookup_run
		calls = []

		def blind_first_time(*args, **kwargs):
			calls.append(1)
			return None if len(calls) == 1 else real(*args, **kwargs)

		with patch.object(shift_run, "lookup_run", side_effect=blind_first_time):
			name = assign_to_shift_run(carton)
		self.assertEqual(name, existing)
		self.assertEqual(len(calls), 1)
		self.assertEqual(len(self.runs()), 1)

	def test_a_run_made_by_another_path_is_reused_without_error(self):
		run = frappe.get_doc(
			{"doctype": "Shift Run", "line": self.line, "shift": "Day", "shift_date": "2026-12-09"}
		).insert(ignore_permissions=True)
		code = self.make_carton()
		self.assertEqual(self.carton(code).shift_run, run.name)
		self.assertEqual(len(self.runs()), 1)

	def test_the_run_key_is_stored_and_hidden_from_the_form(self):
		code = self.make_carton()
		run = self.run_of(code)
		self.assertEqual(run.run_key, f"{self.line}|Day|2026-12-09")
		field = frappe.get_meta("Shift Run").get_field("run_key")
		self.assertTrue(field.unique and field.hidden)


class TestShiftRunDoctype(ShiftRunFixtures, IntegrationTestCase):
	def test_doctype_shape(self):
		meta = frappe.get_meta("Shift Run")
		self.assertEqual(meta.autoname, "SR-.YYYY.-.#####")
		self.assertEqual(meta.get_field("line").options, "Workstation")
		self.assertEqual(meta.get_field("items").options, "Shift Run Item")
		self.assertEqual(meta.get_field("operators").options, "Shift Run Operator")
		self.assertEqual(
			meta.get_field("status").options.split("\n"), ["Open", "Closed", "Posting", "Posted", "Failed"]
		)
		for field in (
			"input_kg output_kg scrap_kg io_ratio standard_ratio variance_kg variance_pct cartons pieces"
		).split():
			self.assertEqual(meta.get_field(field).fieldtype in ("Float", "Int", "Percent"), True, field)
		item = frappe.get_meta("Shift Run Item")
		for field in "item cartons pieces net_kg input_kg_allocated work_order job_card stock_entry".split():
			self.assertTrue(item.has_field(field), field)
		operator = frappe.get_meta("Shift Run Operator")
		for field in "operator employee cartons pieces first_carton_at last_carton_at".split():
			self.assertTrue(operator.has_field(field), field)

	def test_permissions(self):
		code, _ = self.receive_at("2026-12-09 08:00:00")
		name = self.carton(code).shift_run
		roles = {perm.role: perm for perm in frappe.get_meta("Shift Run").permissions}
		self.assertEqual(set(roles), {"System Manager", "Pack Station Manager", "Pack Station User"})
		for role in ("System Manager", "Pack Station Manager"):
			self.assertTrue(roles[role].read and roles[role].write)
			self.assertFalse(roles[role].delete)
			self.assertFalse(roles[role].create)
		self.assertTrue(roles["Pack Station User"].read)
		self.assertFalse(roles["Pack Station User"].write)
		self.assertFalse(roles["Pack Station User"].delete)

	def test_the_form_opens_with_its_data(self):
		from frappe.desk.form.load import getdoc

		code, _ = self.receive_at("2026-12-09 08:00:00")
		name = self.carton(code).shift_run
		getdoc("Shift Run", name)
		docs = frappe.response["docs"]
		self.assertEqual(docs[0].name, name)
		self.assertEqual(len(docs[0].items), 1)

	def test_run_pieces_match_the_cartons_pieces(self):
		code, _ = self.receive_at("2026-12-09 08:00:00")
		self.assertEqual(
			self.run_of(code).pieces,
			frappe.db.get_value("Carton", code, "qty"),
		)


class TestStationModeInheritance(ShiftRunFixtures, IntegrationTestCase):
	"""Shift Close is the station's (its line's) mode: with the SITE default on Receive Finished
	Goods, listed items left on Use Site Default and items the station does not list follow a Shift
	Close station; an explicit row mode still wins; other station modes stay default-item only."""

	def setUp(self):
		super().setUp()
		self.settings_with_shifts(default_mode="Receive Finished Goods")
		self.enable(default_mode="Receive Finished Goods")
		frappe.db.set_value("Pack Station", self.station, "production_mode", SHIFT_CLOSE)
		self.other = self.make_item("PSP-SERIAL-2", serial=1, rate=10)

	def assert_waits_in_the_run(self, code, calls):
		self.assertEqual(calls, [])
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, AWAITING, carton.stock_error)
		self.assertTrue(carton.shift_run)
		self.assertEqual(post_carton(code), AWAITING)
		self.assertEqual(self.entries(code), [])

	def test_a_listed_item_on_use_site_default_follows_the_shift_close_station(self):
		self.add_row(self.other)
		self.assertEqual(
			frappe.db.get_value("Pack Station Item", {"item": self.other}, "production_mode"),
			"Use Site Default",
		)
		code, calls = self.receive_at("2026-12-09 10:30:00", item=self.other)
		self.assert_waits_in_the_run(code, calls)

	def test_an_item_the_station_does_not_list_follows_the_shift_close_station(self):
		code, calls = self.receive_at("2026-12-09 10:30:00", item=self.other)
		self.assert_waits_in_the_run(code, calls)

	def test_an_explicit_row_mode_still_wins_on_a_shift_close_station(self):
		self.add_row(self.other, production_mode="Receive Finished Goods")
		code, calls = self.receive_at("2026-12-09 10:30:00", item=self.other)
		self.assertEqual(len(calls), 1)
		carton = self.carton(code)
		self.assertEqual((carton.stock_status, carton.shift_run), ("Posted", None))

	def test_a_complete_work_order_station_still_follows_the_site_default_for_listed_items(self):
		from ob_packstation.stock_posting import effective_mode, get_settings, get_station, station_row

		frappe.db.set_value("Pack Station", self.station, "production_mode", "Complete Work Order")
		self.add_row(self.other)
		station = get_station(self.station)
		row = station_row(frappe._dict(item=self.other), station)
		self.assertEqual(effective_mode(row, get_settings()), "Receive Finished Goods")
		self.assertEqual(
			effective_mode(station_row(frappe._dict(item="PSP-NOT-LISTED"), station), get_settings()),
			"Receive Finished Goods",
		)
		code, calls = self.receive_at("2026-12-09 10:30:00", item=self.other)
		self.assertEqual(len(calls), 1)
		self.assertEqual(self.carton(code).stock_status, "Posted")

	def test_the_station_and_settings_checks_use_the_inherited_mode(self):
		plain = self.make_item("PSP-PLAIN", serial=0, rate=1)
		# Shift Close with the Carton basis needs serial numbers: refused when the row is saved.
		with self.assertRaisesRegex(frappe.ValidationError, f"Item {plain} has no serial numbers"):
			self.add_row(plain)
		# A Receive station accepts the row; switching the station to Shift Close re-checks it.
		frappe.db.set_value("Pack Station", self.station, "production_mode", "Receive Finished Goods")
		self.add_row(plain)
		station = frappe.get_doc("Pack Station", self.station)
		station.production_mode = SHIFT_CLOSE
		with self.assertRaisesRegex(frappe.ValidationError, f"Item {plain} has no serial numbers"):
			station.save()
		# The settings check sees the inherited mode too.
		frappe.db.set_value("Pack Station", self.station, "production_mode", SHIFT_CLOSE)
		from ob_packstation.stock_posting import validate_station_items

		with self.assertRaisesRegex(frappe.ValidationError, f"Item {plain} has no serial numbers"):
			validate_station_items(frappe.get_doc("Pack Station Settings"))

	def test_shift_close_with_carton_basis_needs_serial_numbers(self):
		from ob_packstation.stock_posting import item_posting_problem

		plain = self.make_item("PSP-PLAIN", serial=0, rate=1)
		self.assertIn("has no serial numbers", item_posting_problem(plain, SHIFT_CLOSE, "Carton"))
		self.assertIsNone(item_posting_problem(plain, "Receive Finished Goods", "Carton"))
		self.assertIsNone(item_posting_problem(self.other, SHIFT_CLOSE, "Carton"))
