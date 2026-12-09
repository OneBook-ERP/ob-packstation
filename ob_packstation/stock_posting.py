"""Stock posting for received cartons: settings, effective mode and basis, and the checks they need."""

from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, flt, get_datetime, now_datetime, strip_html_tags

RECEIVE = "Receive Finished Goods"
COMPLETE = "Complete Work Order"
SITE_DEFAULT = "Use Site Default"
CARTON = "Carton"


def get_settings():
	"""The site's Pack Station Settings (defaults apply until a manager saves them)."""
	return frappe.get_cached_doc("Pack Station Settings")


def effective_mode(item_row, settings) -> str:
	"""The production mode for a Pack Station Item row; None means the station's default item."""
	mode = item_row.get("production_mode") if item_row else None
	if mode and mode != SITE_DEFAULT:
		return mode
	return settings.get("default_mode") or RECEIVE


def effective_basis(item_row, settings) -> str:
	"""The stock quantity basis for a Pack Station Item row; None means the station's default item."""
	basis = item_row.get("stock_basis") if item_row else None
	if basis and basis != SITE_DEFAULT:
		return basis
	return settings.get("default_stock_basis") or CARTON


def validate_station_items(settings):
	"""Check every station's default item and listed items against these settings; name every problem."""
	if settings.get("default_mode") == COMPLETE:
		validate_mode_a()
	problems = []
	for station in frappe.get_all(
		"Pack Station", filters={"enabled": 1}, fields=["name", "item"], order_by="name"
	):
		rows = [frappe._dict(item=station.item, row=None)] + [
			frappe._dict(item=row.item, row=row)
			for row in frappe.get_all(
				"Pack Station Item",
				filters={"parent": station.name, "parenttype": "Pack Station", "enabled": 1},
				fields=["item", "production_mode", "stock_basis"],
				order_by="idx",
			)
		]
		for entry in rows:
			problem = item_posting_problem(
				entry.item, effective_mode(entry.row, settings), effective_basis(entry.row, settings)
			)
			if problem and problem not in problems:
				problems.append(problem)
	if problems:
		frappe.throw("<br>".join(problems))


def validate_item_posting(item_code, mode, basis):
	"""Refuse a mode and basis this item cannot post with."""
	problem = item_posting_problem(item_code, mode, basis)
	if problem:
		frappe.throw(problem)


def item_posting_problem(item_code, mode, basis) -> str | None:
	"""Why this item cannot post with this mode and basis, or None. A disabled item is not checked."""
	if not item_code:
		return None
	item = frappe.db.get_value(
		"Item", item_code, ["stock_uom", "variant_of", "has_serial_no", "disabled"], as_dict=True
	)
	if not item or cint(item.disabled):
		return None
	if mode == COMPLETE and mode_a_blocked():
		return mode_a_message()
	if basis == CARTON:
		return None
	if cint(item.has_serial_no):
		return _(
			"Serial tracking needs the Carton basis: item {0} has serial numbers, so it cannot post by {1}"
		).format(item_code, basis)
	factor = posting_conversion(item_code, item, basis)
	if factor is None:
		return _("Missing UOM conversion {0} for item {1}").format(basis, item_code)
	if cint(frappe.db.get_value("UOM", item.stock_uom, "must_be_whole_number")) and not is_whole(factor):
		return _(
			"Stock UOM {0} must be a whole number, but 1 {1} is {2} {0} for item {3}: "
			"use the Carton basis or a whole-number conversion"
		).format(item.stock_uom, basis, factor, item_code)
	return None


def mode_a_message() -> str:
	return _(
		"Turn off 'Make Serial No / Batch from Work Order' in Manufacturing Settings "
		"to use Complete Work Order: it would replace the carton codes as serial numbers"
	)


def mode_a_blocked() -> bool:
	"""Work Orders that make their own serial numbers would replace the carton codes."""
	return bool(
		cint(
			frappe.db.get_single_value(
				"Manufacturing Settings", "make_serial_no_batch_from_work_order", cache=False
			)
		)
	)


def validate_mode_a():
	if mode_a_blocked():
		frappe.throw(mode_a_message())


def posting_conversion(item_code, item, uom) -> float | None:
	"""Stock units in one `uom`, from the item's own UOM Conversion table (or its template's).

	ERPNext's get_conversion_factor falls back to the global UOM Conversion Factor and then to 1.0;
	this does not, so a missing row is refused instead of posting one stock unit per piece.
	"""
	if uom == item.stock_uom:
		return 1.0
	for code in filter(None, (item_code, item.variant_of)):
		factor = frappe.db.get_value(
			"UOM Conversion Detail",
			{"parent": code, "parenttype": "Item", "uom": uom},
			"conversion_factor",
		)
		if flt(factor) > 0:
			return flt(factor)
	return None


def is_whole(value) -> bool:
	return abs(flt(value) - round(flt(value))) < 1e-9


# -- posting (Mode B: one Material Receipt per carton) ---------------------------------------

NOT_APPLICABLE = "Not Applicable"
PENDING = "Pending"
DRAFT = "Draft"
POSTED = "Posted"
FAILED = "Failed"
HELD = "Held"
CANCELLED = "Cancelled"
REPOSTABLE = (FAILED, HELD, CANCELLED)
POSTING_JOB = "ob_packstation.stock_posting.post_carton"
# A failed carton waits this many minutes per attempt before the sweeper retries it.
RETRY_MINUTES = 5
SWEEP_LIMIT = 500
ERROR_LENGTH = 1000
SAVEPOINT = "ob_packstation_stock_posting"


class HoldCarton(Exception):
	"""The carton cannot be posted until a person looks at it (stock status Held)."""


def posting_enabled(settings=None) -> bool:
	return bool(cint((settings or get_settings()).enable_stock_posting))


def max_attempts(settings) -> int:
	return max(1, cint(settings.max_attempts) or 5)


def enqueue_posting(code: str) -> None:
	"""Queue posting of a newly received carton; the job starts after the request commits.

	Never raises for a queue problem: the carton stays Pending and the sweeper picks it up."""
	if not posting_enabled():
		return
	if frappe.db.get_value("Carton", code, "stock_status") != NOT_APPLICABLE:
		return
	frappe.db.set_value("Carton", code, "stock_status", PENDING, update_modified=False)
	start_job(code, after_commit=True)


def start_job(code: str, after_commit: bool = False) -> bool:
	try:
		frappe.enqueue(
			POSTING_JOB,
			code=code,
			queue="default",
			job_id=f"ob_packstation_post_carton::{code}",
			deduplicate=True,
			enqueue_after_commit=after_commit,
		)
	except Exception:
		frappe.logger("ob_packstation").exception(f"Could not queue stock posting of carton {code}")
		return False
	return True


def sweep_pending(now=None) -> int:
	"""Queue Pending cartons and Failed cartons due for a retry; the number queued (scheduler job)."""
	settings = get_settings()
	if not posting_enabled(settings):
		return 0
	now = get_datetime(now) if now else now_datetime()
	codes = frappe.get_all(
		"Carton",
		filters={"stock_status": PENDING, "stock_entry": ["is", "not set"]},
		pluck="name",
		order_by="received_at asc",
		limit=SWEEP_LIMIT,
	)
	for row in frappe.get_all(
		"Carton",
		filters={
			"stock_status": FAILED,
			"stock_entry": ["is", "not set"],
			"stock_attempts": ["<", max_attempts(settings)],
		},
		fields=["name", "stock_attempts", "modified"],
		order_by="modified asc",
		limit=SWEEP_LIMIT,
	):
		due = add_to_date(row.modified, minutes=RETRY_MINUTES * max(1, cint(row.stock_attempts)))
		if due <= now:
			codes.append(row.name)
	return sum(start_job(code) for code in codes)


def post_carton(code: str) -> str | None:
	"""Post one carton as stock; the carton's stock status afterwards.

	The Carton row is locked and its stock entry re-checked first, and the entry is created in
	the same transaction as the link, so repeated or concurrent calls create one entry. A posting
	error leaves no entry and the carton Failed with the reason; it never raises for that."""
	settings = get_settings()
	state = frappe.db.get_value(
		"Carton", code, ["stock_status", "stock_entry", "stock_attempts"], as_dict=True, for_update=True
	)
	if not state:
		return None
	if not posting_enabled(settings) or state.stock_entry or state.stock_status not in (PENDING, FAILED):
		return state.stock_status
	if state.stock_status == FAILED and cint(state.stock_attempts) >= max_attempts(settings):
		return FAILED
	carton = frappe.get_doc("Carton", code)
	if carton.status != "Closed":
		return record(
			code, {"stock_status": NOT_APPLICABLE, "stock_error": _("Carton was voided before it was posted")}
		)
	attempts = cint(carton.stock_attempts) + 1
	frappe.db.savepoint(SAVEPOINT)
	try:
		with run_as(settings.posting_user or "Administrator"):
			values = make_receipt(carton, settings)
		values["stock_attempts"] = attempts
		save_carton(carton, values)
		return carton.stock_status
	except Exception as error:
		if frappe.db.is_deadlocked(error) or frappe.db.is_timedout(error):
			raise  # the whole transaction is gone; the job runner retries it
		frappe.db.rollback(save_point=SAVEPOINT)
		frappe.local.message_log = []
		status = HELD if isinstance(error, HoldCarton) else FAILED
		return record(
			code, {"stock_status": status, "stock_error": error_text(error), "stock_attempts": attempts}
		)


@contextmanager
def run_as(user: str):
	"""Act as another user, then restore the caller's session as it was.

	frappe.set_user alone also replaces the session id, which a web request (Repost) would send
	back as the caller's cookie."""
	session = frappe._dict(frappe.local.session)
	form_dict = frappe.local.form_dict
	frappe.set_user(user)
	try:
		yield
	finally:
		frappe.set_user(session.user)
		frappe.local.session.update(session)
		frappe.local.form_dict = form_dict


def make_receipt(carton, settings) -> dict:
	"""Create (and with auto_submit, submit) the Material Receipt; the Carton values to store."""
	station = frappe.db.get_value(
		"Pack Station", carton.station, ["name", "station_code", "item", "target_warehouse"], as_dict=True
	)
	row = station_row(carton, station)
	mode = effective_mode(row, settings)
	if mode != RECEIVE:
		raise HoldCarton(_("Complete Work Order posting is not available yet"))
	basis = effective_basis(row, settings)
	validate_item_posting(carton.item, mode, basis)
	item = frappe.db.get_value(
		"Item", carton.item, ["stock_uom", "variant_of", "has_serial_no", "is_stock_item"], as_dict=True
	)
	if not cint(item.is_stock_item):
		frappe.throw(_("Item {0} is not a stock item").format(carton.item))
	warehouse = station.target_warehouse or settings.default_target_warehouse
	if not warehouse:
		frappe.throw(
			_("No target warehouse: set one on Pack Station {0} or in Pack Station Settings").format(
				station.name
			)
		)
	company = frappe.db.get_value("Warehouse", warehouse, "company")
	allow_zero = cint(row.allow_zero_valuation_rate) if row else 0
	uom, factor = (
		(item.stock_uom, 1.0) if basis == CARTON else (basis, posting_conversion(carton.item, item, basis))
	)
	qty = stock_quantity(carton, basis)
	serial = carton.name if basis == CARTON and cint(item.has_serial_no) else None
	entry = frappe.new_doc("Stock Entry")
	entry.purpose = "Material Receipt"
	entry.company = company
	entry.remarks = _("Pack Station carton {0} from station {1}").format(carton.name, station.station_code)
	entry.append(
		"items",
		{
			"item_code": carton.item,
			"t_warehouse": warehouse,
			"qty": qty,
			"uom": uom,
			"stock_uom": item.stock_uom,
			"conversion_factor": factor,
			"transfer_qty": qty * factor,
			"allow_zero_valuation_rate": allow_zero,
			# The carton code becomes the Serial No: ERPNext makes the Serial and Batch Bundle,
			# and the Serial No itself, from these fields when the entry is submitted.
			"serial_no": serial,
			"use_serial_batch_fields": 1 if serial else 0,
		},
	)
	entry.set_stock_entry_type()
	entry.insert()
	if not flt(entry.items[0].basic_rate) and not allow_zero:
		frappe.throw(_("Item has no valuation rate: {0}").format(carton.item))
	if cint(settings.auto_submit):
		entry.submit()
	posted = entry.docstatus == 1
	return {
		"stock_status": POSTED if posted else DRAFT,
		"stock_entry": entry.name,
		"stock_mode_used": mode,
		"stock_error": None,
		"stock_posted_at": now_datetime() if posted else None,
		"warehouse": warehouse,
		"company": company,
	}


def station_row(carton, station):
	"""The Pack Station Item row the carton was packed under; None for the station's default item."""
	if not station or carton.item == station.item:
		return None
	rows = frappe.get_all(
		"Pack Station Item",
		filters={"parent": station.name, "parenttype": "Pack Station", "item": carton.item},
		fields=["item", "production_mode", "stock_basis", "allow_zero_valuation_rate", "enabled"],
		order_by="enabled desc, idx asc",
		limit=1,
	)
	return rows[0] if rows else None


def stock_quantity(carton, basis) -> float:
	"""What one carton posts, in the basis unit: 1 carton, its packs, or its pieces."""
	if basis == "Pack":
		return flt(carton.pack_count)
	if basis == "Piece":
		return flt(carton.qty)
	return 1.0


def save_carton(carton, values: dict):
	carton.update(values)
	carton.flags.stock_posting = True
	carton.save(ignore_permissions=True)


def record(code: str, values: dict) -> str:
	"""Store stock values on a carton (version tracked); the stock status stored.

	A carton that no longer passes its own checks still gets the values, written directly, so a
	carton is never left claiming a state its Stock Entry does not have."""
	frappe.db.savepoint(f"{SAVEPOINT}_record")
	try:
		save_carton(frappe.get_doc("Carton", code), values)
	except Exception as error:
		if frappe.db.is_deadlocked(error) or frappe.db.is_timedout(error):
			raise
		frappe.db.rollback(save_point=f"{SAVEPOINT}_record")
		frappe.db.set_value("Carton", code, values)
	return values.get("stock_status") or frappe.db.get_value("Carton", code, "stock_status")


def error_text(error) -> str:
	text = " ".join(strip_html_tags(str(error) or type(error).__name__).split())
	return text if len(text) <= ERROR_LENGTH else text[: ERROR_LENGTH - 3] + "..."


@frappe.whitelist(methods=["POST"])
def repost_carton(code: str) -> str:
	"""Post a Failed, Held or Cancelled carton again now (Pack Station Manager)."""
	frappe.only_for(("Pack Station Manager", "System Manager"))
	if not posting_enabled():
		frappe.throw(_("Stock posting is turned off in Pack Station Settings"))
	state = frappe.db.get_value(
		"Carton", code, ["stock_status", "stock_entry"], as_dict=True, for_update=True
	)
	if not state:
		raise frappe.DoesNotExistError(_("Carton {0} not found").format(code))
	if state.stock_status not in REPOSTABLE or state.stock_entry:
		frappe.throw(
			_("Only a Failed, Held or Cancelled carton can be reposted; carton {0} is {1}").format(
				code, state.stock_status
			)
		)
	record(code, {"stock_status": PENDING, "stock_attempts": 0})
	frappe.get_doc("Carton", code).add_comment(
		"Info", _("Reposted by {0} (was {1})").format(frappe.session.user, state.stock_status)
	)
	return post_carton(code)


# -- Stock Entry events (hooks.doc_events) ---------------------------------------------------


def linked_carton(entry: str) -> str | None:
	return frappe.db.get_value("Carton", {"stock_entry": entry}, "name")


def on_stock_entry_submit(doc, method=None):
	"""A carton's draft entry was submitted, or a cancelled entry was amended and submitted."""
	code = linked_carton(doc.name)
	if not code and doc.get("amended_from"):
		code = frappe.db.get_value(
			"Carton",
			{
				"stock_status": CANCELLED,
				"stock_entry": ["is", "not set"],
				"stock_error": ["like", f"%{cancel_note_marker(doc.amended_from)}%"],
			},
			"name",
		)
	if code:
		record(
			code,
			{
				"stock_status": POSTED,
				"stock_entry": doc.name,
				"stock_posted_at": now_datetime(),
				"stock_error": None,
			},
		)


def on_stock_entry_cancel(doc, method=None):
	"""Cancelling a carton's entry makes the carton Cancelled and unlinks it, so it can be reposted."""
	code = linked_carton(doc.name)
	if code:
		record(
			code,
			{
				"stock_status": CANCELLED,
				"stock_entry": None,
				"stock_posted_at": None,
				"stock_error": f"{cancel_note_marker(doc.name)} by {frappe.session.user} on {now_datetime()}",
			},
		)


def on_stock_entry_trash(doc, method=None):
	"""Deleting a carton's draft entry returns the carton to Pending (Failed while posting is off)."""
	code = linked_carton(doc.name)
	if code:
		record(
			code,
			{
				"stock_status": PENDING if posting_enabled() else FAILED,
				"stock_entry": None,
				"stock_posted_at": None,
				"stock_error": f"Stock Entry {doc.name} was deleted by {frappe.session.user} on {now_datetime()}",
			},
		)


def cancel_note_marker(entry: str) -> str:
	# Not translated: an amended entry finds its carton by this text.
	return f"Stock Entry {entry} was cancelled"
