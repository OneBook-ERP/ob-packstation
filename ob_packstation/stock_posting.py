"""Stock posting for received cartons: settings, effective mode and basis, and the checks they need."""

from contextlib import contextmanager
from functools import partial

import frappe
from frappe import _, _lt
from frappe.query_builder.functions import Sum
from frappe.utils import add_to_date, cint, cstr, flt, get_datetime, now_datetime, strip_html_tags

RECEIVE = "Receive Finished Goods"
COMPLETE = "Complete Work Order"
SHIFT_CLOSE = "Shift Close"
SITE_DEFAULT = "Use Site Default"
CARTON = "Carton"


def get_settings():
	"""The site's Pack Station Settings (defaults apply until a manager saves them).

	Read from the database, not the shared document cache: one small Singles query, and the posting
	job and the desk banner can never act on a copy that another process (or a test transaction
	that was later rolled back) left in the cache."""
	return frappe.get_doc("Pack Station Settings")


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
		rows = [rows[0]] + [
			frappe._dict(item=entry.item, row=inherit_shift_close(station, entry.row, entry.item))
			for entry in rows[1:]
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
	if mode == SHIFT_CLOSE and basis == CARTON and not cint(item.has_serial_no):
		return _(
			"Item {0} has no serial numbers: Shift Close with the Carton basis makes each carton code "
			"its Serial No; enable stock tracking with serial numbers for it, or post it by Pack or Piece"
		).format(item_code)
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
# Who may repost, cancel a posting or post existing cartons.
MANAGER_ROLES = ("Pack Station Manager", "System Manager")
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
	state, carton = lock_carton(code)
	if not state:
		return None
	if not posting_enabled(settings) or state.stock_entry or state.stock_status not in (PENDING, FAILED):
		return state.stock_status
	if state.stock_status == FAILED and cint(state.stock_attempts) >= max_attempts(settings):
		return FAILED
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
		if is_retryable(error):
			# Not the carton's fault: the whole transaction must run again, so nothing is recorded.
			raise retry_error(error) from error
		frappe.db.rollback(save_point=SAVEPOINT)
		frappe.local.message_log = []
		status = HELD if isinstance(error, HoldCarton) else FAILED
		return record(
			code, {"stock_status": status, "stock_error": error_text(error), "stock_attempts": attempts}
		)


# The Carton values a posting (or a pin) depends on; see lock_carton.
CARTON_STATE = ("modified", "status", "stock_status", "stock_entry", "stock_attempts", "work_order")


class StaleCarton(frappe.RetryBackgroundJobError):
	"""This transaction's snapshot of a Carton is older than the row: run again from scratch.

	As StaleWorkOrder: args[0] is 1020, so frappe.db.is_deadlocked recognises it, and the job runner
	rolls back and re-runs the job in a new transaction."""

	def __init__(self, code: str):
		super().__init__(1020, _("Carton {0} changed while it was being posted; post it again").format(code))

	def __str__(self):
		return str(self.args[1])


def carton_snapshot(code: str):
	"""The Carton as this transaction's snapshot shows it (a plain, consistent read)."""
	return frappe.get_doc("Carton", code)


def lock_carton(code: str):
	"""Lock the Carton row; (the locked state, the Carton document), or (None, None) when missing.

	As with lock_work_order, the lock alone is not enough at REPEATABLE READ: a plain read before it
	(the settings, a web request's own reads) fixes the snapshot, and the document then comes from
	that snapshot. A void, a pin or a recorded failure committed in between would be lost (a voided
	carton posted and saved back as Closed). So the locked row is compared with the document, and
	a difference raises StaleCarton: the job runs again in a fresh transaction."""
	state = frappe.db.get_value("Carton", code, CARTON_STATE, as_dict=True, for_update=True)
	if not state:
		return None, None
	carton = carton_snapshot(code)
	if any(cstr(state.get(field)) != cstr(carton.get(field)) for field in CARTON_STATE):
		raise StaleCarton(code)
	return state, carton


def is_retryable(error) -> bool:
	"""A deadlock, a lock wait timeout or a stale Work Order: run the whole transaction again.

	Frappe raises QueryDeadlockError / QueryTimeoutError for these (wrapping the driver error, so
	frappe.db.is_deadlocked does not recognise them)."""
	return (
		isinstance(
			error, (frappe.RetryBackgroundJobError, frappe.QueryDeadlockError, frappe.QueryTimeoutError)
		)
		or frappe.db.is_deadlocked(error)
		or frappe.db.is_timedout(error)
	)


def retry_error(error):
	"""The error to raise for a retryable one. Frappe's job runner (execute_job) rolls back and
	re-runs the job only for RetryBackgroundJobError (or a raw driver InternalError), not for
	QueryDeadlockError or QueryTimeoutError: wrap those. Past its retries, the carton is still
	Pending or Failed as before, so the sweeper picks it up."""
	if isinstance(error, frappe.RetryBackgroundJobError):
		return error
	return frappe.RetryBackgroundJobError(error_text(error))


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

	Complete Work Order makes a Manufacture entry against the pinned Work Order, or the oldest open
	one with room for the carton (see pick_work_order). With no open Work Order at all the carton
	is Held ("No Work Order") or, by if_no_work_order, received as Mode B. With open Work Orders
	but none with room it is Failed, never received: a Work Order is planned, and the sweeper's
	retries find a raised or new one. A Held carton stays Held until a manager reposts it or pins a
	Work Order: the sweeper only retries Pending and Failed cartons.

	The oldest Work Order with room is picked even when ERPNext then refuses it, for example
	because its Job Cards have not reported the quantity yet: such a Work Order holds up the item's
	cartons (Failed with ERPNext's message) until its Job Cards are completed or a manager pins
	another Work Order on the cartons."""
	station = get_station(carton.station)
	row = station_row(carton, station)
	# A carton made from a roll is posted at once, whatever the station's mode.
	mode = RECEIVE if carton.get("roll_run") else effective_mode(row, settings)
	if mode == SHIFT_CLOSE:
		# Never posted one by one: the carton waits in its Shift Run, which posts at close.
		from ob_packstation.shift_run import shift_close_values

		return shift_close_values(carton)
	basis = effective_basis(row, settings)
	validate_item_posting(carton.item, mode, basis)
	item = frappe.db.get_value(
		"Item", carton.item, ["stock_uom", "variant_of", "has_serial_no", "is_stock_item"], as_dict=True
	)
	if not cint(item.is_stock_item):
		frappe.throw(_("Item {0} is not a stock item").format(carton.item))
	factor = 1.0 if basis == CARTON else posting_conversion(carton.item, item, basis)
	posting = frappe._dict(
		carton=carton,
		settings=settings,
		station=station,
		basis=basis,
		item=item,
		allow_zero=cint(row.allow_zero_valuation_rate) if row else 0,
		factor=factor,
		need=flt(stock_quantity(carton, basis) * factor),
		serial=carton.name if basis == CARTON and cint(item.has_serial_no) else None,
	)
	if mode == COMPLETE:
		company = carton_company(carton, station, settings)
		work_order = pick_work_order(carton, need=posting.need, company=company)
		if work_order:
			return make_manufacture(posting, work_order)
		if settings.get("if_no_work_order") != RECEIVE_IF_NO_WORK_ORDER:
			raise HoldCarton(
				_("No Work Order: no open Work Order for item {0}{1}").format(
					carton.item, _(" in company {0}").format(company) if company else ""
				)
			)
	if carton.get("roll_run"):
		from ob_packstation.roll_run import make_repack

		return make_repack(posting)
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


def carton_need(carton, settings=None) -> float | None:
	"""What the carton is worth in stock UOM under its station's basis; None when it cannot
	convert (the posting refuses that itself)."""
	settings = settings or get_settings()
	station = get_station(carton.station)
	basis = effective_basis(station_row(carton, station), settings)
	if basis == CARTON:
		return 1.0
	item = frappe.db.get_value("Item", carton.item, ["stock_uom", "variant_of"], as_dict=True)
	factor = posting_conversion(carton.item, item, basis) if item else None
	return flt(stock_quantity(carton, basis) * factor) if factor else None


def remarks(carton, station) -> str:
	return _("Pack Station carton {0} from station {1}").format(
		carton.name, station.station_code if station else carton.station
	)


def fmt(value) -> str:
	return f"{flt(value):g}"


# -- Mode A: one Manufacture entry per carton against a Work Order ---------------------------

# The Work Order values a carton's posting depends on; see lock_work_order.
WORK_ORDER_STATE = ("docstatus", "status", "qty", "produced_qty", "process_loss_qty", "modified")


class StaleWorkOrder(frappe.RetryBackgroundJobError):
	"""This transaction's snapshot of a Work Order is older than the row: post again from scratch.

	args[0] is 1020 (ER_CHECKREAD, what MariaDB raises itself for this with snapshot isolation),
	so frappe.db.is_deadlocked also recognises it; as a RetryBackgroundJobError the job runner
	rolls back and re-runs the job in a new transaction."""

	def __init__(self, work_order: str):
		super().__init__(
			1020,
			_("Work Order {0} changed while this carton was being posted; post it again").format(work_order),
		)

	def __str__(self):
		return str(self.args[1])


def pick_work_order(carton, need=None, company=None) -> str | None:
	"""The Work Order a carton completes; None when no Work Order is open at all.

	Its pinned Work Order while that has room for the carton, else the oldest (by creation)
	submitted Work Order for the item in the carton's company, Not Started or In Process and not
	tracking semi-finished goods, that has room for `need` (the carton in stock UOM).
	Room, in stock UOM, with p the Manufacturing Settings over-production allowance and draft(W) the
	finished quantity of W's draft Manufacture entries, follows ERPNext's two checks:
	produced + draft(W) < qty (check_duplicate_entry_for_work_order) and
	qty * (1 + p/100) - produced - process loss - draft(W) >= need (update_work_order_qty).
	When open Work Orders exist but none has room, this throws, naming the shortfall."""
	if need is None:
		need = carton_need(carton) or 0
	if company is None:
		company = carton_company(carton)
	if carton.get("work_order") and not work_order_problem(carton.work_order, carton.item, company, need):
		return carton.work_order
	order = frappe.qb.DocType("Work Order")
	query = (
		frappe.qb.from_(order)
		.select(order.name, order.qty, order.produced_qty, order.process_loss_qty)
		.where(
			(order.docstatus == 1)
			& (order.production_item == carton.item)
			& (order.status.isin(OPEN_WORK_ORDER))
			& (order.track_semi_finished_goods == 0)
		)
		.orderby(order.creation)
		.orderby(order.name)
	)
	if company:
		query = query.where(order.company == company)
	candidates = query.run(as_dict=True)
	if not candidates:
		return None
	drafts = draft_quantities([row.name for row in candidates])
	for row in candidates:
		if work_order_room(row, drafts.get(row.name, 0), need) is not None:
			return row.name
	oldest = candidates[0]
	frappe.throw(
		_(
			"No open Work Order for item {0} has room for {1} (oldest {2} has {3} left): "
			"raise it, create a new one or pin one"
		).format(carton.item, fmt(need), oldest.name, fmt(room_left(oldest, drafts.get(oldest.name, 0))))
	)


def over_production_allowance() -> float:
	return flt(
		frappe.db.get_single_value(
			"Manufacturing Settings", "overproduction_percentage_for_work_order", cache=False
		)
	)


def room_left(order, draft) -> float:
	"""How much more a Work Order can take, in stock UOM (never below zero)."""
	precision = frappe.get_precision("Work Order", "qty")
	if flt(flt(order.produced_qty) + flt(draft), precision) >= flt(order.qty, precision):
		return 0.0
	allowed = flt(order.qty) * (1 + over_production_allowance() / 100)
	left = allowed - flt(order.produced_qty) - flt(order.process_loss_qty) - flt(draft)
	return max(0.0, flt(left, precision))


def work_order_room(order, draft, need):
	"""The room left when it covers `need`, else None."""
	left = room_left(order, draft)
	precision = frappe.get_precision("Work Order", "qty")
	return left if left > 0 and left >= flt(need, precision) else None


def draft_quantities(work_orders) -> dict:
	"""Finished quantity (stock UOM) of the draft Manufacture entries of each Work Order."""
	if not work_orders:
		return {}
	entry = frappe.qb.DocType("Stock Entry")
	detail = frappe.qb.DocType("Stock Entry Detail")
	rows = (
		frappe.qb.from_(detail)
		.join(entry)
		.on(entry.name == detail.parent)
		.select(entry.work_order, Sum(detail.transfer_qty).as_("qty"))
		.where(
			(entry.work_order.isin(work_orders))
			& (entry.purpose == "Manufacture")
			& (entry.docstatus == 0)
			& (detail.is_finished_item == 1)
		)
		.groupby(entry.work_order)
	).run(as_dict=True)
	return {row.work_order: flt(row.qty) for row in rows}


def work_order_problem(name: str, item_code: str, company: str | None, need=None) -> str | None:
	"""Why a carton of this item and company (worth `need` in stock UOM) cannot complete this
	Work Order, or None."""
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
			"process_loss_qty",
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
	if order.status not in OPEN_WORK_ORDER:
		return _("Work Order {0} is not open: it is {1} with {2} of {3} made").format(
			name, order.status, fmt(order.produced_qty), fmt(order.qty)
		)
	draft = draft_quantities([name]).get(name, 0)
	if need is not None and work_order_room(order, draft, need) is None:
		return _("Work Order {0} has {1} left; the carton needs {2}").format(
			name, fmt(room_left(order, draft)), fmt(need)
		)
	return None


def work_order_snapshot(name):
	"""The Work Order as this transaction's snapshot shows it (a plain, consistent read)."""
	return frappe.db.get_value("Work Order", name, WORK_ORDER_STATE, as_dict=True)


def lock_work_order(name: str):
	"""Lock the Work Order row, and refuse to go on if this transaction's snapshot is older.

	MariaDB runs at REPEATABLE READ: a transaction's plain reads all come from the snapshot taken at
	its first plain read. The posting job reads plenty before it gets here (the carton, the station,
	the picker's query), so if another carton of this Work Order committed meanwhile, the lock
	alone would not help: SELECT ... FOR UPDATE returns the current row, but every plain read after
	it, ERPNext's included (the sum of submitted Manufacture entries behind produced_qty and its
	over-production check), would still see the snapshot without that carton, so this carton could
	post past the allowance and overwrite produced_qty with a stale sum.

	So after taking the lock, compare the locked (current) row with the snapshot's copy. Every
	Manufacture submit or cancel rewrites the Work Order's produced_qty and modified, so equal rows
	mean the snapshot already holds every committed Manufacture entry of this Work Order (a
	transaction commits as a whole), and the lock keeps the next one out until we commit. Different
	rows raise StaleWorkOrder: the job runner rolls back and posts again in a fresh transaction,
	which re-picks with current numbers. The lock order stays Carton, Work Order, then ERPNext's
	Bin and ledger rows."""
	current = frappe.db.get_value("Work Order", name, WORK_ORDER_STATE, as_dict=True, for_update=True)
	if current != work_order_snapshot(name):
		raise StaleWorkOrder(name)


def make_manufacture(posting, work_order: str) -> dict:
	"""Complete part of the Work Order with ERPNext's own builder: raw materials follow the Work
	Order (backflush from the source or WIP warehouse, or what was transferred), the finished good
	goes to its FG warehouse, and ERPNext's own checks (stock, transfers, job cards) decide. The
	quantity is the carton's worth in stock UOM."""
	from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

	carton = posting.carton
	lock_work_order(work_order)
	entry = frappe.get_doc(make_stock_entry(work_order, "Manufacture", posting.need))
	entry.remarks = remarks(carton, posting.station)
	finished = finished_row(entry, carton.item)
	if posting.serial:
		# The carton code becomes the Serial No, as in Mode B: ERPNext makes the bundle on submit.
		finished.serial_no = posting.serial
		finished.use_serial_batch_fields = 1
	finished.allow_zero_valuation_rate = 0
	entry.insert()
	finished = finished_row(entry, carton.item)
	finish_entry(
		entry,
		finished,
		posting,
		_("Finished good {0} would be valued at zero: its raw materials have no valuation rate").format(
			carton.item
		),
	)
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


def finish_entry(entry, row, posting, zero_message=None):
	"""Refuse a made-up cost, then submit (auto_submit). ERPNext resolved the rate on insert; the
	row is ticked only when that rate is zero and the item may post at zero, so a rated item never
	posts at zero (ticked, ERPNext would skip the rate lookup)."""
	if not flt(row.basic_rate):
		if not posting.allow_zero:
			frappe.throw(zero_message or _("Item has no valuation rate: {0}").format(posting.carton.item))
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
	# A Work Order left on the carton (a pin, or an earlier Mode A posting) was not completed.
	values.update(warehouse=warehouse, company=company, work_order=None)
	return values


def station_row(carton, station):
	"""The overrides the carton was packed under: the station's own for its default item, else the
	Pack Station Item row (None for an item the station does not list: site defaults). On a Shift
	Close station a row left on Use Site Default, or an unlisted item, is Shift Close (see
	inherit_shift_close)."""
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
	return inherit_shift_close(station, rows[0] if rows else None, carton.item)


def inherit_shift_close(station, row, item):
	"""Shift Close is the station's (its line's) mode: a listed item left on Use Site Default, or an
	item the station does not list, follows it. An explicit row mode still wins. Other station modes
	stay default-item only, so Receive and Complete Work Order resolve as they always did. Only the
	mode is inherited, never the basis."""
	if not station or station.get("production_mode") != SHIFT_CLOSE:
		return row
	if row and row.get("production_mode") not in (None, "", SITE_DEFAULT):
		return row
	base = (row if isinstance(row, dict) else row.as_dict()) if row else {"item": item}
	return frappe._dict({**base, "production_mode": SHIFT_CLOSE})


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
		if is_retryable(error):
			raise retry_error(error) from error
		frappe.db.rollback(save_point=f"{SAVEPOINT}_record")
		frappe.db.set_value("Carton", code, values)
	return values.get("stock_status") or frappe.db.get_value("Carton", code, "stock_status")


def error_text(error) -> str:
	text = " ".join(strip_html_tags(str(error) or type(error).__name__).split())
	return text if len(text) <= ERROR_LENGTH else text[: ERROR_LENGTH - 3] + "..."


@frappe.whitelist(methods=["POST"])
def repost_carton(code: str) -> str:
	"""Post a Failed, Held or Cancelled carton again now (Pack Station Manager)."""
	frappe.only_for(MANAGER_ROLES)
	if not posting_enabled():
		frappe.throw(_("Stock posting is turned off in Pack Station Settings"))
	with explain_retry(RETRY_MESSAGES["post"]):
		return repost(code)


def repost(code: str) -> str:
	state, carton = lock_carton(code)
	if not state:
		raise frappe.DoesNotExistError(_("Carton {0} not found").format(code))
	if state.stock_status not in REPOSTABLE or state.stock_entry:
		frappe.throw(
			_("Only a Failed, Held or Cancelled carton can be reposted; carton {0} is {1}").format(
				code, state.stock_status
			)
		)
	record(code, {"stock_status": PENDING, "stock_attempts": 0})
	carton.add_comment("Info", _("Reposted by {0} (was {1})").format(frappe.session.user, state.stock_status))
	return post_carton(code)


CANCELLABLE = (FAILED, HELD, PENDING)


@frappe.whitelist(methods=["POST"])
def cancel_posting(carton: str, reason: str | None = None) -> str:
	"""Give up posting a Failed, Held or Pending carton (Pack Station Manager); it becomes Cancelled.

	Never touches a Stock Entry: a carton with one is refused (cancel the entry in ERPNext instead).
	Repost can bring the carton back later."""
	frappe.only_for(MANAGER_ROLES)
	reason = " ".join((reason or "").split())
	if not reason:
		frappe.throw(_("Give a reason for cancelling the posting"))
	with explain_retry(RETRY_MESSAGES["cancel"]):
		return cancel(carton, reason)


def cancel(code: str, reason: str) -> str:
	state, carton = lock_carton(code)
	if not state:
		raise frappe.DoesNotExistError(_("Carton {0} not found").format(code))
	if state.stock_entry:
		frappe.throw(
			_("Carton {0} has Stock Entry {1}; cancel that entry in ERPNext instead").format(
				code, state.stock_entry
			)
		)
	if state.stock_status not in CANCELLABLE:
		frappe.throw(
			_("Only a Failed, Held or Pending carton's posting can be cancelled; carton {0} is {1}").format(
				code, state.stock_status
			)
		)
	note = _("Posting cancelled by {0} (was {1}): {2}").format(
		frappe.session.user, state.stock_status, reason
	)
	stored = record(code, {"stock_status": CANCELLED, "stock_error": note[:ERROR_LENGTH]})
	carton.add_comment("Info", frappe.utils.escape_html(note))
	return stored


# What a web action says when it meets a retryable error: the changed row, else a lock conflict.
RETRY_MESSAGES = {
	"post": {
		StaleWorkOrder: _lt("The Work Order changed while posting - post it again"),
		StaleCarton: _lt("The carton changed while posting - post it again"),
		None: _lt("Another posting was busy with this carton or its Work Order - post it again"),
	},
	"cancel": {
		StaleWorkOrder: _lt("The Work Order changed - cancel the posting again"),
		StaleCarton: _lt("The carton changed while cancelling - cancel it again"),
		None: _lt("Another posting was busy with this carton - cancel it again"),
	},
	"pin": {
		StaleWorkOrder: _lt("The Work Order changed while pinning - pin it again"),
		StaleCarton: _lt("The carton changed while pinning - pin it again"),
		None: _lt("Another posting was busy with this carton or its Work Order - pin it again"),
	},
}


@contextmanager
def explain_retry(messages: dict):
	"""A web action (Repost, pin) that meets a retryable error says so plainly instead of failing
	with a server error. The request is rolled back as a whole, so doing it again is safe."""
	try:
		yield
	except Exception as error:
		if not is_retryable(error):
			raise
		for cause in (error, error.__cause__):
			for kind in (StaleWorkOrder, StaleCarton):
				if isinstance(cause, kind):
					frappe.throw(str(messages[kind]))
		frappe.throw(str(messages[None]))


@frappe.whitelist(methods=["POST"])
def pin_work_order(carton: str, work_order: str) -> str:
	"""Pin the Work Order a carton completes (Pack Station Manager); the carton's stock status.

	Only before the carton has a Stock Entry (Pending, Held, Failed or Cancelled), and only an
	open submitted Work Order for the carton's item and company with room for the carton (see
	pick_work_order; a pin that has lost its room by posting time falls back to the picker). A Held carton goes back to
	Pending and is queued; a Failed or Cancelled one uses the pin on its next retry or Repost."""
	frappe.only_for(MANAGER_ROLES)
	with explain_retry(RETRY_MESSAGES["pin"]):
		return pin(carton, work_order)


def pin(code: str, work_order: str) -> str:
	_locked, carton = lock_carton(code)
	if not carton:
		raise frappe.DoesNotExistError(_("Carton {0} not found").format(code))
	if carton.stock_status not in PINNABLE or carton.stock_entry:
		frappe.throw(
			_(
				"A Work Order can be pinned only on a Pending, Held, Failed or Cancelled carton; carton {0} is {1}"
			).format(code, carton.stock_status)
		)
	if carton.status != "Closed":
		frappe.throw(_("Carton {0} is {1}: it will not be posted").format(code, carton.status))
	problem = work_order_problem(work_order, carton.item, carton_company(carton), carton_need(carton))
	if problem:
		frappe.throw(problem)
	was = carton.stock_status
	values = {"work_order": work_order}
	requeue = was == HELD and posting_enabled()
	if requeue:
		values.update(stock_status=PENDING, stock_attempts=0, stock_error=None)
	save_carton(carton, values)
	carton.add_comment(
		"Info",
		_("Work Order {0} pinned by {1} (carton was {2})").format(work_order, frappe.session.user, was),
	)
	if requeue:
		after_commit(partial(start_job, code))
	return carton.stock_status


# -- Stock Entry events (hooks.doc_events) ---------------------------------------------------


def linked_carton(entry: str) -> str | None:
	return frappe.db.get_value("Carton", {"stock_entry": entry}, "name")


def on_stock_entry_validate(doc, method=None):
	"""Refuse an amendment of a carton's cancelled entry once the carton has another entry: it
	would receive the carton twice (serial or not)."""
	from ob_packstation.shift_close import refuse_amending_run_entry

	refuse_amending_run_entry(doc)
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

	The entry is kept as cancelled_stock_entry, so an amendment of it is linked or refused. A Shift
	Run's entry (many cartons) is handled by the run instead (shift_close.on_stock_entry_cancel)."""
	from ob_packstation import shift_close

	if shift_close.on_stock_entry_cancel(doc):
		return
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


# -- making items stock items (Pack Station Manager actions) ---------------------------------

SERIAL_SETTING = "enable_serial_and_batch_no_for_item"
SERIAL_SETTING_LABEL = "Activate Serial / Batch No for Item"
SERIAL_SETTING_ROLES = ("System Manager", "Stock Manager")


@frappe.whitelist(methods=["POST"])
def enable_stock_tracking(item: str) -> dict:
	"""Make an item a stock item, with serial numbers (the carton codes) when it posts by Carton.

	Only for an item a Pack Station packs (a station's default item or one of its Pack Station
	Item rows): the action saves the Item without the caller's Item permission, so it stays within
	the app's own items. Refused, naming the first blocking document, when ERPNext reports submitted
	documents or stock transactions that the change would contradict: such an item needs a new item
	code (or a clean-up in ERPNext first). Serial numbers are added only when every station packing
	the item posts it by Carton and Stock Settings has "Activate Serial / Batch No for Item" on;
	otherwise the item becomes a stock item only and the reply says why. Changes go through the
	Item document (ERPNext's own validation, version history); an item already tracked is left
	untouched."""
	frappe.only_for(MANAGER_ROLES)
	doc = frappe.get_doc("Item", item, for_update=True)
	bases = item_bases(doc.name, get_settings())
	if not bases:
		frappe.throw(
			_(
				"Item {0} is not packed on any Pack Station: add it to a station (as its item or in "
				"Other Items) first"
			).format(doc.name),
			title=_("Not a Pack Station item"),
		)
	no_serial = serial_blocker(bases)
	wanted = {"is_stock_item": 1} if no_serial else {"is_stock_item": 1, "has_serial_no": 1}
	changed = [field for field, value in wanted.items() if cint(doc.get(field)) != value]
	if changed:
		blocking = item_history(doc, changed)
		if blocking:
			frappe.throw(history_message(doc.name, blocking), title=_("Item has history"))
		doc.update(wanted)
		doc.flags.ignore_permissions = True
		doc.save()
		doc.add_comment(
			"Info",
			_("Pack Station stock tracking enabled by {0}: {1}").format(
				frappe.session.user, ", ".join(_(doc.meta.get_label(field)) for field in changed)
			),
		)
	if not changed and cint(doc.has_serial_no):
		message = _("Item {0} already tracks stock with serial numbers; nothing changed").format(doc.name)
	elif not changed:
		message = _("Item {0} already tracks stock; nothing changed").format(doc.name)
	elif cint(doc.has_serial_no):
		message = _(
			"Item {0} is now a stock item with serial numbers: each carton code becomes its Serial No"
		).format(doc.name)
	else:
		message = _("Item {0} is now a stock item").format(doc.name)
	if no_serial and not cint(doc.has_serial_no):
		message += ". " + no_serial
	return {
		"item": doc.name,
		"is_stock_item": cint(doc.is_stock_item),
		"has_serial_no": cint(doc.has_serial_no),
		"changed": changed,
		"message": message,
	}


def history_message(item_code: str, blocking) -> str:
	if blocking.doctype == "Product Bundle":
		# Not a submitted document: the item is itself a bundle of other items.
		return _("Item {0} is a Product Bundle ({1}); use a new item code or clean up first").format(
			item_code, blocking.docname
		)
	return _("Item {0} has submitted {1} history; use a new item code or clean up first ({1} {2})").format(
		item_code, _(blocking.doctype), blocking.docname
	)


def serial_blocker(bases: list) -> str | None:
	"""Why an item listed with these (station, basis) pairs must not get serial numbers, or None."""
	if not serial_batch_active():
		return _(
			"No serial numbers: a System Manager or Stock Manager must first turn on '{0}' in Stock "
			"Settings (Pack Station Settings > Activate serial numbers); then enable stock tracking again"
		).format(SERIAL_SETTING_LABEL)
	for station, basis in bases:
		if basis != CARTON:
			return _(
				"No serial numbers: they need the Carton basis, and station {0} posts this item by {1}"
			).format(station, basis)
	return None


def item_bases(item_code: str, settings) -> list:
	"""(station, effective basis) for every station listing the item, enabled or not (a disabled
	row may be enabled again); empty when no station lists it."""
	bases = [
		(station.name, effective_basis(default_item_row(station), settings))
		for station in frappe.get_all(
			"Pack Station", filters={"item": item_code}, fields=["name", "item", *DEFAULT_ITEM_OVERRIDES]
		)
	]
	bases += [
		(row.parent, effective_basis(row, settings))
		for row in frappe.get_all(
			"Pack Station Item",
			filters={"item": item_code, "parenttype": "Pack Station"},
			fields=["parent", "stock_basis"],
		)
	]
	return bases


def item_history(doc, changed: list):
	"""The first submitted document or stock transaction that blocks changing these Item fields
	(frappe._dict(doctype, docname)), or None: ERPNext's own list (Item.cant_change), then any
	stock ledger entry."""
	report = getattr(doc, "_get_linked_submitted_documents", None)
	if not callable(report):
		# Fail closed: without ERPNext's own report the history cannot be checked as ERPNext does.
		frappe.throw(
			_(
				"This ERPNext version has no Item._get_linked_submitted_documents (ERPNext v16 has it), so "
				"Pack Station cannot check the item's history and changes nothing: update ob_packstation "
				"for this ERPNext version"
			),
			title=_("ERPNext version mismatch"),
		)
	linked = report(changed)
	if linked:
		return frappe._dict(linked)
	ledger = frappe.db.get_value(
		"Stock Ledger Entry",
		{"item_code": doc.name, "is_cancelled": 0},
		["voucher_type as doctype", "voucher_no as docname"],
		as_dict=True,
	)
	return ledger or None


@frappe.whitelist(methods=["POST"])
def activate_serial_batch_setting(confirm: int = 0) -> dict:
	"""Switch on Stock Settings "Activate Serial / Batch No for Item", which serial numbers need
	(System Manager or Stock Manager, the roles that may edit Stock Settings; with confirm=1). It is
	site-wide, and once items have serial numbers ERPNext does not let it be switched off again.
	Who switched it on, and when, is recorded on Pack Station Settings."""
	frappe.only_for(SERIAL_SETTING_ROLES)
	if not cint(confirm):
		frappe.throw(
			_(
				"Please confirm: switching on '{0}' in Stock Settings cannot be undone once items have serial numbers"
			).format(SERIAL_SETTING_LABEL)
		)
	stock = frappe.get_doc("Stock Settings", "Stock Settings", for_update=True)
	if cint(stock.get(SERIAL_SETTING)):
		return {"changed": False, "message": _("'{0}' is already on").format(SERIAL_SETTING_LABEL)}
	stock.set(SERIAL_SETTING, 1)
	stock.flags.ignore_permissions = True
	stock.save()
	frappe.get_doc("Pack Station Settings").add_comment(
		"Info",
		_("'{0}' switched on in Stock Settings by {1} on {2}").format(
			SERIAL_SETTING_LABEL, frappe.session.user, now_datetime()
		),
	)
	return {"changed": True, "message": _("'{0}' is now on").format(SERIAL_SETTING_LABEL)}


def serial_batch_active() -> int:
	return cint(frappe.db.get_single_value("Stock Settings", SERIAL_SETTING, cache=False))


# Cartons queued by one "Post existing cartons" call; the manager runs it again for the rest.
POST_EXISTING_LIMIT = 500


@frappe.whitelist(methods=["POST"])
def post_existing_cartons(from_date=None, to_date=None, station=None) -> dict:
	"""Queue the posting of Closed cartons that were received while posting was off (Not
	Applicable), oldest first, at most POST_EXISTING_LIMIT per call (Pack Station Manager).

	Optional whole-day range on closed_at (site timezone; From alone runs to today, To alone is
	that day; at most a year) and station. Uses the same path as a
	newly received carton (enqueue_posting): the carton turns Pending and its job starts after the
	request commits; the sweeper picks up any job that could not be queued.
	{"queued": n, "more": True when more cartons match}."""
	from ob_packstation.reports import day_range

	frappe.only_for(MANAGER_ROLES)
	if not posting_enabled():
		frappe.throw(_("Stock posting is turned off in Pack Station Settings"))
	filters = [
		["status", "=", "Closed"],
		["stock_status", "=", NOT_APPLICABLE],
		["stock_entry", "is", "not set"],
	]
	if station:
		if not frappe.db.exists("Pack Station", station):
			frappe.throw(
				_("Pack Station {0} not found").format(frappe.bold(frappe.utils.escape_html(station)))
			)
		filters.append(["station", "=", station])
	if from_date or to_date:
		start, end = day_range(frappe._dict(from_date=from_date, to_date=to_date), default_days=1)
		filters += [["closed_at", ">=", start], ["closed_at", "<", end]]
	codes = frappe.get_all(
		"Carton", filters=filters, pluck="name", order_by="closed_at asc", limit=POST_EXISTING_LIMIT + 1
	)
	queued = 0
	for code in codes[:POST_EXISTING_LIMIT]:
		enqueue_posting(code)
		queued += frappe.db.get_value("Carton", code, "stock_status") == PENDING
	return {"queued": queued, "more": len(codes) > POST_EXISTING_LIMIT}


# Cartons released by one "Repost all" call; the manager runs it again for the rest.
REPOST_ALL_LIMIT = 200
REPOST_ALL_STATUSES = (HELD, FAILED)


@frappe.whitelist(methods=["POST"])
def repost_all(stock_status=None, station=None, item=None, from_date=None, to_date=None) -> dict:
	"""Repost every Held (or every Failed) carton matching the Posting Exceptions filters, at most
	REPOST_ALL_LIMIT per call, oldest first (Pack Station Manager or System Manager).

	For the morning after: cartons Held overnight because a Work Order ran out are released in one
	action once the next Work Order is submitted (Held is never swept by itself). Each carton goes
	through the same lock as Repost and is set Pending with 0 attempts, then queued after commit
	(the job, or the sweeper if queueing fails, posts it). A carton with a Stock Entry is skipped,
	and a carton already Pending is not selected again, so nothing is queued twice.
	{"count": cartons requeued, "more": True when more cartons match}."""
	from ob_packstation.reports import day_range

	frappe.only_for(MANAGER_ROLES)
	if not posting_enabled():
		frappe.throw(_("Stock posting is turned off in Pack Station Settings"))
	if stock_status not in REPOST_ALL_STATUSES:
		frappe.throw(
			_("Repost all takes Held or Failed cartons, not {0}").format(
				frappe.bold(frappe.utils.escape_html(cstr(stock_status)) or _("(none)"))
			)
		)
	filters = [["stock_status", "=", stock_status], ["stock_entry", "is", "not set"]]
	if station:
		if not frappe.db.exists("Pack Station", station):
			frappe.throw(
				_("Pack Station {0} not found").format(frappe.bold(frappe.utils.escape_html(station)))
			)
		filters.append(["station", "=", station])
	if item:
		filters.append(["item", "=", item])
	if from_date or to_date:
		start, end = day_range(frappe._dict(from_date=from_date, to_date=to_date), default_days=30)
		filters += [["closed_at", ">=", start], ["closed_at", "<", end]]
	codes = frappe.get_all(
		"Carton", filters=filters, pluck="name", order_by="closed_at asc", limit=REPOST_ALL_LIMIT + 1
	)
	with explain_retry(RETRY_MESSAGES["post"]):
		count = sum(requeue(code) for code in codes[:REPOST_ALL_LIMIT])
	return {"count": count, "more": len(codes) > REPOST_ALL_LIMIT}


def requeue(code: str) -> bool:
	"""Set one Held or Failed carton without an entry Pending (attempts 0) and queue it after
	commit; False when it no longer qualifies."""
	state, carton = lock_carton(code)
	if not state or state.stock_status not in REPOST_ALL_STATUSES or state.stock_entry:
		return False
	record(code, {"stock_status": PENDING, "stock_attempts": 0})
	carton.add_comment(
		"Info", _("Reposted with Repost all by {0} (was {1})").format(frappe.session.user, state.stock_status)
	)
	after_commit(partial(start_job, code))
	return True


def posting_summary(carton=None) -> dict:
	"""What the desk shows about posting: on or off, and the mode and basis that apply (the site
	defaults, or a carton's station overrides for its item)."""
	settings = get_settings()
	row = None
	if carton and carton.station:
		station = get_station(carton.station)
		row = station_row(carton, station) if station else None
	return {
		"enabled": cint(settings.enable_stock_posting),
		"mode": effective_mode(row, settings),
		"basis": effective_basis(row, settings),
		"auto_submit": cint(settings.auto_submit),
	}
