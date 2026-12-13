"""The Pack Station desk: workspace, sidebar, dock, desktop icon, print format and desk actions."""

import json
import os
from unittest.mock import patch

import frappe
from frappe.desk.desktop import Workspace
from frappe.modules.import_file import import_file_by_path
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, get_datetime, getdate, now_datetime

import ob_packstation
from ob_packstation import stock_posting
from ob_packstation.stock_posting import post_existing_cartons, posting_summary
from ob_packstation.tests.site_settings import use_default_settings

APP_PATH = os.path.dirname(ob_packstation.__file__)
MODULE_PATH = os.path.join(APP_PATH, "pack_station")
# The workspace cannot be called "Pack Station": its URL would be /desk/pack-station, the Pack
# Station list, and a workspace slug wins over a doctype slug in the desk router.
WORKSPACE = "Packing"
SIDEBAR = "Packing"
ICON = "Pack Station"
FILES = {
	"Workspace": os.path.join(MODULE_PATH, "workspace", "packing", "packing.json"),
	"Sidebar": os.path.join(MODULE_PATH, "sidebar", "packing", "packing.json"),
	"Dock": os.path.join(APP_PATH, "dock", "ob_packstation", "ob_packstation.json"),
	"Desktop Icon": os.path.join(APP_PATH, "desktop_icon", "pack_station.json"),
	"Print Format": os.path.join(MODULE_PATH, "print_format", "carton_label", "carton_label.json"),
}
ROLES = {"Pack Station Manager", "Pack Station User", "System Manager"}
CARDS = {
	"Cartons Today",
	"Pieces Today",
	"Cartons Waiting to Post",
	"Failed Postings",
	"Held No Work Order",
	"Stations Online",
	"Labels Skipped 30 Days",
	"Open Shift Runs",
	"Awaiting Shift Close",
	"Scrap Percent Today",
}
CHARTS = {"Cartons per Day", "Cartons per Station", "Pieces per Item", "Input Output Ratio by Shift"}
REPORTS = {
	"Carton Register",
	"Station Health",
	"Posting Exceptions",
	"Label Exceptions",
	"Material Balance",
	"Productivity by Station",
	"Productivity by Operator",
	"Day-End Stock",
	"Station Downtime",
	"Roll Receipt Variance",
}
SHORTCUTS = {
	"Shift Run",
	"Pack Station Settings",
	"Pack Station",
	"Carton",
	"Pack Operator",
	"Work Order",
	"BOM",
	"Stock Entry",
	"Serial No",
	"Item",
}


def load(doctype):
	with open(FILES[doctype]) as f:
		return json.load(f)


class TestShippedDeskFiles(IntegrationTestCase):
	"""The JSON files the app ships, and what migrate made of them."""

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		frappe.set_user("Administrator")

	def test_every_file_is_valid_json_of_its_doctype(self):
		for doctype in FILES:
			with self.subTest(doctype=doctype):
				doc = load(doctype)
				self.assertEqual(doc["doctype"], doctype)
				self.assertTrue(doc["name"])
				self.assertTrue(doc["modified"])

	def test_no_legacy_workspace_sidebar_fixture_is_shipped(self):
		# Frappe no longer imports <app>/workspace_sidebar/ and nags apps that still ship one.
		self.assertFalse(os.path.exists(os.path.join(APP_PATH, "workspace_sidebar")))

	def test_number_card_rows_are_labelled_with_the_card_name(self):
		# The desk finds the card a workspace block names by comparing the block's card name with the
		# row's label, so a row labelled anything else (say "Cartons today") draws nothing at all.
		workspace = frappe.get_doc("Workspace", WORKSPACE)
		blocks = {
			block["data"]["number_card_name"]
			for block in json.loads(workspace.content)
			if block["type"] == "number_card"
		}
		self.assertEqual(blocks, CARDS)
		for row in workspace.number_cards:
			with self.subTest(card=row.number_card_name):
				self.assertEqual(row.label, row.number_card_name)

	def test_the_carton_list_does_not_repeat_the_carton_code(self):
		# The carton code is the record name, which the list already shows as its ID column.
		self.assertFalse(frappe.get_meta("Carton").get_field("carton_code").in_list_view)

	def test_migrate_installed_the_workspace(self):
		workspace = frappe.get_doc("Workspace", WORKSPACE)
		self.assertEqual(workspace.module, "Pack Station")
		self.assertTrue(workspace.public)
		self.assertTrue(workspace.standard)
		self.assertEqual({row.role for row in workspace.roles}, ROLES)
		self.assertEqual({row.number_card_name for row in workspace.number_cards}, CARDS)
		self.assertEqual({row.chart_name for row in workspace.charts}, CHARTS)
		self.assertEqual({row.link_to for row in workspace.shortcuts}, SHORTCUTS)
		reports = {row.link_to for row in workspace.links if row.type == "Link" and row.link_type == "Report"}
		self.assertEqual(reports, REPORTS)

	def test_the_workspace_name_does_not_take_a_doctype_url(self):
		slugs = {frappe.scrub(name).replace("_", "-") for name in frappe.get_all("DocType", pluck="name")}
		self.assertNotIn(WORKSPACE.lower().replace(" ", "-"), slugs)

	def test_the_sidebar_name_does_not_take_a_doctype_url(self):
		# Frappe puts the sidebar's slug in front of every link in it. If that slug is a doctype's,
		# /desk/<slug>/carton is read as a record called "carton" of that doctype: "not found".
		slugs = {frappe.scrub(name).replace("_", "-") for name in frappe.get_all("DocType", pluck="name")}
		self.assertNotIn(SIDEBAR.lower().replace(" ", "-"), slugs)

	def test_every_workspace_reference_exists(self):
		workspace = frappe.get_doc("Workspace", WORKSPACE)
		for row in workspace.number_cards:
			self.assertTrue(frappe.db.exists("Number Card", row.number_card_name), row.number_card_name)
		for row in workspace.charts:
			self.assertTrue(frappe.db.exists("Dashboard Chart", row.chart_name), row.chart_name)
		for row in workspace.shortcuts:
			self.assertTrue(frappe.db.exists(row.type, row.link_to), row.link_to)
		for row in workspace.links:
			if row.type == "Link":
				self.assertTrue(frappe.db.exists(row.link_type, row.link_to), row.link_to)

	def test_the_layout_places_every_block_and_names_only_shipped_ones(self):
		workspace = frappe.get_doc("Workspace", WORKSPACE)
		blocks = json.loads(workspace.content)
		named = {
			"number_card": ("number_card_name", {r.number_card_name for r in workspace.number_cards}),
			"chart": ("chart_name", {r.chart_name for r in workspace.charts}),
			"shortcut": ("shortcut_name", {r.label for r in workspace.shortcuts}),
			"card": ("card_name", {r.label for r in workspace.links if r.type == "Card Break"}),
		}
		ids = [block["id"] for block in blocks]
		self.assertEqual(len(ids), len(set(ids)))
		for kind, (key, names) in named.items():
			placed = [block["data"][key] for block in blocks if block["type"] == kind]
			with self.subTest(kind=kind):
				self.assertEqual(set(placed), names)
				self.assertEqual(len(placed), len(names))
		# the number cards come first, as one row
		kinds = [block["type"] for block in blocks if block["type"] not in ("header", "spacer")]
		self.assertEqual(kinds[: len(CARDS)], ["number_card"] * len(CARDS))

	def test_card_break_link_counts_match(self):
		links = frappe.get_doc("Workspace", WORKSPACE).links
		for index, row in enumerate(links):
			if row.type != "Card Break":
				continue
			following = 0
			for other in links[index + 1 :]:
				if other.type == "Card Break":
					break
				following += 1
			self.assertEqual(row.link_count, following, row.label)

	def test_migrate_installed_the_sidebar(self):
		sidebar = frappe.get_doc("Sidebar", SIDEBAR)
		self.assertEqual(sidebar.module, "Pack Station")
		self.assertEqual(sidebar.app, "ob_packstation")
		self.assertTrue(sidebar.standard)
		links = [row for row in sidebar.items if row.type == "Link"]
		self.assertEqual((links[0].link_type, links[0].link_to), ("Workspace", WORKSPACE))
		targets = {(row.link_type, row.link_to) for row in links}
		for doctype in ("Carton", "Shift Run", "Pack Station", "Pack Operator", "Pack Station Settings"):
			self.assertIn(("DocType", doctype), targets)
		for report in REPORTS:
			self.assertIn(("Report", report), targets)
		for link_type, link_to in targets:
			self.assertTrue(frappe.db.exists(link_type, link_to), link_to)

	def test_the_shift_run_links_are_in_the_workspace_and_the_sidebar(self):
		workspace = frappe.get_doc("Workspace", WORKSPACE)
		self.assertIn("Shift Run", {row.link_to for row in workspace.shortcuts})
		by_card = {}
		card = None
		for row in workspace.links:
			if row.type == "Card Break":
				card = row.label
			else:
				by_card.setdefault(card, set()).add((row.link_type, row.link_to))
		self.assertIn(("Report", "Material Balance"), by_card["Reports"])
		for report in ("Productivity by Station", "Productivity by Operator", "Day-End Stock", "Station Downtime"):
			self.assertIn(("Report", report), by_card["Reports"])
		self.assertIn(("DocType", "Shift Run"), by_card["Pack Station"])
		sidebar = frappe.get_doc("Sidebar", SIDEBAR)
		rows = {row.label: row for row in sidebar.items}
		self.assertEqual((rows["Shift Runs"].link_type, rows["Shift Runs"].link_to), ("DocType", "Shift Run"))
		self.assertEqual(rows["Material Balance"].link_to, "Material Balance")
		# the report sits inside the Reports section, after its Section Break
		labels = [row.label for row in sidebar.items]
		self.assertGreater(labels.index("Material Balance"), labels.index("Reports"))
		self.assertLess(labels.index("Material Balance"), labels.index("ERPNext"))

	def test_the_roll_links_are_in_the_workspace_and_the_sidebar(self):
		links = {("Page", "roll-inward"), ("DocType", "Loading Slip"), ("Report", "Roll Receipt Variance")}
		workspace = frappe.get_doc("Workspace", WORKSPACE)
		self.assertLessEqual(links, {(row.link_type, row.link_to) for row in workspace.links})
		sidebar = frappe.get_doc("Sidebar", SIDEBAR)
		self.assertLessEqual(links, {(row.link_type, row.link_to) for row in sidebar.items})

	def test_no_sidebar_or_workspace_label_takes_a_doctype_url(self):
		# Frappe routes /desk/<slug>: a sidebar item or workspace page named like a doctype's slug
		# would open the doctype's list, not the report or page the item stands for.
		slugs = {frappe.scrub(name).replace("_", "-") for name in frappe.get_all("DocType", pluck="name")}
		sidebar = frappe.get_doc("Sidebar", SIDEBAR)
		for row in sidebar.items:
			if row.link_type in ("Report", "Workspace"):
				slug = frappe.scrub(row.link_to).replace("_", "-")
				self.assertNotIn(slug, slugs, row.link_to)

	def test_migrate_installed_the_dock_on_the_erpnext_rail(self):
		dock = frappe.get_doc("Dock", "ob_packstation")
		self.assertTrue(dock.standard)
		self.assertEqual(dock.mount_on, "erpnext")
		self.assertEqual(
			[(row.link_type, row.link_to, row.title) for row in dock.items],
			[("Workspace", WORKSPACE, "Pack Station")],
		)

	def test_desktop_icon_file(self):
		# Imported by Frappe only on a site whose desktop page is the icon grid: import it here.
		icon = load("Desktop Icon")
		self.assertEqual(icon["label"], ICON)
		self.assertEqual(icon["icon"], "package")
		self.assertEqual(
			(icon["icon_type"], icon["link_type"], icon["link_to"]), ("Link", "Workspace Sidebar", SIDEBAR)
		)
		self.assertEqual({row["role"] for row in icon["roles"]}, ROLES)
		import_file_by_path(FILES["Desktop Icon"], force=True)
		stored = frappe.get_doc("Desktop Icon", ICON)
		self.assertEqual(stored.app, "ob_packstation")
		self.assertEqual({row.role for row in stored.roles}, ROLES)

	def test_importing_again_creates_no_duplicates(self):
		for _round in range(2):
			for path in FILES.values():
				import_file_by_path(path, force=True)
		self.assertEqual(frappe.db.count("Workspace", {"name": WORKSPACE}), 1)
		self.assertEqual(frappe.db.count("Sidebar", {"module": "Pack Station"}), 1)
		self.assertEqual(frappe.db.count("Dock", {"app": "ob_packstation", "standard": 1}), 1)
		self.assertEqual(frappe.db.count("Desktop Icon", {"label": ICON}), 1)
		self.assertEqual(frappe.db.count("Print Format", {"name": "Carton Label"}), 1)
		self.assertEqual(frappe.db.count("Has Role", {"parenttype": "Workspace", "parent": WORKSPACE}), 3)
		self.assertEqual(frappe.db.count("Has Role", {"parenttype": "Desktop Icon", "parent": ICON}), 3)
		self.assertEqual(
			frappe.db.count("Workspace Number Card", {"parenttype": "Workspace", "parent": WORKSPACE}), len(CARDS)
		)


class TestRoleGates(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		frappe.set_user("Administrator")

	def make_user(self, email, *roles):
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Desk", "send_welcome_email": 0}
		)
		user.insert()
		if roles:
			user.add_roles(*roles)
		return email

	def visible(self, user):
		frappe.set_user(user)
		try:
			return bool(Workspace({"name": WORKSPACE, "title": WORKSPACE, "public": 1}).is_permitted())
		finally:
			frappe.set_user("Administrator")

	def test_the_workspace_is_for_pack_station_roles_only(self):
		self.assertTrue(self.visible(self.make_user("ws-manager@example.com", "Pack Station Manager")))
		self.assertTrue(self.visible(self.make_user("ws-user@example.com", "Pack Station User")))
		self.assertTrue(self.visible(self.make_user("ws-sysman@example.com", "System Manager")))
		self.assertFalse(self.visible(self.make_user("ws-other@example.com", "Stock User")))

	def test_a_pack_station_user_sees_the_cards_charts_and_reports(self):
		frappe.set_user(self.make_user("ws-user2@example.com", "Pack Station User"))
		page = Workspace({"name": WORKSPACE, "title": WORKSPACE, "public": 1})
		page.build_workspace()
		self.assertEqual({row.chart_name for row in page.charts["items"]}, CHARTS)
		self.assertEqual({row.number_card_name for row in page.number_cards["items"]}, CARDS)
		reports = {link.link_to for card in page.cards["items"] for link in card["links"]}
		# the operator productivity report is manager-only: the link is hidden from the user
		self.assertTrue(REPORTS - {"Productivity by Operator"} <= reports)
		self.assertNotIn("Productivity by Operator", reports)
		shortcuts = {item["link_to"] for item in page.shortcuts["items"]}
		# settings, stations and operators are manager-only doctypes: their shortcuts are hidden
		self.assertIn("Carton", shortcuts)
		self.assertIn("Shift Run", shortcuts)
		for manager_only in ("Pack Station Settings", "Pack Station", "Pack Operator"):
			self.assertNotIn(manager_only, shortcuts)

	def test_a_manager_reaches_pack_station_settings(self):
		frappe.set_user(self.make_user("ws-manager2@example.com", "Pack Station Manager"))
		page = Workspace({"name": WORKSPACE, "title": WORKSPACE, "public": 1})
		page.build_workspace()
		shortcuts = {item["link_to"] for item in page.shortcuts["items"]}
		self.assertTrue({"Pack Station Settings", "Pack Station", "Carton", "Pack Operator"} <= shortcuts)
		reports = {link.link_to for card in page.cards["items"] for link in card["links"]}
		self.assertIn("Productivity by Operator", reports)


class TestPostExistingCartons(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		frappe.set_user("Administrator")
		self.item = frappe.get_all("Item", filters={"disabled": 0}, limit=1, pluck="name", order_by="name")[0]
		self.station = self.make_station("PEC1")
		self.other_station = self.make_station("PEC2")
		self.sequence = 0
		# Jobs would start after commit; the test never commits, but keep redis out of it anyway.
		patcher = patch.object(stock_posting, "start_job", return_value=True)
		patcher.start()
		self.addCleanup(patcher.stop)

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

	def make_carton(self, closed_at=None, station=None, status="Closed", **stock):
		self.sequence += 1
		carton = frappe.get_doc(
			{
				"doctype": "Carton",
				"carton_code": f"PEC-{self.sequence:04d}",
				"station": station or self.station,
				"item": self.item,
				"status": status,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 2,
				"items_per_pack": 12,
				"pack_count": 2,
				"total_weight_grams": 1000,
				"packs": [{"sequence": 1, "weight_grams": 500}, {"sequence": 2, "weight_grams": 500}],
				"closed_at": closed_at or now_datetime(),
			}
		).insert()
		if stock:
			frappe.db.set_value("Carton", carton.name, stock, update_modified=False)
		return carton.name

	def enable(self, on=1):
		frappe.db.set_single_value("Pack Station Settings", "enable_stock_posting", on)
		frappe.clear_document_cache("Pack Station Settings", "Pack Station Settings")

	def make_user(self, email, *roles):
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Post", "send_welcome_email": 0}
		)
		user.insert()
		user.add_roles(*roles)
		return email

	def status(self, code):
		return frappe.db.get_value("Carton", code, "stock_status")

	def test_is_a_post_only_whitelisted_method(self):
		self.assertIn(post_existing_cartons, frappe.whitelisted)
		self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[post_existing_cartons], ["POST"])

	def test_queues_only_not_applicable_closed_cartons(self):
		self.enable()
		waiting = self.make_carton()
		voided = self.make_carton(status="Voided")
		failed = self.make_carton(stock_status="Failed")
		held = self.make_carton(stock_status="Held")
		posted = self.make_carton(stock_status="Posted")
		# scoped to the test station: the site may hold cartons of its own
		with patch.object(stock_posting, "after_commit") as after_commit:
			result = post_existing_cartons(station=self.station)
		self.assertEqual(result["queued"], 1)
		self.assertFalse(result["more"])
		self.assertEqual(self.status(waiting), "Pending")
		self.assertEqual(self.status(voided), "Not Applicable")
		self.assertEqual(self.status(failed), "Failed")
		self.assertEqual(self.status(held), "Held")
		self.assertEqual(self.status(posted), "Posted")
		# the job is queued after the request commits, through the same path as a received carton
		after_commit.assert_called_once()
		after_commit.call_args.args[0]()
		stock_posting.start_job.assert_called_once_with(waiting)

	def test_a_pending_carton_is_not_queued_again(self):
		self.enable()
		pending = self.make_carton(stock_status="Pending")
		with patch.object(stock_posting, "after_commit") as after_commit:
			result = post_existing_cartons(station=self.station)
		self.assertEqual((result["queued"], result["more"]), (0, False))
		after_commit.assert_not_called()
		self.assertEqual(self.status(pending), "Pending")

	def test_queues_only_the_date_range_and_station(self):
		self.enable()
		today = getdate()
		old = self.make_carton(closed_at=get_datetime(add_days(today, -10)))
		recent = self.make_carton(closed_at=get_datetime(add_days(today, -1)))
		elsewhere = self.make_carton(closed_at=get_datetime(add_days(today, -1)), station=self.other_station)
		result = post_existing_cartons(from_date=add_days(today, -2), to_date=today, station=self.station)
		self.assertEqual(result["queued"], 1)
		self.assertEqual(self.status(recent), "Pending")
		self.assertEqual(self.status(old), "Not Applicable")
		self.assertEqual(self.status(elsewhere), "Not Applicable")

	def test_a_batch_is_bounded(self):
		self.enable()
		codes = [self.make_carton() for _ in range(3)]
		with patch.object(stock_posting, "POST_EXISTING_LIMIT", 2):
			first = post_existing_cartons(station=self.station)
			self.assertEqual((first["queued"], first["more"]), (2, True))
			second = post_existing_cartons(station=self.station)
			self.assertEqual((second["queued"], second["more"]), (1, False))
		self.assertEqual({self.status(code) for code in codes}, {"Pending"})

	def test_refused_when_posting_is_off(self):
		code = self.make_carton()
		self.enable(0)
		with self.assertRaisesRegex(frappe.ValidationError, "Stock posting is turned off"):
			post_existing_cartons()
		self.assertEqual(self.status(code), "Not Applicable")

	def test_refused_for_a_pack_station_user(self):
		self.enable()
		code = self.make_carton()
		frappe.set_user(self.make_user("pec-user@example.com", "Pack Station User"))
		with self.assertRaises(frappe.PermissionError):
			post_existing_cartons()
		frappe.set_user("Administrator")
		self.assertEqual(self.status(code), "Not Applicable")

	def test_allowed_for_a_pack_station_manager(self):
		self.enable()
		code = self.make_carton()
		frappe.set_user(self.make_user("pec-manager@example.com", "Pack Station Manager"))
		self.assertEqual(post_existing_cartons(station=self.station)["queued"], 1)
		frappe.set_user("Administrator")
		self.assertEqual(self.status(code), "Pending")

	def test_an_unknown_station_or_a_bad_range_is_refused(self):
		self.enable()
		with self.assertRaises(frappe.ValidationError):
			post_existing_cartons(station="NO-SUCH-STATION")
		with self.assertRaisesRegex(frappe.ValidationError, "From Date must be on or before To Date"):
			post_existing_cartons(from_date="2026-12-09", to_date="2026-12-01")

	def test_posting_summary(self):
		summary = posting_summary()
		self.assertEqual(
			summary, {"enabled": 0, "mode": "Receive Finished Goods", "basis": "Carton", "auto_submit": 1}
		)
		self.enable()
		self.assertEqual(posting_summary()["enabled"], 1)

	def test_carton_form_gets_its_posting_summary_and_links(self):
		code = self.make_carton()
		carton = frappe.get_doc("Carton", code)
		carton.run_method("onload")
		onload = carton.get_onload()
		self.assertEqual(onload["posting"]["mode"], "Receive Finished Goods")
		self.assertEqual(onload["posting"]["basis"], "Carton")
		self.assertIsNone(onload["serial_no"])

	def test_the_label_print_format_renders_the_carton_code(self):
		code = self.make_carton()
		self.assertEqual(frappe.db.get_value("Print Format", "Carton Label", "doc_type"), "Carton")
		html = frappe.get_print("Carton", code, print_format="Carton Label")
		self.assertIn("ob-carton-label", html)
		self.assertIn(f'<div class="ob-carton-code">{code}</div>', html)
		self.assertIn(self.item, html)

	def test_the_label_print_format_escapes_text(self):
		code = self.make_carton()
		frappe.db.set_value("Item", self.item, "item_name", "<b>bold</b>", update_modified=False)
		html = frappe.get_print("Carton", code, print_format="Carton Label")
		self.assertNotIn("<b>bold</b>", html)
