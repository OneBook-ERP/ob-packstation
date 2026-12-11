"""Day-End Stock: stock as at the end of a date from the stock ledger, sections, carton counts, role gate."""

import frappe
from frappe.desk.query_report import run
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate

from ob_packstation import day_end_stock
from ob_packstation.tests.test_stock_posting import PostingFixtures

REPORT = "Day-End Stock"


class DayEndFixtures(PostingFixtures):
	"""A finished good (header item of a station) and a second one (a Pack Station Item row), a foil
	on the finished good's default BOM, a scrap item, and a warehouse for each. All rolled back."""

	def setUp(self):
		super().setUp()
		parent = frappe.db.get_value("Warehouse", {"company": self.company, "is_group": 1}, "name")
		self.fg_wh = self.make_warehouse("DES FG", parent)
		self.foil_wh = self.make_warehouse("DES Foil", parent)
		self.scrap_wh = self.make_warehouse("DES Scrap", parent)
		self.fg1 = self.make_item("DES-FG1", rate=10)
		self.fg2 = self.make_item("DES-FG2", rate=10)
		self.foil = self.make_item("DES-FOIL", rate=200, stock_uom="Kg")
		self.scrap = self.make_item("DES-SCRAP", stock_uom="Kg")
		self.station = self.make_station("DES1", self.fg1)
		self.add_row(self.fg2)
		self.make_bom(self.fg1)
		self.enable(
			foil_warehouse=self.foil_wh, fg_warehouse=self.fg_wh, scrap_warehouse=self.scrap_wh, scrap_item=self.scrap
		)
		self.today = getdate()
		self.day1 = add_days(self.today, -10)
		self.day2 = add_days(self.today, -5)
		self.day3 = add_days(self.today, -2)
		self.receive(self.fg1, self.fg_wh, 100, self.day1)
		self.receive(self.fg2, self.fg_wh, 30, self.day1)
		self.receive(self.foil, self.foil_wh, 500, self.day1)
		self.receive(self.scrap, self.scrap_wh, 7, self.day1)
		self.sequence = 0

	def make_bom(self, item):
		bom = frappe.get_doc(
			{
				"doctype": "BOM",
				"item": item,
				"company": self.company,
				"currency": frappe.db.get_value("Company", self.company, "default_currency"),
				"quantity": 1,
				"is_active": 1,
				"is_default": 1,
				"items": [{"item_code": self.foil, "qty": 1.15, "rate": 200}],
			}
		)
		bom.insert()
		bom.submit()

	def receive(self, item, warehouse, qty, day, issue=False):
		entry = frappe.new_doc("Stock Entry")
		entry.purpose = "Material Issue" if issue else "Material Receipt"
		entry.company = self.company
		entry.set_posting_time = 1
		entry.posting_date = day
		entry.append(
			"items",
			{
				"item_code": item,
				"s_warehouse" if issue else "t_warehouse": warehouse,
				"qty": qty,
				"basic_rate": 10,
			},
		)
		entry.set_stock_entry_type()
		entry.insert()
		entry.submit()

	def make_carton(self, closed_at, stock_status="Not Applicable", packs=2, status="Closed"):
		self.sequence += 1
		name = (
			frappe.get_doc(
				{
					"doctype": "Carton",
					"carton_code": f"DES-{self.sequence:04d}",
					"station": self.station,
					"item": self.fg1,
					"status": status,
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
		# a new carton always starts Not Applicable: set the status the way the posting job would
		frappe.db.set_value("Carton", name, "stock_status", stock_status)
		return name

	def run_report(self, **filters):
		filters.setdefault("date", str(self.today))
		filters.setdefault("company", self.company)
		result = run(REPORT, filters=filters, ignore_prepared_report=True)
		return result["result"], result["columns"], result.get("message")

	def find(self, rows, section, item=None, warehouse=None):
		found = [
			row
			for row in rows
			if row["section"] == section
			and (item is None or row["item"] == item)
			and (warehouse is None or row["warehouse"] == warehouse)
		]
		self.assertEqual(len(found), 1, (section, item, warehouse, found))
		return found[0]

	def make_user(self, email, *roles):
		super().make_user(email)
		if roles:
			frappe.get_doc("User", email).add_roles(*roles)
		return email


class TestDayEndStock(DayEndFixtures, IntegrationTestCase):
	def test_columns_and_sections_with_explicit_quantities(self):
		rows, columns, message = self.run_report(date=str(self.day2))
		self.assertEqual(
			[column["fieldname"] for column in columns], ["section", "item", "warehouse", "qty", "uom"]
		)
		row = self.find(rows, "Finished goods", self.fg1, self.fg_wh)
		self.assertEqual((row["qty"], row["uom"]), (100, "Nos"))
		self.assertEqual(self.find(rows, "Finished goods", self.fg2, self.fg_wh)["qty"], 30)
		raw = self.find(rows, "Raw material", self.foil, self.foil_wh)
		self.assertEqual((raw["qty"], raw["uom"]), (500, "Kg"))
		scrap = self.find(rows, "Scrap", self.scrap, self.scrap_wh)
		self.assertEqual((scrap["qty"], scrap["uom"]), (7, "Kg"))
		self.assertIn("work in process", message.lower())

	def test_a_later_entry_does_not_change_an_earlier_dates_figure(self):
		self.receive(self.fg1, self.fg_wh, 40, self.day3)
		self.receive(self.foil, self.foil_wh, 120, self.day3, issue=True)
		before = self.run_report(date=str(self.day2))[0]
		self.assertEqual(self.find(before, "Finished goods", self.fg1, self.fg_wh)["qty"], 100)
		self.assertEqual(self.find(before, "Raw material", self.foil, self.foil_wh)["qty"], 500)
		on = self.run_report(date=str(self.day3))[0]
		self.assertEqual(self.find(on, "Finished goods", self.fg1, self.fg_wh)["qty"], 140)
		self.assertEqual(self.find(on, "Raw material", self.foil, self.foil_wh)["qty"], 380)
		# the current bin is the latest figure; the earlier date is not the bin
		bin_qty = frappe.db.get_value("Bin", {"item_code": self.fg1, "warehouse": self.fg_wh}, "actual_qty")
		self.assertEqual(bin_qty, 140)
		now = self.run_report()[0]
		self.assertEqual(self.find(now, "Finished goods", self.fg1, self.fg_wh)["qty"], 140)

	def test_the_whole_day_is_included_and_a_date_before_any_entry_is_zero(self):
		on_day = self.run_report(date=str(self.day1))[0]
		self.assertEqual(self.find(on_day, "Finished goods", self.fg1, self.fg_wh)["qty"], 100)
		empty = self.run_report(date=str(add_days(self.day1, -1)))[0]
		self.assertEqual(self.find(empty, "Finished goods", self.fg1, self.fg_wh)["qty"], 0)
		self.assertEqual(self.find(empty, "Raw material", self.foil, self.foil_wh)["qty"], 0)
		self.assertEqual(self.find(empty, "Scrap", self.scrap, self.scrap_wh)["qty"], 0)

	def test_the_date_defaults_to_today_and_a_bad_date_is_refused(self):
		filters = {"company": self.company}
		rows = run(REPORT, filters=filters, ignore_prepared_report=True)["result"]
		self.assertEqual(self.find(rows, "Finished goods", self.fg1, self.fg_wh)["qty"], 100)
		with self.assertRaises(frappe.ValidationError):
			self.run_report(date="not a date")

	def test_stock_in_another_warehouse_gets_its_own_row(self):
		other = self.make_warehouse("DES Other", frappe.db.get_value("Warehouse", self.fg_wh, "parent_warehouse"))
		self.receive(self.fg1, other, 11, self.day1)
		rows = self.run_report()[0]
		self.assertEqual(self.find(rows, "Finished goods", self.fg1, other)["qty"], 11)
		self.assertEqual(self.find(rows, "Finished goods", self.fg1, self.fg_wh)["qty"], 100)

	def test_items_that_do_not_hold_stock_are_left_out(self):
		frappe.db.set_value("Item", self.fg2, "is_stock_item", 0)
		rows = self.run_report()[0]
		self.assertEqual([row for row in rows if row["item"] == self.fg2], [])
		self.assertEqual(self.find(rows, "Finished goods", self.fg1, self.fg_wh)["qty"], 100)

	def test_the_company_filter(self):
		other = frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": "DES Other Co",
				"abbr": "DESO",
				"default_currency": frappe.db.get_value("Company", self.company, "default_currency"),
				"country": frappe.db.get_value("Company", self.company, "country"),
			}
		).insert()
		rows = self.run_report(company=other.name)[0]
		self.assertEqual([row for row in rows if row["item"] in (self.fg1, self.foil)], [])
		with self.assertRaises(frappe.ValidationError):
			self.run_report(company="Nobody Ltd")
		# with no company chosen, the site default company is used
		rows = run(REPORT, filters={"date": str(self.today)}, ignore_prepared_report=True)["result"]
		default = day_end_stock.default_company()
		if default == self.company:
			self.assertEqual(self.find(rows, "Finished goods", self.fg1, self.fg_wh)["qty"], 100)

	# -- cartons ---------------------------------------------------------------------

	def counts(self, date=None):
		rows = self.run_report(date=str(date or self.today))[0]
		return {row["item"]: row["qty"] for row in rows if row["section"] == "Cartons"}

	def test_carton_counts_and_packed_on_the_date(self):
		before = self.counts()
		self.assertTrue(
			{"Awaiting Shift Close", "Pending", "Held", "Failed", "Packed on the date: cartons", "Packed on the date: pieces"}
			<= set(before)
		)
		rows = self.run_report()[0]
		self.assertTrue(all(row["warehouse"] is None for row in rows if row["section"] == "Cartons"))
		now = f"{self.today} 10:00:00"
		self.make_carton(now, "Awaiting Shift Close")
		self.make_carton(now, "Awaiting Shift Close")
		self.make_carton(now, "Pending")
		self.make_carton(now, "Held")
		self.make_carton(now, "Failed")
		self.make_carton(now, "Posted")
		self.make_carton(now, "Held", status="Voided")
		after = self.counts()
		gained = {key: after[key] - before[key] for key in before}
		self.assertEqual(gained["Awaiting Shift Close"], 2)
		self.assertEqual((gained["Pending"], gained["Held"], gained["Failed"]), (1, 1, 1))
		# 6 closed cartons of 2 packs x 12 = 24 pieces; the voided one is not packed output
		self.assertEqual(gained["Packed on the date: cartons"], 6)
		self.assertEqual(gained["Packed on the date: pieces"], 144)

	def test_packed_on_a_past_date_counts_only_that_day_while_the_status_counts_stay_current(self):
		before_past = self.counts(self.day2)
		before_now = self.counts()
		self.make_carton(f"{self.day2} 23:59:59", "Awaiting Shift Close")
		self.make_carton(f"{add_days(self.day2, 1)} 00:00:00", "Awaiting Shift Close")
		past = self.counts(self.day2)
		self.assertEqual(past["Packed on the date: cartons"] - before_past["Packed on the date: cartons"], 1)
		self.assertEqual(past["Packed on the date: pieces"] - before_past["Packed on the date: pieces"], 24)
		# the status counts are as of now whatever the date: both cartons count
		self.assertEqual(past["Awaiting Shift Close"] - before_past["Awaiting Shift Close"], 2)
		self.assertEqual(self.counts()["Awaiting Shift Close"] - before_now["Awaiting Shift Close"], 2)

	def test_the_footer_says_the_carton_counts_are_current(self):
		message = self.run_report()[2]
		self.assertIn("current", message.lower())
		self.assertIn("work in process", message.lower())

	# -- escaping, roles, records ------------------------------------------------------

	def test_text_cells_are_escaped(self):
		frappe.db.set_value("Item", self.fg1, "stock_uom", "<i>U</i>")
		frappe.db.set_value(
			"Stock Ledger Entry",
			{"item_code": self.fg1, "warehouse": self.fg_wh},
			"warehouse",
			"<b>W</b>",
		)
		rows = self.run_report()[0]
		mine = [row for row in rows if row["item"] == self.fg1]
		self.assertTrue(mine)
		blob = repr(mine)
		self.assertNotIn("<b>", blob)
		self.assertNotIn("<i>", blob)
		self.assertIn("&lt;b&gt;W&lt;/b&gt;", blob)
		self.assertIn("&lt;i&gt;U&lt;/i&gt;", blob)

	def test_roles_and_filter_options(self):
		manager = self.make_user("des-manager@example.com", "Pack Station Manager")
		user = self.make_user("des-user@example.com", "Pack Station User")
		plain = self.make_user("des-plain@example.com")
		for allowed in (manager, user):
			frappe.set_user(allowed)
			rows = self.run_report()[0]
			self.assertEqual(self.find(rows, "Finished goods", self.fg1, self.fg_wh)["qty"], 100)
			options = day_end_stock.filter_options()
			self.assertIn(self.company, options["companies"])
			self.assertTrue(options["company"])
		frappe.set_user(plain)
		with self.assertRaises(frappe.PermissionError):
			self.run_report()
		with self.assertRaises(frappe.PermissionError):
			day_end_stock.filter_options()

	def test_the_report_is_a_standard_script_report_for_the_pack_station_roles(self):
		report = frappe.get_doc("Report", REPORT)
		self.assertEqual((report.report_type, report.is_standard, report.module), ("Script Report", "Yes", "Pack Station"))
		self.assertEqual(
			{row.role for row in report.roles}, {"Pack Station Manager", "Pack Station User", "System Manager"}
		)
