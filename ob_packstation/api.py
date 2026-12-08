import frappe
from frappe import _
from frappe.exceptions import DuplicateEntryError
from frappe.utils import now_datetime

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
def receive_carton(carton: dict) -> dict:
	"""Store a closed carton once; repeated posts of the same code change nothing."""
	payload = frappe.parse_json(carton)
	station = get_calling_station()
	if payload.get("station_code") != station.station_code:
		raise PermissionError(_("Carton belongs to another pack station"))
	if payload.get("item") != station.item:
		frappe.throw(_("Carton item does not match the station item"), frappe.ValidationError)
	code = payload["carton_code"]
	created = not frappe.db.exists("Carton", code) and insert_carton(payload, station)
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
				{field: pack.get(field) for field in ("sequence", "weight_grams", "weighed_at")}
				for pack in payload.get("packs", [])
			],
			**{field: payload.get(field) for field in CARTON_FIELDS},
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
