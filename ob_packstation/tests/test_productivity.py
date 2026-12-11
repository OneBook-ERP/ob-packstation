"""Productivity by Station and by Operator: active time, targets, grouping, role gate, escaping."""

import datetime

import frappe
from frappe.desk.query_report import run
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from ob_packstation import productivity
from ob_packstation.productivity import active_hours
from ob_packstation.tests.site_settings import use_default_settings

STATION_REPORT = "Productivity by Station"
OPERATOR_REPORT = "Productivity by Operator"


def at(hour, minute=0, day_offset=0):
	return datetime.datetime.combine(getdate(), datetime.time(hour, minute)) + datetime.timedelta(days=day_offset)


class TestActiveHours(IntegrationTestCase):
	"""The pure rule of spec Decision 3, on explicit numbers."""

	def test_fewer_than_two_cartons_have_no_active_time(self):
		self.assertEqual(active_hours([], 30), 0.0)
		self.assertEqual(active_hours([at(8)], 30), 0.0)

	def test_breaks_are_not_counted_and_the_first_carton_gets_an_average_gap(self):
		times = [at(8, 0), at(8, 10), at(8, 25), at(9, 40), at(9, 50)]
		# counted gaps 10 + 15 + 10 = 35 min (the 75 minute gap is a break); average 35/3 for the first
		self.assertAlmostEqual(active_hours(times, 30), (35 + 35 / 3) / 60)

	def test_a_gap_exactly_at_the_limit_is_counted(self):
		self.assertAlmostEqual(active_hours([at(8, 0), at(8, 30)], 30), 1.0)  # 30 + average 30
		self.assertEqual(active_hours([at(8, 0), at(8, 31)], 30), 0.0)  # only a break: nothing counted

	def test_input_order_does_not_matter(self):
		self.assertAlmostEqual(active_hours([at(8, 20), at(8, 0), at(8, 10)], 30), (20 + 10) / 60)

	def test_the_break_gap_is_a_parameter(self):
		self.assertAlmostEqual(active_hours([at(8, 0), at(8, 45)], 60), 1.5)
		self.assertEqual(active_hours([at(8, 0), at(8, 45)], 30), 0.0)


class TestTargetFor(IntegrationTestCase):
	def test_item_row_wins_over_the_header_and_zero_is_no_target(self):
		targets = {"S": {"header": ("A", 100), "items": {"A": 50, "B": 0, "C": 70}}}
		self.assertEqual(productivity.target_for(targets, "S", "A"), 50)
		self.assertIsNone(productivity.target_for(targets, "S", "B"))
		self.assertEqual(productivity.target_for(targets, "S", "C"), 70)
		self.assertIsNone(productivity.target_for(targets, "S", "D"))
		self.assertIsNone(productivity.target_for(targets, "other", "A"))


class TestProductivityReports(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		frappe.set_user("Administrator")
		self.items = frappe.get_all("Item", filters={"disabled": 0}, limit=2, pluck="name", order_by="name")
		self.assertEqual(len(self.items), 2)
		self.station = self.make_station("PRD1", self.items[0])
		self.other_station = self.make_station("PRD2", self.items[1])
		self.operator = self.make_operator("PRD-OP1")
		self.other_operator = self.make_operator("PRD-OP2")
		self.sequence = 0
		self.today = getdate()

	# -- fixtures -----------------------------------------------------------------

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

	def make_operator(self, operator_id, full_name=None):
		return (
			frappe.get_doc(
				{
					"doctype": "Pack Operator",
					"operator_id": operator_id,
					"full_name": full_name or f"Name {operator_id}",
					"role": "Operator",
					"enabled": 1,
					"all_stations": 1,
				}
			)
			.insert()
			.name
		)

	def make_carton(self, closed_at, station=None, item=None, operator=None, packs=2, no_operator=False):
		"""A carton of `packs` packs of 12 pieces (24 pieces, 1 kg for two packs)."""
		self.sequence += 1
		return (
			frappe.get_doc(
				{
					"doctype": "Carton",
					"carton_code": f"PRD-{self.sequence:04d}",
					"station": station or self.station,
					"item": item or self.items[0],
					"operator": None if no_operator else (operator or self.operator),
					"status": "Closed",
					"target_weight_grams": 500,
					"tolerance_grams": 10,
					"packs_per_carton": 2,
					"items_per_pack": 12,
					"pack_count": packs,
					"total_weight_grams": 500 * packs,
					"packs": [{"sequence": n + 1, "weight_grams": 500} for n in range(packs)],
					"closed_at": closed_at,
				}
			)
			.insert()
			.name
		)

	def burst(self, times, **values):
		for moment in times:
			self.make_carton(moment, **values)

	def run_report(self, name=STATION_REPORT, **filters):
		filters.setdefault("from_date", add_days(self.today, -3))
		filters.setdefault("to_date", add_days(self.today, 1))
		result = run(name, filters=filters, ignore_prepared_report=True)
		return result["result"], result["columns"], result.get("message")

	def make_user(self, email, *roles):
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Prod", "send_welcome_email": 0}
		).insert()
		if roles:
			user.add_roles(*roles)
		return email

	# -- station report -------------------------------------------------------------

	def test_station_row_with_the_break_example(self):
		self.burst([at(8, 0), at(8, 10), at(8, 25), at(9, 40), at(9, 50)])
		rows, columns, message = self.run_report(station=self.station)
		self.assertEqual(len(rows), 1)
		row = rows[0]
		self.assertEqual((row["station"], row["item"], row["cartons"]), (self.station, self.items[0], 5))
		self.assertEqual(row["pieces"], 120)
		self.assertAlmostEqual(row["net_kg"], 5.0)
		expected_hours = (35 + 35 / 3) / 60
		self.assertAlmostEqual(row["active_hours"], expected_hours, places=2)
		self.assertAlmostEqual(row["pieces_per_hour"], 120 / expected_hours, places=1)
		self.assertIsNone(row["target_per_hour"])
		self.assertIsNone(row["percent_of_target"])
		self.assertIn("30", message)
		self.assertIn("break", message.lower())
		self.assertEqual(
			[c["fieldname"] for c in columns],
			["station", "item", "cartons", "pieces", "net_kg", "active_hours", "pieces_per_hour",
			 "target_per_hour", "percent_of_target"],
		)

	def test_a_single_carton_has_no_rate(self):
		self.make_carton(at(8))
		row = self.run_report(station=self.station)[0][0]
		self.assertEqual((row["cartons"], row["pieces"]), (1, 24))
		self.assertEqual(row["active_hours"], 0)
		self.assertIsNone(row["pieces_per_hour"])
		self.assertIsNone(row["percent_of_target"])

	def test_two_cartons_exactly_at_the_gap_are_counted(self):
		self.burst([at(8, 0), at(8, 30)])
		row = self.run_report(station=self.station)[0][0]
		self.assertAlmostEqual(row["active_hours"], 1.0)
		self.assertAlmostEqual(row["pieces_per_hour"], 48.0)

	def test_the_break_gap_comes_from_the_settings(self):
		settings = frappe.get_doc("Pack Station Settings")
		settings.break_gap_minutes = 60
		settings.save()
		self.burst([at(8, 0), at(8, 45)])
		row = self.run_report(station=self.station)[0][0]
		self.assertAlmostEqual(row["active_hours"], 1.5)
		self.assertIn("60", self.run_report(station=self.station)[2])

	def test_a_break_across_midnight_is_never_counted(self):
		# 23:50 and 00:10 are 20 minutes apart but on two days: no day has two cartons
		yesterday = add_days(self.today, -1)
		self.make_carton(datetime.datetime.combine(yesterday, datetime.time(23, 50)))
		self.make_carton(datetime.datetime.combine(self.today, datetime.time(0, 10)))
		row = self.run_report(station=self.station)[0][0]
		self.assertEqual(row["cartons"], 2)
		self.assertEqual(row["active_hours"], 0)
		self.assertIsNone(row["pieces_per_hour"])

	def test_days_are_summed_after_they_are_computed(self):
		yesterday = datetime.datetime.combine(add_days(self.today, -1), datetime.time(8, 0))
		self.burst([yesterday, yesterday + datetime.timedelta(minutes=10)])
		self.burst([at(8, 0), at(8, 20)])
		row = self.run_report(station=self.station)[0][0]
		# 10 + 10 (first-carton average) and 20 + 20 minutes
		self.assertAlmostEqual(row["active_hours"], 60 / 60)
		self.assertEqual(row["pieces"], 96)
		self.assertAlmostEqual(row["pieces_per_hour"], 96.0)

	def test_a_day_with_one_carton_adds_pieces_but_not_to_the_rate(self):
		yesterday = datetime.datetime.combine(add_days(self.today, -1), datetime.time(8, 0))
		self.make_carton(yesterday)
		self.burst([at(8, 0), at(8, 30)])
		row = self.run_report(station=self.station)[0][0]
		self.assertEqual(row["pieces"], 72)
		self.assertAlmostEqual(row["active_hours"], 1.0)
		self.assertAlmostEqual(row["pieces_per_hour"], 48.0)

	def test_item_mix_gives_a_row_per_item(self):
		self.burst([at(8, 0), at(8, 10)])
		self.burst([at(8, 20), at(8, 30)], item=self.items[1])
		rows = self.run_report(station=self.station)[0]
		self.assertEqual(sorted(row["item"] for row in rows), sorted(self.items))
		self.assertTrue(all(row["cartons"] == 2 for row in rows))

	def test_targets_percent_and_fallbacks(self):
		station = self.make_station(
			"PRD3",
			self.items[0],
			target_pieces_per_hour=100,
			items=[{"item": self.items[1], "target_weight_grams": 500, "tolerance_grams": 10, "packs_per_carton": 2, "items_per_pack": 12, "target_pieces_per_hour": 60}],
		)
		self.burst([at(8, 0), at(8, 30)], station=station)  # header item: 48 per hour
		self.burst([at(9, 0), at(9, 30)], station=station, item=self.items[1])  # row target 60
		rows = {row["item"]: row for row in self.run_report(station=station)[0]}
		header = rows[self.items[0]]
		self.assertEqual(header["target_per_hour"], 100)
		self.assertAlmostEqual(header["percent_of_target"], 48.0)
		child = rows[self.items[1]]
		self.assertEqual(child["target_per_hour"], 60)
		self.assertAlmostEqual(child["percent_of_target"], 80.0)

	def test_no_target_means_no_percent(self):
		station = self.make_station("PRD5", self.items[0])
		self.burst([at(8, 0), at(8, 30)], station=station)
		row = self.run_report(station=station)[0][0]
		self.assertIsNone(row["target_per_hour"])
		self.assertIsNone(row["percent_of_target"])
		self.assertAlmostEqual(row["pieces_per_hour"], 48.0)

	def test_target_without_a_rate_has_no_percent(self):
		station = self.make_station("PRD6", self.items[0], target_pieces_per_hour=100)
		self.make_carton(at(8), station=station)
		row = self.run_report(station=station)[0][0]
		self.assertEqual(row["target_per_hour"], 100)
		self.assertIsNone(row["percent_of_target"])

	def test_filters(self):
		self.burst([at(8, 0), at(8, 10)])
		self.burst([at(8, 0), at(8, 10)], station=self.other_station, item=self.items[1])
		self.assertEqual(len(self.run_report(station=self.station)[0]), 1)
		self.assertEqual(len(self.run_report(station=self.station, item=self.items[1])[0]), 0)
		line = frappe.get_doc({"doctype": "Workstation", "workstation_name": "PRD Line"}).insert().name
		frappe.db.set_value("Pack Station", self.other_station, "workstation", line)
		rows = self.run_report(line=line)[0]
		self.assertEqual([row["station"] for row in rows], [self.other_station])
		yesterday = add_days(self.today, -1)
		rows = self.run_report(station=self.station, from_date=yesterday, to_date=yesterday)[0]
		self.assertEqual(rows, [])

	def test_only_closed_cartons_count(self):
		self.burst([at(8, 0), at(8, 10)])
		name = self.make_carton(at(8, 20))
		frappe.db.set_value("Carton", name, "status", "Open")
		self.assertEqual(self.run_report(station=self.station)[0][0]["cartons"], 2)

	def test_empty_range_and_bad_dates(self):
		rows, columns, _message = self.run_report(station=self.station)
		self.assertEqual(rows, [])
		self.assertTrue(columns)
		with self.assertRaises(frappe.ValidationError):
			self.run_report(from_date=self.today, to_date=add_days(self.today, -1))

	def test_station_report_roles(self):
		self.burst([at(8, 0), at(8, 10)])
		for roles, allowed in (
			(("Pack Station User",), True),
			(("Pack Station Manager",), True),
			((), False),
		):
			email = self.make_user(f"prd-role{int(allowed)}{len(roles)}{roles[0][13:17].lower() if roles else 'x'}@example.com", *roles)
			frappe.set_user(email)
			if allowed:
				self.assertEqual(len(self.run_report(station=self.station)[0]), 1)
			else:
				with self.assertRaises(frappe.PermissionError):
					self.run_report(station=self.station)
			frappe.set_user("Administrator")

	def test_station_text_is_escaped(self):
		name = self.make_carton(at(8, 0))
		frappe.db.set_value("Carton", name, "station", "<b>X</b>")
		row = self.run_report(station="<b>X</b>")[0][0]
		self.assertNotIn("<b>", row["station"])
		self.assertIn("&lt;b&gt;", row["station"])

	# -- operator report ------------------------------------------------------------

	def test_operator_rows_and_names(self):
		self.burst([at(8, 0), at(8, 30)])
		rows = self.run_report(OPERATOR_REPORT, station=self.station)[0]
		self.assertEqual(len(rows), 1)
		row = rows[0]
		self.assertEqual((row["operator"], row["cartons"], row["pieces"]), (self.operator, 2, 48))
		self.assertEqual(row["operator_name"], f"Name {self.operator}")
		self.assertAlmostEqual(row["active_hours"], 1.0)
		self.assertAlmostEqual(row["pieces_per_hour"], 48.0)

	def test_operator_on_two_stations_is_one_row_per_item_with_merged_times(self):
		# 08:00 on station A, 08:10 on station B, 08:20 on A: same item, one operator, one shift
		station_b = self.make_station("PRD7", self.items[0])
		self.make_carton(at(8, 0))
		self.make_carton(at(8, 10), station=station_b)
		self.make_carton(at(8, 20))
		rows = self.run_report(OPERATOR_REPORT, operator=self.operator)[0]
		rows = [row for row in rows if row["item"] == self.items[0]]
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["cartons"], 3)
		self.assertAlmostEqual(rows[0]["active_hours"], 30 / 60)  # 10 + 10 + average 10

	def test_operator_target_is_blank_unless_every_station_has_one(self):
		with_target = self.make_station("PRD8", self.items[0], target_pieces_per_hour=100)
		without = self.make_station("PRD9", self.items[0])
		self.burst([at(8, 0), at(8, 10)], station=with_target)
		rows = self.run_report(OPERATOR_REPORT, operator=self.operator, station=with_target)[0]
		self.assertEqual(rows[0]["target_per_hour"], 100)
		self.assertAlmostEqual(rows[0]["percent_of_target"], 24 * 2 / (20 / 60) / 100 * 100)
		self.burst([at(9, 0), at(9, 10)], station=without)
		rows = self.run_report(OPERATOR_REPORT, operator=self.operator)[0]
		mixed = [r for r in rows if r["item"] == self.items[0] and r["cartons"] == 4]
		self.assertEqual(len(mixed), 1)
		self.assertIsNone(mixed[0]["target_per_hour"])
		self.assertIsNone(mixed[0]["percent_of_target"])

	def test_cartons_without_an_operator_are_grouped(self):
		station = self.make_station("PRD10", self.items[0])
		for moment in (at(8, 0), at(8, 10), at(8, 20)):
			self.make_carton(moment, station=station, no_operator=True)
		rows = self.run_report(OPERATOR_REPORT, station=station)[0]
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["operator"], "No operator")
		self.assertEqual(rows[0]["cartons"], 3)
		self.assertIsNone(rows[0].get("employee"))

	def test_operator_report_is_manager_only(self):
		self.burst([at(8, 0), at(8, 10)])
		user = self.make_user("prd-user@example.com", "Pack Station User")
		manager = self.make_user("prd-manager@example.com", "Pack Station Manager")
		frappe.set_user(user)
		with self.assertRaises(frappe.PermissionError):
			self.run_report(OPERATOR_REPORT, station=self.station)
		with self.assertRaises(frappe.PermissionError):
			productivity.operator_filter_options()
		self.assertNotIn("operators", productivity.filter_options())
		frappe.set_user(manager)
		self.assertEqual(len(self.run_report(OPERATOR_REPORT, station=self.station)[0]), 1)
		self.assertIn(self.operator, [row["value"] for row in productivity.operator_filter_options()])

	def test_operator_text_is_escaped(self):
		operator = self.make_operator("PRD-OP3")
		frappe.db.set_value("Pack Operator", operator, "full_name", "<img src=x>")
		self.burst([at(8, 0), at(8, 10)], operator=operator)
		row = self.run_report(OPERATOR_REPORT, operator=operator)[0][0]
		self.assertNotIn("<img", row["operator_name"])

	def test_operator_filter_and_empty_range(self):
		self.burst([at(8, 0), at(8, 10)], operator=self.other_operator)
		self.assertEqual(self.run_report(OPERATOR_REPORT, operator=self.operator)[0], [])

	# -- filter options -------------------------------------------------------------

	def test_filter_options_include_lines(self):
		line = frappe.get_doc({"doctype": "Workstation", "workstation_name": "PRD Line 2"}).insert().name
		frappe.db.set_value("Pack Station", self.station, "workstation", line)
		options = productivity.filter_options()
		self.assertIn(line, options["lines"])
		self.assertIn(self.station, options["stations"])
		self.assertIn(self.items[0], [row["value"] for row in options["items"]])
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			productivity.filter_options()

	# -- fix round: one timeline per key and day; the aggregate cap -------------------

	def alternate(self, steps, **values):
		"""Cartons from 08:00 every 5 minutes, items alternating (the first item first)."""
		for step in range(steps):
			self.make_carton(at(8, 0) + datetime.timedelta(minutes=5 * step), item=self.items[step % 2], **values)

	def test_interleaved_items_count_the_wall_time_once(self):
		# 08:00 to 10:00 every 5 minutes, A and B alternating: 25 cartons, 24 gaps of 5 minutes.
		# One timeline: 120 counted minutes plus one average gap of 5 for the first carton = 125.
		# Each carton is credited the gap before it: A gets 12 gaps + the first average = 65 minutes,
		# B gets 12 gaps = 60 minutes. Per item timelines would have given 130 + 120 = 250.
		self.alternate(25)
		rows = {row["item"]: row for row in self.run_report(station=self.station)[0]}
		first, second = rows[self.items[0]], rows[self.items[1]]
		self.assertEqual((first["cartons"], second["cartons"]), (13, 12))
		self.assertAlmostEqual(first["active_hours"], round(65 / 60, 2))
		self.assertAlmostEqual(second["active_hours"], 1.0)
		self.assertAlmostEqual(first["pieces_per_hour"], round(13 * 24 / (65 / 60), 1))
		self.assertAlmostEqual(second["pieces_per_hour"], 288.0)
		moments = [at(8, 0) + datetime.timedelta(minutes=5 * step) for step in range(25)]
		self.assertAlmostEqual(
			sum(productivity.credited_hours([(m, None) for m in moments], 30).values()), active_hours(moments, 30)
		)
		operator_rows = self.run_report(OPERATOR_REPORT, operator=self.operator)[0]
		self.assertAlmostEqual(sum(row["active_hours"] for row in operator_rows), round(65 / 60, 2) + 1.0)

	def test_a_short_switch_to_another_item_is_not_counted_twice(self):
		# A 08:00, 08:10; B 08:20, 08:30, 08:40; A 08:50: six cartons, five gaps of 10 minutes.
		for minute, item in ((0, 0), (10, 0), (20, 1), (30, 1), (40, 1), (50, 0)):
			self.make_carton(at(8, minute), item=self.items[item])
		rows = {row["item"]: row for row in self.run_report(station=self.station)[0]}
		self.assertAlmostEqual(rows[self.items[0]]["active_hours"], 0.5)  # 10 + 10 + first average 10
		self.assertAlmostEqual(rows[self.items[1]]["active_hours"], 0.5)  # 10 + 10 + 10

	def test_the_aggregate_cap_keeps_the_newest_cartons_and_says_so(self):
		from unittest.mock import patch

		from ob_packstation import reports

		self.make_carton(at(8, 0, day_offset=-1))
		self.burst([at(8, 0), at(8, 10)])
		with patch.object(reports, "AGGREGATE_LIMIT", 2):
			rows, _columns, message = self.run_report(station=self.station)
		self.assertEqual(rows[0]["cartons"], 2)  # today's two, not yesterday's
		self.assertAlmostEqual(rows[0]["active_hours"], 20 / 60, places=2)
		self.assertIn("newest 2 cartons", message)
		rows, _columns, message = self.run_report(station=self.station)
		self.assertEqual(rows[0]["cartons"], 3)
		self.assertNotIn("newest", message)
