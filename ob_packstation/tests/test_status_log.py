from datetime import datetime, timedelta

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from ob_packstation import hooks
from ob_packstation.api import get_station_config, receive_carton
from ob_packstation.shift_run import apply_defaults
from ob_packstation.status_log import mark_offline_stations, record_state
from ob_packstation.tests.site_settings import use_default_settings

LOG = "Station Status Log"
T0 = datetime(2026, 12, 11, 8, 0, 0)


class TestStatusLog(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		self.addCleanup(frappe.set_user, "Administrator")
		self.item = frappe.db.get_value("Item", {"disabled": 0}, "name")
		self.user = "status-log-t1@example.com"
		frappe.get_doc(
			{"doctype": "User", "email": self.user, "first_name": "Station", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		self.station = self.make_station("SL1", self.user)
		self.other = self.make_station("SL2")

	def make_station(self, code, user=None, **values):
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
				**values,
			}
		).insert(ignore_permissions=True)

	def rows(self, station=None, kind=None, **filters):
		station = station or self.station.name
		if kind:
			filters["status_kind"] = kind
		return frappe.get_all(
			LOG,
			filters={"station": station, **filters},
			fields=["name", "status_kind", "state", "started_at", "ended_at", "duration_minutes"],
			order_by="started_at asc, creation asc",
		)

	def test_the_doctype_is_read_only_for_everyone(self):
		meta = frappe.get_meta(LOG)
		self.assertEqual(meta.get_field("status_kind").options.split("\n"), ["Online", "Offline", "Scale", "Printer"])
		self.assertTrue(meta.get_field("started_at").search_index)
		for field in meta.fields:
			self.assertTrue(field.read_only, field.fieldname)
		for permission in meta.permissions:
			self.assertFalse(permission.write or permission.create or permission.delete, permission.role)

	def test_first_state_opens_a_row(self):
		record_state(self.station.name, "Scale", "error", T0)
		(row,) = self.rows()
		self.assertEqual((row.status_kind, row.state, row.started_at, row.ended_at), ("Scale", "error", T0, None))

	def test_unchanged_state_is_a_no_op(self):
		record_state(self.station.name, "Scale", "connected", T0)
		record_state(self.station.name, "Scale", "connected", T0 + timedelta(minutes=10))
		self.assertEqual(len(self.rows()), 1)
		self.assertIsNone(self.rows()[0].ended_at)

	def test_a_change_closes_the_previous_row_with_its_duration(self):
		record_state(self.station.name, "Printer", "connected", T0)
		record_state(self.station.name, "Printer", "error", T0 + timedelta(minutes=90))
		first, second = self.rows()
		self.assertEqual(first.ended_at, T0 + timedelta(minutes=90))
		self.assertEqual(first.duration_minutes, 90)
		self.assertEqual((second.state, second.started_at, second.ended_at), ("error", T0 + timedelta(minutes=90), None))

	def test_two_rapid_identical_calls_make_one_row(self):
		record_state(self.station.name, "Scale", "error", T0)
		record_state(self.station.name, "Scale", "error", T0)
		self.assertEqual(len(self.rows(kind="Scale")), 1)

	def test_kinds_and_stations_are_independent(self):
		record_state(self.station.name, "Scale", "error", T0)
		record_state(self.station.name, "Printer", "error", T0)
		record_state(self.other.name, "Scale", "error", T0)
		record_state(self.station.name, "Scale", "connected", T0 + timedelta(minutes=1))
		self.assertEqual(len(self.rows(kind="Printer")), 1)
		self.assertIsNone(self.rows(kind="Printer")[0].ended_at)
		self.assertEqual(len(self.rows(self.other.name)), 1)
		self.assertIsNone(self.rows(self.other.name)[0].ended_at)

	def test_a_none_state_closes_without_opening(self):
		record_state(self.station.name, "Scale", "error", T0)
		record_state(self.station.name, "Scale", None, T0 + timedelta(minutes=5))
		(row,) = self.rows()
		self.assertEqual(row.duration_minutes, 5)
		record_state(self.station.name, "Scale", None, T0 + timedelta(minutes=6))
		self.assertEqual(len(self.rows()), 1)

	def test_an_unknown_kind_is_refused(self):
		with self.assertRaises(ValueError):
			record_state(self.station.name, "Battery", "low", T0)

	def test_a_time_before_the_start_is_clamped_to_zero_minutes(self):
		record_state(self.station.name, "Scale", "error", T0)
		record_state(self.station.name, "Scale", "connected", T0 - timedelta(minutes=3))
		self.assertEqual(self.rows(kind="Scale")[0].duration_minutes, 0)

	def stale(self, station, minutes):
		seen = add_to_date(now_datetime(), minutes=-minutes)
		frappe.db.set_value("Pack Station", station.name, "last_seen", seen, update_modified=False)
		return seen

	def test_the_sweep_opens_offline_once_and_is_idempotent(self):
		seen = self.stale(self.station, 20)
		self.assertGreaterEqual(mark_offline_stations(), 1)
		offline = self.rows(kind="Offline")
		self.assertEqual(len(offline), 1)
		self.assertEqual(offline[0].started_at, seen)
		self.assertEqual(mark_offline_stations(), 0)
		self.assertEqual(len(self.rows(kind="Offline")), 1)

	def test_the_sweep_closes_online_when_going_offline(self):
		record_state(self.station.name, "Online", "Online", add_to_date(now_datetime(), hours=-2))
		self.stale(self.station, 20)
		mark_offline_stations()
		(online,) = self.rows(kind="Online")
		self.assertIsNotNone(online.ended_at)

	def test_the_sweep_skips_never_seen_recent_and_disabled_stations(self):
		self.assertIsNone(frappe.db.get_value("Pack Station", self.station.name, "last_seen"))
		recent = self.make_station("SL3")
		self.stale(recent, 3)
		disabled = self.make_station("SL4", enabled=0)
		self.stale(disabled, 60)
		mark_offline_stations()
		for station in (self.station, disabled):
			self.assertEqual(self.rows(station.name), [], station.name)
		# A recently seen station gets its Online row, never an Offline one.
		self.assertEqual([row.status_kind for row in self.rows(recent.name)], ["Online"])

	def test_the_sweep_brings_a_returned_station_back_online(self):
		self.stale(self.station, 20)
		mark_offline_stations()
		frappe.db.set_value("Pack Station", self.station.name, "last_seen", now_datetime(), update_modified=False)
		self.assertGreaterEqual(mark_offline_stations(), 1)
		(offline,) = self.rows(kind="Offline")
		self.assertIsNotNone(offline.ended_at)
		(online,) = [row for row in self.rows(kind="Online") if row.ended_at is None]
		self.assertEqual(online.state, "Online")
		self.assertEqual(mark_offline_stations(), 0)
		self.assertEqual(len(self.rows(kind="Online")), 1)

	# --- through the station's own API calls -------------------------------------------------

	def test_the_config_pull_records_scale_and_printer_changes(self):
		frappe.set_user(self.user)
		get_station_config(scale_state="connected", printer_state="connected")
		get_station_config(scale_state="connected", printer_state="connected")
		get_station_config(scale_state="error", printer_state="connected")
		scale = self.rows(kind="Scale")
		self.assertEqual([row.state for row in scale], ["connected", "error"])
		self.assertIsNotNone(scale[0].ended_at)
		self.assertIsNone(scale[1].ended_at)
		self.assertEqual(len(self.rows(kind="Printer")), 1)

	def test_an_invalid_or_absent_state_records_nothing(self):
		frappe.set_user(self.user)
		get_station_config()
		get_station_config(scale_state="<b>x</b>", printer_state="nonsense")
		self.assertEqual(self.rows(kind="Scale"), [])
		self.assertEqual(self.rows(kind="Printer"), [])

	def test_a_config_pull_opens_one_online_row(self):
		frappe.set_user(self.user)
		get_station_config()
		get_station_config()
		(row,) = self.rows(kind="Online")
		self.assertIsNone(row.ended_at)

	def test_a_pull_after_an_offline_period_closes_it_and_opens_online(self):
		self.stale(self.station, 20)
		mark_offline_stations()
		frappe.set_user(self.user)
		get_station_config()
		frappe.set_user("Administrator")
		(offline,) = self.rows(kind="Offline")
		self.assertIsNotNone(offline.ended_at)
		self.assertEqual([row.ended_at is None for row in self.rows(kind="Online")], [True])

	def test_a_carton_post_also_brings_the_station_online(self):
		self.stale(self.station, 20)
		mark_offline_stations()
		frappe.set_user(self.user)
		receive_carton(
			{
				"carton_code": "SL1-0001",
				"station_code": "SL1",
				"item": self.item,
				"pack_count": 1,
				"items_per_pack": 100,
				"qty": 100,
				"total_weight_grams": 500,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"is_partial": 0,
				"closed_at": "2026-12-08 10:30:00",
				"reprint_count": 0,
				"packs": [{"sequence": 1, "weight_grams": 500, "weighed_at": "2026-12-08 10:00:00"}],
			}
		)
		frappe.set_user("Administrator")
		self.assertIsNotNone(self.rows(kind="Offline")[0].ended_at)

	# --- hook and fields ---------------------------------------------------------------------

	def test_the_scheduler_runs_the_sweep_every_five_minutes(self):
		self.assertIn(
			"ob_packstation.status_log.mark_offline_stations", hooks.scheduler_events["cron"]["*/5 * * * *"]
		)

	def test_new_fields(self):
		station = frappe.get_meta("Pack Station")
		for name, fieldtype in (
			("target_pieces_per_hour", "Float"),
			("floor_x", "Int"),
			("floor_y", "Int"),
			("floor_zone", "Data"),
		):
			self.assertEqual(station.get_field(name).fieldtype, fieldtype, name)
		self.assertEqual(frappe.get_meta("Pack Station Item").get_field("target_pieces_per_hour").fieldtype, "Float")
		self.assertEqual(frappe.get_meta("Pack Station Settings").get_field("break_gap_minutes").fieldtype, "Int")

	def test_floor_position_must_not_be_negative(self):
		for field in ("floor_x", "floor_y"):
			station = frappe.get_doc("Pack Station", self.station.name)
			station.set(field, -1)
			with self.assertRaises(frappe.ValidationError):
				station.save(ignore_permissions=True)
		station = frappe.get_doc("Pack Station", self.station.name)
		station.update({"floor_x": 1, "floor_y": 4, "floor_zone": "Line 1", "target_pieces_per_hour": 1200})
		station.save(ignore_permissions=True)

	def test_an_unpositioned_station_stores_zero_zero(self):
		# Frappe stores an empty Int as 0, so 0 means "not placed" and floor cells start at 1.
		values = frappe.db.get_value("Pack Station", self.station.name, ["floor_x", "floor_y"], as_dict=True)
		self.assertEqual((values.floor_x, values.floor_y), (0, 0))

	def test_negative_targets_are_refused(self):
		station = frappe.get_doc("Pack Station", self.station.name)
		station.target_pieces_per_hour = -5
		with self.assertRaises(frappe.ValidationError):
			station.save(ignore_permissions=True)
		station.target_pieces_per_hour = 0
		station.append("items", {"item": frappe.db.get_value("Item", {"disabled": 0, "name": ["!=", self.item]}, "name"),
			"target_weight_grams": 500, "tolerance_grams": 10, "packs_per_carton": 12, "items_per_pack": 1,
			"target_pieces_per_hour": -1})
		with self.assertRaises(frappe.ValidationError):
			station.save(ignore_permissions=True)

	# --- break gap setting -------------------------------------------------------------------

	def save_gap(self, value):
		settings = frappe.get_doc("Pack Station Settings")
		settings.break_gap_minutes = value
		settings.save()
		return settings

	def test_an_unset_break_gap_is_thirty_and_does_not_block_saving(self):
		self.assertEqual(apply_defaults(frappe._dict()).break_gap_minutes, 30)
		self.assertEqual(apply_defaults(frappe._dict(break_gap_minutes=None)).break_gap_minutes, 30)
		self.assertEqual(apply_defaults(frappe._dict(break_gap_minutes=45)).break_gap_minutes, 45)
		settings = self.save_gap(None)
		self.assertEqual(frappe.get_doc("Pack Station Settings").break_gap_minutes, 30)
		self.assertEqual(settings.break_gap_minutes, 30)

	def test_break_gap_bounds(self):
		for bad in (4, 241, -1):
			with self.subTest(bad=bad), self.assertRaises(frappe.ValidationError):
				self.save_gap(bad)
		for good in (5, 240, 30):
			self.assertEqual(self.save_gap(good).break_gap_minutes, good)

	def test_get_break_gap(self):
		from ob_packstation.shift_run import get_break_gap

		self.assertEqual(get_break_gap(), 30)
		self.save_gap(90)
		self.assertEqual(get_break_gap(), 90)

	# --- fix round: index, guarded pull, device rows while offline, untested printer ---------

	def test_the_open_row_lookup_has_its_own_index_and_the_locking_read_uses_it(self):
		from ob_packstation import status_log

		self.assertTrue(frappe.db.has_index(f"tab{LOG}", status_log.OPEN_ROW_INDEX))
		plan = frappe.db.sql(
			"explain " + status_log.OPEN_ROW_SQL.replace(" for update", ""),
			{"station": self.station.name, "kind": "Scale"},
			as_dict=True,
		)
		self.assertEqual(plan[0]["key"], status_log.OPEN_ROW_INDEX)

	def test_a_failing_status_log_never_fails_the_config_pull(self):
		from unittest.mock import patch

		from ob_packstation import status_log

		frappe.set_user(self.user)
		with patch.object(status_log, "record_state", side_effect=RuntimeError("deadlock")):
			config = get_station_config(scale_state="error", printer_state="connected")
		self.assertEqual(config["station_code"], "SL1")
		with patch.object(status_log, "note_contact", side_effect=RuntimeError("deadlock")):
			self.assertEqual(get_station_config()["station_code"], "SL1")
		frappe.set_user("Administrator")
		self.assertTrue(frappe.get_all("Error Log", filters={"method": ["like", "%Station Status Log%"]}))

	def test_a_failing_status_log_still_fails_a_carton_post(self):
		from unittest.mock import patch

		from ob_packstation import status_log

		frappe.set_user(self.user)
		with patch.object(status_log, "note_contact", side_effect=RuntimeError("deadlock")):
			with self.assertRaises(RuntimeError):
				receive_carton(self.carton_payload("SL1-0002"))

	def test_going_offline_closes_the_device_rows_at_last_seen(self):
		earlier = add_to_date(now_datetime(), hours=-3)
		record_state(self.station.name, "Scale", "connected", earlier)
		record_state(self.station.name, "Printer", "error", earlier)
		seen = self.stale(self.station, 20)
		mark_offline_stations()
		for kind in ("Scale", "Printer"):
			(row,) = self.rows(kind=kind)
			self.assertEqual(row.ended_at, seen, kind)

	def test_coming_back_reopens_the_device_rows_from_the_stored_states(self):
		frappe.db.set_value(
			"Pack Station", self.station.name, {"scale_state": "error", "printer_state": "connected"},
			update_modified=False,
		)
		record_state(self.station.name, "Scale", "error", add_to_date(now_datetime(), hours=-3))
		self.stale(self.station, 20)
		mark_offline_stations()
		frappe.db.set_value("Pack Station", self.station.name, "last_seen", now_datetime(), update_modified=False)
		mark_offline_stations()
		scale = self.rows(kind="Scale")
		self.assertEqual([(row.state, row.ended_at is None) for row in scale], [("error", False), ("error", True)])
		self.assertEqual([(row.state, row.ended_at is None) for row in self.rows(kind="Printer")], [("connected", True)])

	def test_a_state_current_before_any_change_is_logged_by_the_next_pull(self):
		# the state was stored before the log existed, so it is no change against the stored field
		frappe.db.set_value("Pack Station", self.station.name, "scale_state", "error", update_modified=False)
		frappe.set_user(self.user)
		get_station_config(scale_state="error")
		frappe.set_user("Administrator")
		self.assertEqual([row.state for row in self.rows(kind="Scale")], ["error"])

	def test_a_searching_printer_is_logged_as_untested(self):
		frappe.set_user(self.user)
		get_station_config(scale_state="searching", printer_state="searching")
		frappe.set_user("Administrator")
		self.assertEqual([row.state for row in self.rows(kind="Printer")], ["untested"])
		self.assertEqual([row.state for row in self.rows(kind="Scale")], ["searching"])

	def carton_payload(self, code):
		return {
			"carton_code": code,
			"station_code": "SL1",
			"item": self.item,
			"pack_count": 1,
			"items_per_pack": 100,
			"qty": 100,
			"total_weight_grams": 500,
			"target_weight_grams": 500,
			"tolerance_grams": 10,
			"is_partial": 0,
			"closed_at": "2026-12-08 10:30:00",
			"reprint_count": 0,
			"packs": [{"sequence": 1, "weight_grams": 500, "weighed_at": "2026-12-08 10:00:00"}],
		}
