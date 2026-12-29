import datetime
import json
import os
from unittest.mock import patch

import frappe
from frappe.desk.doctype.dashboard_chart.dashboard_chart import get as get_chart
from frappe.desk.doctype.number_card.number_card import get_result
from frappe.desk.query_report import run
from frappe.modules.import_file import import_file_by_path
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, add_to_date, getdate, now_datetime

from ob_packstation import reports
from ob_packstation.stock_posting import cancel_posting, repost_carton
from ob_packstation.tests.site_settings import use_default_settings

REPORTS = ("Carton Register", "Station Health", "Posting Exceptions", "Label Exceptions")
REPORT_ROLES = {"Pack Station Manager", "Pack Station User", "System Manager"}
CARDS = {
	"Cartons Today": "today",
	"Pieces Today": "pieces",
	"Cartons Waiting to Post": "waiting",
	"Failed Postings": "failed",
	"Held No Work Order": "held",
	"Stations Online": "online",
	"Labels Skipped 30 Days": "skipped",
}
CHARTS = ("Cartons per Day", "Cartons per Station", "Pieces per Item")
# Shift close records live with tests/test_material_balance.py; they share the module's folders.
SHIFT_CARDS = {"Open Shift Runs", "Awaiting Shift Close", "Scrap Percent Today"}
SHIFT_CHARTS = {"Input Output Ratio by Shift"}
# Material Balance and the productivity reports live with their own test modules.
SHIFT_REPORTS = {
	"Material Balance",
	"Productivity by Station",
	"Productivity by Operator",
	"Day-End Stock",
	"Station Downtime",
	"Roll Receipt Variance",
}
MODULE_PATH = os.path.join(os.path.dirname(reports.__file__), "pack_station")


class TestPackStationReports(IntegrationTestCase):
	"""Reports, number cards and charts over cartons seeded inside the test transaction."""

	def setUp(self):
		# Cleanups run last-in first-out: roll back first, then drop cached chart data and the user.
		for chart in CHARTS:
			self.addCleanup(frappe.cache.delete_key, f"chart-data:{chart}")
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		frappe.set_user("Administrator")
		self.items = frappe.get_all("Item", filters={"disabled": 0}, limit=2, pluck="name", order_by="name")
		self.assertEqual(len(self.items), 2)
		self.station = self.make_station("PSR1", self.items[0])
		self.other_station = self.make_station("PSR2", self.items[1])
		self.operator = self.make_operator("PSR-OP1")
		self.other_operator = self.make_operator("PSR-OP2")
		self.sequence = 0
		self.today = getdate()

	# -- fixtures ---------------------------------------------------------------

	def make_station(self, code, item, **values):
		return (
			frappe.get_doc(
				{
					"doctype": "Pack Station",
					"station_code": code,
					"item": item,
					"target_weight_grams": 500,
					"tolerance_grams": 10,
					"packs_per_carton": 2,
					"items_per_pack": 12,
					**values,
				}
			)
			.insert()
			.name
		)

	def make_operator(self, operator_id):
		return (
			frappe.get_doc(
				{
					"doctype": "Pack Operator",
					"operator_id": operator_id,
					"full_name": f"Name {operator_id}",
					"role": "Operator",
					"enabled": 1,
					"all_stations": 1,
				}
			)
			.insert()
			.name
		)

	def make_carton(self, closed_at=None, station=None, item=None, operator=None, packs=2, **values):
		"""A carton of `packs` packs of 12 pieces; stock fields are written as the posting job would."""
		self.sequence += 1
		stock = {key: values.pop(key) for key in list(values) if key.startswith("stock_")}
		carton = frappe.get_doc(
			{
				"doctype": "Carton",
				"carton_code": f"PSR-{self.sequence:04d}",
				"station": station or self.station,
				"item": item or self.items[0],
				"operator": operator or self.operator,
				"status": "Closed",
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 2,
				"items_per_pack": 12,
				"pack_count": packs,
				"total_weight_grams": 500 * packs,
				"packs": [{"sequence": n + 1, "weight_grams": 500} for n in range(packs)],
				"closed_at": closed_at or now_datetime(),
				**values,
			}
		).insert()
		if stock:
			frappe.db.set_value("Carton", carton.name, stock, update_modified=False)
		return carton.name

	def make_override_carton(self, **values):
		if not frappe.db.exists("Pack Operator", "PSR-SUP1"):
			frappe.get_doc(
				{"doctype": "Pack Operator", "operator_id": "PSR-SUP1", "full_name": "Sup", "role": "Supervisor"}
			).insert()
		return self.make_carton(
			**{
				"gross_weight_grams": 1480,
				"expected_gross_grams": 1350,
				"packing_weight_grams": 350,
				"box_tolerance_grams": 50,
				"box_weighed": 1,
				"box_override": 1,
				"override_reason": "Different carton used",
				"override_supervisor": "PSR-SUP1",
				**values,
			}
		)

	def make_user(self, email, *roles):
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Reports", "send_welcome_email": 0}
		).insert()
		if roles:
			user.add_roles(*roles)
		return email

	def run_report(self, name, **filters):
		result = run(name, filters=filters, ignore_prepared_report=True)
		return result["result"], result["columns"], result.get("message")

	def names(self, rows, key="carton"):
		return [row[key] for row in rows]

	def card(self, name):
		"""The card's number as the desk computes it, for the session user."""
		card = frappe.get_doc("Number Card", name)
		if card.type == "Custom":
			return frappe.get_attr(card.method)(filters=card.filters_json)["value"]
		return get_result(card.as_dict(), card.filters_json)

	def chart(self, name):
		data = get_chart(chart_name=name, refresh=1) or {"labels": [], "datasets": [{"values": []}]}
		return dict(zip(data["labels"], data["datasets"][0]["values"], strict=True))

	def at(self, day, hour=10, minute=0):
		return datetime.datetime.combine(day, datetime.time(hour, minute))

	# -- shipped records --------------------------------------------------------

	def test_reports_are_standard_script_reports_on_carton_for_the_pack_station_roles(self):
		for name in REPORTS:
			report = frappe.get_doc("Report", name)
			self.assertEqual(report.report_type, "Script Report", name)
			self.assertEqual(report.is_standard, "Yes", name)
			self.assertEqual(report.module, "Pack Station", name)
			self.assertEqual(report.ref_doctype, "Carton", name)
			self.assertEqual({row.role for row in report.roles}, REPORT_ROLES, name)

	def test_cards_and_charts_are_standard_public_records_of_the_module(self):
		for name in CARDS:
			card = frappe.get_doc("Number Card", name)
			self.assertTrue(card.is_standard and card.is_public, name)
			self.assertEqual(card.module, "Pack Station", name)
			self.assertEqual(card.document_type, "Carton", name)
		for name in CHARTS:
			chart = frappe.get_doc("Dashboard Chart", name)
			self.assertTrue(chart.is_standard and chart.is_public, name)
			self.assertEqual(chart.module, "Pack Station", name)
			self.assertEqual({row.role for row in chart.roles}, REPORT_ROLES, name)
		self.assertEqual(
			frappe.db.count("Number Card", {"module": "Pack Station"}), len(CARDS) + len(SHIFT_CARDS)
		)
		self.assertEqual(
			frappe.db.count("Dashboard Chart", {"module": "Pack Station"}), len(CHARTS) + len(SHIFT_CHARTS)
		)

	def test_importing_the_shipped_files_again_creates_no_duplicates(self):
		for folder, doctype, names in (
			("number_card", "Number Card", set(CARDS) | SHIFT_CARDS),
			("dashboard_chart", "Dashboard Chart", set(CHARTS) | SHIFT_CHARTS),
			("report", "Report", set(REPORTS) | SHIFT_REPORTS | {"Loose Carry Forward"}),
		):
			files = sorted(os.listdir(os.path.join(MODULE_PATH, folder)))
			shipped = [name for name in files if not name.startswith("_")]
			self.assertEqual(len(shipped), len(names), folder)
			for name in shipped:
				import_file_by_path(os.path.join(MODULE_PATH, folder, name, f"{name}.json"), force=True)
			for name in names:
				self.assertEqual(frappe.db.count(doctype, {"name": name}), 1, name)
			self.assertEqual(frappe.db.count(doctype, {"module": "Pack Station"}), len(names), doctype)

	def test_the_closed_at_index_backs_the_date_ranges(self):
		self.assertTrue(frappe.get_meta("Carton").get_field("closed_at").search_index)
		indexes = frappe.db.sql("show index from `tabCarton` where Column_name = 'closed_at'")
		self.assertTrue(indexes)

	# -- roles -----------------------------------------------------------------

	def test_a_pack_station_user_can_run_every_report_and_card(self):
		self.make_carton(stock_status="Failed", label_status="Skipped", label_skip_reason="Printer jam")
		frappe.set_user(self.make_user("psr-user@example.com", "Pack Station User"))
		for name in REPORTS:
			rows, columns, _message = self.run_report(name)
			self.assertTrue(columns, name)
			self.assertIsInstance(rows, list, name)
		for name in CARDS:
			self.assertGreaterEqual(self.card(name), 0, name)
		for name in CHARTS:
			self.assertIsInstance(self.chart(name), dict, name)

	def test_a_user_without_the_roles_cannot_run_reports_or_cards(self):
		frappe.set_user(self.make_user("psr-plain@example.com"))
		for name in REPORTS:
			with self.assertRaises(frappe.PermissionError, msg=name):
				self.run_report(name)
		with self.assertRaises(frappe.PermissionError):
			reports.stations_online()
		with self.assertRaises(frappe.PermissionError):
			reports.filter_options()

	# -- carton register --------------------------------------------------------

	def test_carton_register_lists_cartons_in_the_range_newest_first(self):
		old = self.make_carton(self.at(add_days(self.today, -3)))
		first = self.make_carton(self.at(self.today, 9))
		second = self.make_carton(self.at(self.today, 11), packs=1, is_partial=1)
		self.make_carton(self.at(add_days(self.today, -40)))
		rows, columns, _message = self.run_report(
			"Carton Register", from_date=add_days(self.today, -7), to_date=self.today, station=self.station
		)
		self.assertEqual(self.names(rows), [second, first, old])
		fields = [column["fieldname"] for column in columns]
		for field in (
			"carton",
			"closed_at",
			"station",
			"item",
			"operator",
			"status",
			"pack_count",
			"qty",
			"total_weight_grams",
			"is_partial",
			"label_status",
			"stock_status",
			"stock_entry",
		):
			self.assertIn(field, fields)
		by_name = {row["carton"]: row for row in rows}
		self.assertEqual(by_name[second]["qty"], 12)
		self.assertEqual(by_name[second]["is_partial"], 1)
		self.assertEqual(by_name[first]["qty"], 24)

	def test_carton_register_shows_net_gross_and_the_override_flag(self):
		weighed = self.make_carton(
			gross_weight_grams=1362,
			box_weighed=1,
			packing_weight_grams=350,
			box_tolerance_grams=50,
			expected_gross_grams=1350,
		)
		overridden = self.make_override_carton()
		older = self.make_carton()
		rows, columns, _message = self.run_report("Carton Register", station=self.station)
		by_name = {row["carton"]: row for row in rows}
		labels = {column["fieldname"]: column["label"] for column in columns}
		self.assertEqual(labels["total_weight_grams"], "Net (g)")
		self.assertEqual(labels["gross_weight_grams"], "Gross (g)")
		self.assertEqual(labels["box_weighed"], "Box Weighed")
		self.assertEqual(labels["box_override"], "Box Override")
		self.assertEqual(labels["override_reason"], "Override Reason")
		self.assertEqual(labels["override_supervisor"], "Override By")
		self.assertEqual(
			(by_name[weighed]["total_weight_grams"], by_name[weighed]["gross_weight_grams"]), (1000, 1362)
		)
		self.assertEqual((by_name[weighed]["box_weighed"], by_name[weighed]["box_override"]), (1, 0))
		self.assertEqual((by_name[overridden]["box_weighed"], by_name[overridden]["box_override"]), (1, 1))
		self.assertEqual(by_name[overridden]["override_supervisor"], "PSR-SUP1")
		self.assertEqual((by_name[older]["box_weighed"], by_name[older]["box_override"]), (0, 0))

	def test_carton_register_lists_only_overridden_boxes_when_asked(self):
		self.make_carton()
		overridden = self.make_override_carton()
		rows, _columns, _message = self.run_report("Carton Register", station=self.station, box_override=1)
		self.assertEqual(self.names(rows), [overridden])
		rows, _columns, _message = self.run_report("Carton Register", station=self.station, box_override=0)
		self.assertEqual(len(rows), 2)

	def test_carton_register_escapes_the_override_reason(self):
		carton = self.make_override_carton()
		frappe.db.set_value("Carton", carton, "override_reason", "<script>alert(1)</script>")
		rows, _columns, _message = self.run_report("Carton Register", station=self.station, box_override=1)
		self.assertNotIn("<script>", rows[0]["override_reason"])
		self.assertIn("&lt;script&gt;", rows[0]["override_reason"])

	def test_carton_register_respects_every_filter(self):
		plain = self.make_carton()
		other_station = self.make_carton(station=self.other_station)
		other_item = self.make_carton(item=self.items[1])
		other_operator = self.make_carton(operator=self.other_operator)
		failed = self.make_carton(stock_status="Failed")
		skipped = self.make_carton(label_status="Skipped", label_skip_reason="No paper")
		ours = {plain, other_item, other_operator, failed, skipped}

		def register(**filters):
			rows, _columns, _message = self.run_report("Carton Register", **filters)
			return set(self.names(rows)) & (ours | {other_station})

		self.assertEqual(register(station=self.station), ours)
		self.assertEqual(register(station=self.other_station), {other_station})
		self.assertEqual(register(station=self.station, item=self.items[1]), {other_item})
		self.assertEqual(register(operator=self.other_operator), {other_operator})
		self.assertEqual(register(station=self.station, stock_status="Failed"), {failed})
		self.assertEqual(register(station=self.station, label_status="Skipped"), {skipped})
		self.assertEqual(
			register(station=self.station, stock_status="Not Applicable", label_status="Pending"),
			{plain, other_item, other_operator},
		)

	def test_carton_register_dates_are_whole_days_in_the_site_timezone(self):
		midnight = datetime.datetime.combine(self.today, datetime.time.min)
		yesterday_late = self.make_carton(midnight - datetime.timedelta(seconds=30))
		today_early = self.make_carton(midnight + datetime.timedelta(seconds=30))
		today_late = self.make_carton(midnight + datetime.timedelta(hours=23, minutes=59, seconds=59))
		rows, _columns, _message = self.run_report(
			"Carton Register", from_date=self.today, to_date=self.today, station=self.station
		)
		self.assertEqual(set(self.names(rows)), {today_early, today_late})
		rows, _columns, _message = self.run_report(
			"Carton Register", from_date=add_days(self.today, -1), to_date=add_days(self.today, -1)
		)
		self.assertIn(yesterday_late, self.names(rows))
		self.assertNotIn(today_early, self.names(rows))

	def test_carton_register_defaults_to_the_last_seven_days(self):
		recent = self.make_carton(self.at(add_days(self.today, -6)))
		older = self.make_carton(self.at(add_days(self.today, -7)))
		rows, _columns, _message = self.run_report("Carton Register", station=self.station)
		self.assertIn(recent, self.names(rows))
		self.assertNotIn(older, self.names(rows))

	def test_carton_register_refuses_a_reversed_or_overlong_range(self):
		with self.assertRaisesRegex(frappe.ValidationError, "From Date must be on or before To Date"):
			self.run_report("Carton Register", from_date=self.today, to_date=add_days(self.today, -1))
		with self.assertRaisesRegex(frappe.ValidationError, "at most 366 days"):
			self.run_report("Carton Register", from_date=add_days(self.today, -366), to_date=self.today)
		rows, _columns, _message = self.run_report(
			"Carton Register", from_date=add_days(self.today, -365), to_date=self.today
		)
		self.assertIsInstance(rows, list)

	def test_carton_register_refuses_an_unknown_status(self):
		with self.assertRaises(frappe.ValidationError):
			self.run_report("Carton Register", stock_status="Bogus")
		with self.assertRaises(frappe.ValidationError):
			self.run_report("Carton Register", label_status="Bogus")

	def test_carton_register_stops_at_the_row_limit_and_says_so(self):
		for _n in range(3):
			self.make_carton()
		with patch.object(reports, "ROW_LIMIT", 2):
			rows, _columns, message = self.run_report("Carton Register", station=self.station)
		self.assertEqual(len(rows), 2)
		self.assertIn("first 2", message)
		rows, _columns, message = self.run_report("Carton Register", station=self.station)
		self.assertEqual(len(rows), 3)
		self.assertFalse(message)

	# -- station health ---------------------------------------------------------

	def test_station_health_shows_age_telemetry_and_online_within_five_minutes(self):
		now = now_datetime()
		frappe.db.set_value(
			"Pack Station",
			self.station,
			{
				"last_seen": add_to_date(now, minutes=-2),
				"sync_pending": 3,
				"scale_state": "ok",
				"printer_state": "paper_out",
				"software_version": "1.4.0",
			},
		)
		frappe.db.set_value("Pack Station", self.other_station, "last_seen", add_to_date(now, minutes=-10))
		silent = self.make_station("PSR3", self.items[0])
		self.make_carton()
		self.make_carton(self.at(add_days(self.today, -1)))
		rows, columns, _message = self.run_report("Station Health")
		by_station = {row["station"]: row for row in rows}
		fields = [column["fieldname"] for column in columns]
		for field in (
			"station",
			"last_seen",
			"minutes_since_seen",
			"online",
			"sync_pending",
			"scale_state",
			"printer_state",
			"software_version",
			"cartons_today",
		):
			self.assertIn(field, fields)
		online = by_station[self.station]
		self.assertEqual(online["online"], 1)
		self.assertAlmostEqual(online["minutes_since_seen"], 2, delta=1)
		self.assertEqual(online["sync_pending"], 3)
		self.assertEqual(online["printer_state"], "paper_out")
		self.assertEqual(online["software_version"], "1.4.0")
		self.assertEqual(online["cartons_today"], 1)
		self.assertEqual(by_station[self.other_station]["online"], 0)
		self.assertEqual(by_station[self.other_station]["cartons_today"], 0)
		self.assertEqual(by_station[silent]["online"], 0)
		self.assertIsNone(by_station[silent]["minutes_since_seen"])

	# -- posting exceptions -----------------------------------------------------

	def test_posting_exceptions_lists_failed_and_held_with_error_and_repost(self):
		failed = self.make_carton(
			stock_status="Failed", stock_error="Item has no valuation rate", stock_attempts=5
		)
		held = self.make_carton(stock_status="Held", stock_error="No open Work Order")
		self.make_carton(stock_status="Posted")
		self.make_carton(stock_status="Pending")
		self.make_carton(stock_status="Cancelled")
		self.make_carton()
		rows, columns, _message = self.run_report("Posting Exceptions", station=self.station)
		self.assertEqual(set(self.names(rows)), {failed, held})
		by_name = {row["carton"]: row for row in rows}
		self.assertEqual(by_name[failed]["stock_error"], "Item has no valuation rate")
		self.assertEqual(by_name[failed]["stock_attempts"], 5)
		self.assertEqual(by_name[held]["stock_status"], "Held")
		self.assertEqual(by_name[failed]["repost"], failed)
		self.assertIn("repost", [column["fieldname"] for column in columns])
		rows, _columns, _message = self.run_report(
			"Posting Exceptions", station=self.station, stock_status="Held"
		)
		self.assertEqual(self.names(rows), [held])

	def test_posting_exceptions_keeps_old_failures_unless_a_range_is_chosen(self):
		old = self.make_carton(self.at(add_days(self.today, -200)), stock_status="Failed")
		rows, _columns, _message = self.run_report("Posting Exceptions", station=self.station)
		self.assertEqual(self.names(rows), [old])
		rows, _columns, _message = self.run_report(
			"Posting Exceptions",
			station=self.station,
			from_date=add_days(self.today, -30),
			to_date=self.today,
		)
		self.assertEqual(rows, [])
		with self.assertRaises(frappe.ValidationError):
			self.run_report("Posting Exceptions", stock_status="Posted")

	# -- label exceptions -------------------------------------------------------

	def test_label_exceptions_lists_skipped_labels_with_who_and_why(self):
		skipped = self.make_carton(
			label_status="Skipped", label_skipped_by=self.other_operator, label_skip_reason="Printer jam"
		)
		self.make_carton(label_status="Printed", label_printed_at=now_datetime())
		self.make_carton()
		self.make_carton(
			self.at(add_days(self.today, -45)), label_status="Skipped", label_skip_reason="Too old"
		)
		rows, columns, _message = self.run_report("Label Exceptions", station=self.station)
		self.assertEqual(self.names(rows), [skipped])
		row = rows[0]
		self.assertEqual(row["label_skipped_by"], self.other_operator)
		self.assertEqual(row["skipped_by_name"], f"Name {self.other_operator}")
		self.assertEqual(row["label_skip_reason"], "Printer jam")
		self.assertEqual(row["operator"], self.operator)
		self.assertIn("label_skip_reason", [column["fieldname"] for column in columns])
		rows, _columns, _message = self.run_report("Label Exceptions", skipped_by=self.operator)
		self.assertNotIn(skipped, self.names(rows))

	# -- empty site -------------------------------------------------------------

	def test_an_empty_site_gives_empty_reports_zero_cards_and_empty_charts(self):
		with patch.object(frappe.db, "commit", side_effect=AssertionError("no commit in this test")):
			for table in (
				"Carton Pack",
				"Carton",
				"Pack Station Item",
				"Pack Station",
				"Pack Operator Station",
				"Pack Operator",
			):
				frappe.db.delete(table)
			for name in REPORTS:
				rows, columns, _message = self.run_report(name)
				self.assertEqual(rows, [], name)
				self.assertTrue(columns, name)
			for name in CARDS:
				self.assertEqual(self.card(name), 0, name)
			for name in CHARTS:
				self.assertFalse(any(self.chart(name).values()), name)
			self.assertEqual(reports.filter_options(), {"stations": [], "items": [], "operators": []})

	# -- number cards -----------------------------------------------------------

	def test_number_cards_count_the_right_cartons(self):
		before = {name: self.card(name) for name in CARDS}
		midnight = datetime.datetime.combine(self.today, datetime.time.min)
		self.make_carton(midnight + datetime.timedelta(seconds=30))
		self.make_carton(packs=1, stock_status="Pending")
		self.make_carton(stock_status="Draft")
		self.make_carton(midnight - datetime.timedelta(seconds=30), stock_status="Failed")
		self.make_carton(self.at(add_days(self.today, -3)), stock_status="Held")
		self.make_carton(stock_status="Posted", label_status="Skipped", label_skip_reason="Jam")
		self.make_carton(self.at(add_days(self.today, -29)), label_status="Skipped", label_skip_reason="Jam")
		self.make_carton(self.at(add_days(self.today, -45)), label_status="Skipped", label_skip_reason="Jam")
		self.make_carton(status="Voided")
		frappe.db.set_value(
			"Pack Station", self.station, "last_seen", add_to_date(now_datetime(), minutes=-4)
		)
		frappe.db.set_value(
			"Pack Station", self.other_station, "last_seen", add_to_date(now_datetime(), minutes=-6)
		)
		frappe.set_user(self.make_user("psr-cards@example.com", "Pack Station User"))
		after = {name: self.card(name) for name in CARDS}
		expected = {
			"Cartons Today": 4,
			"Pieces Today": 24 + 12 + 24 + 24,
			"Cartons Waiting to Post": 2,
			"Failed Postings": 1,
			"Held No Work Order": 1,
			"Stations Online": 1,
			"Labels Skipped 30 Days": 2,
		}
		self.assertEqual({name: after[name] - before[name] for name in CARDS}, expected)

	def test_the_stations_card_links_to_station_health(self):
		value = reports.stations_online()
		self.assertEqual(value["route"], ["query-report", "Station Health"])
		self.assertEqual(value["fieldtype"], "Int")

	# -- charts -----------------------------------------------------------------

	def test_charts_return_series(self):
		before = {name: self.chart(name) for name in CHARTS}
		self.make_carton()
		self.make_carton(packs=1)
		self.make_carton(station=self.other_station, item=self.items[1])
		self.make_carton(self.at(add_days(self.today, -1)))
		self.make_carton(self.at(add_days(self.today, -45)))
		self.make_carton(status="Voided")
		after = {name: self.chart(name) for name in CHARTS}

		def grew(name):
			return {
				label: value - before[name].get(label, 0)
				for label, value in after[name].items()
				if value != before[name].get(label, 0)
			}

		self.assertEqual(sum(grew("Cartons per Day").values()), 4)
		self.assertEqual(max(grew("Cartons per Day").values()), 3)
		self.assertEqual(
			grew("Cartons per Station"),
			{self.title("Pack Station", self.station): 3, self.title("Pack Station", self.other_station): 1},
		)
		self.assertEqual(
			grew("Pieces per Item"),
			{self.title("Item", self.items[0]): 24 + 12 + 24, self.title("Item", self.items[1]): 24},
		)

	def title(self, doctype, name):
		field = frappe.get_meta(doctype).title_field
		return frappe.db.get_value(doctype, name, field) if field else name

	# -- filter options ---------------------------------------------------------

	def test_filter_options_list_stations_items_and_operators_for_report_users(self):
		frappe.set_user(self.make_user("psr-options@example.com", "Pack Station User"))
		options = reports.filter_options()
		self.assertIn(self.station, options["stations"])
		item_values = [option["value"] for option in options["items"]]
		self.assertIn(self.items[0], item_values)
		self.assertIn(self.items[1], item_values)
		self.assertIn(
			{"value": self.operator, "label": f"{self.operator}: Name {self.operator}"}, options["operators"]
		)
		self.assertEqual(json.loads(json.dumps(options)), options)

	# -- fix round 1 --------------------------------------------------------------

	def test_waiting_card_says_it_counts_drafts(self):
		self.assertEqual(
			frappe.db.get_value("Number Card", "Cartons Waiting to Post", "label"),
			"Cartons Waiting to Post (incl. drafts)",
		)

	def test_group_by_charts_describe_their_31_day_window(self):
		for name in ("Cartons per Station", "Pieces per Item"):
			message = frappe.db.get_value("Dashboard Chart", name, "empty_state_message")
			self.assertIn("31 days", message, name)

	def test_label_exceptions_default_to_the_cards_31_days(self):
		inside = self.make_carton(
			self.at(add_days(self.today, -30)), label_status="Skipped", label_skip_reason="Jam"
		)
		outside = self.make_carton(
			self.at(add_days(self.today, -31)), label_status="Skipped", label_skip_reason="Jam"
		)
		rows, _columns, _message = self.run_report("Label Exceptions", station=self.station)
		self.assertIn(inside, self.names(rows))
		self.assertNotIn(outside, self.names(rows))

	def test_a_bad_date_gives_a_friendly_message(self):
		for name in ("Carton Register", "Label Exceptions", "Posting Exceptions"):
			for bad in ("0000-00-00", "not-a-date", "2026-13-45"):
				with self.subTest(report=name, date=bad):
					with self.assertRaisesRegex(frappe.ValidationError, "is not a valid date"):
						self.run_report(name, from_date=bad, to_date=self.today)
					with self.assertRaisesRegex(frappe.ValidationError, "is not a valid date"):
						self.run_report(name, from_date=self.today, to_date=bad)

	def test_a_disabled_station_is_never_online(self):
		before = reports.stations_online()["value"]
		frappe.db.set_value(
			"Pack Station",
			self.station,
			{"last_seen": add_to_date(now_datetime(), minutes=-1), "enabled": 0},
		)
		rows, _columns, _message = self.run_report("Station Health")
		self.assertEqual({row["station"]: row for row in rows}[self.station]["online"], 0)
		self.assertEqual(reports.stations_online()["value"], before)

	def test_station_health_says_when_it_stops_at_the_row_limit(self):
		with patch.object(reports, "ROW_LIMIT", 1):
			rows, _columns, message = self.run_report("Station Health")
		self.assertEqual(len(rows), 1)
		self.assertIn("first 1", message)

	# -- markup in report cells ------------------------------------------------

	XSS = '<img src=x onerror="alert(1)">'

	def assert_text_cells_escaped(self, name, rows, columns):
		text = {c["fieldname"] for c in columns if c.get("fieldtype") in ("Data", "Small Text", "Text")}
		self.assertTrue(rows, name)
		for row in rows:
			for field in text:
				value = row.get(field)
				if isinstance(value, str):
					self.assertNotIn("<", value, f"{name}.{field}")
					self.assertNotIn('"', value, f"{name}.{field}")

	def test_station_written_text_is_escaped_in_every_report(self):
		carton = self.make_carton(
			stock_status="Failed", label_status="Skipped", label_skip_reason="Jam", stock_error="x"
		)
		frappe.db.set_value(
			"Carton",
			carton,
			{
				"operator": self.XSS,
				"label_skipped_by": self.XSS,
				"label_skip_reason": self.XSS,
				"stock_error": self.XSS,
			},
			update_modified=False,
		)
		frappe.db.set_value(
			"Pack Station",
			self.station,
			{"scale_state": self.XSS, "printer_state": self.XSS, "software_version": self.XSS},
		)
		for name in REPORTS:
			rows, columns, _message = self.run_report(name)
			rows = [row for row in rows if row.get("carton") == carton or row.get("station") == self.station]
			self.assert_text_cells_escaped(name, rows, columns)
		rows, _columns, _message = self.run_report("Label Exceptions", station=self.station)
		self.assertEqual(rows[0]["label_skip_reason"], frappe.utils.escape_html(self.XSS))

	def test_names_cannot_carry_markup(self):
		with self.assertRaises(frappe.NameError):
			self.make_station(self.XSS, self.items[0])
		with self.assertRaises(frappe.NameError):
			self.make_operator(self.XSS)
		with self.assertRaises(frappe.NameError):
			frappe.get_doc(
				{
					"doctype": "Carton",
					"carton_code": self.XSS,
					"station": self.station,
					"item": self.items[0],
					"status": "Closed",
					"target_weight_grams": 500,
					"tolerance_grams": 10,
					"packs_per_carton": 2,
					"items_per_pack": 12,
					"pack_count": 1,
					"total_weight_grams": 500,
					"packs": [{"sequence": 1, "weight_grams": 500}],
					"closed_at": now_datetime(),
				}
			).insert()

	# -- cancel posting ----------------------------------------------------------

	def as_manager(self):
		frappe.set_user(self.make_user("psr-manager@example.com", "Pack Station Manager"))

	def test_cancel_posting_is_a_manager_post_action(self):
		self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[cancel_posting], ["POST"])
		carton = self.make_carton(stock_status="Failed")
		frappe.set_user(self.make_user("psr-reader@example.com", "Pack Station User"))
		with self.assertRaises(frappe.PermissionError):
			cancel_posting(carton, "No longer needed")
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Carton", carton, "stock_status"), "Failed")

	def test_cancel_posting_of_failed_held_and_pending_cartons(self):
		before = {name: self.card(name) for name in ("Failed Postings", "Held No Work Order")}
		cartons = {
			status: self.make_carton(stock_status=status, stock_error="Item has no valuation rate")
			for status in ("Failed", "Held", "Pending")
		}
		self.as_manager()
		for status, carton in cartons.items():
			with self.subTest(status=status):
				self.assertEqual(cancel_posting(carton, " Sample carton, not stock "), "Cancelled")
				self.assertEqual(frappe.db.get_value("Carton", carton, "stock_status"), "Cancelled")
				comment = frappe.get_all(
					"Comment",
					filters={"reference_doctype": "Carton", "reference_name": carton},
					pluck="content",
				)
				self.assertTrue(
					any(
						"Sample carton, not stock" in text and "psr-manager@example.com" in text
						for text in comment
					),
					comment,
				)
		frappe.set_user("Administrator")
		rows, _columns, _message = self.run_report("Posting Exceptions", station=self.station)
		self.assertEqual(rows, [])
		self.assertEqual({name: self.card(name) for name in before}, before)

	def test_cancel_posting_refuses_other_statuses_entries_and_a_blank_reason(self):
		others = {
			status: self.make_carton(stock_status=status)
			for status in ("Posted", "Draft", "Not Applicable", "Cancelled")
		}
		linked = self.make_carton(stock_status="Failed", stock_entry="MAT-STE-PSR-0001")
		failed = self.make_carton(stock_status="Failed")
		self.as_manager()
		for status, carton in others.items():
			with self.subTest(status=status), self.assertRaises(frappe.ValidationError):
				cancel_posting(carton, "Why")
			self.assertEqual(frappe.db.get_value("Carton", carton, "stock_status"), status)
		with self.assertRaisesRegex(frappe.ValidationError, "MAT-STE-PSR-0001"):
			cancel_posting(linked, "Why")
		self.assertEqual(frappe.db.get_value("Carton", linked, "stock_status"), "Failed")
		for reason in ("", "   ", None):
			with self.subTest(reason=reason), self.assertRaises(frappe.ValidationError):
				cancel_posting(failed, reason)
		self.assertEqual(frappe.db.get_value("Carton", failed, "stock_status"), "Failed")
		with self.assertRaises(frappe.DoesNotExistError):
			cancel_posting("PSR-NOPE", "Why")

	def test_a_cancelled_posting_can_be_reposted(self):
		carton = self.make_carton(stock_status="Held")
		self.as_manager()
		cancel_posting(carton, "Wrong item")
		with (
			patch("ob_packstation.stock_posting.posting_enabled", return_value=True),
			patch("ob_packstation.stock_posting.post_carton", return_value="Pending") as post,
		):
			self.assertEqual(repost_carton(carton), "Pending")
		post.assert_called_once_with(carton)
		self.assertEqual(frappe.db.get_value("Carton", carton, "stock_status"), "Pending")
