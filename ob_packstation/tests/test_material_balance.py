"""Material Balance report, its number cards and chart, over Shift Runs seeded inside the test."""

import json

import frappe
from frappe.desk.doctype.dashboard_chart.dashboard_chart import get as get_chart
from frappe.desk.doctype.number_card.number_card import get_result
from frappe.desk.query_report import run
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, now_datetime

from ob_packstation import material_balance
from ob_packstation.tests.site_settings import use_default_settings

REPORT = "Material Balance"
CHART = "Input Output Ratio by Shift"
ROLES = {"Pack Station Manager", "Pack Station User", "System Manager"}


class MaterialBalanceFixtures:
	def setUp(self):
		self.addCleanup(frappe.cache.delete_key, f"chart-data:{CHART}")
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		frappe.set_user("Administrator")
		self.items = frappe.get_all("Item", filters={"disabled": 0}, limit=2, pluck="name", order_by="name")
		self.assertEqual(len(self.items), 2)
		self.line = self.make_line("MB Line 1")
		self.other_line = self.make_line("MB Line 2")
		self.today = getdate()
		self.count = 0

	def make_line(self, name):
		return frappe.get_doc({"doctype": "Workstation", "workstation_name": name}).insert().name

	def make_run(self, input_kg, kg_by_item, status="Posted", line=None, shift="Day", day=None,
		allocation=None, closed_at=None):
		"""A run with item rows of the given net kg; `allocation` is {item: allocated input kg}."""
		self.count += 1
		items = [
			{
				"item": item,
				"cartons": 1,
				"pieces": 10,
				"net_kg": kg,
				"input_kg_allocated": (allocation or {}).get(item, input_kg if len(kg_by_item) == 1 else 0),
			}
			for item, kg in kg_by_item.items()
		]
		run_doc = frappe.get_doc(
			{
				"doctype": "Shift Run",
				"line": line or self.line,
				"shift": shift,
				"shift_date": day or self.today,
				"input_kg": input_kg,
				"items": items,
			}
		).insert()
		values = {"status": status}
		if status != "Open":
			values["closed_at"] = closed_at or now_datetime()
		frappe.db.set_value("Shift Run", run_doc.name, values, update_modified=False)
		return run_doc.name

	def make_user(self, email, *roles):
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Balance", "send_welcome_email": 0}
		).insert()
		if roles:
			user.add_roles(*roles)
		return email

	def run_report(self, **filters):
		filters.setdefault("line", self.line)
		result = run(REPORT, filters=filters, ignore_prepared_report=True)
		return result["result"], result["columns"], result.get("message")

	def card(self, name):
		card = frappe.get_doc("Number Card", name)
		if card.type == "Custom":
			return frappe.get_attr(card.method)(filters=card.filters_json)["value"]
		return get_result(card.as_dict(), card.filters_json)


class TestMaterialBalanceReport(MaterialBalanceFixtures, IntegrationTestCase):
	def test_the_spec_example_1150_in_1000_out(self):
		name = self.make_run(1150, {self.items[0]: 1000})
		rows, columns, _message = self.run_report()
		self.assertEqual(len(rows), 1)
		row = rows[0]
		self.assertEqual(row["shift_run"], name)
		self.assertEqual(row["item"], self.items[0])
		self.assertEqual(row["input_kg"], 1150)
		self.assertEqual(row["output_kg"], 1000)
		self.assertEqual(row["scrap_kg"], 150)
		self.assertAlmostEqual(row["scrap_pct_of_input"], 13.04, places=2)
		self.assertAlmostEqual(row["ratio"], 1.15, places=3)
		self.assertAlmostEqual(row["standard"], 1.15, places=3)
		self.assertEqual(row["variance_kg"], 0)
		self.assertEqual(row["variance_pct"], 0)
		self.assertFalse(row["above_standard"])
		self.assertEqual(
			[column["fieldname"] for column in columns],
			[
				"shift_run", "date", "shift", "line", "item", "input_kg", "output_kg", "scrap_kg",
				"scrap_pct_of_input", "ratio", "standard", "variance_kg", "variance_pct", "above_standard",
			],
		)

	def test_a_ratio_above_the_standard_is_flagged(self):
		self.make_run(1300, {self.items[0]: 1000})
		row = self.run_report()[0][0]
		self.assertAlmostEqual(row["ratio"], 1.30, places=3)
		self.assertEqual(row["variance_kg"], 150)
		self.assertAlmostEqual(row["variance_pct"], 13.04, places=2)
		self.assertTrue(row["above_standard"])

	def test_a_ratio_below_the_standard_is_not_flagged(self):
		self.make_run(1050, {self.items[0]: 1000})
		row = self.run_report()[0][0]
		self.assertFalse(row["above_standard"])
		self.assertEqual(row["variance_kg"], -100)

	def test_the_item_standard_overrides_the_default(self):
		settings = frappe.get_doc("Pack Station Settings")
		settings.append("item_standards", {"item": self.items[0], "ratio": 1.4})
		settings.save()
		self.make_run(1300, {self.items[0]: 1000})
		row = self.run_report()[0][0]
		self.assertAlmostEqual(row["standard"], 1.4, places=3)
		self.assertFalse(row["above_standard"])

	def test_only_closed_posting_posted_and_failed_runs_with_input_appear(self):
		shown = {}
		for index, status in enumerate(("Closed", "Posting", "Posted", "Failed")):
			shown[status] = self.make_run(1150, {self.items[0]: 1000}, status=status, shift=f"S{index}")
		self.make_run(1150, {self.items[0]: 1000}, status="Open", shift="Open one")
		self.make_run(0, {self.items[0]: 1000}, status="Closed", shift="No input")
		rows, _columns, _message = self.run_report()
		self.assertEqual({row["shift_run"] for row in rows}, set(shown.values()))

	def test_a_multi_item_run_has_one_row_per_item_with_its_allocated_input(self):
		first, second = self.items
		name = self.make_run(
			2000, {first: 1000, second: 500}, allocation={first: 1400, second: 600}
		)
		rows, _columns, _message = self.run_report()
		by_item = {row["item"]: row for row in rows}
		self.assertEqual(set(by_item), {first, second})
		self.assertTrue(all(row["shift_run"] == name for row in rows))
		self.assertEqual(by_item[first]["input_kg"], 1400)
		self.assertEqual(by_item[first]["output_kg"], 1000)
		self.assertAlmostEqual(by_item[first]["ratio"], 1.4, places=3)
		self.assertTrue(by_item[first]["above_standard"])
		self.assertEqual(by_item[second]["input_kg"], 600)
		self.assertAlmostEqual(by_item[second]["ratio"], 1.2, places=3)
		self.assertEqual(by_item[second]["scrap_kg"], 100)
		self.assertAlmostEqual(by_item[second]["scrap_pct_of_input"], 16.67, places=2)

	def test_the_item_filter_keeps_that_items_rows_of_a_multi_item_run(self):
		first, second = self.items
		self.make_run(2000, {first: 1000, second: 500}, allocation={first: 1400, second: 600})
		self.make_run(1150, {first: 1000}, shift="Evening")
		rows, _columns, _message = self.run_report(item=second)
		self.assertEqual([row["item"] for row in rows], [second])
		self.assertEqual(rows[0]["input_kg"], 600)

	def test_the_filters(self):
		old = self.make_run(1150, {self.items[0]: 1000}, day=add_days(self.today, -20), shift="Night")
		day = self.make_run(1150, {self.items[0]: 1000}, shift="Day")
		night = self.make_run(1150, {self.items[0]: 1000}, shift="Night")
		other = self.make_run(1150, {self.items[0]: 1000}, line=self.other_line, shift="Day")

		def names(**filters):
			rows, _columns, _message = self.run_report(**filters)
			return {row["shift_run"] for row in rows}

		self.assertEqual(names(), {day, night})  # default range is the last 7 days
		self.assertEqual(names(from_date=add_days(self.today, -30)), {old, day, night})
		self.assertEqual(names(to_date=add_days(self.today, -10), from_date=add_days(self.today, -30)), {old})
		self.assertEqual(names(shift="Night"), {night})
		self.assertEqual(names(line=self.other_line), {other})
		self.assertEqual(names(item=self.items[1]), set())

	def test_a_bad_date_range_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.run_report(from_date=add_days(self.today, 1), to_date=self.today)

	def test_the_footer_note_says_what_scrap_includes(self):
		self.make_run(1150, {self.items[0]: 1000})
		message = self.run_report()[2]
		self.assertIn("input minus output", message)
		self.assertIn("not yet packed", message)
		self.assertIn("rejects", message)

	def test_text_cells_are_escaped(self):
		name = self.make_run(1150, {self.items[0]: 1000})
		# the form strips tags on save: a value written around it (an import, SQL) still must not run
		frappe.db.set_value("Shift Run", name, "shift", "<img src=x onerror=alert(1)>")
		row = self.run_report()[0][0]
		self.assertNotIn("<img", row["shift"])
		self.assertIn("&lt;img", row["shift"])

	def test_the_report_is_a_standard_script_report_for_the_pack_station_roles(self):
		report = frappe.get_doc("Report", REPORT)
		self.assertEqual(report.report_type, "Script Report")
		self.assertEqual(report.is_standard, "Yes")
		self.assertEqual(report.module, "Pack Station")
		self.assertEqual(report.ref_doctype, "Shift Run")
		self.assertEqual({row.role for row in report.roles}, ROLES)

	def test_a_pack_station_user_can_run_it_and_a_stranger_cannot(self):
		self.make_run(1150, {self.items[0]: 1000})
		user = self.make_user("mb-user@example.com", "Pack Station User")
		plain = self.make_user("mb-plain@example.com")
		frappe.set_user(user)
		rows, columns, _message = self.run_report()
		self.assertTrue(columns)
		self.assertEqual(len(rows), 1)
		options = material_balance.filter_options()
		self.assertIn(self.line, options["lines"])
		self.assertIn(self.items[0], [row["value"] for row in options["items"]])
		frappe.set_user(plain)
		with self.assertRaises(frappe.PermissionError):
			self.run_report()
		with self.assertRaises(frappe.PermissionError):
			material_balance.filter_options()
		with self.assertRaises(frappe.PermissionError):
			material_balance.scrap_percent_today()

	def test_an_empty_report_has_columns(self):
		rows, columns, _message = self.run_report()
		self.assertEqual(rows, [])
		self.assertTrue(columns)

	def test_the_filter_options_list_lines_shifts_and_items(self):
		self.make_run(1150, {self.items[0]: 1000})
		settings = frappe.get_doc("Pack Station Settings")
		settings.set("shifts", [])
		settings.append("shifts", {"shift_name": "Day", "from_time": "06:00:00", "to_time": "18:00:00"})
		settings.save()
		options = material_balance.filter_options()
		self.assertIn(self.line, options["lines"])
		self.assertIn("Day", options["shifts"])
		self.assertIn(self.items[0], [row["value"] for row in options["items"]])


class TestDeskRecords(MaterialBalanceFixtures, IntegrationTestCase):
	def test_open_shift_runs_counts_open_runs(self):
		before = self.card("Open Shift Runs")
		self.make_run(0, {self.items[0]: 100}, status="Open", shift="A")
		self.make_run(0, {self.items[0]: 100}, status="Open", shift="B")
		self.make_run(1150, {self.items[0]: 1000}, status="Posted", shift="C")
		self.assertEqual(self.card("Open Shift Runs") - before, 2)

	def test_awaiting_shift_close_counts_cartons(self):
		card = frappe.get_doc("Number Card", "Awaiting Shift Close")
		self.assertEqual(card.document_type, "Carton")
		self.assertEqual(json.loads(card.filters_json), [["Carton", "stock_status", "=", "Awaiting Shift Close", False]])

	def test_scrap_percent_today_is_scrap_over_input_of_runs_closed_today(self):
		frappe.db.sql("update `tabShift Run` set closed_at = null where date(closed_at) = %s", self.today)
		before = material_balance.scrap_percent_today()
		self.assertEqual(before["value"], 0)
		self.assertEqual(before["fieldtype"], "Percent")
		self.assertEqual(before["route"], ["query-report", REPORT])
		self.make_run(1150, {self.items[0]: 1000}, shift="A")
		self.assertAlmostEqual(material_balance.scrap_percent_today()["value"], 13.04, places=2)
		self.make_run(1300, {self.items[0]: 1000}, shift="B")
		# (150 + 300) / (1150 + 1300)
		self.assertAlmostEqual(material_balance.scrap_percent_today()["value"], 18.37, places=2)
		self.make_run(1300, {self.items[0]: 1000}, shift="Y", closed_at=add_days(now_datetime(), -1))
		self.assertAlmostEqual(material_balance.scrap_percent_today()["value"], 18.37, places=2)

	def test_the_cards_and_chart_are_standard_records(self):
		for name, kind in (
			("Open Shift Runs", "Document Type"),
			("Awaiting Shift Close", "Document Type"),
			("Scrap Percent Today", "Custom"),
		):
			card = frappe.get_doc("Number Card", name)
			self.assertTrue(card.is_standard and card.is_public, name)
			self.assertEqual((card.module, card.type), ("Pack Station", kind), name)
		self.assertEqual(
			frappe.get_doc("Number Card", "Scrap Percent Today").method,
			"ob_packstation.material_balance.scrap_percent_today",
		)
		chart = frappe.get_doc("Dashboard Chart", CHART)
		self.assertTrue(chart.is_standard and chart.is_public)
		self.assertEqual({row.role for row in chart.roles}, ROLES)

	def test_the_chart_averages_the_ratio_by_shift(self):
		self.make_run(1150, {self.items[0]: 1000}, shift="Alpha")
		self.make_run(1350, {self.items[0]: 1000}, shift="Alpha", day=add_days(self.today, -1))
		self.make_run(1300, {self.items[0]: 1000}, shift="Beta")
		self.make_run(0, {self.items[0]: 1000}, status="Open", shift="Gamma")
		data = get_chart(chart_name=CHART, refresh=1)
		values = dict(zip(data["labels"], data["datasets"][0]["values"], strict=True))
		self.assertAlmostEqual(values["Alpha"], 1.25, places=2)
		self.assertAlmostEqual(values["Beta"], 1.3, places=2)
		self.assertNotIn("Gamma", values)
