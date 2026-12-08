import frappe
from frappe.tests import IntegrationTestCase

from ob_packstation.api import get_station_config, lookup_carton, receive_carton


class TestStationApi(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		self.item = self.make_item("API-TEST-ITEM")
		self.user = self.make_user("station-api-t1@example.com")
		self.station = self.make_station("API1", self.user)
		self.other_station = self.make_station("API2", self.make_user("station-api-t2@example.com"))
		frappe.set_user(self.user)

	def make_item(self, code):
		return frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": "Nos",
				"gst_hsn_code": frappe.db.get_value("GST HSN Code", {}, "name"),
			}
		).insert(ignore_permissions=True).name

	def make_user(self, email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Station", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		return email

	def make_station(self, code, user):
		return frappe.get_doc(
			{
				"doctype": "Pack Station",
				"station_code": code,
				"item": self.item,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 12,
				"api_user": user,
			}
		).insert(ignore_permissions=True)

	def payload(self, carton_code="API1-0001", station_code="API1", weights=(500, 502)):
		return {
			"carton_code": carton_code,
			"station_code": station_code,
			"item": self.item,
			"pack_count": len(weights),
			"total_weight_grams": sum(weights),
			"target_weight_grams": 500,
			"tolerance_grams": 10,
			"is_partial": 0,
			"closed_at": "2026-12-08 10:30:00",
			"reprint_count": 0,
			"packs": [
				{"sequence": index + 1, "weight_grams": weight, "weighed_at": "2026-12-08 10:00:00"}
				for index, weight in enumerate(weights)
			],
		}

	def test_get_station_config_returns_item_master_values(self):
		config = get_station_config()
		self.assertEqual(
			config,
			{
				"station_code": "API1",
				"item": self.item,
				"item_name": frappe.db.get_value("Item", self.item, "item_name"),
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 12,
			},
		)

	def test_receive_carton_creates_record_and_touches_station(self):
		result = receive_carton(self.payload())
		self.assertEqual(result, {"carton_code": "API1-0001", "created": True})
		carton = frappe.get_doc("Carton", "API1-0001")
		self.assertEqual(carton.station, "API1")
		self.assertEqual(len(carton.packs), 2)
		self.assertTrue(carton.received_at)
		self.assertTrue(frappe.db.get_value("Pack Station", "API1", "last_seen"))

	def test_receive_carton_is_idempotent(self):
		self.assertTrue(receive_carton(self.payload())["created"])
		second = receive_carton(self.payload())
		self.assertEqual(second, {"carton_code": "API1-0001", "created": False})
		self.assertEqual(frappe.db.count("Carton", {"carton_code": "API1-0001"}), 1)

	def test_station_cannot_post_for_another_station(self):
		with self.assertRaises(PermissionError):
			receive_carton(self.payload(station_code="API2"))
		self.assertFalse(frappe.db.exists("Carton", "API1-0001"))

	def test_item_must_match_station_item(self):
		payload = self.payload()
		payload["item"] = self.make_item("API-OTHER-ITEM")
		with self.assertRaises(frappe.ValidationError):
			receive_carton(payload)
		self.assertFalse(frappe.db.exists("Carton", "API1-0001"))

	def test_user_without_station_cannot_post(self):
		frappe.set_user("Administrator")
		with self.assertRaises(PermissionError):
			receive_carton(self.payload())

	def test_lookup_exposes_no_pack_weights(self):
		receive_carton(self.payload())
		frappe.set_user("Guest")
		result = lookup_carton("API1-0001")
		self.assertEqual(
			set(result),
			{"carton_code", "item_name", "pack_count", "total_weight_grams", "closed_at", "is_partial", "status"},
		)
		self.assertEqual(result["total_weight_grams"], 1002)
		self.assertEqual(result["status"], "Closed")

	def test_lookup_shows_voided_status(self):
		receive_carton(self.payload())
		frappe.db.set_value("Carton", "API1-0001", "status", "Voided")
		frappe.set_user("Guest")
		self.assertEqual(lookup_carton("API1-0001")["status"], "Voided")

	def test_lookup_unknown_code_returns_empty(self):
		frappe.set_user("Guest")
		self.assertEqual(lookup_carton("NOPE-0000"), {})
