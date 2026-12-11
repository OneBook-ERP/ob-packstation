"""Floor plan page: states, today's figures, percent of target, unplaced and disabled stations, role gate."""

import datetime
import json
import os

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, add_to_date, getdate, now_datetime

import ob_packstation
from ob_packstation.pack_station.page.floor_plan.floor_plan import get_floor_plan
from ob_packstation.tests.site_settings import use_default_settings

PAGE_JSON = os.path.join(
	os.path.dirname(ob_packstation.__file__), "pack_station", "page", "floor_plan", "floor_plan.json"
)


def at(hour, minute=0, second=0, day_offset=0):
	return datetime.datetime.combine(getdate(), datetime.time(hour, minute, second)) + datetime.timedelta(
		days=day_offset
	)


class TestFloorPlan(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		frappe.set_user("Administrator")
		self.items = frappe.get_all("Item", filters={"disabled": 0}, limit=2, pluck="name", order_by="name")
		self.assertEqual(len(self.items), 2)
		self.operator = self.make_operator("FLP-OP1", "Ada Lovelace")
		self.other_operator = self.make_operator("FLP-OP2", "Grace Hopper")
		self.sequence = 0

	# -- fixtures -----------------------------------------------------------------

	def make_station(self, code, x=1, y=1, **values):
		doc = frappe.get_doc(
			{
				"doctype": "Pack Station",
				"station_code": code,
				"item": self.items[0],
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 2,
				"items_per_pack": 12,
				"floor_x": x,
				"floor_y": y,
				**values,
			}
		).insert()
		return doc.name

	def make_operator(self, operator_id, full_name):
		return (
			frappe.get_doc(
				{
					"doctype": "Pack Operator",
					"operator_id": operator_id,
					"full_name": full_name,
					"role": "Operator",
					"enabled": 1,
					"all_stations": 1,
				}
			)
			.insert()
			.name
		)

	def make_carton(self, station, closed_at, operator=None, packs=2, item=None):
		"""24 pieces for two packs of 12."""
		self.sequence += 1
		return (
			frappe.get_doc(
				{
					"doctype": "Carton",
					"carton_code": f"FLP-{self.sequence:04d}",
					"station": station,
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
					"closed_at": closed_at,
				}
			)
			.insert()
			.name
		)

	def seen(self, station, minutes_ago=0, **values):
		frappe.db.set_value(
			"Pack Station",
			station,
			{"last_seen": add_to_date(now_datetime(), minutes=-minutes_ago), **values},
			update_modified=False,
		)

	def plan(self):
		return get_floor_plan()

	def tile(self, code):
		found = [row for row in self.plan()["stations"] if row["code"] == code]
		self.assertEqual(len(found), 1, code)
		return found[0]

	def make_user(self, email, *roles):
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Floor", "send_welcome_email": 0}
		).insert()
		if roles:
			user.add_roles(*roles)
		return email

	# -- states ---------------------------------------------------------------------

	def test_state_follows_last_seen_and_the_device_states(self):
		fresh = self.make_station("FLP1", 1, 1, scale_state="connected", printer_state="connected")
		self.seen(fresh, 2)
		stale = self.make_station("FLP2", 2, 1, scale_state="connected", printer_state="connected")
		self.seen(stale, 20)
		never = self.make_station("FLP3", 3, 1)
		scale = self.make_station("FLP4", 1, 2, scale_state="error", printer_state="not_found")
		self.seen(scale, 1)
		printer = self.make_station("FLP5", 2, 2, scale_state="simulated", printer_state="not_found")
		self.seen(printer, 1)
		sim = self.make_station("FLP6", 3, 2, scale_state="simulated", printer_state="simulated")
		self.seen(sim, 1)
		self.assertEqual(self.tile(fresh)["state"], "Online")
		self.assertEqual(self.tile(stale)["state"], "Offline")
		self.assertIn("20", self.tile(stale)["reason"])
		self.assertEqual(self.tile(never)["state"], "Offline")
		self.assertEqual(self.tile(never)["reason"], "Never seen")
		# a stale station is Offline even if its last device state was an error
		stale_error = self.make_station("FLP7", 4, 1, scale_state="error")
		self.seen(stale_error, 20)
		self.assertEqual(self.tile(stale_error)["state"], "Offline")
		self.assertEqual(self.tile(scale)["state"], "Scale fault")  # the scale wins over the printer
		self.assertIn("error", self.tile(scale)["reason"])
		self.assertEqual(self.tile(printer)["state"], "Printer fault")
		self.assertIn("not_found", self.tile(printer)["reason"])
		self.assertEqual(self.tile(sim)["state"], "Online")

	def test_a_station_that_reports_no_device_state_is_not_faulty(self):
		code = self.make_station("FLP8")
		self.seen(code, 1)
		self.assertEqual(self.tile(code)["state"], "Online")

	# -- position and listing -------------------------------------------------------

	def test_tile_carries_position_zone_and_item(self):
		code = self.make_station("FLP9", 3, 4, floor_zone="Line A")
		tile = self.tile(code)
		self.assertEqual((tile["x"], tile["y"], tile["zone"], tile["item"]), (3, 4, "Line A", self.items[0]))
		self.assertEqual((tile["cartons"], tile["pieces"], tile["operator"]), (0, 0, None))
		self.assertIsNone(tile["target_pieces_per_hour"])
		self.assertIsNone(tile["percent_of_target"])

	def test_unplaced_stations_are_listed_with_their_state(self):
		no_x = self.make_station("FLPU1", 0, 3)
		no_y = self.make_station("FLPU2", 3, 0)
		neither = self.make_station("FLPU3", 0, 0)
		self.seen(neither, 1)
		placed = self.make_station("FLPU4", 1, 1)
		plan = self.plan()
		listed = {row["code"]: row["state"] for row in plan["unplaced"]}
		self.assertEqual((listed[no_x], listed[no_y]), ("Offline", "Offline"))
		self.assertEqual(listed[neither], "Online")
		self.assertNotIn(placed, listed)
		self.assertEqual({row["code"] for row in plan["stations"]} & {no_x, no_y, neither}, set())

	def test_disabled_stations_are_omitted_everywhere(self):
		placed = self.make_station("FLPD1", 1, 1, enabled=0)
		unplaced = self.make_station("FLPD2", 0, 0, enabled=0)
		plan = self.plan()
		codes = {row["code"] for row in plan["stations"] + plan["unplaced"]}
		self.assertNotIn(placed, codes)
		self.assertNotIn(unplaced, codes)

	def test_generated_at_is_present(self):
		self.assertTrue(self.plan()["generated_at"])

	# -- today's figures --------------------------------------------------------------

	def test_cartons_pieces_and_operator_now_count_today_only(self):
		code = self.make_station("FLPC1")
		other = self.make_station("FLPC2", 2, 1)
		self.make_carton(code, at(0, 0, 0), self.operator)  # today's first second: counts
		self.make_carton(code, at(23, 59, 59, -1), self.other_operator)  # yesterday: not counted
		self.make_carton(code, at(0, 0, 0, 1), self.other_operator)  # tomorrow's first second: not counted
		self.make_carton(code, at(10, 0), self.other_operator, packs=1)  # 12 pieces
		self.make_carton(code, at(9, 0), self.operator)  # 24 pieces, earlier than the last
		self.make_carton(other, at(8, 0), self.operator)
		tile = self.tile(code)
		self.assertEqual((tile["cartons"], tile["pieces"]), (3, 24 + 12 + 24))
		self.assertEqual(tile["operator"], "FLP-OP2: Grace Hopper")  # the carton closed last today
		self.assertEqual(self.tile(other)["operator"], "FLP-OP1: Ada Lovelace")
		self.assertEqual(self.tile(other)["cartons"], 1)

	def test_a_carton_without_an_operator_gives_no_operator_name(self):
		code = self.make_station("FLPC3")
		name = self.make_carton(code, at(8, 0))
		frappe.db.set_value("Carton", name, "operator", None)
		tile = self.tile(code)
		self.assertEqual(tile["cartons"], 1)
		self.assertIsNone(tile["operator"])

	def test_voided_cartons_are_not_counted(self):
		code = self.make_station("FLPC4")
		name = self.make_carton(code, at(8, 0))
		frappe.db.set_value("Carton", name, "status", "Voided")
		self.assertEqual(self.tile(code)["cartons"], 0)

	# -- target ---------------------------------------------------------------------

	def test_percent_of_target_uses_pieces_per_active_hour_today(self):
		code = self.make_station("FLPT1", target_pieces_per_hour=60)
		for hour, minute in ((8, 0), (8, 10), (8, 20)):
			self.make_carton(code, at(hour, minute))
		# counted gaps 10 + 10 plus one average gap 10 = 30 minutes; 72 pieces in 0.5 h = 144/h = 240 %
		tile = self.tile(code)
		self.assertEqual(tile["target_pieces_per_hour"], 60)
		self.assertEqual(tile["percent_of_target"], 240.0)

	def test_a_break_is_not_counted_in_the_rate(self):
		code = self.make_station("FLPT2", target_pieces_per_hour=100)
		for hour, minute in ((8, 0), (8, 30), (10, 0)):  # gaps: 30 counted, 90 a break (gap 30)
			self.make_carton(code, at(hour, minute))
		# counted 30 + average 30 = 1 h; 72 pieces / 1 h = 72/h = 72 %
		self.assertEqual(self.tile(code)["percent_of_target"], 72.0)

	def test_no_percent_without_a_target_or_without_active_time(self):
		no_target = self.make_station("FLPT3")
		for minute in (0, 10):
			self.make_carton(no_target, at(8, minute))
		self.assertIsNone(self.tile(no_target)["percent_of_target"])
		self.assertIsNone(self.tile(no_target)["target_pieces_per_hour"])
		single = self.make_station("FLPT4", target_pieces_per_hour=60)
		self.make_carton(single, at(8, 0))
		tile = self.tile(single)
		self.assertEqual(tile["target_pieces_per_hour"], 60)
		self.assertIsNone(tile["percent_of_target"])  # one carton: no active time
		self.assertEqual(tile["pieces"], 24)

	def test_an_item_row_target_wins_over_the_station_header(self):
		code = self.make_station(
			"FLPT5",
			target_pieces_per_hour=10,
			items=[
				{
					"item": self.items[1],
					"enabled": 1,
					"target_weight_grams": 500,
					"tolerance_grams": 10,
					"packs_per_carton": 2,
					"items_per_pack": 12,
					"target_pieces_per_hour": 144,
				}
			],
		)
		for minute in (0, 10, 20):
			self.make_carton(code, at(8, minute), item=self.items[1])
		tile = self.tile(code)
		self.assertEqual(tile["percent_of_target"], 100.0)  # 144 per hour against 144
		self.assertEqual(tile["target_pieces_per_hour"], 144)

	# -- roles ------------------------------------------------------------------------

	def test_role_gate(self):
		code = self.make_station("FLPR1")
		for index, roles in enumerate((("Pack Station User",), ("Pack Station Manager",), ("System Manager",))):
			frappe.set_user(self.make_user(f"flp-ok{index}@example.com", *roles))
			self.assertIn(code, {row["code"] for row in get_floor_plan()["stations"]})
			frappe.set_user("Administrator")
		frappe.set_user(self.make_user("flp-none@example.com"))
		with self.assertRaises(frappe.PermissionError):
			get_floor_plan()

	def test_a_pack_station_user_sees_the_figures_without_reading_stations(self):
		code = self.make_station("FLPR2", target_pieces_per_hour=60)
		self.make_carton(code, at(8, 0))
		frappe.set_user(self.make_user("flp-user@example.com", "Pack Station User"))
		self.assertEqual(self.tile(code)["cartons"], 1)

	# -- page registration ------------------------------------------------------------

	def test_the_page_is_registered_for_the_three_roles(self):
		page = frappe.get_doc("Page", "floor-plan")
		self.assertEqual((page.title, page.module, page.standard), ("Floor Plan", "Pack Station", "Yes"))
		self.assertEqual(
			{row.role for row in page.roles}, {"Pack Station Manager", "Pack Station User", "System Manager"}
		)
		with open(PAGE_JSON) as handle:
			self.assertEqual(json.load(handle)["name"], "floor-plan")

	def test_the_page_slug_is_not_a_doctype_slug(self):
		slugs = {frappe.scrub(name).replace("_", "-") for name in frappe.get_all("DocType", pluck="name")}
		self.assertNotIn("floor-plan", slugs)

	def test_the_page_is_linked_from_the_workspace_and_the_sidebar(self):
		workspace = frappe.get_doc("Workspace", "Packing")
		self.assertIn(("Page", "floor-plan"), {(r.link_type, r.link_to) for r in workspace.links if r.type == "Link"})
		sidebar = frappe.get_doc("Sidebar", "Packing")
		rows = {row.label: row for row in sidebar.items}
		self.assertEqual((rows["Floor Plan"].link_type, rows["Floor Plan"].link_to), ("Page", "floor-plan"))

	def test_the_form_hint_for_an_unplaced_station(self):
		from ob_packstation.pack_station.doctype.pack_station.pack_station import PackStation

		code = self.make_station("FLPH1", 0, 0)
		doc = frappe.get_doc("Pack Station", code)
		doc.onload()
		self.assertIn("Floor X", doc.get_onload("floor_plan_hint"))
		placed = frappe.get_doc("Pack Station", self.make_station("FLPH2", 1, 1))
		placed.onload()
		self.assertIsNone(placed.get_onload("floor_plan_hint"))
		doc.enabled = 0
		doc.onload()
		self.assertIsNone(doc.get_onload("floor_plan_hint"))

	# -- fix round ----------------------------------------------------------------------

	def test_a_searching_printer_is_untested_not_a_fault_but_a_searching_scale_is(self):
		printer = self.make_station("FLPX1", scale_state="connected", printer_state="searching")
		self.seen(printer, 1)
		tile = self.tile(printer)
		self.assertEqual(tile["state"], "Online")
		self.assertEqual(tile["reason"], "Printer not tested yet")
		scale = self.make_station("FLPX2", 2, 1, scale_state="searching", printer_state="searching")
		self.seen(scale, 1)
		self.assertEqual(self.tile(scale)["state"], "Scale fault")
		for state in ("not_found", "error"):
			code = self.make_station(f"FLPX3{state[0]}", 3, 1, scale_state="connected", printer_state=state)
			self.seen(code, 1)
			self.assertEqual(self.tile(code)["state"], "Printer fault", state)

	def test_interleaved_items_share_one_timeline(self):
		code = self.make_station(
			"FLPX4",
			target_pieces_per_hour=120,
			items=[
				{
					"item": self.items[1],
					"enabled": 1,
					"target_weight_grams": 500,
					"tolerance_grams": 10,
					"packs_per_carton": 2,
					"items_per_pack": 12,
					"target_pieces_per_hour": 120,
				}
			],
		)
		for step in range(13):  # 08:00 to 09:00 every 5 minutes, items alternating
			self.make_carton(code, at(8, 0) + datetime.timedelta(minutes=5 * step), item=self.items[step % 2])
		# one timeline: 12 gaps of 5 plus an average 5 = 65 min; 312 pieces / (65/60) h = 288/h = 240 %
		tile = self.tile(code)
		self.assertEqual(tile["percent_of_target"], 240.0)
		self.assertEqual(tile["target_pieces_per_hour"], 120)

	def test_a_capped_fetch_never_drops_todays_newest_cartons_and_says_so(self):
		from unittest.mock import patch

		from ob_packstation import reports

		code = self.make_station("FLPX5", target_pieces_per_hour=60)
		self.make_carton(code, at(8, 0), self.operator)
		self.make_carton(code, at(8, 10), self.operator, packs=1)
		self.make_carton(code, at(8, 20), self.other_operator)
		with patch.object(reports, "AGGREGATE_LIMIT", 2):
			plan = get_floor_plan()
		(tile,) = [row for row in plan["stations"] if row["code"] == code]
		self.assertEqual((tile["cartons"], tile["pieces"]), (3, 24 + 12 + 24))
		self.assertEqual(tile["operator"], "FLP-OP2: Grace Hopper")
		self.assertIn("2", plan["note"])
		self.assertFalse(get_floor_plan().get("note"))
