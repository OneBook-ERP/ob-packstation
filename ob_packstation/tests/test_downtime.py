"""Station Downtime: Station Status Log rows clipped to a date range, totals per station, filters, roles."""

import datetime

import frappe
from frappe.desk.query_report import run
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, add_to_date, getdate, now_datetime

from ob_packstation import downtime
from ob_packstation.tests.site_settings import use_default_settings

REPORT = "Station Downtime"
LOG = "Station Status Log"


def at(day, hour, minute=0):
	return datetime.datetime.combine(day, datetime.time(hour, minute))


class TestStationDowntime(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		frappe.set_user("Administrator")
		self.item = frappe.db.get_value("Item", {"disabled": 0}, "name")
		self.day = add_days(getdate(), -20)
		self.one = self.make_station("DTN1")
		self.two = self.make_station("DTN2")

	def make_station(self, code):
		return (
			frappe.get_doc(
				{
					"doctype": "Pack Station",
					"station_code": code,
					"item": self.item,
					"target_weight_grams": 500,
					"tolerance_grams": 10,
					"packs_per_carton": 2,
					"items_per_pack": 12,
				}
			)
			.insert()
			.name
		)

	def log(self, station, kind, state, started, ended=None):
		return (
			frappe.get_doc(
				{
					"doctype": LOG,
					"station": station,
					"status_kind": kind,
					"state": state,
					"started_at": started,
					"ended_at": ended,
					"duration_minutes": (ended - started).total_seconds() / 60 if ended else None,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def run_report(self, **filters):
		filters.setdefault("from_date", str(self.day))
		filters.setdefault("to_date", str(self.day))
		result = run(REPORT, filters=filters, ignore_prepared_report=True)
		return result["result"], result["columns"], result.get("message")

	def split(self, rows):
		totals = [row for row in rows if row["state"] == "Total"]
		details = [row for row in rows if row["state"] != "Total"]
		return {row["station"]: row for row in totals}, details

	def make_user(self, email, *roles):
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Down", "send_welcome_email": 0}
		).insert()
		if roles:
			user.add_roles(*roles)
		return email

	def fixture_day(self):
		day, before, after = self.day, add_days(self.day, -1), add_days(self.day, 1)
		# station one: clipped at the start (23:00 the day before to 01:30: 90 minutes inside)
		self.log(self.one, "Offline", "Offline", at(before, 23), at(day, 1, 30))
		self.log(self.one, "Offline", "Offline", at(day, 10), at(day, 10, 45))  # 45
		self.log(self.one, "Offline", "Offline", at(day, 23), at(after, 2))  # clipped at the end: 60
		self.log(self.one, "Scale", "error", at(day, 12), at(day, 12, 20))  # 20
		self.log(self.one, "Scale", "connected", at(day, 13), at(day, 14))  # healthy: not downtime
		self.log(self.one, "Printer", "not_found", at(day, 15), at(day, 15, 10))  # 10
		self.log(self.one, "Online", "Online", at(day, 0), at(day, 23))  # not downtime
		self.log(self.two, "Offline", "Offline", at(day, 8), at(day, 9))  # 60
		# outside the range altogether
		self.log(self.one, "Offline", "Offline", at(add_days(day, -3), 8), at(add_days(day, -3), 9))
		self.log(self.one, "Offline", "Offline", at(add_days(day, 3), 8), at(add_days(day, 3), 9))

	def test_columns_rows_clipped_to_the_range_and_online_excluded(self):
		self.fixture_day()
		rows, columns, message = self.run_report(station=self.one)
		self.assertEqual(
			[column["fieldname"] for column in columns],
			["station", "kind", "state", "from_time", "to_time", "minutes",
			 "offline_minutes", "scale_minutes", "printer_minutes"],
		)
		totals, details = self.split(rows)
		self.assertEqual(
			[(d["kind"], d["state"], d["minutes"]) for d in details],
			[
				("Offline", "Offline", 90),
				("Offline", "Offline", 45),
				("Scale", "error", 20),
				("Printer", "not_found", 10),
				("Offline", "Offline", 60),
			],
		)
		first, last = details[0], details[-1]
		self.assertEqual((first["from_time"], first["to_time"]), (at(self.day, 0), at(self.day, 1, 30)))
		self.assertEqual((last["from_time"], last["to_time"]), (at(self.day, 23), at(add_days(self.day, 1), 0)))
		total = totals[self.one]
		self.assertEqual(
			(total["offline_minutes"], total["scale_minutes"], total["printer_minutes"], total["minutes"]),
			(195, 20, 10, 225),
		)
		self.assertIsNone(total["from_time"])
		self.assertIn("now", message.lower())

	def test_totals_per_station_with_several_stations(self):
		self.fixture_day()
		rows = self.run_report()[0]
		totals, details = self.split(rows)
		mine = {code: totals[code] for code in (self.one, self.two)}
		self.assertEqual(mine[self.one]["minutes"], 225)
		self.assertEqual(
			(mine[self.two]["offline_minutes"], mine[self.two]["scale_minutes"], mine[self.two]["minutes"]),
			(60, 0, 60),
		)
		self.assertEqual(len([d for d in details if d["station"] == self.two]), 1)
		# totals come first
		states = [row["state"] == "Total" for row in rows]
		self.assertEqual(states, sorted(states, reverse=True))

	def test_the_kind_filter_limits_rows_and_totals(self):
		self.fixture_day()
		rows = self.run_report(station=self.one, kind="Scale")[0]
		totals, details = self.split(rows)
		self.assertEqual([(d["kind"], d["minutes"]) for d in details], [("Scale", 20)])
		self.assertEqual(
			(totals[self.one]["scale_minutes"], totals[self.one]["offline_minutes"], totals[self.one]["minutes"]),
			(20, 0, 20),
		)
		with self.assertRaises(frappe.ValidationError):
			self.run_report(kind="Online")
		with self.assertRaises(frappe.ValidationError):
			self.run_report(kind="Nonsense")

	def test_the_station_filter(self):
		self.fixture_day()
		totals, details = self.split(self.run_report(station=self.two)[0])
		self.assertEqual(list(totals), [self.two])
		self.assertEqual({d["station"] for d in details}, {self.two})

	def test_an_open_row_counts_until_the_end_of_the_range_or_now(self):
		# open since five days before the range: the whole day, 1440 minutes
		self.log(self.one, "Offline", "Offline", at(add_days(self.day, -5), 8))
		details = self.split(self.run_report(station=self.one)[0])[1]
		self.assertEqual([(d["minutes"], d["to_time"]) for d in details], [(1440, at(add_days(self.day, 1), 0))])
		# open since 30 minutes ago and the range reaches today: counts up to now
		started = add_to_date(now_datetime(), minutes=-30)
		self.log(self.two, "Offline", "Offline", started)
		today = str(getdate())
		details = self.split(self.run_report(station=self.two, from_date=today, to_date=today)[0])[1]
		self.assertEqual(len(details), 1)
		self.assertAlmostEqual(details[0]["minutes"], 30, delta=1.5)
		self.assertLessEqual(details[0]["to_time"], now_datetime())

	def test_a_range_in_the_future_is_empty(self):
		self.log(self.one, "Offline", "Offline", add_to_date(now_datetime(), minutes=-10))
		tomorrow = str(add_days(getdate(), 1))
		rows = self.run_report(station=self.one, from_date=tomorrow, to_date=tomorrow)[0]
		self.assertEqual(rows, [])

	def test_an_empty_range_has_columns_and_no_rows(self):
		self.fixture_day()
		far = str(add_days(self.day, -200))
		rows, columns, message = self.run_report(station=self.one, from_date=far, to_date=far)
		self.assertEqual(rows, [])
		self.assertTrue(columns)
		self.assertTrue(message)

	def test_a_row_that_only_touches_the_range_edge_adds_no_minutes(self):
		self.log(self.one, "Offline", "Offline", at(add_days(self.day, -1), 22), at(self.day, 0))
		self.log(self.one, "Offline", "Offline", at(add_days(self.day, 1), 0), at(add_days(self.day, 1), 1))
		self.assertEqual(self.run_report(station=self.one)[0], [])

	def test_bad_ranges_are_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.run_report(from_date=str(self.day), to_date=str(add_days(self.day, -1)))
		with self.assertRaises(frappe.ValidationError):
			self.run_report(from_date="nope")

	def test_text_cells_are_escaped(self):
		name = self.log(self.one, "Scale", "error", at(self.day, 9), at(self.day, 9, 30))
		frappe.db.set_value(LOG, name, {"state": "<b>x</b>", "station": "<i>S</i>"})
		rows = self.run_report(station="<i>S</i>")[0]
		blob = repr(rows)
		self.assertNotIn("<b>", blob)
		self.assertNotIn("<i>", blob)
		self.assertIn("&lt;b&gt;x&lt;/b&gt;", blob)
		self.assertIn("&lt;i&gt;S&lt;/i&gt;", blob)

	def test_roles_and_filter_options(self):
		self.fixture_day()
		manager = self.make_user("dt-manager@example.com", "Pack Station Manager")
		user = self.make_user("dt-user@example.com", "Pack Station User")
		plain = self.make_user("dt-plain@example.com")
		for allowed in (manager, user):
			frappe.set_user(allowed)
			totals = self.split(self.run_report(station=self.one)[0])[0]
			self.assertEqual(totals[self.one]["minutes"], 225)
			self.assertIn(self.one, downtime.filter_options()["stations"])
		frappe.set_user(plain)
		with self.assertRaises(frappe.PermissionError):
			self.run_report()
		with self.assertRaises(frappe.PermissionError):
			downtime.filter_options()

	def test_the_report_is_a_standard_script_report_for_the_pack_station_roles(self):
		report = frappe.get_doc("Report", REPORT)
		self.assertEqual((report.report_type, report.is_standard, report.module), ("Script Report", "Yes", "Pack Station"))
		self.assertEqual(report.ref_doctype, LOG)
		self.assertEqual(
			{row.role for row in report.roles}, {"Pack Station Manager", "Pack Station User", "System Manager"}
		)

	# -- fix round: an untested printer is not a fault; a device stretch under a minute is not shown --

	def test_an_untested_printer_is_not_downtime_but_a_searching_scale_is(self):
		day = self.day
		self.log(self.one, "Printer", "untested", at(day, 8), at(day, 9))
		self.log(self.one, "Printer", "searching", at(day, 9), at(day, 10))  # a row written before the fix
		self.log(self.one, "Scale", "searching", at(day, 8), at(day, 8, 30))
		self.log(self.one, "Printer", "not_found", at(day, 11), at(day, 11, 5))
		self.log(self.one, "Printer", "error", at(day, 12), at(day, 12, 5))
		totals, details = self.split(self.run_report(station=self.one)[0])
		self.assertEqual(
			[(d["kind"], d["state"], d["minutes"]) for d in details],
			[("Scale", "searching", 30), ("Printer", "not_found", 5), ("Printer", "error", 5)],
		)
		self.assertEqual((totals[self.one]["scale_minutes"], totals[self.one]["printer_minutes"]), (30, 10))

	def test_a_device_stretch_shorter_than_a_minute_is_not_downtime(self):
		day = self.day
		second = datetime.timedelta(seconds=1)
		self.log(self.one, "Scale", "searching", at(day, 8), at(day, 8) + 20 * second)
		self.log(self.one, "Printer", "error", at(day, 9), at(day, 9) + 59 * second)
		self.log(self.one, "Printer", "error", at(day, 10), at(day, 10, 1))  # exactly a minute: shown
		self.log(self.one, "Offline", "Offline", at(day, 11), at(day, 11) + 30 * second)  # Offline: no grace
		details = self.split(self.run_report(station=self.one)[0])[1]
		self.assertEqual([(d["kind"], d["minutes"]) for d in details], [("Printer", 1), ("Offline", 0.5)])
		# an open device row younger than a minute is not shown either
		self.log(self.two, "Scale", "error", add_to_date(now_datetime(), seconds=-20))
		today = str(getdate())
		self.assertEqual(self.run_report(station=self.two, from_date=today, to_date=today)[0], [])
