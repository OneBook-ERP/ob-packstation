from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.exceptions import DuplicateEntryError
from frappe.utils import get_datetime, get_system_timezone, now_datetime

LOOKUP_FIELDS = ["name", "item", "pack_count", "qty", "total_weight_grams", "closed_at", "is_partial", "status"]
CARTON_FIELDS = [
	"carton_code",
	"item",
	"pack_count",
	"items_per_pack",
	"qty",
	"total_weight_grams",
	"target_weight_grams",
	"tolerance_grams",
	"is_partial",
	"closed_at",
	"reprint_count",
]


REQUIRED_FIELDS = ["carton_code", "station_code", "item", "packs"]
# Without these a carton would publish a piece count that ignores the items in each pack.
QUANTITY_FIELDS = ["items_per_pack", "qty"]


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
	missing += [field for field in QUANTITY_FIELDS if field not in payload]
	if missing:
		frappe.throw(_("Carton payload is missing {0}").format(", ".join(missing)), frappe.ValidationError)
	validate_numbers(payload)
	packs = payload["packs"]
	if not isinstance(packs, list) or not all(
		isinstance(pack, dict) and is_number(pack.get("sequence")) and is_number(pack.get("weight_grams"))
		for pack in packs
	):
		frappe.throw(_("Packs must be a list of objects with numeric sequence and weight_grams"), frappe.ValidationError)
	validate_quantity(payload)


def validate_numbers(payload):
	"""Throw ValidationError when a count, weight or quantity is present but not numeric."""
	for field in ("pack_count", "total_weight_grams", "qty"):
		if field in payload and not is_number(payload[field]):
			frappe.throw(_("{0} must be a number").format(field), frappe.ValidationError)
	if "items_per_pack" in payload:
		items = payload["items_per_pack"]
		if not is_number(items) or items <= 0 or items != int(items):
			frappe.throw(_("items_per_pack must be a whole number greater than zero"), frappe.ValidationError)


def validate_quantity(payload):
	"""Throw ValidationError unless qty equals the packs times items per pack."""
	expected = len(payload["packs"]) * int(payload["items_per_pack"])
	if payload["qty"] != expected:
		frappe.throw(
			_("qty {0} does not match {1} packs of {2} items").format(
				payload["qty"], len(payload["packs"]), payload["items_per_pack"]
			),
			frappe.ValidationError,
		)


def carton_exists(code) -> bool:
	return bool(frappe.db.exists("Carton", code))


def get_calling_station() -> frappe._dict:
	"""Pack Station linked to the session user, or frappe.PermissionError (HTTP 403)."""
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
			"items_per_pack",
		],
		as_dict=True,
	)
	if not station:
		raise frappe.PermissionError(_("No pack station is linked to this user"))
	return station


ITEM_SETTINGS = ["target_weight_grams", "tolerance_grams", "packs_per_carton", "items_per_pack"]


def item_config(row) -> dict:
	"""One item the station may pack, in the shape of the old single-item config."""
	return {
		"item": row.item,
		"item_name": frappe.db.get_value("Item", row.item, "item_name"),
		**{field: row.get(field) for field in ITEM_SETTINGS},
	}


def station_items(station: frappe._dict) -> list[dict]:
	"""The default item first, then the enabled rows whose Item is not disabled, in table order."""
	rows = frappe.get_all(
		"Pack Station Item",
		filters={"parent": station.name, "parenttype": "Pack Station", "parentfield": "items", "enabled": 1},
		fields=["item", *ITEM_SETTINGS],
		order_by="idx asc",
	)
	listed = [item_config(station)]
	for row in rows:
		if row.item != station.item and not frappe.db.get_value("Item", row.item, "disabled"):
			listed.append(item_config(row))
	return listed


@frappe.whitelist()
def get_station_config() -> dict:
	"""Configuration of the calling user's pack station.

	The top-level item keys describe the default item, as before the station could switch items;
	items lists every item the operator may pick (the default first)."""
	station = get_calling_station()
	touch_station(station)
	return {
		"station_code": station.station_code,
		**item_config(station),
		"default_item": station.item,
		"items": station_items(station),
	}


@frappe.whitelist()
def receive_carton(carton) -> dict:
	"""Store a closed carton once; repeated posts of the same code change nothing."""
	payload = frappe.parse_json(carton)
	station = get_calling_station()
	validate_payload(payload)
	if payload.get("station_code") != station.station_code:
		raise frappe.PermissionError(_("Carton belongs to another pack station"))
	if not frappe.db.exists("Item", payload["item"]):
		frappe.throw(_("Item {0} does not exist").format(payload["item"]), frappe.ValidationError)
	code = payload["carton_code"]
	created = not carton_exists(code) and insert_carton(payload, station)
	if not created:
		validate_owner(code, station)
	touch_station(station)
	return {"carton_code": code, "created": bool(created)}


def touch_station(station: frappe._dict):
	"""Record contact; the flag makes Frappe commit even for a GET request."""
	frappe.db.set_value("Pack Station", station.name, "last_seen", now_datetime())
	frappe.flags.commit = True


def validate_owner(code, station: frappe._dict):
	"""Throw ValidationError when the carton code already belongs to another station."""
	if frappe.db.get_value("Carton", code, "station") != station.name:
		frappe.throw(_("Carton code {0} is already in use").format(code), frappe.ValidationError)


def build_review_note(payload: dict, station: frappe._dict, listed: dict | None) -> str:
	"""Reasons a person should look at this carton; empty when it looks normal.

	A carton of a listed item is checked against that item's settings; any other item is noted
	and checked against the default item's settings."""
	notes = []
	settings = listed or item_config(station)
	if listed is None:
		notes.append(
			_("Carton item {0} is not one of the items of station {1} (default item {2})").format(
				payload["item"], station.station_code, station.item
			)
		)
	is_full = len(payload["packs"]) == settings["packs_per_carton"]
	if bool(payload.get("is_partial")) == is_full:
		notes.append(
			_("{0} packs with is_partial={1}; the station packs {2} per carton").format(
				len(payload["packs"]), int(bool(payload.get("is_partial"))), settings["packs_per_carton"]
			)
		)
	items = payload["items_per_pack"]
	if items != settings["items_per_pack"]:
		notes.append(
			_("{0} items per pack; the station packs {1} items per pack").format(items, settings["items_per_pack"])
		)
	return "\n".join(notes)


def insert_carton(payload: dict, station: frappe._dict) -> bool:
	"""Insert the carton; False when a concurrent post already created it.

	An item not listed for the station is stored and flagged for review, never rejected."""
	listed = next((row for row in station_items(station) if row["item"] == payload["item"]), None)
	document = frappe.get_doc(
		{
			"doctype": "Carton",
			"station": station.name,
			"status": "Closed",
			"item_differs_from_station": int(listed is None),
			"review_note": build_review_note(payload, station, listed),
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
			"items_per_pack": int(payload["items_per_pack"]),
			"qty": int(payload["qty"]),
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
	"""Public, read-only carton summary without pack weights: carton_code, item_name, pack_count,
	qty, total_weight_grams, closed_at, is_partial, status."""
	row = frappe.db.get_value("Carton", code, LOOKUP_FIELDS, as_dict=True)
	if not row:
		return {}
	return {
		"carton_code": row.name,
		"item_name": frappe.db.get_value("Item", row.item, "item_name"),
		"pack_count": row.pack_count,
		"qty": row.qty,
		"total_weight_grams": row.total_weight_grams,
		"closed_at": row.closed_at,
		"is_partial": row.is_partial,
		"status": row.status,
	}



@frappe.whitelist()
def update_reprint(carton_code, reprint_count) -> dict:
	"""Raise the reprint count of the station's own carton; lower or equal values change nothing."""
	station = get_calling_station()
	if not is_number(reprint_count) or reprint_count < 0 or reprint_count != int(reprint_count):
		frappe.throw(_("reprint_count must be a whole number of zero or more"), frappe.ValidationError)
	row = frappe.db.get_value("Carton", carton_code, ["station", "reprint_count"], as_dict=True)
	if not row:
		frappe.throw(_("Carton {0} does not exist").format(carton_code), frappe.ValidationError)
	if row.station != station.name:
		raise frappe.PermissionError(_("Carton belongs to another pack station"))
	stored = max(row.reprint_count or 0, int(reprint_count))
	if stored != (row.reprint_count or 0):
		frappe.db.set_value("Carton", carton_code, "reprint_count", stored)
	touch_station(station)
	return {"carton_code": carton_code, "reprint_count": stored}
