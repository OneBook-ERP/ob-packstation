"""Health of the station's computer: the latest readings on the Pack Station, a sample every few
minutes in Station Telemetry, and an alert when the power or the temperature goes bad."""

import math

import frappe
from frappe import _
from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification
from frappe.utils import add_to_date, now_datetime
from frappe.utils.user import get_users_with_role

SAMPLE = "Station Telemetry"
SAMPLE_MINUTES = 5
KEEP_DAYS = 30
HOT_C = 75
# field: (type, lowest, highest). A GET sends every value as text.
READINGS = {
	"cpu_temp_c": (float, -40, 150),
	"under_voltage": (int, 0, 1),
	"throttled": (int, 0, 1),
	"mem_free_mb": (int, 0, 10**7),
	"disk_free_mb": (int, 0, 10**9),
	"load_1m": (float, 0, 10**4),
	"uptime_s": (int, 0, 10**10),
	"wifi_dbm": (int, -150, 0),
}


def read_health(values: dict) -> dict:
	"""The valid readings; anything absent, unreadable or out of range is left out."""
	health = {}
	for field, (kind, lowest, highest) in READINGS.items():
		try:
			number = float(values.get(field))
		except (TypeError, ValueError):
			continue
		if math.isfinite(number) and lowest <= number <= highest:
			health[field] = int(number) if kind is int else number
	return health


def record_health(station: str, health: dict):
	"""Alert and sample. Call before the new readings are stored on the station: an alert is raised
	only when a fault starts, judged against what is stored."""
	if not health:
		return
	before = frappe.db.get_value("Pack Station", station, ["under_voltage", "cpu_temp_c"], as_dict=True)
	if health.get("under_voltage") and not before.under_voltage:
		alert(station, _("Station {0}: the power supply is too weak (under-voltage)").format(station))
	if health.get("cpu_temp_c", 0) > HOT_C and (before.cpu_temp_c or 0) <= HOT_C:
		alert(station, _("Station {0} is running hot: {1} °C").format(station, health["cpu_temp_c"]))
	now = now_datetime()
	recent = {"station": station, "recorded_at": [">", add_to_date(now, minutes=-SAMPLE_MINUTES)]}
	if not frappe.db.exists(SAMPLE, recent):
		frappe.get_doc({"doctype": SAMPLE, "station": station, "recorded_at": now, **health}).insert(
			ignore_permissions=True
		)


def alert(station: str, subject: str):
	managers = get_users_with_role("Pack Station Manager")
	if managers:
		enqueue_create_notification(
			managers,
			{"type": "Alert", "subject": subject, "document_type": "Pack Station", "document_name": station},
		)


def clear_old_samples():
	"""Scheduler entry, daily."""
	frappe.db.delete(SAMPLE, {"recorded_at": ["<", add_to_date(now_datetime(), days=-KEEP_DAYS)]})
