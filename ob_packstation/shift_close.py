"""Shift close: turn a Shift Run into ERPNext's own production records with the true numbers.

The supervisor enters the shift's input kg of foil (close). Per item of the run, a background job
(post_shift_run) then makes, in this order:

1. a Work Order for what the cartons were worth (submitted; ERPNext makes its Job Card),
2. the Job Card, with one time log per operator (first to last carton of that item, their quantity
   and Employee), submitted: ERPNext refuses the Manufacture entry before it,
3. a Material Transfer for Manufacture of the item's allocated foil kg, foil warehouse to WIP,
4. one Manufacture entry that consumes those kg from WIP, receives the finished goods (one Serial No
   per carton: the carton code) and books the scrap (allocated kg minus the cartons' net kg) at zero
   rate; the cartons become Posted with it.

Each step creates one document and stores its name on the Shift Run Item row in the same
transaction, which is committed before the next step: a retry or a Repost resumes after the last
recorded document and never makes a second one. The run row is locked first in every step (then
its item rows, then the cartons, then ERPNext's own rows), and compared with this transaction's
snapshot as stock_posting.lock_work_order does (MariaDB REPEATABLE READ)."""

from datetime import timedelta

import frappe
from frappe import _, _lt
from frappe.utils import cint, cstr, flt, get_datetime, now_datetime

from ob_packstation import stock_posting
from ob_packstation.shift_run import (
	KG_PRECISION,
	RUN,
	balance,
	get_io_ratio,
	get_scrap_item,
	refresh_totals,
	shift_span,
)
from ob_packstation.stock_posting import (
	CARTON,
	MANAGER_ROLES,
	POSTED,
	SHIFT_CLOSE,
	StaleCarton,
	StaleWorkOrder,
	effective_basis,
	error_text,
	explain_retry,
	finished_row,
	get_settings,
	get_station,
	is_retryable,
	item_posting_problem,
	mode_a_blocked,
	posting_conversion,
	posting_enabled,
	run_as,
	station_row,
	stock_quantity,
)

# The one operation a shift BOM carries, on the run's line.
OPERATION = "Weigh and Pack"
OPEN, CLOSED, POSTING, FAILED = "Open", "Closed", "Posting", "Failed"
AWAITING = "Awaiting Shift Close"
JOB = "ob_packstation.shift_close.post_shift_run"
STEP = "ob_packstation_shift_close_step"
# A deadlock or lock timeout is tried this many times in one job before the run is Failed.
RETRIES = 3
JOB_TIMEOUT = 3600
KG_UOMS = ("kg", "kgs", "kilogram", "kilograms")
# The last stretch of an operator's time lasts at least this long (a single carton has time).
LAST_LOG = timedelta(minutes=1)

# The Shift Run values a step depends on, and its item rows'; see lock_run.
RUN_STATE = ("name", "status", "line", "shift", "shift_date", "input_kg", "modified")
ROW_FIELDS = (
	"name",
	"idx",
	"item",
	"cartons",
	"net_kg",
	"input_kg_allocated",
	"work_order",
	"job_card",
	"material_transfer",
	"stock_entry",
)
# The steps in order: the Shift Run Item field that records each one's document.
STEPS = ("work_order", "job_card", "material_transfer", "stock_entry")
STEP_LABELS = {
	"work_order": _lt("Work Order"),
	"job_card": _lt("Job Card"),
	"material_transfer": _lt("Material Transfer"),
	"stock_entry": _lt("Manufacture entry"),
}

RETRY_MESSAGES = {
	StaleWorkOrder: _lt("A Work Order of the shift run changed - try again"),
	StaleCarton: _lt("A carton of the shift run changed - try again"),
	None: _lt("Another process was busy with this shift run - try again"),
}


class StaleShiftRun(frappe.RetryBackgroundJobError):
	"""This transaction's snapshot of a Shift Run is older than the row: run the step again.

	As StaleWorkOrder: args[0] is 1020, so frappe.db.is_deadlocked recognises it."""

	def __init__(self, name: str):
		super().__init__(1020, _("Shift Run {0} changed while it was being posted").format(name))

	def __str__(self):
		return str(self.args[1])


# -- transactions (tests replace these: they run inside one rolled-back transaction) ----------


def commit():
	frappe.db.commit()


def rollback_transaction():
	frappe.db.rollback()


# -- locks --------------------------------------------------------------------------------


def run_snapshot(name: str):
	"""The run as this transaction's snapshot shows it (a plain, consistent read)."""
	return frappe.db.get_value(RUN, name, RUN_STATE, as_dict=True)


def rows_snapshot(name: str, for_update=False):
	return frappe.db.sql(
		"select {} from `tabShift Run Item` where parent = %s and parenttype = %s order by idx{}".format(
			", ".join(f"`{field}`" for field in ROW_FIELDS), " for update" if for_update else ""
		),
		(name, RUN),
		as_dict=True,
	)


def lock_run(name: str):
	"""Lock the run and its item rows; (run, rows) as they are now.

	The lock alone is not enough at REPEATABLE READ (see stock_posting.lock_work_order): a document
	recorded by a step another job committed after this transaction's snapshot would be invisible to
	every plain read that follows. So the locked rows are compared with the snapshot's, and a
	difference raises StaleShiftRun: the step runs again in a fresh transaction."""
	current = frappe.db.get_value(RUN, name, RUN_STATE, as_dict=True, for_update=True)
	if not current:
		raise frappe.DoesNotExistError(_("Shift Run {0} not found").format(name))
	rows = rows_snapshot(name, for_update=True)
	if current != run_snapshot(name) or rows != rows_snapshot(name):
		raise StaleShiftRun(name)
	return current, rows


# -- close ---------------------------------------------------------------------------------


def close(name: str, input_kg, allocation=None) -> dict:
	"""Record the input kg and its split over the items, check everything the posting needs, and
	queue the posting. Nothing is created and the run stays Open when anything is missing."""
	settings = get_settings()
	if not posting_enabled(settings):
		frappe.throw(_("Stock posting is turned off in Pack Station Settings"))
	run, _rows = lock_run(name)
	if run.status != OPEN:
		frappe.throw(_("Shift Run {0} is {1}: only an Open run can be closed").format(name, run.status))
	input_kg = flt(input_kg, KG_PRECISION)
	if input_kg <= 0:
		frappe.throw(_("Enter the input kg: the foil put into the line this shift"))
	refresh_totals(name)
	plan = close_plan(run, input_kg, allocation, settings)
	if plan.problems:
		frappe.throw("<br>".join(dict.fromkeys(plan.problems)), title=_("Shift Run cannot be closed"))
	shares = plan.shares
	for row in rows_snapshot(name):
		frappe.db.set_value(
			"Shift Run Item", row.name, "input_kg_allocated", shares.get(row.item, 0), update_modified=False
		)
	frappe.db.set_value(
		RUN, name, {"input_kg": input_kg, "status": CLOSED, "closed_at": now_datetime(), "error": None}
	)
	refresh_totals(name)
	frappe.get_doc(RUN, name).add_comment(
		"Info", _("Closed by {0} with {1} kg input").format(frappe.session.user, fmt(input_kg))
	)
	queue(name)
	return {"name": name, "status": CLOSED, "allocation": shares}


def close_plan(run, input_kg, allocation, settings, lock=True):
	"""Everything the close checks, without writing anything: a dict of problems (all of them, named
	together once the input and its split are valid), the shares {item: kg}, the per-item plans.

	A first problem with the input, the cartons or the split is returned alone: nothing else can be
	judged until it is fixed. The run's stored totals are used (the close refreshes them first).
	lock=False reads the cartons without locking them (the preview)."""
	name = run.name
	plan = frappe._dict(problems=[], shares=None, plans=[], rows=[], kg_by_item={})
	input_kg = flt(input_kg, KG_PRECISION)
	rows = [row for row in rows_snapshot(name) if cint(row.cartons) > 0]
	plan.rows = rows
	for row in rows:
		plan.kg_by_item[row.item] = plan.kg_by_item.get(row.item, 0) + flt(row.net_kg)
	output_kg = flt(sum(plan.kg_by_item.values()), KG_PRECISION)
	if input_kg <= 0:
		plan.problems.append(_("Enter the input kg: the foil put into the line this shift"))
	elif input_kg < output_kg:
		plan.problems.append(
			_("Input {0} kg is less than the output {1} kg: scrap cannot be negative").format(
				fmt(input_kg), fmt(output_kg)
			)
		)
	if not rows:
		plan.problems.append(_("Shift Run {0} has no cartons to post").format(name))
		return plan
	for item, kg in plan.kg_by_item.items():
		if flt(kg, KG_PRECISION) <= 0:
			plan.problems.append(_("Item {0} has no weighed output: its cartons weigh 0 kg").format(item))
			return plan
	if plan.problems:
		return plan
	try:
		plan.shares = allocate(input_kg, plan.kg_by_item, allocation)
	except frappe.ValidationError as error:
		plan.problems.append(error_text(error))
		frappe.local.message_log = []
		return plan
	logs = time_segments(run, run_cartons(name, lock=lock), settings)
	for row in rows:
		item_plan_, found = item_plan(
			run, row, settings, allocated=plan.shares[row.item], segments=logs, lock=lock
		)
		plan.problems += found
		plan.plans.append(item_plan_)
	plan.problems += capacity_problems(run, logs)
	plan.problems += foil_shortages(plan.plans)
	plan.problems = list(dict.fromkeys(plan.problems))
	return plan


def preview(name: str, input_kg=None, allocation=None) -> dict:
	"""What closing the run with this input and split would do, and what stands in its way, without
	creating or changing anything (the supervisor's confirm dialog and allocation grid).

	items: per item the cartons, pieces, output kg, the input allocated, scrap, input to output
	ratio against the standard, and how many operators get time on its Job Card. allocation is the
	split that would be used (the given one, else the default); default_allocation always the default.
	can_close is True when problems is empty."""
	settings = get_settings()
	run = run_snapshot(name)
	if not run:
		raise frappe.DoesNotExistError(_("Shift Run {0} not found").format(name))
	input_kg = flt(input_kg, KG_PRECISION)
	problems = []
	if not posting_enabled(settings):
		problems.append(_("Stock posting is turned off in Pack Station Settings"))
	if run.status != OPEN:
		problems.append(_("Shift Run {0} is {1}: only an Open run can be closed").format(name, run.status))
	plan = close_plan(run, input_kg, allocation, settings, lock=False) if run.status == OPEN else None
	if plan:
		problems += plan.problems
	rows = plan.rows if plan else [r for r in rows_snapshot(name) if cint(r.cartons) > 0]
	kg_by_item = plan.kg_by_item if plan else {}
	if not plan:
		for row in rows:
			kg_by_item[row.item] = kg_by_item.get(row.item, 0) + flt(row.net_kg)
	output_kg = flt(sum(kg_by_item.values()), KG_PRECISION)
	valid = input_kg >= output_kg > 0
	default = {}
	if valid and all(flt(kg) > 0 for kg in kg_by_item.values()):
		default = allocate(input_kg, kg_by_item)
	shares = plan.shares if plan and plan.shares else {}
	plans = {p.item: p for p in (plan.plans if plan else [])}
	pieces = {}
	cartons = {}
	for row in rows:
		pieces[row.item] = pieces.get(row.item, 0) + cint(row.pieces)
		cartons[row.item] = cartons.get(row.item, 0) + cint(row.cartons)
	items = []
	for item, kg in kg_by_item.items():
		allocated = flt(shares.get(item), KG_PRECISION)
		standard = get_io_ratio(item)
		item_plan_ = plans.get(item)
		items.append(
			{
				"item": item,
				"cartons": cartons[item],
				"pieces": pieces[item],
				"net_kg": flt(kg, KG_PRECISION),
				"allocated": allocated,
				"scrap_kg": flt(allocated - kg, KG_PRECISION) if allocated else 0,
				"io_ratio": flt(allocated / kg, KG_PRECISION) if allocated and kg else 0,
				"standard_ratio": flt(standard, KG_PRECISION),
				"variance_kg": flt(allocated - kg * standard, KG_PRECISION) if allocated else 0,
				"operators": len({log.operator for log in item_plan_.operators}) if item_plan_ else 0,
				"time_logs": len(item_plan_.operators) if item_plan_ else 0,
			}
		)
	count = len(items) if shares else 0
	return {
		"name": name,
		"status": run.status,
		"posting_enabled": bool(posting_enabled(settings)),
		"input_kg": input_kg if input_kg > 0 else 0,
		"output_kg": output_kg,
		"scrap_kg": flt(input_kg - output_kg, KG_PRECISION) if valid else 0,
		"io_ratio": flt(input_kg / output_kg, KG_PRECISION) if valid else 0,
		"standard_ratio": balance(input_kg, kg_by_item)["standard_ratio"],
		"items": items,
		"allocation": dict(shares),
		"default_allocation": default,
		"problems": list(dict.fromkeys(problems)),
		"can_close": not problems,
		"creates": {
			"work_orders": count,
			"job_cards": count,
			"time_logs": sum(i["time_logs"] for i in items) if shares else 0,
			"material_transfers": count,
			"manufacture_entries": count,
		},
	}


def repost(name: str) -> str:
	"""Post a Failed run again: it resumes after the last document recorded on its rows; its status.

	A Closed or Posting run whose job was lost (the queue failed, the worker stopped) is queued again
	as it is; a job still queued or running is not queued twice (job id), and two jobs at once
	would only take turns on the run lock, each step finding the other's documents."""
	if not posting_enabled():
		frappe.throw(_("Stock posting is turned off in Pack Station Settings"))
	run, _rows = lock_run(name)
	if run.status not in (FAILED, CLOSED, POSTING):
		frappe.throw(_("Shift Run {0} is {1}: only a Failed run can be reposted").format(name, run.status))
	status = POSTING if run.status == POSTING else CLOSED
	frappe.db.set_value(RUN, name, {"status": status, "error": None})
	frappe.get_doc(RUN, name).add_comment(
		"Info", _("Reposted by {0} (was {1})").format(frappe.session.user, run.status)
	)
	queue(name)
	return status


def queue(name: str):
	stock_posting.after_commit(lambda: start_job(name))


def start_job(name: str) -> bool:
	try:
		frappe.enqueue(
			JOB,
			name=name,
			queue="long",
			timeout=JOB_TIMEOUT,
			job_id=f"ob_packstation_post_shift_run::{name}",
			deduplicate=True,
		)
	except Exception:
		try:
			frappe.logger("ob_packstation").exception(f"Could not queue the posting of shift run {name}")
		except Exception:
			pass
		return False
	return True


def allocate(input_kg, kg_by_item: dict, allocation=None) -> dict:
	"""The input kg split over the items: {item: kg}, adding up to input_kg exactly (3 decimals),
	never below an item's own output (that would book negative scrap for it).

	Without an allocation every item gets its output kg plus a share of the scrap (input minus
	output) in proportion to its output; the rounding remainder goes to the item with the most
	output (a negative remainder is taken from the largest scrap shares, never below zero). A given
	allocation ({item: kg}, or its JSON) must name every item of the run, each at least its output,
	and add up to the input."""
	input_kg = flt(input_kg, KG_PRECISION)
	output = flt(sum(flt(kg) for kg in kg_by_item.values()), KG_PRECISION)
	if input_kg < output:
		frappe.throw(
			_("Input {0} kg is less than the output {1} kg: scrap cannot be negative").format(
				fmt(input_kg), fmt(output)
			)
		)
	if isinstance(allocation, str) and allocation.strip() in ("", "{}", "null"):
		allocation = None
	if allocation not in (None, {}):
		return given_allocation(input_kg, kg_by_item, allocation)
	scrap = flt(input_kg - output, KG_PRECISION)
	if output > 0:
		extra = {item: flt(scrap * flt(kg) / output, KG_PRECISION) for item, kg in kg_by_item.items()}
	else:
		extra = {item: flt(scrap / len(kg_by_item), KG_PRECISION) for item in kg_by_item}
	largest = max(kg_by_item, key=lambda item: flt(kg_by_item[item]))
	remainder = flt(scrap - sum(extra.values()), KG_PRECISION)
	if remainder >= 0:
		extra[largest] = flt(extra[largest] + remainder, KG_PRECISION)
	else:
		for item in sorted(extra, key=lambda item: -extra[item]):
			take = min(extra[item], -remainder)
			extra[item] = flt(extra[item] - take, KG_PRECISION)
			remainder = flt(remainder + take, KG_PRECISION)
			if not remainder:
				break
	return {item: flt(flt(kg) + extra[item], KG_PRECISION) for item, kg in kg_by_item.items()}


def given_allocation(input_kg, kg_by_item: dict, allocation) -> dict:
	given = allocation
	if isinstance(allocation, str):
		try:
			given = frappe.parse_json(allocation)
		except ValueError:
			given = None
	if not isinstance(given, dict):
		frappe.throw(_("This is not a valid allocation: give the input kg of each item"))
	for item in given:
		if item not in kg_by_item:
			frappe.throw(_("Item {0} is not in this shift run").format(item))
	shares = {}
	for item in kg_by_item:
		if given.get(item) in (None, ""):
			frappe.throw(_("The allocation gives no input kg for {0}").format(item))
		shares[item] = flt(given[item], KG_PRECISION)
		if shares[item] <= 0:
			frappe.throw(_("The input kg for {0} must be more than 0").format(item))
		if shares[item] < flt(kg_by_item[item], KG_PRECISION):
			frappe.throw(
				_(
					"Item {0} gets {1} kg of input but packed {2} kg: give each item at least its output"
				).format(item, fmt(shares[item]), fmt(kg_by_item[item]))
			)
	total = flt(sum(shares.values()), KG_PRECISION)
	if total != input_kg:
		frappe.throw(
			_("The allocation adds up to {0} kg, not the input {1} kg").format(fmt(total), fmt(input_kg))
		)
	return shares


def fmt(value) -> str:
	return f"{flt(value, KG_PRECISION):g}"


# -- what one item posts -------------------------------------------------------------------


def item_plan(run, row, settings, allocated=None, segments=None, lock=True):
	"""What the item's documents will hold, and every problem in the way: (plan, problems).

	Quantities are in the item's stock UOM, as the per-carton engine posts the same cartons under
	each station's stock basis: one per carton (Carton), the packs or the pieces times their UOM
	conversion (Pack, Piece). Once a Work Order exists its BOM and warehouses are used."""
	problems = []
	plan = frappe._dict(
		run=run.name,
		item=row.item,
		allocated=flt(row.input_kg_allocated if allocated is None else allocated, KG_PRECISION),
		net_kg=flt(row.net_kg, KG_PRECISION),
		remarks=_("Shift Run {0}: {1} shift of {2} on line {3}").format(
			run.name, run.shift, run.shift_date, run.line
		),
	)
	if not run.line:
		problems.append(_("Shift Run {0} has no line").format(run.name))
	item = frappe.db.get_value(
		"Item",
		row.item,
		["stock_uom", "variant_of", "has_serial_no", "is_stock_item", "disabled"],
		as_dict=True,
	)
	if not item:
		return plan, [*problems, _("Item {0} not found").format(row.item)]
	if not cint(item.is_stock_item):
		problems.append(_("Item {0} is not a stock item").format(row.item))
	cartons = locked_cartons(run.name, row.item, lock=lock)
	plan.cartons = [carton.name for carton in cartons]
	plan.qty, needs, bases = carton_quantities(cartons, item, settings, problems)
	plan.serial = bool(cint(item.has_serial_no))
	for basis in bases:
		problem = item_posting_problem(row.item, SHIFT_CLOSE, basis)
		if problem:
			problems.append(problem)
	if plan.serial and mode_a_blocked():
		problems.append(
			_(
				"Turn off 'Make Serial No / Batch from Work Order' in Manufacturing Settings: it would "
				"replace the carton codes as serial numbers"
			)
		)
	if segments is None:
		segments = time_segments(run, run_cartons(run.name), settings)
	plan.operators = operator_logs(row.item, cartons, needs, segments, problems)
	if plan.operators and all(carton.operator for carton in cartons):
		# The Work Order quantity is what the Job Card's logs add up to (ERPNext checks it exactly).
		plan.qty = flt(sum(log.qty for log in plan.operators), 6)
	problems += bom_problems(plan, run, row, settings)
	plan.scrap_kg = flt(plan.allocated - plan.net_kg, KG_PRECISION)
	if plan.scrap_kg > 0:
		plan.scrap_item = get_scrap_item()
		if not frappe.db.exists("Item", plan.scrap_item):
			problems.append(
				_("Scrap item {0} not found: set Scrap Item in Pack Station Settings").format(plan.scrap_item)
			)
		plan.scrap_warehouse = settings.get("scrap_warehouse") or plan.fg_warehouse
	return plan, problems


def locked_cartons(run: str, item: str, lock=True):
	"""The item's cartons waiting in the run, read with a lock (current rows; see refresh_totals);
	lock=False for a read that only looks (the preview)."""
	return frappe.db.sql(
		"""select name, station, item, qty, pack_count, operator, closed_at
		from `tabCarton`
		where shift_run = %s and item = %s and status = 'Closed' and stock_status = %s
		order by closed_at, name"""
		+ (" for update" if lock else ""),
		(run, item, AWAITING),
		as_dict=True,
	)


def carton_quantities(cartons, item, settings, problems):
	"""(total, {carton: quantity}, bases seen) in the item's stock UOM."""
	stations = {}
	needs = {}
	bases = []
	for carton in cartons:
		if carton.station not in stations:
			station = get_station(carton.station)
			workstation = frappe.db.get_value("Pack Station", carton.station, "workstation")
			if not workstation:
				problems.append(
					_("Station {0} has no line: set its Workstation, then close the run again").format(
						(station and station.station_code) or carton.station
					)
				)
			basis = effective_basis(station_row(frappe._dict(item=carton.item), station), settings)
			factor = 1.0 if basis == CARTON else posting_conversion(carton.item, item, basis)
			stations[carton.station] = (basis, factor)
			if basis not in bases:
				bases.append(basis)
		basis, factor = stations[carton.station]
		needs[carton.name] = flt(stock_quantity(carton, basis) * flt(factor))
	return flt(sum(needs.values()), 6), needs, bases


def shift_window(run, settings):
	"""(start, end) of the run's shift, or None when the shift is no longer set up."""
	for shift in settings.get("shifts") or []:
		if shift.shift_name == run.shift:
			start, length = shift_span(shift)
			begin = get_datetime(run.shift_date) + timedelta(seconds=start)
			return begin, begin + timedelta(seconds=length)
	return None


def run_cartons(run: str, lock=True):
	"""Every carton of the run (any item, waiting or posted by it), locked: the operators' time."""
	return frappe.db.sql(
		"""select name, item, operator, closed_at from `tabCarton`
		where shift_run = %s and status = 'Closed' order by closed_at, name"""
		+ (" for update" if lock else ""),
		run,
		as_dict=True,
	)


def time_segments(run, cartons, settings):
	"""The operators' time on the line, as stretches of one item that never overlap for an operator.

	Each operator's cartons, by time, form stretches of consecutive cartons of one item; a stretch
	runs from its first carton to the operator's first carton of the next stretch, the last one to
	its last carton (at least LAST_LOG long, so a single carton has time). Times are kept inside the
	run's shift: a late carton (closed in an earlier shift) counts from this shift's start, so no
	log overlaps the earlier run's Job Cards."""
	window = shift_window(run, settings)

	def inside(moment):
		moment = get_datetime(moment)
		if window:
			moment = min(max(moment, window[0]), window[1])
		return moment

	by_operator = {}
	for carton in cartons:
		if carton.operator:
			by_operator.setdefault(carton.operator, []).append(carton)
	result = []
	for operator in sorted(by_operator):
		own = sorted(by_operator[operator], key=lambda carton: (inside(carton.closed_at), carton.name))
		stretches = []
		for carton in own:
			if stretches and stretches[-1].item == carton.item:
				stretches[-1].cartons.append(carton.name)
			else:
				stretches.append(
					frappe._dict(
						operator=operator,
						item=carton.item,
						cartons=[carton.name],
						from_time=inside(carton.closed_at),
					)
				)
			stretches[-1].last = inside(carton.closed_at)
		for index, stretch in enumerate(stretches):
			if index + 1 < len(stretches):
				stretch.to_time = stretches[index + 1].from_time
			else:
				stretch.to_time = max(stretch.last, stretch.from_time + LAST_LOG)
				if window:
					stretch.to_time = min(stretch.to_time, window[1])
		result += stretches
	return result


def items_at_once(segments) -> int:
	"""The most items whose time logs are open at the same moment: ERPNext needs the workstation's
	production capacity to be at least this (each item is its own Job Card). A zero-length log
	counts at its moment and touches a log that ends then, as ERPNext's own overlap query does."""
	most = 1 if segments else 0
	for moment in {segment.from_time for segment in segments}:
		point = any(s.from_time == s.to_time == moment for s in segments)
		active = {
			s.item
			for s in segments
			if (s.from_time < s.to_time and s.from_time <= moment < s.to_time)
			or s.from_time == s.to_time == moment
			or (point and s.from_time < s.to_time and s.to_time == moment)
		}
		most = max(most, len(active))
	return most


def capacity_problems(run, segments) -> list:
	if not run.line:
		return []
	need = items_at_once(segments)
	capacity = cint(frappe.db.get_value("Workstation", run.line, "production_capacity")) or 1
	if need > capacity:
		return [
			_(
				"Set Production Capacity of workstation {0} to at least {1}: {1} items were packed at the "
				"same time in this shift, and each item's Job Card needs the workstation"
			).format(run.line, need)
		]
	return []


def operator_logs(item, cartons, needs, segments, problems):
	"""The item's Job Card time logs: one per stretch of the item by an operator, with the
	Employee and the stretch's quantity."""
	missing = sum(1 for carton in cartons if not carton.operator)
	if missing:
		problems.append(
			_("{0} carton of item {1} has no operator").format(missing, item)
			if missing == 1
			else _("{0} cartons of item {1} have no operator").format(missing, item)
		)
	precision = frappe.get_precision("Job Card Time Log", "completed_qty") or 6
	employees = {}
	result = []
	for segment in segments:
		if segment.item != item:
			continue
		qty = flt(sum(needs.get(code, 0) for code in segment.cartons), precision)
		if qty <= 0:
			continue
		if segment.operator not in employees:
			employees[segment.operator] = frappe.db.get_value("Pack Operator", segment.operator, "employee")
			if not employees[segment.operator]:
				problems.append(
					_("Operator {0} has no Employee: set it on the Pack Operator").format(segment.operator)
				)
		result.append(
			frappe._dict(
				operator=segment.operator,
				employee=employees[segment.operator],
				from_time=segment.from_time,
				to_time=segment.to_time,
				qty=qty,
			)
		)
	return result


def bom_problems(plan, run, row, settings) -> list:
	"""Set the plan's BOM, foil, company and warehouses; the problems found."""
	problems = []
	order = (
		frappe.db.get_value(
			"Work Order",
			row.work_order,
			["bom_no", "company", "source_warehouse", "wip_warehouse", "fg_warehouse", "qty"],
			as_dict=True,
		)
		if row.get("work_order")
		else None
	)
	plan.bom = order.bom_no if order else default_bom(row.item)
	plan.fg_warehouse = order.fg_warehouse if order else None
	if not plan.bom:
		return [_("Item {0} has no default BOM: make one with the operation {1}").format(row.item, OPERATION)]
	bom = frappe.get_doc("BOM", plan.bom)
	plan.company = bom.company
	operations = (
		[(op.operation, op.workstation) for op in bom.operations] if cint(bom.with_operations) else []
	)
	if not order and operations != [(OPERATION, run.line)]:
		problems.append(
			_(
				"BOM {0} of item {1} needs the operation {2} on workstation {3}, and no other operation"
			).format(bom.name, row.item, OPERATION, run.line)
		)
	if cint(frappe.db.get_value("Operation", OPERATION, "create_job_card_based_on_batch_size")):
		problems.append(
			_(
				"Operation {0} makes Job Cards by batch size: untick it, shift close needs one Job Card per item"
			).format(OPERATION)
		)
	if bom.get("secondary_items"):
		problems.append(
			_(
				"BOM {0} of item {1} has its own secondary items: shift close books the scrap itself, "
				"remove them from the BOM"
			).format(bom.name, row.item)
		)
	if len(bom.items) != 1:
		problems.append(
			_("BOM {0} of item {1} must have one raw material (the foil), not {2}").format(
				bom.name, row.item, len(bom.items)
			)
		)
		return problems
	raw = bom.items[0]
	plan.foil = raw.item_code
	foil_uom = frappe.db.get_value("Item", plan.foil, "stock_uom")
	if cstr(foil_uom).lower() not in KG_UOMS:
		problems.append(
			_("Raw material {0} of BOM {1} must be kept in Kg (its stock UOM is {2})").format(
				plan.foil, bom.name, foil_uom
			)
		)
	company = frappe.get_cached_value(
		"Company", plan.company, ["default_wip_warehouse", "default_fg_warehouse"]
	)
	if order:
		plan.foil_warehouse, plan.wip_warehouse = order.source_warehouse, order.wip_warehouse
		return problems
	plan.foil_warehouse = (
		raw.source_warehouse or bom.get("default_source_warehouse") or settings.get("foil_warehouse")
	)
	plan.wip_warehouse = settings.get("wip_warehouse") or company[0]
	plan.fg_warehouse = bom.get("default_target_warehouse") or settings.get("fg_warehouse") or company[1]
	for value, label in (
		(plan.foil_warehouse, _("Foil Warehouse")),
		(plan.wip_warehouse, _("Work In Progress Warehouse")),
		(plan.fg_warehouse, _("Finished Goods Warehouse")),
	):
		if not value:
			problems.append(_("No {0}: set it in Pack Station Settings").format(label))
	return problems


def default_bom(item: str) -> str | None:
	return frappe.db.get_value("BOM", {"item": item, "is_default": 1, "is_active": 1, "docstatus": 1}, "name")


def foil_shortages(plans) -> list:
	"""Foil the close needs that its warehouse does not hold (unless negative stock is allowed)."""
	if cint(frappe.db.get_single_value("Stock Settings", "allow_negative_stock")):
		return []
	need = {}
	for plan in plans:
		if plan.get("foil") and plan.get("foil_warehouse"):
			key = (plan.foil, plan.foil_warehouse)
			need[key] = need.get(key, 0) + plan.allocated
	problems = []
	for (foil, warehouse), kg in need.items():
		have = flt(frappe.db.get_value("Bin", {"item_code": foil, "warehouse": warehouse}, "actual_qty"))
		if flt(kg, KG_PRECISION) > flt(have, KG_PRECISION):
			problems.append(
				_("The shift needs {0} kg of {1} from {2}; only {3} kg is there").format(
					fmt(kg), foil, warehouse, fmt(have)
				)
			)
	return problems


# -- posting -------------------------------------------------------------------------------


def post_shift_run(name: str) -> str:
	"""Post a Closed (or interrupted Posting) run, item by item and step by step; its status after.

	A deadlock or lock timeout runs the step again (RETRIES times in all), then fails the run; any
	other error fails the run with the reason, keeping what earlier steps made. Cartons stay
	Awaiting Shift Close until their item's Manufacture entry exists."""
	last = None
	for _attempt in range(RETRIES):
		try:
			return post_steps(name)
		except Exception as error:
			if not is_retryable(error):
				raise
			rollback_transaction()
			frappe.local.message_log = []
			last = error
	return fail(
		name, _("Another process was busy with this shift run ({0}): Repost it").format(error_text(last))
	)


def post_steps(name: str) -> str:
	settings = get_settings()
	while True:
		frappe.db.savepoint(STEP)
		run, rows = lock_run(name)
		if run.status not in (CLOSED, POSTING):
			return run.status
		if not posting_enabled(settings):
			return fail(name, _("Stock posting is turned off in Pack Station Settings"))
		if run.status == CLOSED:
			frappe.db.set_value(RUN, name, {"status": POSTING, "error": None})
			commit()
			continue
		step = next_step(rows)
		if not step:
			frappe.db.set_value(RUN, name, {"status": POSTED, "error": None})
			commit()
			return POSTED
		row, field = step
		try:
			with run_as(settings.posting_user or "Administrator"):
				plan, problems = item_plan(run, row, settings)
				if problems:
					frappe.throw("<br>".join(dict.fromkeys(problems)))
				document = make_step(field, plan, row)
		except Exception as error:
			if is_retryable(error):
				raise
			frappe.db.rollback(save_point=STEP)
			frappe.local.message_log = []
			return fail(
				name,
				_("{0} for item {1} failed: {2}").format(STEP_LABELS[field], row.item, error_text(error)),
			)
		frappe.db.set_value("Shift Run Item", row.name, field, document, update_modified=False)
		commit()


def next_step(rows):
	"""(item row, field of the next document) or None when every item is done."""
	for row in rows:
		if cint(row.cartons) <= 0:
			continue
		for field in STEPS:
			if not row.get(field):
				return row, field
	return None


def make_step(field, plan, row) -> str:
	if field == "work_order":
		return make_work_order(plan)
	if field == "job_card":
		return submit_job_card(plan, row.work_order)
	if field == "material_transfer":
		return make_transfer(plan, row.work_order)
	return make_manufacture(plan, row.work_order)


def fail(name: str, text: str) -> str:
	"""Fail a Closed or Posting run with the reason; a run another job finished is left alone."""
	status = frappe.db.get_value(RUN, name, "status", for_update=True)
	if status not in (CLOSED, POSTING):
		commit()
		return status
	frappe.db.set_value(RUN, name, {"status": FAILED, "error": text[: stock_posting.ERROR_LENGTH]})
	commit()
	return FAILED


def make_work_order(plan) -> str:
	"""A Work Order for what the cartons are worth, planned from the first carton; submitted, so
	ERPNext makes its Job Card. set_work_order_operations is what gives it the operation."""
	if plan.qty <= 0:
		frappe.throw(_("The cartons of item {0} come to no quantity").format(plan.item))
	order = frappe.new_doc("Work Order")
	order.update(
		{
			"production_item": plan.item,
			"bom_no": plan.bom,
			"company": plan.company,
			"qty": plan.qty,
			"skip_transfer": 0,
			"source_warehouse": plan.foil_warehouse,
			"wip_warehouse": plan.wip_warehouse,
			"fg_warehouse": plan.fg_warehouse,
			"planned_start_date": min(log.from_time for log in plan.operators),
		}
	)
	order.set_required_items()
	order.set_work_order_operations()
	for item in order.required_items:
		item.source_warehouse = plan.foil_warehouse
	order.insert()
	order.submit()
	return order.name


def submit_job_card(plan, work_order: str) -> str:
	"""The Work Order's Job Card with one time log per operator, submitted. The quantities add up
	to the Work Order's: ERPNext refuses anything else."""
	names = frappe.get_all(
		"Job Card",
		filters={"work_order": work_order, "docstatus": ["<", 2]},
		pluck="name",
		order_by="creation",
	)
	if len(names) != 1:
		frappe.throw(_("Work Order {0} has {1} Job Cards; expected one").format(work_order, len(names)))
	card = frappe.get_doc("Job Card", names[0])
	if card.docstatus == 1:
		return card.name
	card.set("time_logs", [])
	for log in plan.operators:
		card.append(
			"time_logs",
			{
				"employee": log.employee,
				"from_time": log.from_time,
				"to_time": log.to_time,
				"completed_qty": log.qty,
			},
		)
	card.remarks = plan.remarks
	card.save()
	card.submit()
	return card.name


def set_kg(row, kg):
	row.uom = row.stock_uom
	row.conversion_factor = 1
	row.qty = kg
	row.transfer_qty = kg


def foil_row(entry, plan, rows):
	if len(rows) != 1 or rows[0].item_code != plan.foil:
		frappe.throw(
			_("Stock Entry for Work Order {0} gives {1} raw material rows; expected one for {2}").format(
				entry.work_order, len(rows), plan.foil
			)
		)
	return rows[0]


def make_transfer(plan, work_order: str) -> str:
	"""Move the item's allocated foil kg from the foil warehouse to the Work Order's WIP warehouse."""
	from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

	entry = frappe.get_doc(make_stock_entry(work_order, "Material Transfer for Manufacture", plan.qty))
	row = foil_row(entry, plan, list(entry.items))
	set_kg(row, plan.allocated)
	row.s_warehouse, row.t_warehouse = plan.foil_warehouse, plan.wip_warehouse
	entry.remarks = plan.remarks
	entry.insert()
	entry.submit()
	return entry.name


def make_manufacture(plan, work_order: str) -> str:
	"""One Manufacture entry: the allocated kg consumed from WIP, the finished goods received with
	the carton codes as Serial Nos, and the scrap (allocated minus net kg) at zero rate. The
	cartons become Posted with it."""
	from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

	ordered = flt(frappe.db.get_value("Work Order", work_order, "qty"), 6)
	if ordered != flt(plan.qty, 6):
		frappe.throw(
			_("Work Order {0} is for {1}, but the cartons of item {2} now come to {3}").format(
				work_order, fmt(ordered), plan.item, fmt(plan.qty)
			)
		)
	entry = frappe.get_doc(make_stock_entry(work_order, "Manufacture", plan.qty))
	raw = foil_row(entry, plan, [row for row in entry.items if row.s_warehouse and not row.is_finished_item])
	set_kg(raw, plan.allocated)
	raw.s_warehouse = plan.wip_warehouse
	finished = finished_row(entry, plan.item)
	if plan.serial:
		# One Serial No per carton: ERPNext makes the Serial and Batch Bundle on submit.
		finished.serial_no = "\n".join(plan.cartons)
		finished.use_serial_batch_fields = 1
	finished.allow_zero_valuation_rate = 0
	if plan.scrap_kg > 0:
		entry.append(
			"items",
			{
				"item_code": plan.scrap_item,
				"t_warehouse": plan.scrap_warehouse,
				"qty": plan.scrap_kg,
				"basic_rate": 0,
				"allow_zero_valuation_rate": 1,
				"secondary_item_type": "Scrap",
			},
		)
	entry.remarks = plan.remarks
	entry.insert()
	if not flt(finished_row(entry, plan.item).basic_rate):
		frappe.throw(
			_("Finished good {0} would be valued at zero: its foil has no valuation rate").format(plan.item)
		)
	entry.submit()
	frappe.db.set_value(
		"Carton",
		{"name": ["in", plan.cartons]},
		{
			"stock_status": POSTED,
			"stock_entry": entry.name,
			"stock_mode_used": SHIFT_CLOSE,
			"stock_error": None,
			"stock_posted_at": now_datetime(),
			"work_order": work_order,
			"warehouse": plan.fg_warehouse,
			"company": entry.company,
		},
	)
	return entry.name


# -- whitelisted actions (see shift_run.close_shift_run and repost_shift_run) --------------------


def close_action(name, input_kg, allocation=None) -> dict:
	frappe.only_for(MANAGER_ROLES)
	with explain_retry(RETRY_MESSAGES):
		return close(name, input_kg, allocation)


def repost_action(name) -> str:
	frappe.only_for(MANAGER_ROLES)
	with explain_retry(RETRY_MESSAGES):
		return repost(name)


# -- ERPNext documents of a run cancelled by hand (hooks) -----------------------------------------


def row_naming(field: str, name: str):
	return frappe.db.get_value(
		"Shift Run Item",
		{field: name, "parenttype": RUN},
		["name", "parent", "work_order", "job_card", "material_transfer", "stock_entry"],
		as_dict=True,
	)


def before_stock_entry_cancel(doc, method=None):
	"""A run's foil transfer can be cancelled only while its Manufacture entry does not exist."""
	row = row_naming("material_transfer", doc.name)
	if row and row.stock_entry:
		frappe.throw(
			_("Material Transfer {0} belongs to Shift Run {1}: cancel Manufacture entry {2} first").format(
				doc.name, row.parent, row.stock_entry
			)
		)


def on_stock_entry_cancel(doc, method=None) -> bool:
	"""A run's Manufacture entry or foil transfer was cancelled: forget it on the run's row and fail
	the run, so Repost makes it again for the same Work Order and Job Card. The Manufacture entry's
	cartons go back to Awaiting Shift Close in their run. True when the entry was a run's."""
	for field in ("stock_entry", "material_transfer"):
		row = row_naming(field, doc.name)
		if row:
			break
	else:
		return False
	frappe.db.get_value(RUN, row.parent, "status", for_update=True)
	frappe.db.set_value("Shift Run Item", row.name, field, None, update_modified=False)
	if field == "stock_entry":
		frappe.db.set_value(
			"Carton",
			{"stock_entry": doc.name},
			{
				"stock_status": AWAITING,
				"stock_entry": None,
				"cancelled_stock_entry": doc.name,
				"stock_posted_at": None,
				"stock_error": _("Manufacture entry {0} was cancelled by {1} on {2}").format(
					doc.name, frappe.session.user, now_datetime()
				),
			},
		)
		text = _(
			"Manufacture entry {0} was cancelled by {1}: its cartons are Awaiting Shift Close again; "
			"Repost to rebuild it"
		).format(doc.name, frappe.session.user)
	else:
		text = _("Material Transfer {0} was cancelled by {1}; Repost to move the foil again").format(
			doc.name, frappe.session.user
		)
	frappe.db.set_value(RUN, row.parent, {"status": FAILED, "error": text})
	return True


def refuse_amending_run_entry(doc):
	"""An amendment of a run's cancelled entry would post it outside the run: Repost instead."""
	if not doc.get("amended_from") or not doc.get("work_order"):
		return
	run = frappe.db.get_value("Shift Run Item", {"work_order": doc.work_order, "parenttype": RUN}, "parent")
	if run:
		frappe.throw(
			_(
				"Stock Entry {0} was made by Shift Run {1}: Repost Shift Run {1} instead of amending it"
			).format(doc.amended_from, run)
		)


def before_work_order_cancel(doc, method=None):
	refuse_cancel("work_order", doc, _("Work Order"))


def before_job_card_cancel(doc, method=None):
	refuse_cancel("job_card", doc, _("Job Card"))


def refuse_cancel(field, doc, label):
	"""A run's Work Order and Job Card stay: Repost reuses them for the documents it rebuilds."""
	row = row_naming(field, doc.name)
	if row:
		frappe.throw(
			_(
				"{0} {1} belongs to Shift Run {2} and cannot be cancelled: cancel the run's Manufacture "
				"entry or foil transfer instead, then Repost the run"
			).format(label, doc.name, row.parent)
		)
