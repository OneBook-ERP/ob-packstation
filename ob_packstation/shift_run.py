"""Shift Run: shift lookup and the input to output standard.

The shift list and the standards live in Pack Station Settings."""

from datetime import date, timedelta

import frappe
from frappe import _
from frappe.exceptions import DuplicateEntryError, UniqueValidationError
from frappe.utils import flt, get_datetime, get_time, getdate, now_datetime

from ob_packstation.item_standards import DEFAULT_BOX_HOLD_SECONDS, DEFAULT_PACK_HOLD_SECONDS
from ob_packstation.stock_posting import (
	HELD,
	MANAGER_ROLES,
	SHIFT_CLOSE,
	HoldCarton,
	default_item_row,
	effective_mode,
	error_text,
	get_settings,
	get_station,
	inherit_shift_close,
	is_retryable,
	lock_carton,
	posting_enabled,
	record,
	station_row,
)

DAY_SECONDS = 24 * 3600
DEFAULT_IO_RATIO = 1.15
DEFAULT_SCRAP_ITEM = "Aluminium Scrap"
DEFAULT_BREAK_GAP = 30
BREAK_GAP_RANGE = (5, 240)


def apply_defaults(settings):
	"""Give unset values their documented defaults: a Single saved before a field existed loads it as None."""
	if settings.get("default_io_ratio") in (None, ""):
		settings.default_io_ratio = DEFAULT_IO_RATIO
	if not settings.get("scrap_item"):
		settings.scrap_item = DEFAULT_SCRAP_ITEM
	if not settings.get("break_gap_minutes"):
		settings.break_gap_minutes = DEFAULT_BREAK_GAP
	if not settings.get("default_pack_hold_seconds"):
		settings.default_pack_hold_seconds = DEFAULT_PACK_HOLD_SECONDS
	if not settings.get("default_box_hold_seconds"):
		settings.default_box_hold_seconds = DEFAULT_BOX_HOLD_SECONDS
	return settings


def seconds_of(value) -> int:
	"""Seconds since midnight for a Time value (string, time or timedelta)."""
	if isinstance(value, timedelta):
		return int(value.total_seconds()) % DAY_SECONDS
	moment = get_time(value)
	return moment.hour * 3600 + moment.minute * 60 + moment.second


def shift_span(shift) -> tuple[int, int]:
	"""(start, length) in seconds; a shift that ends at or before its start ends the next day."""
	start, end = seconds_of(shift.from_time), seconds_of(shift.to_time)
	return start, (end - start) % DAY_SECONDS


def validate_shifts(settings):
	"""Names unique, no zero-length shift, no two shifts overlapping (midnight crossing included)."""
	names = set()
	spans = []
	for row in settings.get("shifts") or []:
		name = (row.shift_name or "").strip()
		if name.lower() in names:
			frappe.throw(_("Shift {0} is listed twice").format(name))
		names.add(name.lower())
		start, length = shift_span(row)
		if not length:
			frappe.throw(_("Shift {0} starts and ends at the same time").format(name))
		spans.append((name, start, length))
	for i, (name_a, start_a, length_a) in enumerate(spans):
		for name_b, start_b, length_b in spans[i + 1 :]:
			if (start_b - start_a) % DAY_SECONDS < length_a or (start_a - start_b) % DAY_SECONDS < length_b:
				frappe.throw(_("Shifts {0} and {1} overlap").format(name_a, name_b))


def validate_ratios(settings):
	apply_defaults(settings)
	if settings.default_io_ratio < 1:
		frappe.throw(_("Default Input to Output Ratio must be at least 1"))
	seen = set()
	for row in settings.get("item_standards") or []:
		if row.ratio and row.ratio < 1:
			frappe.throw(_("Ratio for {0} must be at least 1").format(row.item))
		if row.item in seen:
			frappe.throw(_("Item {0} has two standards").format(row.item))
		seen.add(row.item)


def get_shift_for(dt) -> tuple[str, date]:
	"""(shift name, shift date) for a moment. The boundary minute belongs to the shift that starts
	then; a shift that crosses midnight is dated the day it started."""
	moment = get_datetime(dt)
	shifts = get_settings().get("shifts") or []
	if not shifts:
		frappe.throw(_("No shift is set up: add the shifts in Pack Station Settings"))
	now = moment.hour * 3600 + moment.minute * 60 + moment.second
	for shift in shifts:
		start, length = shift_span(shift)
		offset = (now - start) % DAY_SECONDS
		if offset < length:
			started = moment.date() if now >= start else moment.date() - timedelta(days=1)
			return shift.shift_name, started
	frappe.throw(_("No shift covers {0}: check the shifts in Pack Station Settings").format(moment.time()))


def get_io_ratio(item: str) -> float:
	"""Standard kg in per kg out for an item: its override, else the default."""
	settings = apply_defaults(get_settings())
	for row in settings.get("item_standards") or []:
		if row.item == item and row.ratio:
			return float(row.ratio)
	return float(settings.default_io_ratio)


def get_break_gap() -> int:
	"""Minutes between two cartons above which the time is a break, not work (productivity reports)."""
	return int(apply_defaults(get_settings()).break_gap_minutes)


def validate_break_gap(settings):
	"""An unset gap is the default (a site with older stored settings); a set one is 5 to 240 minutes."""
	apply_defaults(settings)
	low, high = BREAK_GAP_RANGE
	if not low <= settings.break_gap_minutes <= high:
		frappe.throw(_("Break Gap must be between {0} and {1} minutes").format(low, high))


def get_scrap_item() -> str:
	return apply_defaults(get_settings()).scrap_item


# -- Shift Run: assignment of cartons and live totals ---------------------------------------------

RUN = "Shift Run"
OPEN = "Open"
AWAITING = "Awaiting Shift Close"
SAVEPOINT = "ob_packstation_shift_run"
KG_PRECISION = 3
RELEASE_LIMIT = 500


def run_key(line: str, shift: str, shift_date) -> str:
	"""The database keeps one run per key (a unique column): this is what makes concurrent
	assignments safe."""
	return f"{line}|{shift}|{getdate(shift_date)}"


def lookup_run(key: str):
	"""The run with this key as this transaction's snapshot shows it (a plain read, no lock): a
	locking read of a missing key takes a gap lock, and two first cartons of a shift would then
	deadlock on their inserts."""
	return frappe.db.get_value(RUN, {"run_key": key}, ["name", "status"], as_dict=True)


def find_run(key: str):
	"""The run with this key (name, status), read with a locking read.

	A plain read at REPEATABLE READ shows the transaction's own snapshot, which cannot contain a run
	another process committed after it started; a locking read sees the latest committed row (and
	waits for a run another transaction is still inserting). Only for a key known to exist."""
	return frappe.db.get_value(RUN, {"run_key": key}, ["name", "status"], as_dict=True, for_update=True)


def find_run_by_name(name: str):
	"""A run that is known to exist, read with a locking read (its current status)."""
	return frappe.db.get_value(RUN, name, ["name", "status"], as_dict=True, for_update=True)


def get_or_create_run(line: str, shift: str, shift_date):
	"""(name, status) of the run for this line, shift and date, creating it when none exists.

	The lookup takes no lock; a run it shows is then locked by name. When none is shown the run is
	inserted: if another process created it meanwhile (committed after our snapshot, or still
	uncommitted) the unique run key refuses the insert once that process commits, and the loser
	takes the run the winner created with a locking re-read. A deadlock or lock timeout is raised
	for the caller's retry."""
	key = run_key(line, shift, shift_date)
	row = lookup_run(key)
	if row:
		return find_run_by_name(row.name)
	frappe.db.savepoint(SAVEPOINT)
	try:
		document = frappe.get_doc(
			{"doctype": RUN, "line": line, "shift": shift, "shift_date": getdate(shift_date), "run_key": key}
		).insert(ignore_permissions=True)
	except (DuplicateEntryError, UniqueValidationError):
		frappe.db.rollback(save_point=SAVEPOINT)
		frappe.local.message_log = []
		row = find_run(key)
		if not row:
			raise
		return row
	return frappe._dict(name=document.name, status=document.status)


def line_of(carton) -> str:
	station = frappe.db.get_value(
		"Pack Station", carton.station, ["station_code", "workstation"], as_dict=True
	)
	line = station.workstation if station else None
	if not line:
		frappe.throw(
			_("Station {0} has no line: set its Workstation to use Shift Close").format(
				(station and station.get("station_code")) or carton.station
			)
		)
	return line


def open_run_for_late_carton(line: str):
	"""The line's run for the current shift when it is open (created when missing), else the line's
	newest open run; None when the line has no open run.

	Every candidate is re-read under a lock and its status checked there: a run the supervisor closed
	after this transaction's snapshot never takes a carton."""
	try:
		shift, shift_date = get_shift_for(now_datetime())
	except frappe.ValidationError:
		pass  # no shift covers now: the newest open run still takes the carton
	else:
		run = get_or_create_run(line, shift, shift_date)
		if run.status == OPEN:
			return run
	rows = frappe.db.sql(
		"""select name, status from `tabShift Run` where line = %s and status = %s
		order by shift_date desc, creation desc for update""",
		(line, OPEN),
		as_dict=True,
	)
	return rows[0] if rows else None


def shift_of(carton) -> tuple[str, date]:
	"""(shift name, shift date) of a carton: what its station counted it in, when that is a shift
	set up here, so a box packed before the station's shift close stays in it; else by the clock."""
	if carton.get("station_shift") and carton.get("station_shift_date"):
		for shift in get_settings().get("shifts") or []:
			if shift.shift_name.strip().lower() == carton.station_shift.strip().lower():
				return shift.shift_name, getdate(carton.station_shift_date)
	return get_shift_for(carton.closed_at)


def assign_to_shift_run(carton) -> str:
	"""Put a carton in the run of its line, shift and date; the run's name.

	The run is the one for the shift the carton was closed in. When that run is no longer open
	(the supervisor closed it) the carton is late: it goes to the line's current open run and is
	flagged late_for_shift; it is never lost and the closed run is left untouched. Raises a
	ValidationError when the station has no line, no shift covers the time, or the line has no open
	run to take a late carton."""
	line = line_of(carton)
	shift, shift_date = shift_of(carton)
	run = get_or_create_run(line, shift, shift_date)
	late = 0
	if run.status != OPEN:
		late = 1
		run = open_run_for_late_carton(line)
		if not run:
			frappe.throw(
				_("The {0} run of {1} for line {2} is closed and the line has no open run").format(
					shift, shift_date, line
				)
			)
	frappe.db.set_value(
		"Carton", carton.name, {"shift_run": run.name, "late_for_shift": late}, update_modified=False
	)
	carton.shift_run, carton.late_for_shift = run.name, late
	refresh_totals(run.name)
	return run.name


def balance(input_kg, kg_by_item: dict) -> dict:
	"""Output, scrap, ratio and variance for an input and the weighed kg of each item.

	Scrap is derived (input minus output); nothing is derived until an input is entered. The standard
	ratio is the item standards weighted by output kg; the variance is the input above (below) what
	the standard allows for the output, in kg and in percent of that allowance."""
	output = flt(sum(kg_by_item.values()), KG_PRECISION)
	standard = (
		sum(kg * get_io_ratio(item) for item, kg in kg_by_item.items()) / output
		if output
		else get_io_ratio(None)
	)
	values = {
		"output_kg": output,
		"standard_ratio": flt(standard, KG_PRECISION),
		"scrap_kg": 0,
		"io_ratio": 0,
		"variance_kg": 0,
		"variance_pct": 0,
	}
	input_kg = flt(input_kg)
	if input_kg > 0 and output > 0:
		allowed = output * standard
		values.update(
			scrap_kg=flt(input_kg - output, KG_PRECISION),
			io_ratio=flt(input_kg / output, KG_PRECISION),
			variance_kg=flt(input_kg - allowed, KG_PRECISION),
			variance_pct=flt((input_kg - allowed) / allowed * 100, 2),
		)
	return values


def apply_balance(run):
	"""Set the derived balance fields of a Shift Run document from its input kg and item rows."""
	kg_by_item = {}
	for row in run.get("items") or []:
		kg_by_item[row.item] = kg_by_item.get(row.item, 0) + flt(row.net_kg)
	run.update(balance(run.get("input_kg"), kg_by_item))


def carton_totals(run: str):
	"""Per item and per operator totals of the run's closed cartons: (items, operators).

	Locking reads, so cartons another process committed since this transaction began are counted
	(see find_run)."""
	items = frappe.db.sql(
		"""select item, count(*) as cartons, coalesce(sum(qty), 0) as pieces,
			coalesce(sum(total_weight_grams), 0) as grams
		from `tabCarton` where shift_run = %s and status = 'Closed'
		group by item order by item for update""",
		run,
		as_dict=True,
	)
	operators = frappe.db.sql(
		"""select operator, count(*) as cartons, coalesce(sum(qty), 0) as pieces,
			min(closed_at) as first_carton_at, max(closed_at) as last_carton_at
		from `tabCarton` where shift_run = %s and status = 'Closed' and operator is not null
		group by operator order by operator for update""",
		run,
		as_dict=True,
	)
	return items, operators


def refresh_totals(run: str):
	"""Recount the run from its cartons and store the totals, the item and operator rows and the
	balance. Locks the run first, so concurrent receipts are counted one after the other.

	Item rows keep what a close recorded on them (allocated input, Work Order, Job Card, Stock
	Entry); a row whose item has no carton any more is zeroed, not removed."""
	state = frappe.db.get_value(RUN, run, ["name", "input_kg"], as_dict=True, for_update=True)
	if not state:
		frappe.throw(_("Shift Run {0} not found").format(run))
	items, operators = carton_totals(run)
	rows = {
		row.item: row.name
		for row in frappe.db.sql(
			"select name, item from `tabShift Run Item` where parent = %s for update", run, as_dict=True
		)
	}
	for item in set(rows) - {row.item for row in items}:
		frappe.db.set_value(
			"Shift Run Item", rows[item], {"cartons": 0, "pieces": 0, "net_kg": 0}, update_modified=False
		)
	for row in items:
		values = {"cartons": row.cartons, "pieces": row.pieces, "net_kg": flt(row.grams / 1000, KG_PRECISION)}
		if row.item in rows:
			frappe.db.set_value("Shift Run Item", rows[row.item], values, update_modified=False)
		else:
			add_child_row(run, "items", "Shift Run Item", {"item": row.item, **values})
	frappe.db.delete("Shift Run Operator", {"parent": run})
	for row in operators:
		add_child_row(
			run,
			"operators",
			"Shift Run Operator",
			{
				"operator": row.operator,
				"employee": frappe.db.get_value("Pack Operator", row.operator, "employee"),
				"cartons": row.cartons,
				"pieces": row.pieces,
				"first_carton_at": row.first_carton_at,
				"last_carton_at": row.last_carton_at,
			},
		)
	kg_by_item = {row.item: flt(row.grams / 1000, KG_PRECISION) for row in items}
	values = {
		"cartons": sum(row.cartons for row in items),
		"pieces": sum(row.pieces for row in items),
		**balance(state.input_kg, kg_by_item),
	}
	frappe.db.set_value(RUN, run, values)


def add_child_row(run: str, fieldname: str, doctype: str, values: dict):
	"""Insert a child row directly: the run document itself is not loaded, so a stale copy of it
	(read before the lock) can never overwrite what another receipt stored."""
	idx = (
		(frappe.db.sql("select coalesce(max(idx), 0) from `tab%s` where parent = %%s" % doctype, run)[0][0])
		+ 1
	)
	frappe.get_doc(
		{
			"doctype": doctype,
			"parent": run,
			"parenttype": RUN,
			"parentfield": fieldname,
			"idx": idx,
			**values,
		}
	).db_insert()


def shift_close_values(carton) -> dict:
	"""Assign a carton of a Shift Close station and give the Carton values to store: Awaiting Shift
	Close with its run. A carton that cannot be assigned is Held (HoldCarton) with the reason."""
	try:
		run = assign_to_shift_run(carton)
	except frappe.ValidationError as error:
		raise HoldCarton(error_text(error)) from error
	return {
		"stock_status": AWAITING,
		"stock_error": None,
		"shift_run": run,
		"late_for_shift": carton.late_for_shift,
	}


def receive_into_run(code: str) -> bool:
	"""Called when a carton is received: a carton of a Shift Close station is assigned to its run
	(True), anything else is left to the posting engine (False).

	The carton is always kept: a carton that cannot be assigned is Held with the reason, never
	refused. Deadlocks and lock timeouts are re-raised so the station's post is run again whole."""
	settings = get_settings()
	carton = frappe.get_doc("Carton", code)
	if effective_mode(station_row(carton, get_station(carton.station)), settings) != SHIFT_CLOSE:
		return False
	frappe.db.savepoint(f"{SAVEPOINT}_receive")
	try:
		values = shift_close_values(carton)
	except Exception as error:
		if is_retryable(error):
			raise
		frappe.db.rollback(save_point=f"{SAVEPOINT}_receive")
		frappe.local.message_log = []
		values = {
			"stock_status": HELD,
			"stock_error": error_text(error),
			"shift_run": None,
			"late_for_shift": 0,
		}
	record(code, values)
	return True


@frappe.whitelist(methods=["POST"])
def release_shift_held_cartons(station: str | None = None) -> dict:
	"""Assign the Held cartons of Shift Close stations to their runs again (Pack Station Manager).

	A carton is Held when it could not be assigned (its station had no line, no shift covered its
	time). Once that is fixed this puts it in its run, whether or not stock posting is on. A carton
	whose station still has no line is skipped; one that is still refused stays Held with the reason."""
	frappe.only_for(MANAGER_ROLES)
	filters = {"stock_status": HELD, "stock_entry": ["is", "not set"], "status": "Closed"}
	if station:
		filters["station"] = station
	released, skipped, still_held = 0, 0, 0
	for code in frappe.get_all(
		"Carton", filters=filters, pluck="name", order_by="closed_at asc", limit=RELEASE_LIMIT
	):
		state, carton = lock_carton(code)
		if not state or state.stock_status != HELD or state.stock_entry:
			continue
		if effective_mode(station_row(carton, get_station(carton.station)), get_settings()) != SHIFT_CLOSE:
			continue
		if not frappe.db.get_value("Pack Station", carton.station, "workstation"):
			skipped += 1
			continue
		frappe.db.savepoint(f"{SAVEPOINT}_release")
		try:
			values = shift_close_values(carton)
		except Exception as error:
			if is_retryable(error):
				raise
			frappe.db.rollback(save_point=f"{SAVEPOINT}_release")
			frappe.local.message_log = []
			record(code, {"stock_status": HELD, "stock_error": error_text(error)})
			still_held += 1
			continue
		record(code, values)
		carton.add_comment(
			"Info", _("Assigned to shift run {0} by {1}").format(values["shift_run"], frappe.session.user)
		)
		released += 1
	return {"released": released, "skipped": skipped, "still_held": still_held}


# -- what the desk shows, decided here (the forms' JS only draws it) -----------------------------

STATUS_COLOURS = {"Open": "blue", "Closed": "orange", "Posting": "orange", "Posted": "green", "Failed": "red"}
REPOSTABLE = ("Failed", "Closed", "Posting")


def is_manager() -> bool:
	return bool(set(MANAGER_ROLES) & set(frappe.get_roles()))


def desk_state(run) -> dict:
	"""What the Shift Run form offers: its indicator, whether it can still be edited, and which
	buttons this user may press now (the server still checks again when they are pressed)."""
	status = run.get("status") or OPEN
	enabled = bool(posting_enabled())
	manager = is_manager()
	return {
		"status": status,
		"indicator": [status, STATUS_COLOURS.get(status, "gray")],
		"editable": status == OPEN,
		"posting_enabled": enabled,
		"can_close": manager and enabled and status == OPEN and (run.get("cartons") or 0) > 0,
		"can_repost": manager and enabled and status in REPOSTABLE,
		"error": run.get("error") or None,
	}


def shift_info(carton) -> dict | None:
	"""The Shift Run a carton sits in, for the Carton form's banner (None when it has none)."""
	if not carton.get("shift_run"):
		return None
	run = frappe.db.get_value(
		RUN, carton.shift_run, ["name", "status", "shift", "shift_date", "line"], as_dict=True
	)
	if not run:
		return None
	run["shift_date"] = str(run.shift_date)
	run["late"] = bool(carton.get("late_for_shift"))
	return run


def station_shift_hint(station) -> str | None:
	"""A station whose effective mode is Shift Close (for its default item or a listed one) but that
	has no line (Workstation): its cartons would be Held."""
	if station.get("workstation"):
		return None
	settings = get_settings()
	rows = [default_item_row(station)] + [
		inherit_shift_close(station, row, row.get("item"))
		for row in station.get("items") or []
		if row.get("enabled", 1)
	]
	if not any(effective_mode(row, settings) == SHIFT_CLOSE for row in rows):
		return None
	return _(
		"This station is in Shift Close mode but has no line: set its Workstation (the production line "
		"it packs for), or its cartons will be Held and not counted in any shift."
	)


def settings_shift_hint(settings) -> str | None:
	"""Shift Close is in use (the site default or a station) but no shifts are configured."""
	if settings.get("shifts"):
		return None
	in_use = (settings.get("default_mode") or "") == SHIFT_CLOSE or frappe.db.exists(
		"Pack Station", {"enabled": 1, "production_mode": SHIFT_CLOSE}
	)
	if not in_use:
		return None
	return _(
		"Shift Close is selected but there are no shifts: add the shifts (name, from, to) below, or "
		"cartons cannot be given a shift and will be Held."
	)


# -- close (see ob_packstation.shift_close) ------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def close_shift_run(name: str, input_kg: float, allocation: str | dict | None = None) -> dict:
	"""Close an Open run with the shift's input kg of foil (Pack Station Manager) and queue its
	posting; allocation ({item: kg} or its JSON) splits the input over the items, by default in
	proportion to their output kg. {"name", "status": "Closed", "allocation"}."""
	from ob_packstation.shift_close import close_action

	return close_action(name, input_kg, allocation)


@frappe.whitelist(methods=["POST"])
def repost_shift_run(name: str) -> str:
	"""Post a Failed run again (Pack Station Manager); it resumes where it stopped."""
	from ob_packstation.shift_close import repost_action

	return repost_action(name)


@frappe.whitelist(methods=["POST"])
def get_close_preview(
	name: str, input_kg: float | str | None = None, allocation: str | dict | None = None
) -> dict:
	"""What closing the run with this input kg (and split) would create, and what blocks it, for
	the supervisor's dialog (Pack Station Manager). Creates and changes nothing."""
	frappe.only_for(MANAGER_ROLES)
	from ob_packstation.shift_close import preview

	return preview(name, input_kg, allocation)
