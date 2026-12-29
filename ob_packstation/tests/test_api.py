import datetime
import json
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import get_system_timezone

from ob_packstation.api import (
	get_station_config,
	get_station_operators,
	lookup_carton,
	receive_carton,
	update_label,
	update_reprint,
)
from ob_packstation.tests.site_settings import use_default_settings

CONTRACT = Path(__file__).parent / "fixtures" / "box_contract" / "station_config.json"
BOX_KEYS = ("packing_weight_grams", "box_tolerance_grams", "pack_hold_seconds", "box_hold_seconds")
OLD_KEYS = (
	"item",
	"item_name",
	"target_weight_grams",
	"tolerance_grams",
	"packs_per_carton",
	"items_per_pack",
)
NO_BOX_SETTINGS = {
	"packing_weight_grams": 0,
	"box_tolerance_grams": 0,
	"pack_hold_seconds": 10,
	"box_hold_seconds": 3,
}

# What a station is told when no supervisor limit, shift or roll is set up.
NO_LIMITS = {
	"allow_weight_per_roll": 0, "allow_weight_extra_g": 20, "reprint_limit_per_shift": 0,
	"shifts": [], "needs_job_card": False, "roll": None,
}


class TestStationApi(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		self.addCleanup(frappe.set_user, "Administrator")
		self.item = self.make_item("API-TEST-ITEM")
		self.user = self.make_user("station-api-t1@example.com")
		self.station = self.make_station("API1", self.user)
		self.other_station = self.make_station("API2", self.make_user("station-api-t2@example.com"))
		frappe.set_user(self.user)

	def make_item(self, code):
		return (
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": code,
					"item_name": code,
					"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
					"stock_uom": "Nos",
					"gst_hsn_code": frappe.db.get_value("GST HSN Code", {}, "name"),
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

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
				"items_per_pack": 100,
				"api_user": user,
			}
		).insert(ignore_permissions=True)

	def payload(self, carton_code="API1-0001", station_code="API1", weights=(500, 502)):
		return {
			"carton_code": carton_code,
			"station_code": station_code,
			"item": self.item,
			"pack_count": len(weights),
			"items_per_pack": 100,
			"qty": len(weights) * 100,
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

	def default_item_config(self):
		return {
			"item": self.item,
			"item_name": frappe.db.get_value("Item", self.item, "item_name"),
			"target_weight_grams": 500,
			"tolerance_grams": 10,
			"packs_per_carton": 12,
			"items_per_pack": 100,
			**NO_BOX_SETTINGS,
		}

	def add_station_item(self, item, enabled=1, **values):
		frappe.set_user("Administrator")
		station = frappe.get_doc("Pack Station", "API1")
		row = {
			"item": item,
			"target_weight_grams": 4500,
			"tolerance_grams": 100,
			"packs_per_carton": 6,
			"items_per_pack": 24,
			"enabled": enabled,
		}
		row.update(values)
		station.append("items", row)
		station.save(ignore_permissions=True)
		frappe.set_user(self.user)
		return row

	def test_get_station_config_returns_item_master_values(self):
		config = get_station_config()
		self.assertIsInstance(config.pop("shifts"), list)  # whatever shifts the site has
		self.assertEqual(
			config,
			{
				"station_code": "API1",
				**self.default_item_config(),
				"default_item": self.item,
				"items": [self.default_item_config()],
				**{key: value for key, value in NO_LIMITS.items() if key != "shifts"},
			},
		)

	def set_item_standard(self, item, **values):
		frappe.set_user("Administrator")
		settings = frappe.get_doc("Pack Station Settings")
		settings.append("item_standards", {"item": item, **values})
		settings.save(ignore_permissions=True)
		frappe.set_user(self.user)

	def make_contract_station(self):
		"""The two items of the contract fixture: one weighs boxes, one does not."""
		frappe.set_user("Administrator")
		station = frappe.get_doc("Pack Station", "API1")
		station.update(
			{
				"target_weight_grams": 1000,
				"tolerance_grams": 20,
				"packs_per_carton": 10,
				"items_per_pack": 100,
			}
		)
		station.save(ignore_permissions=True)
		frappe.set_user(self.user)
		nobox = self.make_item("API-NOBOX-ITEM")
		self.add_station_item(
			nobox,
			target_weight_grams=1000,
			tolerance_grams=20,
			packs_per_carton=10,
			items_per_pack=100,
		)
		self.set_item_standard(
			self.item,
			packing_weight_grams=350,
			box_tolerance_grams=50,
			pack_hold_seconds=10,
			box_hold_seconds=3,
		)
		return nobox

	def test_get_station_config_sends_the_box_settings_for_every_item(self):
		nobox = self.make_contract_station()
		expected = json.loads(CONTRACT.read_text())["message"]
		config = get_station_config()
		names = {"ITEM-001": self.item, "ITEM-NOBOX": nobox}

		def renamed(row):
			return {**row, "item": names[row["item"]], "item_name": names[row["item"]]}

		self.assertEqual(config["items"], [renamed(row) for row in expected["items"]])
		for key in ("item", "item_name", *OLD_KEYS[2:], *BOX_KEYS):
			self.assertEqual(config[key], config["items"][0][key], key)
		self.assertEqual(config["default_item"], self.item)
		self.assertEqual(list(config), ["station_code", *list(expected)[1:], *NO_LIMITS])

	def test_get_station_config_keeps_every_old_key(self):
		self.make_contract_station()
		config = get_station_config()
		old = {key: config[key] for key in OLD_KEYS}
		self.assertEqual(
			old,
			{
				"item": self.item,
				"item_name": self.item,
				"target_weight_grams": 1000,
				"tolerance_grams": 20,
				"packs_per_carton": 10,
				"items_per_pack": 100,
			},
		)
		for row in config["items"]:
			self.assertEqual(list(row)[: len(OLD_KEYS)], list(OLD_KEYS))
			self.assertEqual(list(row)[len(OLD_KEYS) :], list(BOX_KEYS))
		self.assertEqual(list(config)[:2], ["station_code", "item"])

	def test_an_item_without_a_standard_is_sent_with_box_weigh_off(self):
		config = get_station_config()
		for row in (config, *config["items"]):
			for key, value in NO_BOX_SETTINGS.items():
				self.assertEqual(row[key], value, key)

	def test_get_station_config_lists_enabled_items_after_the_default_and_keeps_the_old_keys(self):
		second = self.make_item("API-SECOND-ITEM")
		self.add_station_item(second)
		self.add_station_item(self.make_item("API-DISABLED-ITEM"), enabled=0)
		config = get_station_config()
		self.assertEqual(config["default_item"], self.item)
		self.assertEqual(
			config["items"],
			[
				self.default_item_config(),
				{
					"item": second,
					"item_name": second,
					"target_weight_grams": 4500,
					"tolerance_grams": 100,
					"packs_per_carton": 6,
					"items_per_pack": 24,
					**NO_BOX_SETTINGS,
				},
			],
		)
		for key, value in self.default_item_config().items():
			self.assertEqual(config[key], value, key)

	def test_items_whose_item_master_is_disabled_are_not_listed(self):
		second = self.make_item("API-RETIRED-ITEM")
		self.add_station_item(second)
		frappe.db.set_value("Item", second, "disabled", 1)
		self.assertEqual([row["item"] for row in get_station_config()["items"]], [self.item])

	def test_carton_of_a_listed_item_is_accepted_without_a_flag_and_checked_against_its_row(self):
		second = self.make_item("API-SECOND-ITEM")
		self.add_station_item(second)
		payload = self.payload(weights=(4500,) * 6)
		payload.update(item=second, items_per_pack=24, qty=144, target_weight_grams=4500, tolerance_grams=100)
		self.assertTrue(receive_carton(payload)["created"])
		carton = frappe.get_doc("Carton", "API1-0001")
		self.assertEqual(
			(carton.item, carton.target_weight_grams, carton.tolerance_grams), (second, 4500, 100)
		)
		self.assertEqual((carton.items_per_pack, carton.qty), (24, 144))
		self.assertFalse(carton.item_differs_from_station)
		self.assertFalse(carton.review_note)

	def test_partial_carton_of_a_listed_item_is_noted_against_its_row_count(self):
		second = self.make_item("API-SECOND-ITEM")
		self.add_station_item(second)
		payload = self.payload(weights=(4500,) * 6)
		payload.update(item=second, items_per_pack=24, qty=144, is_partial=1)
		receive_carton(payload)
		self.assertIn("6", frappe.db.get_value("Carton", "API1-0001", "review_note"))

	def test_carton_of_a_disabled_listed_item_is_accepted_and_flagged(self):
		second = self.make_item("API-PAUSED-ITEM")
		self.add_station_item(second, enabled=0)
		payload = self.payload()
		payload["item"] = second
		self.assertTrue(receive_carton(payload)["created"])
		carton = frappe.get_doc("Carton", "API1-0001")
		self.assertTrue(carton.item_differs_from_station)
		self.assertIn("API-PAUSED-ITEM", carton.review_note)

	def test_payload_with_packs_per_carton_snapshot_is_accepted(self):
		payload = self.payload()
		payload["packs_per_carton"] = 12
		self.assertTrue(receive_carton(payload)["created"])

	def test_receive_carton_creates_record_and_touches_station(self):
		result = receive_carton(self.payload())
		self.assertEqual(
			result,
			{"carton_code": "API1-0001", "created": True, "label_status": "Pending", "box_weighed": False},
		)
		carton = frappe.get_doc("Carton", "API1-0001")
		self.assertEqual(carton.station, "API1")
		self.assertEqual(len(carton.packs), 2)
		self.assertTrue(carton.received_at)
		self.assertTrue(frappe.db.get_value("Pack Station", "API1", "last_seen"))

	def test_receive_carton_is_idempotent(self):
		self.assertTrue(receive_carton(self.payload())["created"])
		second = receive_carton(self.payload())
		self.assertEqual(
			second,
			{"carton_code": "API1-0001", "created": False, "label_status": "Pending", "box_weighed": False},
		)
		self.assertEqual(frappe.db.count("Carton", {"carton_code": "API1-0001"}), 1)

	def test_station_cannot_post_for_another_station(self):
		with self.assertRaises(frappe.PermissionError):
			receive_carton(self.payload(station_code="API2"))
		self.assertFalse(frappe.db.exists("Carton", "API1-0001"))

	def test_other_existing_item_is_accepted_and_flagged(self):
		payload = self.payload()
		payload["item"] = self.make_item("API-OTHER-ITEM")
		self.assertTrue(receive_carton(payload)["created"])
		carton = frappe.get_doc("Carton", "API1-0001")
		self.assertEqual(carton.item, "API-OTHER-ITEM")
		self.assertTrue(carton.item_differs_from_station)
		self.assertIn("API-OTHER-ITEM", carton.review_note)

	def test_station_item_carton_is_not_flagged_for_item(self):
		receive_carton(self.payload())
		self.assertFalse(frappe.db.get_value("Carton", "API1-0001", "item_differs_from_station"))

	def test_unknown_item_is_validation_error(self):
		payload = self.payload()
		payload["item"] = "NO-SUCH-ITEM"
		self.assert_rejected_and_not_stored(payload)

	def test_station_user_disabled_is_frappe_permission_error(self):
		frappe.db.set_value("Pack Station", "API1", "enabled", 0)
		with self.assertRaises(frappe.PermissionError):
			get_station_config()

	def test_get_station_config_updates_last_seen_and_commits(self):
		get_station_config()
		self.assertTrue(frappe.db.get_value("Pack Station", "API1", "last_seen"))
		self.assertTrue(frappe.local.flags.commit)

	def test_count_not_matching_station_is_noted_for_review(self):
		receive_carton(self.payload())
		self.assertIn("12", frappe.db.get_value("Carton", "API1-0001", "review_note"))

	def test_full_carton_has_no_review_note(self):
		receive_carton(self.payload(weights=(500,) * 12))
		self.assertFalse(frappe.db.get_value("Carton", "API1-0001", "review_note"))

	def test_noncontiguous_sequences_are_rejected(self):
		payload = self.payload()
		payload["packs"][1]["sequence"] = 5
		self.assert_rejected_and_not_stored(payload)

	def test_update_reprint_raises_count_and_is_idempotent(self):
		receive_carton(self.payload())
		self.assertEqual(update_reprint("API1-0001", 2), {"carton_code": "API1-0001", "reprint_count": 2})
		self.assertEqual(update_reprint("API1-0001", 2)["reprint_count"], 2)
		self.assertEqual(frappe.db.get_value("Carton", "API1-0001", "reprint_count"), 2)

	def test_update_reprint_never_lowers_count(self):
		receive_carton(self.payload())
		update_reprint("API1-0001", 3)
		self.assertEqual(update_reprint("API1-0001", 1)["reprint_count"], 3)
		self.assertEqual(frappe.db.get_value("Carton", "API1-0001", "reprint_count"), 3)

	def test_update_reprint_of_another_stations_carton_is_forbidden(self):
		receive_carton(self.payload())
		frappe.set_user(self.other_station.api_user)
		with self.assertRaises(frappe.PermissionError):
			update_reprint("API1-0001", 4)
		self.assertEqual(frappe.db.get_value("Carton", "API1-0001", "reprint_count"), 0)

	def test_update_reprint_validates_input(self):
		receive_carton(self.payload())
		for bad in ("two", -1, True, 1.5):
			with self.assertRaises(frappe.ValidationError):
				update_reprint("API1-0001", bad)
		with self.assertRaises(frappe.ValidationError):
			update_reprint("NOPE-0000", 1)

	def test_user_without_station_cannot_post(self):
		frappe.set_user("Administrator")
		with self.assertRaises(frappe.PermissionError):
			receive_carton(self.payload())

	def test_lookup_exposes_no_pack_weights(self):
		receive_carton(self.payload())
		frappe.set_user("Guest")
		result = lookup_carton("API1-0001")
		self.assertEqual(
			set(result),
			{
				"carton_code",
				"item_name",
				"pack_count",
				"qty",
				"total_weight_grams",
				"closed_at",
				"is_partial",
				"status",
				"gross_weight_grams",
				"box_weighed",
			},
		)
		self.assertEqual(result["total_weight_grams"], 1002)
		self.assertEqual(result["qty"], 200)
		self.assertEqual(result["status"], "Closed")

	def test_lookup_shows_voided_status(self):
		receive_carton(self.payload())
		frappe.db.set_value("Carton", "API1-0001", "status", "Voided")
		frappe.set_user("Guest")
		self.assertEqual(lookup_carton("API1-0001")["status"], "Voided")

	def test_lookup_unknown_code_returns_empty(self):
		frappe.set_user("Guest")
		self.assertEqual(lookup_carton("NOPE-0000"), {})

	def stored_closed_at(self, closed_at):
		payload = self.payload()
		payload["closed_at"] = closed_at
		receive_carton(payload)
		return frappe.db.get_value("Carton", "API1-0001", "closed_at")

	def expected_system_time(self):
		utc = datetime.datetime(2026, 12, 8, 10, 30, tzinfo=datetime.UTC)
		return utc.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)

	def test_utc_offset_timestamp_is_stored_in_system_timezone(self):
		self.assertEqual(
			self.stored_closed_at("2026-12-08T10:30:00.000000+00:00"), self.expected_system_time()
		)

	def test_zulu_timestamp_is_stored_in_system_timezone(self):
		self.assertEqual(self.stored_closed_at("2026-12-08T10:30:00Z"), self.expected_system_time())

	def test_pack_weighed_at_is_converted_to_system_timezone(self):
		payload = self.payload()
		payload["packs"][0]["weighed_at"] = "2026-12-08T10:30:00+00:00"
		receive_carton(payload)
		stored = frappe.db.get_value("Carton Pack", {"parent": "API1-0001", "sequence": 1}, "weighed_at")
		self.assertEqual(stored, self.expected_system_time())

	def test_missing_carton_code_is_validation_error(self):
		payload = self.payload()
		del payload["carton_code"]
		with self.assertRaises(frappe.ValidationError):
			receive_carton(payload)

	def test_non_object_payload_is_validation_error(self):
		with self.assertRaises(frappe.ValidationError):
			receive_carton([1, 2])

	def test_bad_pack_entry_is_validation_error(self):
		payload = self.payload()
		payload["packs"].append("oops")
		with self.assertRaises(frappe.ValidationError):
			receive_carton(payload)

	def test_pack_count_mismatch_is_validation_error(self):
		payload = self.payload()
		payload["pack_count"] = 9
		with self.assertRaises(frappe.ValidationError):
			receive_carton(payload)
		self.assertFalse(frappe.db.exists("Carton", "API1-0001"))

	def test_total_mismatch_is_validation_error(self):
		payload = self.payload()
		payload["total_weight_grams"] = 1
		with self.assertRaises(frappe.ValidationError):
			receive_carton(payload)

	def test_duplicate_race_returns_not_created(self):
		receive_carton(self.payload())
		with patch("ob_packstation.api.carton_exists", return_value=False):
			result = receive_carton(self.payload())
		self.assertEqual(
			result,
			{"carton_code": "API1-0001", "created": False, "label_status": "Pending", "box_weighed": False},
		)
		self.assertEqual(frappe.db.count("Carton", {"carton_code": "API1-0001"}), 1)

	def test_code_owned_by_another_station_is_rejected_and_unchanged(self):
		frappe.set_user(self.other_station.api_user)
		receive_carton(self.payload("SHARED-1", "API2"))
		frappe.set_user(self.user)
		with self.assertRaises(frappe.ValidationError):
			receive_carton(self.payload("SHARED-1", "API1"))
		self.assertEqual(frappe.db.get_value("Carton", "SHARED-1", "station"), "API2")

	def assert_rejected_and_not_stored(self, payload):
		with self.assertRaises(frappe.ValidationError):
			receive_carton(payload)
		self.assertFalse(frappe.db.exists("Carton", "API1-0001"))

	def test_bad_closed_at_is_validation_error(self):
		payload = self.payload()
		payload["closed_at"] = "not-a-date"
		self.assert_rejected_and_not_stored(payload)

	def test_non_string_closed_at_is_validation_error(self):
		payload = self.payload()
		payload["closed_at"] = 12345
		self.assert_rejected_and_not_stored(payload)

	def test_bad_weighed_at_is_validation_error(self):
		payload = self.payload()
		payload["packs"][0]["weighed_at"] = "not-a-date"
		self.assert_rejected_and_not_stored(payload)

	def test_string_weight_is_validation_error(self):
		payload = self.payload()
		payload["packs"][0]["weight_grams"] = "500"
		self.assert_rejected_and_not_stored(payload)

	def test_non_numeric_pack_count_is_validation_error(self):
		payload = self.payload()
		payload["pack_count"] = "two"
		self.assert_rejected_and_not_stored(payload)

	def test_carton_stores_items_per_pack_and_quantity(self):
		receive_carton(self.payload(weights=(500,) * 10))
		carton = frappe.get_doc("Carton", "API1-0001")
		self.assertEqual((carton.items_per_pack, carton.qty), (100, 1000))

	def test_quantity_not_matching_packs_times_items_is_validation_error(self):
		payload = self.payload()
		payload["qty"] = 201
		self.assert_rejected_and_not_stored(payload)

	def test_items_per_pack_must_be_a_positive_whole_number(self):
		for value in (0, -1, 2.5, "100", True):
			payload = self.payload()
			payload["items_per_pack"] = value
			payload["qty"] = 200
			self.assert_rejected_and_not_stored(payload)

	def test_non_numeric_qty_is_validation_error(self):
		payload = self.payload()
		payload["qty"] = "200"
		self.assert_rejected_and_not_stored(payload)

	def test_payload_without_items_per_pack_and_qty_is_refused(self):
		payload = self.payload()
		del payload["items_per_pack"], payload["qty"]
		self.assert_rejected_and_not_stored(payload)

	def test_qty_without_items_per_pack_is_refused(self):
		payload = self.payload()
		del payload["items_per_pack"]
		self.assert_rejected_and_not_stored(payload)

	def test_items_per_pack_without_qty_is_refused(self):
		payload = self.payload()
		del payload["qty"]
		self.assert_rejected_and_not_stored(payload)

	def test_whole_float_qty_is_accepted_like_other_numbers(self):
		payload = self.payload()
		payload["qty"] = 200.0
		self.assertTrue(receive_carton(payload)["created"])
		self.assertEqual(frappe.db.get_value("Carton", "API1-0001", "qty"), 200)

	def test_fractional_qty_is_refused(self):
		payload = self.payload()
		payload["qty"] = 200.5
		self.assert_rejected_and_not_stored(payload)

	def test_payload_with_item_name_snapshot_is_accepted(self):
		payload = self.payload()
		payload["item_name"] = "Round 500ML T/T (old name)"
		self.assertTrue(receive_carton(payload)["created"])
		self.assertEqual(frappe.db.get_value("Carton", "API1-0001", "qty"), 200)

	def test_items_per_pack_differing_from_station_is_noted_for_review(self):
		payload = self.payload(weights=(500,) * 12)
		payload["items_per_pack"] = 50
		payload["qty"] = 600
		receive_carton(payload)
		note = frappe.db.get_value("Carton", "API1-0001", "review_note")
		self.assertIn("50", note)
		self.assertIn("100", note)

	# --- I2: contact never bumps modified -------------------------------------------------------

	def test_station_contact_does_not_change_modified(self):
		before = frappe.db.get_value("Pack Station", "API1", ["modified", "modified_by"], as_dict=True)
		get_station_config()
		get_station_operators()
		receive_carton(self.payload())
		update_reprint("API1-0001", 1)
		update_label("API1-0001", "Printed", "2026-12-08T10:31:00+00:00")
		after = frappe.db.get_value(
			"Pack Station", "API1", ["modified", "modified_by", "last_seen"], as_dict=True
		)
		self.assertEqual((after.modified, after.modified_by), (before.modified, before.modified_by))
		self.assertTrue(after.last_seen)

	def test_desk_save_of_a_station_works_after_a_config_pull(self):
		frappe.set_user("Administrator")
		station = frappe.get_doc("Pack Station", "API1")
		frappe.set_user(self.user)
		get_station_config()
		frappe.set_user("Administrator")
		station.tolerance_grams = 12
		station.save()
		self.assertEqual(frappe.db.get_value("Pack Station", "API1", "tolerance_grams"), 12)

	# --- I3: label outcome -------------------------------------------------------------------

	def label_row(self, code="API1-0001"):
		return frappe.db.get_value(
			"Carton",
			code,
			["label_status", "label_printed_at", "label_skipped_by", "label_skip_reason", "review_note"],
			as_dict=True,
		)

	def make_supervisor(self, operator_id="SUP-LBL"):
		frappe.set_user("Administrator")
		frappe.get_doc(
			{
				"doctype": "Pack Operator",
				"operator_id": operator_id,
				"full_name": "Sup Label",
				"role": "Supervisor",
			}
		).insert(ignore_permissions=True)
		frappe.set_user(self.user)
		return operator_id

	def test_new_carton_label_is_pending(self):
		receive_carton(self.payload())
		self.assertEqual(self.label_row().label_status, "Pending")

	def test_update_label_records_printed_time_in_system_timezone(self):
		receive_carton(self.payload())
		result = update_label("API1-0001", "Printed", "2026-12-08T10:30:00+00:00")
		self.assertEqual(result["label_status"], "Printed")
		row = self.label_row()
		self.assertEqual((row.label_status, row.label_printed_at), ("Printed", self.expected_system_time()))
		self.assertTrue(frappe.local.flags.commit)

	def test_update_label_records_a_supervisor_skip_with_reason(self):
		supervisor = self.make_supervisor()
		receive_carton(self.payload())
		update_label("API1-0001", "Skipped", "2026-12-08T10:30:00+00:00", supervisor, "Label done by hand")
		row = self.label_row()
		self.assertEqual(
			(row.label_status, row.label_skipped_by, row.label_skip_reason),
			("Skipped", supervisor, "Label done by hand"),
		)

	def test_skip_by_an_unknown_operator_is_kept_and_noted(self):
		receive_carton(self.payload(weights=(500,) * 12))
		update_label("API1-0001", "Skipped", "2026-12-08T10:30:00Z", "GHOST-9", "Label done by hand")
		row = self.label_row()
		self.assertEqual(row.label_status, "Skipped")
		self.assertFalse(row.label_skipped_by)
		self.assertIn("GHOST-9", row.review_note)

	def test_repeating_the_same_label_update_changes_nothing(self):
		receive_carton(self.payload(weights=(500,) * 12))
		update_label("API1-0001", "Printed", "2026-12-08T10:30:00Z")
		modified = frappe.db.get_value("Carton", "API1-0001", "modified")
		self.assertEqual(
			update_label("API1-0001", "Printed", "2026-12-08T10:30:00+00:00")["label_status"], "Printed"
		)
		self.assertEqual(frappe.db.get_value("Carton", "API1-0001", "modified"), modified)
		self.assertFalse(self.label_row().review_note)

	def test_contradictory_label_update_is_refused_and_noted(self):
		receive_carton(self.payload(weights=(500,) * 12))
		update_label("API1-0001", "Printed", "2026-12-08T10:30:00Z")
		with self.assertRaises(frappe.ValidationError):
			update_label("API1-0001", "Skipped", "2026-12-08T10:40:00Z", None, "Label done by hand")
		row = self.label_row()
		self.assertEqual((row.label_status, row.label_printed_at), ("Printed", self.expected_system_time()))
		self.assertIn("Skipped", row.review_note)

	def test_update_label_of_another_stations_carton_is_forbidden(self):
		receive_carton(self.payload())
		frappe.set_user(self.other_station.api_user)
		with self.assertRaises(frappe.PermissionError):
			update_label("API1-0001", "Printed", "2026-12-08T10:30:00Z")
		frappe.set_user(self.user)
		self.assertEqual(self.label_row().label_status, "Pending")

	def test_update_label_validates_input(self):
		receive_carton(self.payload())
		for args in (
			("Pending", "2026-12-08T10:30:00Z"),
			("Lost", "2026-12-08T10:30:00Z"),
			("Printed", None),
			("Printed", "not-a-date"),
			("Skipped", "2026-12-08T10:30:00Z", None, ""),
			("Skipped", "2026-12-08T10:30:00Z", 5, "Label done by hand"),
		):
			with self.assertRaises(frappe.ValidationError, msg=str(args)):
				update_label("API1-0001", *args)
		with self.assertRaises(frappe.ValidationError):
			update_label("NOPE-0000", "Printed", "2026-12-08T10:30:00Z")
		self.assertEqual(self.label_row().label_status, "Pending")

	def test_receive_carton_accepts_a_label_already_printed(self):
		payload = self.payload()
		payload.update(label_status="Printed", label_printed_at="2026-12-08T10:30:00Z")
		result = receive_carton(payload)
		self.assertEqual(result["label_status"], "Printed")
		self.assertEqual(self.label_row().label_printed_at, self.expected_system_time())

	def test_receive_carton_accepts_a_label_already_skipped(self):
		supervisor = self.make_supervisor()
		payload = self.payload()
		payload.update(
			label_status="Skipped",
			label_printed_at="2026-12-08T10:30:00Z",
			label_skipped_by=supervisor,
			label_skip_reason="Label done by hand",
		)
		receive_carton(payload)
		row = self.label_row()
		self.assertEqual((row.label_status, row.label_skipped_by), ("Skipped", supervisor))

	def test_receive_carton_with_a_bad_label_status_is_refused(self):
		payload = self.payload()
		payload.update(label_status="Burnt", label_printed_at="2026-12-08T10:30:00Z")
		self.assert_rejected_and_not_stored(payload)

	def test_repeat_receive_with_a_label_records_the_label(self):
		receive_carton(self.payload())
		payload = self.payload()
		payload.update(label_status="Printed", label_printed_at="2026-12-08T10:30:00Z")
		result = receive_carton(payload)
		self.assertEqual(
			result,
			{"carton_code": "API1-0001", "created": False, "label_status": "Printed", "box_weighed": False},
		)
		self.assertEqual(self.label_row().label_status, "Printed")

	def test_repeat_receive_with_a_contradicting_label_is_noted_not_refused(self):
		receive_carton(self.payload())
		update_label("API1-0001", "Printed", "2026-12-08T10:30:00Z")
		payload = self.payload()
		payload.update(label_status="Skipped", label_printed_at="2026-12-08T10:40:00Z", label_skip_reason="x")
		self.assertEqual(receive_carton(payload)["label_status"], "Printed")
		self.assertIn("Skipped", self.label_row().review_note)

	def test_lookup_does_not_expose_who_skipped_or_why(self):
		payload = self.payload()
		payload.update(
			label_status="Skipped",
			label_printed_at="2026-12-08T10:30:00Z",
			label_skip_reason="Label done by hand",
		)
		receive_carton(payload)
		frappe.set_user("Guest")
		result = lookup_carton("API1-0001")
		self.assertEqual(
			set(result),
			{
				"carton_code",
				"item_name",
				"pack_count",
				"qty",
				"total_weight_grams",
				"closed_at",
				"is_partial",
				"status",
				"gross_weight_grams",
				"box_weighed",
			},
		)

	# --- T16 M4: review notes against the carton's own snapshot --------------------------------

	def test_full_carton_is_checked_against_its_own_packs_per_carton_snapshot(self):
		payload = self.payload(weights=(500,) * 10)
		payload["packs_per_carton"] = 10
		receive_carton(payload)
		row = frappe.db.get_value("Carton", "API1-0001", ["review_note", "packs_per_carton"], as_dict=True)
		self.assertFalse(row.review_note)
		self.assertEqual(row.packs_per_carton, 10)

	def test_partial_carton_short_of_its_snapshot_has_no_note(self):
		payload = self.payload(weights=(500,) * 3)
		payload.update(packs_per_carton=10, is_partial=1)
		receive_carton(payload)
		self.assertFalse(frappe.db.get_value("Carton", "API1-0001", "review_note"))

	def test_carton_not_matching_its_own_snapshot_is_noted(self):
		payload = self.payload(weights=(500,) * 3)
		payload["packs_per_carton"] = 10
		receive_carton(payload)
		self.assertIn("10", frappe.db.get_value("Carton", "API1-0001", "review_note"))

	def test_items_per_pack_snapshot_differing_from_the_current_row_is_not_noted(self):
		payload = self.payload(weights=(500,) * 12)
		payload.update(packs_per_carton=12, items_per_pack=50, qty=600)
		receive_carton(payload)
		self.assertFalse(frappe.db.get_value("Carton", "API1-0001", "review_note"))

	def test_bad_packs_per_carton_snapshot_is_refused(self):
		for value in (0, -1, 2.5, "12", True):
			payload = self.payload()
			payload["packs_per_carton"] = value
			self.assert_rejected_and_not_stored(payload)

	# --- Task 5: station telemetry on the config pull ----------------------------------------

	TELEMETRY = ("sync_pending", "scale_state", "printer_state", "software_version")

	def telemetry(self):
		return frappe.db.get_value("Pack Station", "API1", self.TELEMETRY, as_dict=True)

	def test_config_pull_stores_the_station_telemetry(self):
		# A GET sends every value as text; the count is stored as a number.
		reply = get_station_config(
			sync_pending="3", scale_state="connected", printer_state="not_found", software_version="0.1.0"
		)
		self.assertEqual(reply["station_code"], "API1")
		self.assertEqual(
			self.telemetry(),
			{
				"sync_pending": 3,
				"scale_state": "connected",
				"printer_state": "not_found",
				"software_version": "0.1.0",
			},
		)

	def test_an_old_station_without_telemetry_keeps_the_stored_values(self):
		get_station_config(
			sync_pending=2, scale_state="error", printer_state="simulated", software_version="1.0"
		)
		reply = get_station_config()
		self.assertEqual(reply["station_code"], "API1")
		self.assertEqual(
			self.telemetry(),
			{
				"sync_pending": 2,
				"scale_state": "error",
				"printer_state": "simulated",
				"software_version": "1.0",
			},
		)

	def test_a_long_version_is_cut_to_its_cap(self):
		get_station_config(software_version="1." + "9" * 500)
		self.assertEqual(self.telemetry().software_version, "1." + "9" * 62)

	def test_bad_telemetry_values_are_dropped_and_the_config_still_returns(self):
		get_station_config(
			sync_pending=4, scale_state="connected", printer_state="connected", software_version="1.0"
		)
		bad = [
			{"sync_pending": "many"},
			{"sync_pending": -1},
			{"sync_pending": True},
			{"sync_pending": 10**12},
			{"sync_pending": "2.5"},
			{"scale_state": "<script>alert(1)</script>"},
			{"scale_state": "connected" * 100},
			{"printer_state": ["connected"]},
			{"printer_state": ""},
			{"software_version": "1.0\n<b>x</b>\x00"},
			{"software_version": {"v": 1}},
			{"software_version": "   "},
		]
		for values in bad:
			with self.subTest(values=values):
				reply = get_station_config(**values)
				self.assertEqual(reply["station_code"], "API1")
				self.assertEqual(
					self.telemetry(),
					{
						"sync_pending": 4,
						"scale_state": "connected",
						"printer_state": "connected",
						"software_version": "1.0",
					},
				)

	def test_telemetry_does_not_change_modified(self):
		before = frappe.db.get_value("Pack Station", "API1", ["modified", "modified_by"], as_dict=True)
		get_station_config(
			sync_pending=7, scale_state="searching", printer_state="error", software_version="2.0"
		)
		after = frappe.db.get_value("Pack Station", "API1", ["modified", "modified_by"], as_dict=True)
		self.assertEqual(after, before)
		self.assertEqual(self.telemetry().sync_pending, 7)

	def test_unchanged_telemetry_writes_only_last_seen(self):
		values = {
			"sync_pending": 1,
			"scale_state": "connected",
			"printer_state": "connected",
			"software_version": "1",
		}
		get_station_config(**values)
		with patch("ob_packstation.api.frappe.db.set_value", wraps=frappe.db.set_value) as set_value:
			get_station_config(**values)
		self.assertEqual(set_value.call_count, 1)
		written = set_value.call_args.args[2]
		self.assertEqual(list(written), ["last_seen"])

	def test_changed_telemetry_is_written_with_last_seen_in_one_update(self):
		get_station_config(sync_pending=1, scale_state="connected")
		with patch("ob_packstation.api.frappe.db.set_value", wraps=frappe.db.set_value) as set_value:
			get_station_config(sync_pending=0, scale_state="connected")
		self.assertEqual(set_value.call_count, 1)
		self.assertEqual(set(set_value.call_args.args[2]), {"last_seen", "sync_pending"})
		self.assertEqual(set_value.call_args.kwargs, {"update_modified": False})

	def test_the_request_path_passes_telemetry_and_ignores_unknown_fields(self):
		# frappe.call is how the request handler calls a whitelisted method with the form values:
		# fields this app does not know (from a newer station) are left out, never an error.
		reply = frappe.call(
			"ob_packstation.api.get_station_config",
			sync_pending="5",
			scale_state="connected",
			battery_state="low",
		)
		self.assertEqual(reply["station_code"], "API1")
		self.assertEqual(self.telemetry().sync_pending, 5)

	def test_telemetry_fields_are_read_only_on_the_station_form(self):
		meta = frappe.get_meta("Pack Station")
		for fieldname in self.TELEMETRY:
			with self.subTest(fieldname=fieldname):
				self.assertTrue(meta.get_field(fieldname).read_only)

	# --- Task 6 fix round: markup from a station never reaches the database as markup ------------

	XSS = '<img src=x onerror="alert(1)">'

	def test_a_version_with_markup_characters_is_dropped(self):
		get_station_config(software_version="1.0")
		for bad in (self.XSS, "1.0 & co", '1.0"', "1.0'", "1<2", "2>1"):
			with self.subTest(version=bad):
				get_station_config(software_version=bad)
				self.assertEqual(self.telemetry().software_version, "1.0")
		get_station_config(software_version="1.2.3-rc1+build.7")
		self.assertEqual(self.telemetry().software_version, "1.2.3-rc1+build.7")

	def test_a_skip_reason_keeps_its_text_but_loses_markup(self):
		receive_carton(self.payload())
		update_label(
			"API1-0001", "Skipped", "2026-12-08T10:30:00Z", None, f"Jam {self.XSS} on <b>roll</b> & reload"
		)
		reason = self.label_row().label_skip_reason
		for character in "<>":
			self.assertNotIn(character, reason)
		self.assertNotIn("onerror", reason)
		for text in ("Jam", "roll", "& reload"):
			self.assertIn(text, reason)

	def test_a_skip_reason_sent_with_the_carton_loses_markup(self):
		payload = self.payload()
		payload.update(
			label_status="Skipped",
			label_printed_at="2026-12-08T10:30:00Z",
			label_skip_reason=f"{self.XSS}Printer offline",
		)
		receive_carton(payload)
		self.assertEqual(self.label_row().label_skip_reason, "Printer offline")

	def test_a_skip_reason_that_is_only_markup_is_stored_as_a_placeholder(self):
		# The operator gave a reason, it just held no text: keep the outcome, never refuse it.
		receive_carton(self.payload())
		update_label("API1-0001", "Skipped", "2026-12-08T10:30:00Z", None, self.XSS)
		self.assertEqual(self.label_row().label_skip_reason, "(no text)")
		# the same outcome sent again is the same label, not a conflict
		update_label("API1-0001", "Skipped", "2026-12-08T10:30:00Z", None, self.XSS)
		self.assertEqual(self.label_row().label_skip_reason, "(no text)")

	def test_a_carton_whose_skip_reason_is_only_markup_is_accepted(self):
		payload = self.payload()
		payload.update(
			label_status="Skipped", label_printed_at="2026-12-08T10:30:00Z", label_skip_reason="<>"
		)
		receive_carton(payload)
		self.assertTrue(frappe.db.exists("Carton", "API1-0001"))
		self.assertEqual(self.label_row().label_skip_reason, "(no text)")

	def test_a_blank_skip_reason_is_still_refused(self):
		receive_carton(self.payload())
		for blank in ("", "   ", None):
			with self.subTest(reason=blank):
				with self.assertRaisesRegex(frappe.ValidationError, "A skipped label needs a reason"):
					update_label("API1-0001", "Skipped", "2026-12-08T10:30:00Z", None, blank)
