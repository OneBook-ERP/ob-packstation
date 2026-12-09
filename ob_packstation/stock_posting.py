"""Stock posting for received cartons: settings, effective mode and basis, and the checks they need."""

from contextlib import contextmanager
from functools import partial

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
	"""The production mode for a Pack Station Item row (or the station's default-item overrides,
	see default_item_row); None means the site default."""
	mode = item_row.get("production_mode") if item_row else None
	if mode and mode != SITE_DEFAULT:
		return mode
	return settings.get("default_mode") or RECEIVE


def effective_basis(item_row, settings) -> str:
	"""The stock quantity basis for a Pack Station Item row (or the station's default-item
	overrides); None means the site default."""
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
		"Pack Station",
		filters={"enabled": 1},
		fields=["name", "item", *DEFAULT_ITEM_OVERRIDES],
		order_by="name",
	):
		rows = [frappe._dict(item=station.item, row=default_item_row(station))] + [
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


# -- posting -------------------------------------------------------------------------------

NOT_APPLICABLE = "Not Applicable"
PENDING = "Pending"
DRAFT = "Draft"
POSTED = "Posted"
FAILED = "Failed"
HELD = "Held"
CANCELLED = "Cancelled"
REPOSTABLE = (FAILED, HELD, CANCELLED)
# A manager may pin a Work Order on a carton that has no Stock Entry yet.
PINNABLE = (PENDING, HELD, FAILED, CANCELLED)
OPEN_WORK_ORDER = ("Not Started", "In Process")
RECEIVE_IF_NO_WORK_ORDER = "Receive as finished goods"
# Pack Station fields that override the site defaults for the station's default item.
DEFAULT_ITEM_OVERRIDES = ("production_mode", "stock_basis", "allow_zero_valuation_rate")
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
	"""Mark a newly received carton Pending and queue its posting once the request has committed.

	Never raises into receive_carton: any problem (settings, redis, the queue) is logged and the
	carton is left for the sweeper (Pending), or Not Applicable when it was never marked."""
	try:
		if not posting_enabled():
			return
		if frappe.db.get_value("Carton", code, "stock_status") != NOT_APPLICABLE:
			return
		frappe.db.set_value("Carton", code, "stock_status", PENDING, update_modified=False)
		after_commit(partial(start_job, code))
	except Exception:
		log_queue_error(code)


def after_commit(callback):
	"""Run after the request commits. start_job catches its own errors, so a redis failure there
	cannot fail the commit (frappe.enqueue(enqueue_after_commit=True) would raise inside it)."""
	frappe.db.after_commit.add(callback)


def start_job(code: str) -> bool:
	try:
		frappe.enqueue(
			POSTING_JOB,
			code=code,
			queue="default",
			job_id=f"ob_packstation_post_carton::{code}",
			deduplicate=True,
		)
	except Exception:
		log_queue_error(code)
		return False
	return True


def log_queue_error(code: str):
	try:
		frappe.logger("ob_packstation").exception(f"Could not queue stock posting of carton {code}")
	except Exception:
		pass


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
	attempts = cint(state.stock_attempts) + 1
	frappe.db.savepoint(SAVEPOINT)
	try:
		with run_as(settings.posting_user or "Administrator"):
			values = make_entry(carton, settings)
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


def make_entry(carton, settings) -> dict:
	"""Create (and with auto_submit, submit) the carton's Stock Entry; the Carton values to store.

	Complete Work Order makes a Manufacture entry against the pinned or oldest open Work Order.
	Without one the carton is Held ("No Work Order") or, by if_no_work_order, received as Mode B.
	A Held carton stays Held until a manager reposts it or pins a Work Order: the sweeper only
	retries Pending and Failed cartons."""
	station = get_station(carton.station)
	row = station_row(carton, station)
	mode = effective_mode(row, settings)
	basis = effective_basis(row, settings)
	validate_item_posting(carton.item, mode, basis)
	item = frappe.db.get_value(
		"Item", carton.item, ["stock_uom", "variant_of", "has_serial_no", "is_stock_item"], as_dict=True
	)
	if not cint(item.is_stock_item):
		frappe.throw(_("Item {0} is not a stock item").format(carton.item))
	posting = frappe._dict(
		carton=carton,
		settings=settings,
		station=station,
		basis=basis,
		item=item,
		allow_zero=cint(row.allow_zero_valuation_rate) if row else 0,
		factor=1.0 if basis == CARTON else posting_conversion(carton.item, item, basis),
		serial=carton.name if basis == CARTON and cint(item.has_serial_no) else None,
	)
	if mode == COMPLETE:
		work_order = pick_work_order(carton)
		if work_order:
			return make_manufacture(posting, work_order)
		if settings.get("if_no_work_order") != RECEIVE_IF_NO_WORK_ORDER:
			company = carton_company(carton, station, settings)
			raise HoldCarton(
				_("No Work Order: no open Work Order for item {0}{1}").format(
					carton.item, _(" in company {0}").format(company) if company else ""
				)
			)
	return make_receipt(posting)


def get_station(name):
	return frappe.db.get_value(
		"Pack Station",
		name,
		["name", "station_code", "item", "target_warehouse", *DEFAULT_ITEM_OVERRIDES],
		as_dict=True,
	)


def receipt_warehouse(station, settings) -> str | None:
	"""Mode B's target: the station's warehouse, else the site default."""
	return (station.target_warehouse if station else None) or settings.default_target_warehouse


def carton_company(carton, station=None, settings=None) -> str | None:
	"""The company a carton belongs to: its own (written by an earlier posting), else the company of
	the warehouse Mode B would receive it into; None when neither is known."""
	if carton.get("company"):
		return carton.company
	settings = settings or get_settings()
	if station is None and carton.get("station"):
		station = get_station(carton.station)
	warehouse = receipt_warehouse(station, settings)
	return frappe.db.get_value("Warehouse", warehouse, "company") if warehouse else None


def remarks(carton, station) -> str:
	return _("Pack Station carton {0} from station {1}").format(
		carton.name, station.station_code if station else carton.station
	)


# -- Mode A: one Manufacture entry per carton against a Work Order ---------------------------


def pick_work_order(carton) -> str | None:
	"""The Work Order a carton completes: its pinned one while that is open, else the oldest open
	submitted Work Order for the item in the carton's company; None when there is none."""
	company = carton_company(carton)
	if carton.get("work_order") and not work_order_problem(carton.work_order, carton.item, company):
		return carton.work_order
	order = frappe.qb.DocType("Work Order")
	query = (
		frappe.qb.from_(order)
		.select(order.name)
		.where(
			(order.docstatus == 1)
			& (order.production_item == carton.item)
			& (order.status.isin(OPEN_WORK_ORDER))
			& (order.qty > order.produced_qty)
			& (order.track_semi_finished_goods == 0)
		)
		.orderby(order.creation)
		.orderby(order.name)
		.limit(1)
	)
	if company:
		query = query.where(order.company == company)
	rows = query.run(pluck=True)
	return rows[0] if rows else None


def work_order_problem(name: str, item_code: str, company: str | None) -> str | None:
	"""Why a carton of this item and company cannot complete this Work Order, or None."""
	order = frappe.db.get_value(
		"Work Order",
		name,
		[
			"name",
			"docstatus",
			"production_item",
			"company",
			"status",
			"qty",
			"produced_qty",
			"track_semi_finished_goods",
		],
		as_dict=True,
	)
	if not order:
		return _("Work Order {0} not found").format(name)
	if order.docstatus != 1:
		return _("Work Order {0} is not submitted").format(name)
	if order.production_item != item_code:
		return _("Work Order {0} makes {1}, not the carton's item {2}").format(
			name, order.production_item, item_code
		)
	if company and order.company != company:
		return _("Work Order {0} belongs to company {1}, not the carton's company {2}").format(
			name, order.company, company
		)
	if cint(order.track_semi_finished_goods):
		return _("Work Order {0} tracks semi-finished goods through its Job Cards").format(name)
	if order.status not in OPEN_WORK_ORDER or flt(order.qty) <= flt(order.produced_qty):
		return _("Work Order {0} is not open: it is {1} with {2} of {3} made").format(
			name, order.status, flt(order.produced_qty), flt(order.qty)
		)
	return None


def make_manufacture(posting, work_order: str) -> dict:
	"""Complete part of the Work Order with ERPNext's own builder: raw materials follow the Work
	Order (backflush from the source or WIP warehouse, or what was transferred), the finished good
	goes to its FG warehouse, and ERPNext's own checks (stock, over-production allowance, job
	cards) decide. The quantity is the carton's worth in stock UOM."""
	from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

	carton = posting.carton
	# Cartons of one Work Order post one at a time, so each sees what the last one produced.
	frappe.db.get_value("Work Order", work_order, "name", for_update=True)
	qty = flt(stock_quantity(carton, posting.basis) * posting.factor)
	entry = frappe.get_doc(make_stock_entry(work_order, "Manufacture", qty))
	entry.remarks = remarks(carton, posting.station)
	finished = finished_row(entry, carton.item)
	if posting.serial:
		# The carton code becomes the Serial No, as in Mode B: ERPNext makes the bundle on submit.
		finished.serial_no = posting.serial
		finished.use_serial_batch_fields = 1
	finished.allow_zero_valuation_rate = 0
	entry.insert()
	finished = finished_row(entry, carton.item)
	finish_entry(entry, finished, posting)
	values = posted_values(entry, COMPLETE)
	values.update(work_order=work_order, warehouse=finished.t_warehouse, company=entry.company)
	return values


def finished_row(entry, item_code):
	rows = [row for row in entry.items if row.is_finished_item and row.item_code == item_code]
	if len(rows) != 1:
		frappe.throw(
			_("Work Order {0} gives {1} finished good rows for {2}; expected one").format(
				entry.work_order, len(rows), item_code
			)
		)
	return rows[0]


def finish_entry(entry, row, posting):
	"""Refuse a made-up cost, then submit (auto_submit). ERPNext resolved the rate on insert; the
	row is ticked only when that rate is zero and the item may post at zero, so a rated item never
	posts at zero (ticked, ERPNext would skip the rate lookup)."""
	if not flt(row.basic_rate):
		if not posting.allow_zero:
			frappe.throw(_("Item has no valuation rate: {0}").format(posting.carton.item))
		row.allow_zero_valuation_rate = 1
		entry.save()
	if cint(posting.settings.auto_submit):
		entry.submit()


def posted_values(entry, mode) -> dict:
	posted = entry.docstatus == 1
	return {
		"stock_status": POSTED if posted else DRAFT,
		"stock_entry": entry.name,
		"stock_mode_used": mode,
		"stock_error": None,
		"stock_posted_at": now_datetime() if posted else None,
	}


# -- Mode B: one Material Receipt per carton -----------------------------------------------------


def make_receipt(posting) -> dict:
	"""Receive the carton into the station's (or the site's) target warehouse."""
	carton, settings, station, item = posting.carton, posting.settings, posting.station, posting.item
	warehouse = receipt_warehouse(station, settings)
	if not warehouse:
		frappe.throw(
			_("No target warehouse: set one on Pack Station {0} or in Pack Station Settings").format(
				station.name if station else carton.station
			)
		)
	company = frappe.db.get_value("Warehouse", warehouse, "company")
	basis, factor, serial = posting.basis, posting.factor, posting.serial
	uom = item.stock_uom if basis == CARTON else basis
	qty = stock_quantity(carton, basis)
	entry = frappe.new_doc("Stock Entry")
	entry.purpose = "Material Receipt"
	entry.company = company
	entry.remarks = remarks(carton, station)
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
			# Ticked by finish_entry only when the item really has no rate.
			"allow_zero_valuation_rate": 0,
			# The carton code becomes the Serial No: ERPNext makes the Serial and Batch Bundle,
			# and the Serial No itself, from these fields when the entry is submitted.
			"serial_no": serial,
			"use_serial_batch_fields": 1 if serial else 0,
		},
	)
	entry.set_stock_entry_type()
	entry.insert()
	finish_entry(entry, entry.items[0], posting)
	values = posted_values(entry, RECEIVE)
	values.update(warehouse=warehouse, company=company)
	return values


def station_row(carton, station):
	"""The overrides the carton was packed under: the station's own for its default item, else the
	Pack Station Item row (None for an item the station does not list: site defaults)."""
	if not station:
		return None
	if carton.item == station.item:
		return default_item_row(station)
	rows = frappe.get_all(
		"Pack Station Item",
		filters={"parent": station.name, "parenttype": "Pack Station", "item": carton.item},
		fields=["item", "production_mode", "stock_basis", "allow_zero_valuation_rate", "enabled"],
		order_by="enabled desc, idx asc",
		limit=1,
	)
	return rows[0] if rows else None


def default_item_row(station):
	"""The station's default-item overrides, shaped like a Pack Station Item row."""
	return frappe._dict(
		{"item": station.item, **{field: station.get(field) for field in DEFAULT_ITEM_OVERRIDES}}
	)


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


@frappe.whitelist(methods=["POST"])
def pin_work_order(carton: str, work_order: str) -> str:
	"""Pin the Work Order a carton completes (Pack Station Manager); the carton's stock status.

	Only before the carton has a Stock Entry (Pending, Held, Failed or Cancelled), and only an
	open submitted Work Order for the carton's item and company. A Held carton goes back to
	Pending and is queued; a Failed or Cancelled one uses the pin on its next retry or Repost."""
	frappe.only_for("Pack Station Manager")
	code = carton
	state = frappe.db.get_value(
		"Carton",
		code,
		["name", "status", "station", "item", "company", "stock_status", "stock_entry"],
		as_dict=True,
		for_update=True,
	)
	if not state:
		raise frappe.DoesNotExistError(_("Carton {0} not found").format(code))
	if state.stock_status not in PINNABLE or state.stock_entry:
		frappe.throw(
			_(
				"A Work Order can be pinned only on a Pending, Held, Failed or Cancelled carton; carton {0} is {1}"
			).format(code, state.stock_status)
		)
	if state.status != "Closed":
		frappe.throw(_("Carton {0} is {1}: it will not be posted").format(code, state.status))
	problem = work_order_problem(work_order, state.item, carton_company(state))
	if problem:
		frappe.throw(problem)
	values = {"work_order": work_order}
	requeue = state.stock_status == HELD and posting_enabled()
	if requeue:
		values.update(stock_status=PENDING, stock_attempts=0, stock_error=None)
	doc = frappe.get_doc("Carton", code)
	save_carton(doc, values)
	doc.add_comment(
		"Info",
		_("Work Order {0} pinned by {1} (carton was {2})").format(
			work_order, frappe.session.user, state.stock_status
		),
	)
	if requeue:
		after_commit(partial(start_job, code))
	return doc.stock_status


# -- Stock Entry events (hooks.doc_events) ---------------------------------------------------


def linked_carton(entry: str) -> str | None:
	return frappe.db.get_value("Carton", {"stock_entry": entry}, "name")


def on_stock_entry_validate(doc, method=None):
	"""Refuse an amendment of a carton's cancelled entry once the carton has another entry: it
	would receive the carton twice (serial or not)."""
	carton = amended_carton(doc)
	if carton and carton.stock_entry and carton.stock_entry != doc.name:
		frappe.throw(
			_(
				"Stock Entry {0} was the cancelled receipt of carton {1}, which now has Stock Entry {2}: "
				"amending it would receive the carton twice"
			).format(doc.amended_from, carton.name, carton.stock_entry)
		)


def on_stock_entry_after_insert(doc, method=None):
	"""An amendment of a carton's cancelled entry becomes the carton's entry (Draft until submitted)."""
	carton = amended_carton(doc, for_update=True)
	if carton and not carton.stock_entry:
		link_amendment(carton.name, doc)


def on_stock_entry_submit(doc, method=None):
	"""A carton's draft entry (or an amendment of its cancelled one) was submitted: Posted."""
	code = linked_carton(doc.name)
	if not code:
		carton = amended_carton(doc, for_update=True)
		code = carton.name if carton and not carton.stock_entry else None
	if code:
		link_amendment(code, doc, posted=True)


def amended_carton(doc, for_update=False):
	if not doc.get("amended_from"):
		return None
	return frappe.db.get_value(
		"Carton",
		{"cancelled_stock_entry": doc.amended_from},
		["name", "stock_entry", "stock_status"],
		as_dict=True,
		for_update=for_update,
	)


def link_amendment(code: str, doc, posted: bool = False):
	posted = posted or doc.docstatus == 1
	record(
		code,
		{
			"stock_status": POSTED if posted else DRAFT,
			"stock_entry": doc.name,
			"stock_posted_at": now_datetime() if posted else None,
			"stock_error": None,
		},
	)


def on_stock_entry_cancel(doc, method=None):
	"""Cancelling a carton's entry makes the carton Cancelled and unlinks it, so it can be reposted.

	The entry is kept as cancelled_stock_entry, so an amendment of it is linked or refused."""
	code = linked_carton(doc.name)
	if code:
		record(
			code,
			{
				"stock_status": CANCELLED,
				"stock_entry": None,
				"cancelled_stock_entry": doc.name,
				"stock_posted_at": None,
				"stock_error": f"Stock Entry {doc.name} was cancelled by {frappe.session.user} on {now_datetime()}",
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
