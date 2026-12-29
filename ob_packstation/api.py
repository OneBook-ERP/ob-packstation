import math
from datetime import date
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.exceptions import DuplicateEntryError
from frappe.utils import cint, get_datetime, get_system_timezone, now_datetime, strip_html_tags

from ob_packstation import credentials, roll_run, shift_run, status_log, stock_posting
from ob_packstation import telemetry as telemetry_health
from ob_packstation.item_standards import weighing_standards

LOOKUP_FIELDS = [
	"name",
	"item",
	"pack_count",
	"qty",
	"total_weight_grams",
	"closed_at",
	"is_partial",
	"status",
	"gross_weight_grams",
	"box_weighed",
]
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
	"packs_per_carton",
]
# Who packed (logged in when the carton opened) and who closed it; optional for older stations.
OPERATOR_FIELDS = {"operator_id": "operator", "closed_by_id": "closed_by"}
OPERATOR_KEYS = ["operator_id", "full_name", "role", "pin_salt", "pin_iterations", "pin_hash", "badge_hash"]


REQUIRED_FIELDS = ["carton_code", "station_code", "item", "packs"]
# The label outcome a station reports once the label printed or a supervisor skipped it.
LABEL_STATUSES = ("Printed", "Skipped")
LABEL_KEYS = ["label_status", "label_printed_at", "label_skipped_by", "label_skip_reason"]


# The closed box as the station weighed it (spec 4.6); an older station sends none of these.
BOX_NUMBER_MAX = 1_000_000
BOX_NUMBER_KEYS = [
	"packing_weight_grams",
	"box_tolerance_grams",
	"expected_gross_grams",
	"gross_weight_grams",
]
BOX_KEYS = ["box_weighed", "box_override", *BOX_NUMBER_KEYS, "override_reason", "override_supervisor"]


# Without these a carton would publish a piece count that ignores the items in each pack.
QUANTITY_FIELDS = ["items_per_pack", "qty"]


def to_system_datetime(value, field):
	"""Naive system-time datetime; timezone-aware input is converted, naive is taken as system time."""
	if not value:
		return None
	try:
		moment = get_datetime(value)
	except ValueError, TypeError, OverflowError:
		moment = None
	if moment is None:
		frappe.throw(_("{0} is not a valid timestamp").format(field), frappe.ValidationError)
	if moment.tzinfo is None:
		return moment
	return moment.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def is_number(value) -> bool:
	return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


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
		frappe.throw(
			_("Packs must be a list of objects with numeric sequence and weight_grams"),
			frappe.ValidationError,
		)
	validate_quantity(payload)
	for field in OPERATOR_FIELDS:
		value = payload.get(field)
		if value is not None and not isinstance(value, str):
			frappe.throw(_("{0} must be text").format(field), frappe.ValidationError)
	if payload.get("label_status") is not None:
		read_label(*(payload.get(key) for key in LABEL_KEYS))
	read_box(payload)


def validate_numbers(payload):
	"""Throw ValidationError when a count, weight or quantity is present but not numeric."""
	for field in ("pack_count", "total_weight_grams", "qty"):
		if field in payload and not is_number(payload[field]):
			frappe.throw(_("{0} must be a number").format(field), frappe.ValidationError)
	if "packs_per_carton" in payload:
		packs = payload["packs_per_carton"]
		if not is_number(packs) or packs <= 0 or packs != int(packs):
			frappe.throw(
				_("packs_per_carton must be a whole number greater than zero"), frappe.ValidationError
			)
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
			"workstation",
		],
		as_dict=True,
	)
	if not station:
		raise frappe.PermissionError(_("No pack station is linked to this user"))
	return station


ITEM_SETTINGS = ["target_weight_grams", "tolerance_grams", "packs_per_carton", "items_per_pack"]


def item_config(row, standards: dict[str, dict]) -> dict:
	"""One item the station may pack: the old single-item keys, then its resolved box settings."""
	standard = dict(standards[row.item])
	config = {
		"item": row.item,
		"item_name": frappe.db.get_value("Item", row.item, "item_name"),
		**{field: row.get(field) for field in ITEM_SETTINGS},
	}
	high = standard.pop("pack_max_weight_grams", 0)
	low = standard.pop("pack_min_weight_grams", 0)
	if high:
		# The station counts a target +- tolerance: an odd-width range opens 1 g lower.
		target = (low + high) // 2
		config.update(target_weight_grams=target, tolerance_grams=high - target)
	return {**config, **standard}


def station_items(station: frappe._dict, standards: dict[str, dict] | None = None) -> list[dict]:
	"""The default item first, then the enabled rows whose Item is not disabled, in table order."""
	rows = frappe.get_all(
		"Pack Station Item",
		filters={"parent": station.name, "parenttype": "Pack Station", "parentfield": "items", "enabled": 1},
		fields=["item", *ITEM_SETTINGS],
		order_by="idx asc",
	)
	if standards is None:
		standards = weighing_standards([station.item, *(row.item for row in rows)])
	listed = [item_config(station, standards)]
	for row in rows:
		if row.item != station.item and not frappe.db.get_value("Item", row.item, "disabled"):
			listed.append(item_config(row, standards))
	return listed


def config_items(station: frappe._dict) -> list[str]:
	"""The default item and every item row of the station, for one lookup of the box settings."""
	rows = frappe.get_all(
		"Pack Station Item",
		filters={"parent": station.name, "parenttype": "Pack Station", "parentfield": "items"},
		pluck="item",
	)
	return [station.item, *rows]


# Telemetry a station may send with its config pull, shown on the Pack Station (read-only).
# Device states are the words of the station's Devices screen.
DEVICE_STATES = ("connected", "searching", "not_found", "error", "simulated")
VERSION_LIMIT = 64
SYNC_PENDING_LIMIT = 1_000_000_000


@frappe.whitelist()
def get_station_config(
	sync_pending=None, scale_state=None, printer_state=None, software_version=None, **readings
) -> dict:
	"""Configuration of the calling user's pack station.

	The top-level item keys describe the default item, as before the station could switch items;
	items lists every item the operator may pick (the default first).

	A newer station also reports its sync backlog, device states and software version; each is
	optional (an older station sends none), and a value that is not valid is left out, never an
	error: the config is what the station needs. The arguments carry no type hints on purpose,
	so Frappe's type check cannot refuse the pull over a bad value."""
	station = get_calling_station()
	telemetry = read_telemetry(
		{
			"sync_pending": sync_pending,
			"scale_state": scale_state,
			"printer_state": printer_state,
			"software_version": software_version,
		}
	)
	health = telemetry_health.read_health(readings)
	log_health(station.name, health)
	changed = changed_telemetry(station, {**telemetry, **health})
	touch_station(station, changed, log_contact=False)
	log_pull(station.name, telemetry)
	standards = weighing_standards(config_items(station))
	return {
		"station_code": station.station_code,
		**item_config(station, standards),
		"default_item": station.item,
		"items": station_items(station, standards),
		**station_limits(station),
	}


def station_limits(station: frappe._dict) -> dict:
	"""What the station may allow on its own, the shifts it counts them in, and the open roll."""
	settings = frappe.get_cached_doc("Pack Station Settings")
	run = station.workstation and frappe.db.get_value(
		"Roll Run", {"workstation": station.workstation, "status": "Running"}, ["name", "batch_no", "job_card"],
		as_dict=True,
	)
	return {
		"allow_weight_per_roll": cint(settings.allow_weight_per_roll),
		"allow_weight_extra_g": cint(settings.allow_weight_extra_g),
		"reprint_limit_per_shift": cint(settings.reprint_limit_per_shift),
		"shifts": [
			{"from_time": str(row.from_time), "to_time": str(row.to_time), "shift_name": row.shift_name}
			for row in settings.shifts
		],
		"needs_job_card": settings.packing_basis == "Job Card",
		"roll": {"name": run.name, "batch_no": run.batch_no, "job_card": run.job_card} if run else None,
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
	if created:
		# A Shift Close station's carton goes to its Shift Run and is never posted one by one;
		# any other only gets marked Pending (posting on) and queued to start after commit.
		on_roll = frappe.db.get_value("Carton", code, "roll_run")
		if on_roll or not shift_run.receive_into_run(code):
			stock_posting.enqueue_posting(code)
	if not created:
		validate_owner(code, station)
		if payload.get("label_status") is not None:
			# The first post's reply was lost and the label was done since: record it now. A
			# contradiction is noted for review but never refuses the carton itself.
			apply_label(code, read_label(*(payload.get(key) for key in LABEL_KEYS)), refuse_conflict=False)
	touch_station(station)
	stored = frappe.db.get_value("Carton", code, ["label_status", "box_weighed"], as_dict=True)
	return {
		"carton_code": code,
		"created": bool(created),
		"label_status": stored.label_status,
		"box_weighed": bool(stored.box_weighed),
	}


@frappe.whitelist(methods=["POST"])
def receive_loose(count) -> dict:
	"""Store a station's loose count once; the same uid posted again changes nothing."""
	payload = frappe.parse_json(count)
	station = get_calling_station()
	if payload.get("station_code") != station.station_code:
		raise frappe.PermissionError(_("Loose count belongs to another pack station"))
	uid = payload.get("uid")
	if not isinstance(uid, str) or not uid or len(uid) > 140:
		frappe.throw(_("A loose count needs a uid"), frappe.ValidationError)
	weights = {}
	for key in ("packs_weight_g", "pieces_weight_g"):
		value = payload.get(key)
		if not is_number(value) or value < 0:
			frappe.throw(_("{0} must be a weight in grams").format(key), frappe.ValidationError)
		weights[key] = cint(value)
	if not frappe.db.exists("Loose Count", uid):
		links = {
			field: payload.get(key) if payload.get(key) and frappe.db.exists(doctype, payload.get(key)) else None
			for field, key, doctype in (
				("operator", "operator_id", "Pack Operator"),
				("item", "item", "Item"),
				("roll_run", "roll_run", "Roll Run"),
			)
		}
		try:
			frappe.get_doc(
				{
					"doctype": "Loose Count",
					"uid": uid,
					"station": station.name,
					"counted_at": to_system_datetime(payload.get("counted_at"), "counted_at"),
					**links,
					**weights,
				}
			).insert(ignore_permissions=True)
		except DuplicateEntryError:
			pass
	touch_station(station)
	return {"uid": uid}


def touch_station(station: frappe._dict, values: dict | None = None, log_contact: bool = True):
	"""Record contact (and any changed telemetry, in the same update); the flag makes Frappe
	commit even for a GET request.

	modified is left alone: a station calls every few seconds, and a bumped timestamp would stop
	anyone saving the Pack Station form in Desk (and hide who last changed it)."""
	frappe.db.set_value(
		"Pack Station",
		station.name,
		{"last_seen": now_datetime(), **(values or {})},
		update_modified=False,
	)
	frappe.flags.commit = True
	if log_contact:
		status_log.note_contact(station.name)


STATUS_LOG_SAVEPOINT = "station_status_log"


def log_health(station: str, health: dict):
	"""Sample and alert; like log_pull, a failure is logged and never fails the config pull."""
	frappe.db.savepoint(STATUS_LOG_SAVEPOINT)
	try:
		telemetry_health.record_health(station, health)
	except Exception:
		frappe.db.rollback(save_point=STATUS_LOG_SAVEPOINT)
		frappe.log_error(title="Station telemetry not recorded")


def log_pull(station: str, telemetry: dict):
	"""Station Status Log for a config pull: the station is online, and every device state it sent
	(record_state does nothing when the state is unchanged, so a state current before the log
	existed is still logged once).

	Logging must never fail the pull: an error is written to the Error Log and the pull carries on.
	A deadlock has already rolled the whole transaction back (the contact is then simply recorded
	by the next pull); any other error is undone to the savepoint. receive_carton is deliberately
	not guarded: there a swallowed deadlock would report a rolled-back carton as stored."""
	frappe.db.savepoint(STATUS_LOG_SAVEPOINT)
	try:
		status_log.note_contact(station)
		for kind, field in status_log.DEVICE_KINDS:
			if field in telemetry:
				status_log.record_state(station, kind, telemetry[field])
	except Exception:
		try:
			frappe.db.rollback(save_point=STATUS_LOG_SAVEPOINT)
		except Exception:
			pass  # the savepoint went with a transaction the database rolled back (a deadlock)
		frappe.log_error(
			title=f"Station Status Log failed for {station}",
			reference_doctype="Pack Station",
			reference_name=station,
		)


def read_telemetry(values: dict) -> dict:
	"""The valid telemetry values sent; an absent or invalid value is left out."""
	readers = {
		"sync_pending": read_sync_pending,
		"scale_state": read_device_state,
		"printer_state": read_device_state,
		"software_version": read_version,
	}
	telemetry = {}
	for field, value in values.items():
		if value is None:
			continue
		value = readers[field](value)
		if value is not None:
			telemetry[field] = value
	return telemetry


def read_sync_pending(value) -> int | None:
	"""A whole count of cartons from 0 up; sent as text by a GET."""
	if isinstance(value, bool):
		return None
	if isinstance(value, str) and value.strip().isdigit():
		value = int(value.strip())
	if isinstance(value, int) and 0 <= value <= SYNC_PENDING_LIMIT:
		return value
	return None


def read_device_state(value) -> str | None:
	return value if isinstance(value, str) and value in DEVICE_STATES else None


# Characters that could make a stored version markup on a desk page (reports render cells as HTML).
MARKUP_CHARACTERS = set("<>&\"'")


def read_version(value) -> str | None:
	"""Printable text without markup characters, cut to its cap; blank or anything else is left out."""
	if not isinstance(value, str):
		return None
	value = value.strip()[:VERSION_LIMIT]
	if not value or not value.isprintable() or MARKUP_CHARACTERS & set(value):
		return None
	return value


# Stored for a skipped label whose reason held only markup (nothing left once tags are removed).
NO_TEXT_REASON = "(no text)"


def plain_text(value: str) -> str:
	"""Free text typed on a station, without HTML: tags are removed, then any stray angle bracket."""
	return " ".join(strip_html_tags(value).replace("<", " ").replace(">", " ").split())


def changed_telemetry(station: frappe._dict, telemetry: dict) -> dict:
	"""The telemetry values that differ from the stored ones (nothing to read when none sent)."""
	if not telemetry:
		return {}
	stored = frappe.db.get_value("Pack Station", station.name, list(telemetry), as_dict=True)
	return {field: value for field, value in telemetry.items() if stored.get(field) != value}


def validate_owner(code, station: frappe._dict):
	"""Throw ValidationError when the carton code already belongs to another station."""
	if frappe.db.get_value("Carton", code, "station") != station.name:
		frappe.throw(_("Carton code {0} is already in use").format(code), frappe.ValidationError)


def build_review_note(payload: dict, station: frappe._dict, listed: dict | None) -> str:
	"""Reasons a person should look at this carton; empty when it looks normal.

	A carton of a listed item is checked against that item's settings; any other item is noted
	and checked against the default item's settings. A station that sends its packs_per_carton
	snapshot is checked against that snapshot (the settings when the carton opened), so a later
	change of the settings in the ERP never notes the cartons packed before it."""
	notes = []
	settings = listed or item_config(station, weighing_standards([station.item]))
	if listed is None:
		notes.append(
			_("Carton item {0} is not one of the items of station {1} (default item {2})").format(
				payload["item"], station.station_code, station.item
			)
		)
	snapshot = "packs_per_carton" in payload
	per_carton = int(payload["packs_per_carton"]) if snapshot else settings["packs_per_carton"]
	is_full = len(payload["packs"]) == per_carton
	if bool(payload.get("is_partial")) == is_full:
		notes.append(
			_("{0} packs with is_partial={1}; the station packs {2} per carton").format(
				len(payload["packs"]), int(bool(payload.get("is_partial"))), per_carton
			)
		)
	items = payload["items_per_pack"]
	if not snapshot and items != settings["items_per_pack"]:
		notes.append(
			_("{0} items per pack; the station packs {1} items per pack").format(
				items, settings["items_per_pack"]
			)
		)
	return "\n".join(notes)


@frappe.whitelist()
def receive_shift_close(shift) -> dict:
	"""Store a station's shift close once; the same uid posted again changes nothing."""
	payload = frappe.parse_json(shift)
	station = get_calling_station()
	if payload.get("station_code") != station.station_code:
		raise frappe.PermissionError(_("Shift close belongs to another pack station"))
	uid = payload.get("uid")
	if not isinstance(uid, str) or not uid or len(uid) > 140:
		frappe.throw(_("A shift close needs a uid"), frappe.ValidationError)
	name, date = read_station_shift(payload)
	if not name:
		frappe.throw(_("A shift close needs its shift name and date"), frappe.ValidationError)
	counts = {}
	for key in ("boxes", "packs", "pieces", "total_weight_grams"):
		value = payload.get(key)
		if not is_number(value) or value < 0:
			frappe.throw(_("{0} must be a count").format(key), frappe.ValidationError)
		counts[key] = cint(value)
	if not frappe.db.exists("Station Shift Close", uid):
		operator = payload.get("closed_by_id")
		try:
			frappe.get_doc(
				{
					"doctype": "Station Shift Close",
					"uid": uid,
					"station": station.name,
					"shift_name": name,
					"shift_date": date,
					"started_at": to_system_datetime(payload.get("started_at"), "started_at"),
					"closed_at": to_system_datetime(payload.get("closed_at"), "closed_at"),
					"closed_by": operator if operator and frappe.db.exists("Pack Operator", operator) else None,
					"closed_automatically": int(bool(payload.get("closed_automatically"))),
					**counts,
				}
			).insert(ignore_permissions=True)
		except DuplicateEntryError:
			pass
	touch_station(station)
	return {"uid": uid}


def read_station_shift(payload: dict) -> tuple[str | None, date | None]:
	"""The shift name and date a station sent; (None, None) when absent or malformed."""
	name, day = payload.get("shift_name"), payload.get("shift_date")
	if not isinstance(name, str) or not name.strip() or not isinstance(day, str):
		return None, None
	try:
		return name.strip()[:140], date.fromisoformat(day)
	except ValueError:
		return None, None


def insert_carton(payload: dict, station: frappe._dict) -> bool:
	"""Insert the carton; False when a concurrent post already created it.

	An item not listed for the station is stored and flagged for review, never rejected."""
	listed = next((row for row in station_items(station) if row["item"] == payload["item"]), None)
	operators, unknown = carton_operators(payload)
	label = None
	if payload.get("label_status") is not None:
		label = read_label(*(payload.get(key) for key in LABEL_KEYS))
		label, unknown_skipper = label_values(label)
		unknown += unknown_skipper
	box, box_notes = read_box(payload)
	closed_at = to_system_datetime(payload.get("closed_at"), "closed_at")
	run, run_note = roll_run.run_for_carton(station, payload["item"], closed_at)
	note = "\n".join(
		filter(None, [build_review_note(payload, station, listed), *unknown, *box_notes, run_note])
	)
	document = frappe.get_doc(
		{
			"doctype": "Carton",
			"station": station.name,
			"status": "Closed",
			"item_differs_from_station": int(listed is None),
			"review_note": note,
			"roll_run": run,
			"job_card": run and frappe.db.get_value("Roll Run", run, "job_card"),
			**operators,
			"received_at": now_datetime(),
			"packs": [
				{
					"sequence": pack["sequence"],
					"weight_grams": pack["weight_grams"],
					"weighed_at": to_system_datetime(pack.get("weighed_at"), "weighed_at"),
					**read_pack_override(pack),
				}
				for pack in payload["packs"]
			],
			**{field: payload.get(field) for field in CARTON_FIELDS},
			"packs_per_carton": int(payload["packs_per_carton"]) if "packs_per_carton" in payload else None,
			"items_per_pack": int(payload["items_per_pack"]),
			"qty": int(payload["qty"]),
			**(label or {}),
			**box,
			"closed_at": closed_at,
			**station_shift_fields(payload),
		}
	)
	try:
		document.insert(ignore_permissions=True)
	except DuplicateEntryError:
		return False
	return True


def station_shift_fields(payload: dict) -> dict:
	"""The box number and shift the station counted this carton in; empty from an older station."""
	name, day = read_station_shift(payload)
	number = payload.get("box_no")
	if not name or not is_number(number) or number < 1:
		return {}
	return {"box_no": cint(number), "station_shift": name, "station_shift_date": day}


def read_box(payload: dict) -> tuple[dict, list[str]]:
	"""Carton values for the closed box, and review notes; ValidationError for a malformed box.

	A carton is proof: a box outside its window or an expected gross that is not net plus
	packing is stored and noted, never refused."""
	weighed, override = read_flag(payload, "box_weighed"), read_flag(payload, "box_override")
	for key in BOX_NUMBER_KEYS:
		if payload.get(key) is not None and not is_number(payload[key]):
			frappe.throw(_("{0} must be a number").format(key), frappe.ValidationError)
		if payload.get(key) is not None and not 0 <= payload[key] <= BOX_NUMBER_MAX:
			frappe.throw(_("{0} must be between 0 and {1}").format(key, BOX_NUMBER_MAX), frappe.ValidationError)
	values = {
		"box_weighed": int(weighed),
		"packing_weight_grams": round(payload.get("packing_weight_grams") or 0),
		"box_tolerance_grams": round(payload.get("box_tolerance_grams") or 0),
		"box_override": 0,
	}
	if not weighed:
		return values, [_("box_override sent for a box not weighed")] if override else []
	gross, expected = payload.get("gross_weight_grams"), payload.get("expected_gross_grams")
	if gross is None or gross <= 0:
		frappe.throw(_("A weighed box needs a gross_weight_grams above 0"), frappe.ValidationError)
	values.update(gross_weight_grams=round(gross), expected_gross_grams=round(expected) if expected else None)
	net = sum(pack["weight_grams"] for pack in payload["packs"])
	notes = box_notes(values, net, override, read_box_limits(payload))
	if override:
		override_values, override_notes = read_override(payload)
		values.update(override_values)
		notes += override_notes
	return values, notes


def read_flag(payload: dict, key: str) -> bool:
	"""A box flag; missing (an older station) is false, anything but true or false is refused."""
	value = payload.get(key)
	if value is not None and not isinstance(value, bool):
		frappe.throw(_("{0} must be true or false").format(key), frappe.ValidationError)
	return bool(value)


def read_box_limits(payload: dict) -> dict:
	"""The fixed box limit the station judged by; empty when the item has none."""
	keys = ("box_min_weight_grams", "box_max_weight_grams")
	limits = {key: payload.get(key) for key in keys}
	if all(value is None for value in limits.values()):
		return {}
	if not all(is_number(value) and 0 <= value <= BOX_NUMBER_MAX for value in limits.values()):
		frappe.throw(_("{0} and {1} must be numbers").format(*keys), frappe.ValidationError)
	return {key: round(value) for key, value in limits.items()}


def box_notes(box: dict, net: int, override: bool, limits: dict | None = None) -> list[str]:
	"""Review notes for a weighed box: an expected gross that is not net plus packing, and a box
	outside its window that no supervisor accepted."""
	notes = []
	gross, expected, packing = (
		box["gross_weight_grams"],
		box["expected_gross_grams"],
		box["packing_weight_grams"],
	)
	if not expected:
		notes.append(_("No expected box weight was sent"))
	elif expected != net + packing:
		notes.append(
			_("Expected box weight {0} g is not net {1} g + packing {2} g").format(expected, net, packing)
		)
	window_centre = expected or net + packing
	if limits:
		low, high = limits["box_min_weight_grams"], limits["box_max_weight_grams"]
		if not override and not low <= gross <= high:
			notes.append(
				_("Box weight {0} g is outside {1} g to {2} g without a supervisor override").format(
					gross, low, high
				)
			)
	elif not override and abs(gross - window_centre) > box["box_tolerance_grams"]:
		notes.append(
			_("Box weight {0} g is outside {1} g ± {2} g without a supervisor override").format(
				gross, window_centre, box["box_tolerance_grams"]
			)
		)
	return notes


def read_pack_override(pack: dict) -> dict:
	"""The row values of a pack a supervisor counted outside its range; empty for an ordinary one."""
	reason, supervisor = pack.get("override_reason"), pack.get("override_supervisor")
	if not isinstance(reason, str) or not reason.strip():
		return {}
	known = isinstance(supervisor, str) and frappe.db.exists("Pack Operator", supervisor)
	return {
		"allowed": 1,
		"allowed_reason": (plain_text(reason) or NO_TEXT_REASON)[:140],
		"allowed_supervisor": supervisor if known else None,
	}


def read_override(payload: dict) -> tuple[dict, list[str]]:
	"""Carton values for a supervisor-accepted box, and a note for a supervisor the ERP does not know."""
	reason, supervisor = payload.get("override_reason"), payload.get("override_supervisor")
	for key, value in (("override_reason", reason), ("override_supervisor", supervisor)):
		if value is not None and not isinstance(value, str):
			frappe.throw(_("{0} must be text").format(key), frappe.ValidationError)
	if not (reason or "").strip():
		frappe.throw(_("A box accepted by a supervisor needs a reason"), frappe.ValidationError)
	values = {"box_override": 1, "override_reason": plain_text(reason) or NO_TEXT_REASON}
	if supervisor and frappe.db.exists("Pack Operator", supervisor):
		return {**values, "override_supervisor": supervisor}, []
	if not supervisor:
		return values, [_("Box accepted by an override without a supervisor id")]
	return values, [_("override_supervisor {0} is not a Pack Operator").format(supervisor)]


def carton_operators(payload: dict) -> tuple[dict, list[str]]:
	"""Carton link values for the operators the station recorded, and notes for unknown ones.

	A carton is proof of packing: an operator id the ERP does not know is never a reason to
	refuse it; it stays out of the link and is noted for review."""
	links, notes = {}, []
	for key, field in OPERATOR_FIELDS.items():
		operator = payload.get(key)
		if not operator:
			continue
		if frappe.db.exists("Pack Operator", operator):
			links[field] = operator
		else:
			notes.append(_("{0} {1} is not a Pack Operator").format(key, operator))
	return links, notes


@frappe.whitelist(methods=["POST"])
def set_pin(operator, pin) -> dict:
	"""Set an operator's PIN (4 to 6 digits); only its salted hash is stored. System Manager only."""
	frappe.only_for("System Manager")
	credentials.require_pin(pin)
	name = require_operator(operator)
	salt = credentials.new_salt()
	frappe.db.set_value(
		"Pack Operator",
		name,
		{
			"pin_salt": salt,
			"pin_iterations": credentials.ITERATIONS,
			"pin_hash": credentials.pbkdf2(pin, salt),
			"pin_set": 1,
			"pin_changed_at": now_datetime(),
		},
	)
	frappe.get_doc("Pack Operator", name).add_comment("Info", _("PIN changed"))
	return {"operator": name, "pin_set": True}


@frappe.whitelist(methods=["POST"])
def set_badge(operator, badge_code) -> dict:
	"""Set (or with an empty code remove) an operator's badge; only its hash is stored and each
	badge belongs to one operator. System Manager only."""
	frappe.only_for("System Manager")
	name = require_operator(operator)
	digest = None
	if badge_code != "":
		digest = credentials.badge_hash(credentials.require_badge(badge_code))
		if frappe.db.exists("Pack Operator", {"badge_hash": digest, "name": ["!=", name]}):
			refuse_taken_badge()
	try:
		frappe.db.set_value(
			"Pack Operator",
			name,
			{"badge_hash": digest, "badge_set": int(digest is not None), "badge_changed_at": now_datetime()},
		)
	except Exception as error:
		# A parallel request gave the same badge to another operator after the check above;
		# the unique index refused it.
		if not frappe.db.is_unique_key_violation(error):
			raise
		refuse_taken_badge()
	frappe.get_doc("Pack Operator", name).add_comment(
		"Info", _("Badge changed") if digest else _("Badge removed")
	)
	return {"operator": name, "badge_set": digest is not None}


def refuse_taken_badge():
	frappe.throw(_("This badge already belongs to another operator"), frappe.ValidationError)


def require_operator(operator) -> str:
	if not isinstance(operator, str) or not frappe.db.exists("Pack Operator", operator):
		raise frappe.DoesNotExistError(_("Pack Operator {0} not found").format(operator))
	return operator


@frappe.whitelist(methods=["POST"])
def get_station_operators() -> dict:
	"""Enabled operators allowed at the calling station, with the hashes the station needs to
	check a PIN or a badge offline. Operators with neither a PIN nor a badge are left out.
	POST only, so no proxy keeps a copy of the hashes."""
	station = get_calling_station()
	allowed_here = set(
		frappe.get_all(
			"Pack Operator Station",
			filters={"parenttype": "Pack Operator", "parentfield": "stations", "station": station.name},
			pluck="parent",
		)
	)
	rows = frappe.get_all(
		"Pack Operator",
		filters={"enabled": 1},
		fields=["name", "all_stations", *OPERATOR_KEYS],
		order_by="full_name asc",
	)
	operators = [
		{key: row.get(key) or None for key in OPERATOR_KEYS}
		for row in rows
		if (row.all_stations or row.name in allowed_here) and (row.pin_hash or row.badge_hash)
	]
	touch_station(station)
	return {
		"operators": operators,
		"badge_salt": credentials.badge_salt(),
		"badge_iterations": credentials.ITERATIONS,
	}


@frappe.whitelist(allow_guest=True)
def lookup_carton(code: str) -> dict:
	"""Public, read-only carton summary without pack weights: carton_code, item_name, pack_count,
	qty, total_weight_grams (net), closed_at, is_partial, status, gross_weight_grams (the label's
	weight) and box_weighed."""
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
		"gross_weight_grams": row.gross_weight_grams or row.total_weight_grams,
		"box_weighed": bool(row.box_weighed),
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


@frappe.whitelist(methods=["POST"])
def update_label(carton_code, label_status, label_printed_at, skipped_by=None, reason=None) -> dict:
	"""Record the label outcome of the station's own carton, once: Pending moves to Printed or
	Skipped. Repeating the same outcome changes nothing; a different later outcome is refused
	(ValidationError) and noted on the carton for review."""
	station = get_calling_station()
	label = read_label(label_status, label_printed_at, skipped_by, reason)
	owner = frappe.db.get_value("Carton", carton_code, "station") if isinstance(carton_code, str) else None
	if not owner:
		frappe.throw(_("Carton {0} does not exist").format(carton_code), frappe.ValidationError)
	if owner != station.name:
		raise frappe.PermissionError(_("Carton belongs to another pack station"))
	stored = apply_label(carton_code, label, refuse_conflict=True)
	touch_station(station)
	return {"carton_code": carton_code, "label_status": stored}


def read_label(label_status, label_printed_at, skipped_by, reason) -> dict:
	"""The label outcome as Carton values, or ValidationError when it is not a complete outcome."""
	if label_status not in LABEL_STATUSES:
		frappe.throw(_("label_status must be Printed or Skipped"), frappe.ValidationError)
	if not isinstance(label_printed_at, str) or not label_printed_at:
		frappe.throw(_("label_printed_at is required"), frappe.ValidationError)
	if skipped_by is not None and not isinstance(skipped_by, str):
		frappe.throw(_("skipped_by must be text"), frappe.ValidationError)
	if reason is not None and not isinstance(reason, str):
		frappe.throw(_("reason must be text"), frappe.ValidationError)
	if label_status == "Skipped" and not (reason or "").strip():
		frappe.throw(_("A skipped label needs a reason"), frappe.ValidationError)
	# A reason typed as nothing but markup strips to nothing: keep the carton and the outcome.
	reason = plain_text(reason or "") or (NO_TEXT_REASON if (reason or "").strip() else "")
	skipped = label_status == "Skipped"
	return {
		"label_status": label_status,
		"label_printed_at": to_system_datetime(label_printed_at, "label_printed_at"),
		"label_skipped_by": (skipped_by or None) if skipped else None,
		"label_skip_reason": reason if skipped else None,
	}


def label_values(label: dict) -> tuple[dict, list[str]]:
	"""Carton values for a label outcome, and a review note for a skipper the ERP does not know."""
	skipper = label["label_skipped_by"]
	if skipper and not frappe.db.exists("Pack Operator", skipper):
		return {**label, "label_skipped_by": None}, [
			_("label_skipped_by {0} is not a Pack Operator").format(skipper)
		]
	return label, []


def apply_label(code: str, label: dict, refuse_conflict: bool) -> str:
	"""Store a label outcome on a carton still Pending; the label status stored afterwards.

	The same outcome again is a no-op. A different outcome is noted on the carton and, when
	refuse_conflict, refused."""
	row = frappe.db.get_value("Carton", code, [*LABEL_KEYS, "review_note"], as_dict=True, for_update=True)
	values, unknown = label_values(label)
	current = row.label_status or "Pending"
	if current == "Pending":
		note = "\n".join(filter(None, [row.review_note, *unknown]))
		frappe.db.set_value("Carton", code, {**values, "review_note": note})
		return values["label_status"]
	if same_label(row, label):
		return current
	conflict = _("Station reported label {0} at {1} (by {2}: {3}), but the label was already {4}").format(
		label["label_status"],
		label["label_printed_at"],
		label["label_skipped_by"] or "-",
		label["label_skip_reason"] or "-",
		current,
	)
	note = "\n".join(filter(None, [row.review_note, conflict]))
	frappe.db.set_value("Carton", code, "review_note", note, update_modified=False)
	if refuse_conflict:
		# The refusal rolls the request back; the note is written again after that, on its own.
		frappe.db.after_rollback.add(lambda: keep_review_note(code, conflict))
		frappe.throw(conflict, frappe.ValidationError)
	return current


def keep_review_note(code: str, conflict: str):
	"""Append a conflict note to a carton and commit it (runs after a refused request's rollback)."""
	existing = frappe.db.get_value("Carton", code, "review_note")
	if existing is None and not frappe.db.exists("Carton", code):
		return
	if conflict not in (existing or ""):
		frappe.db.set_value(
			"Carton",
			code,
			"review_note",
			"\n".join(filter(None, [existing, conflict])),
			update_modified=False,
		)
		frappe.db.commit()


def same_label(row, label: dict) -> bool:
	"""True when the stored outcome is the reported one (an unknown skipper is stored as empty)."""
	stored_skipper = row.label_skipped_by or None
	reported_skipper = label["label_skipped_by"]
	if reported_skipper and not frappe.db.exists("Pack Operator", reported_skipper):
		reported_skipper = None
	return (
		row.label_status == label["label_status"]
		and get_datetime(row.label_printed_at) == label["label_printed_at"]
		and stored_skipper == reported_skipper
		and (row.label_skip_reason or None) == label["label_skip_reason"]
	)
