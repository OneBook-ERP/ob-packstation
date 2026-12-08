from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.exceptions import DuplicateEntryError
from frappe.utils import get_datetime, get_system_timezone, now_datetime

LOOKUP_FIELDS = ["name", "item", "pack_count", "total_weight_grams", "closed_at", "is_partial", "status"]
CARTON_FIELDS = [
	"carton_code",
	"item",
	"pack_count",
	"total_weight_grams",
	"target_weight_grams",
	"tolerance_grams",
	"is_partial",
	"closed_at",
	"reprint_count",
]


REQUIRED_FIELDS = ["carton_code", "station_code", "item", "packs"]


def to_system_datetime(value, field):
	"""Naive system-time datetime; timezone-aware input is converted, naive is taken as system time."""
	if not value:
		return None
	try:
		moment = get_datetime(value)
	except (ValueError, TypeError, OverflowError):
		moment = None
	if moment is None:
		frappe.throw(_("{0} is not a valid timestamp").format(field), frappe.ValidationError)
	if moment.tzinfo is None:
		return moment
	return moment.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def is_number(value) -> bool:
	return isinstance(value, int | float) and not isinstance(value, bool)


def validate_payload(payload):
	"""Throw ValidationError unless the payload has the expected shape."""
	if not isinstance(payload, dict):
		frappe.throw(_("Carton payload must be an object"), frappe.ValidationError)
	missing = [field for field in REQUIRED_FIELDS if not payload.get(field)]
	if missing:
		frappe.throw(_("Carton payload is missing {0}").format(", ".join(missing)), frappe.ValidationError)
	validate_numbers(payload)
	packs = payload["packs"]
	if not isinstance(packs, list) or not all(
		isinstance(pack, dict) and is_number(pack.get("sequence")) and is_number(pack.get("weight_grams"))
		for pack in packs
	):
		frappe.throw(_("Packs must be a list of objects with numeric sequence and weight_grams"), frappe.ValidationError)


def validate_numbers(payload):
	"""Throw ValidationError when pack_count or total_weight_grams is present but not numeric."""
	for field in ("pack_count", "total_weight_grams"):
		if field in payload and not is_number(payload[field]):
			frappe.throw(_("{0} must be a number").format(field), frappe.ValidationError)


def carton_exists(code) -> bool:
	return bool(frappe.db.exists("Carton", code))


def get_calling_station() -> frappe._dict:
	"""Pack Station linked to the session user, or PermissionError."""
	station = frappe.db.get_value(
		"Pack Station",
		{"api_user": frappe.session.user, "enabled": 1},
		[
			"name",
			"station_code",
			"item",
			"target_weight_grams",
			"tolerance_grams",
			"packs_per_carton",
		],
		as_dict=True,
	)
	if not station:
		raise PermissionError(_("No pack station is linked to this user"))
	return station


@frappe.whitelist()
def get_station_config() -> dict:
	"""Configuration of the calling user's pack station."""
	station = get_calling_station()
	return {
		"station_code": station.station_code,
		"item": station.item,
		"item_name": frappe.db.get_value("Item", station.item, "item_name"),
		"target_weight_grams": station.target_weight_grams,
		"tolerance_grams": station.tolerance_grams,
		"packs_per_carton": station.packs_per_carton,
	}


@frappe.whitelist()
def receive_carton(carton) -> dict:
	"""Store a closed carton once; repeated posts of the same code change nothing."""
	payload = frappe.parse_json(carton)
	station = get_calling_station()
	validate_payload(payload)
	if payload.get("station_code") != station.station_code:
		raise PermissionError(_("Carton belongs to another pack station"))
	if payload.get("item") != station.item:
		frappe.throw(_("Carton item does not match the station item"), frappe.ValidationError)
	code = payload["carton_code"]
	created = not carton_exists(code) and insert_carton(payload, station)
	frappe.db.set_value("Pack Station", station.name, "last_seen", now_datetime())
	return {"carton_code": code, "created": bool(created)}


def insert_carton(payload: dict, station: frappe._dict) -> bool:
	"""Insert the carton; False when a concurrent post already created it."""
	document = frappe.get_doc(
		{
			"doctype": "Carton",
			"station": station.name,
			"status": "Closed",
			"received_at": now_datetime(),
			"packs": [
				{
					"sequence": pack["sequence"],
					"weight_grams": pack["weight_grams"],
					"weighed_at": to_system_datetime(pack.get("weighed_at"), "weighed_at"),
				}
				for pack in payload["packs"]
			],
			**{field: payload.get(field) for field in CARTON_FIELDS},
			"closed_at": to_system_datetime(payload.get("closed_at"), "closed_at"),
		}
	)
	try:
		document.insert(ignore_permissions=True)
	except DuplicateEntryError:
		return False
	return True


@frappe.whitelist(allow_guest=True)
def lookup_carton(code: str) -> dict:
	"""Public, read-only carton summary without pack weights."""
	row = frappe.db.get_value("Carton", code, LOOKUP_FIELDS, as_dict=True)
	if not row:
		return {}
	return {
		"carton_code": row.name,
		"item_name": frappe.db.get_value("Item", row.item, "item_name"),
		"pack_count": row.pack_count,
		"total_weight_grams": row.total_weight_grams,
		"closed_at": row.closed_at,
		"is_partial": row.is_partial,
		"status": row.status,
	}
