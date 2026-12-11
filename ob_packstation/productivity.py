"""Productivity by Station and by Operator: pieces per active hour against a target.

Output is measured from closed Cartons (station, item, operator, qty, weight, closed_at). Active
time is a convention, not a clock: for one station (or operator), item and calendar day (site
timezone) the carton times are sorted; a gap longer than the break gap is a break and is not
counted, a gap at or below it is; active hours are the counted gaps plus one average counted gap
for the first carton. Days are computed one by one and summed, so a break across midnight is
never counted. Queries run with the session user's permissions through reports.cartons.
"""

import frappe
from frappe import _
from frappe.utils import flt

from ob_packstation.reports import (
	REPORT_ROLES,
	ROW_LIMIT,
	cartons,
	day_range,
	escape_text,
	label,
	operator_names,
	range_conditions,
)
from ob_packstation.shift_run import get_break_gap
from ob_packstation.stock_posting import MANAGER_ROLES

DEFAULT_DAYS = 7
NO_OPERATOR = "No operator"
FIELDS = ["station", "item", "operator", "qty", "total_weight_grams", "closed_at"]


def active_hours(timestamps, gap_minutes) -> float:
	"""Active hours of one carton sequence: counted gaps plus one average counted gap, else 0.0.

	A gap of at most `gap_minutes` is counted; a longer one is a break. Fewer than two timestamps,
	or no counted gap at all (nothing to average), give 0.0."""
	moments = sorted(timestamps)
	if len(moments) < 2:
		return 0.0
	limit = gap_minutes * 60
	counted = [
		seconds
		for seconds in ((later - earlier).total_seconds() for earlier, later in zip(moments, moments[1:]))
		if seconds <= limit
	]
	if not counted:
		return 0.0
	return (sum(counted) + sum(counted) / len(counted)) / 3600


def group_cartons(rows, key_of) -> dict:
	"""{(key, item): [(day, closed_at, pieces, grams, station)]} for rows of closed cartons."""
	groups = {}
	for row in rows:
		moment = row.closed_at
		if not moment:
			continue
		groups.setdefault((key_of(row), row.item), []).append(
			(moment.date(), moment, row.qty or 0, row.total_weight_grams or 0, row.station)
		)
	return groups


def summarise(entries, gap_minutes) -> dict:
	"""Totals of one (key, item) group: per day active hours first, then summed.

	The rate uses only the pieces of days that have active time: a day with a single carton adds
	its pieces to the totals but no time, so it must not inflate the rate."""
	by_day = {}
	for entry in entries:
		by_day.setdefault(entry[0], []).append(entry)
	hours = 0.0
	rated_pieces = 0
	for day_entries in by_day.values():
		day_hours = active_hours([entry[1] for entry in day_entries], gap_minutes)
		if day_hours > 0:
			hours += day_hours
			rated_pieces += sum(entry[2] for entry in day_entries)
	return {
		"cartons": len(entries),
		"pieces": sum(entry[2] for entry in entries),
		"net_kg": flt(sum(entry[3] for entry in entries) / 1000, 3),
		"active_hours": flt(hours, 2),
		"pieces_per_hour": flt(rated_pieces / hours, 1) if hours > 0 else None,
	}


def targets_by_station(stations) -> dict:
	"""{station: {"header": (item, target), "items": {item: target}}}."""
	stations = [name for name in set(stations) if name]
	if not stations:
		return {}
	result = {}
	for row in frappe.get_all(
		"Pack Station",
		fields=["name", "item", "target_pieces_per_hour"],
		filters={"name": ["in", stations]},
		limit=0,
	):
		result[row.name] = {"header": (row.item, row.target_pieces_per_hour), "items": {}}
	for row in frappe.get_all(
		"Pack Station Item",
		fields=["parent", "item", "target_pieces_per_hour"],
		filters={"parenttype": "Pack Station", "parent": ["in", stations]},
		limit=0,
	):
		if row.parent in result:
			result[row.parent]["items"][row.item] = row.target_pieces_per_hour
	return result


def target_for(targets, station, item) -> float | None:
	"""The station's item row target, else the header target for the header item, else None."""
	data = targets.get(station)
	if not data:
		return None
	value = data["items"].get(item)
	if not flt(value) and data["header"][0] == item:
		value = data["header"][1]
	return flt(value) if flt(value) > 0 else None


def percent(rate, target) -> float | None:
	return flt(rate / target * 100, 1) if rate is not None and target else None


def query(filters, with_operator=False):
	"""The closed cartons of the range that match the filters (the line filter selects its stations)."""
	start, end = day_range(filters, DEFAULT_DAYS)
	conditions = range_conditions(start, end) + [["status", "=", "Closed"]]
	for name in ("station", "item") + (("operator",) if with_operator else ()):
		if filters.get(name):
			conditions.append([name, "=", filters[name]])
	if filters.get("line"):
		on_line = frappe.get_all("Pack Station", pluck="name", filters={"workstation": filters["line"]}, limit=0)
		conditions.append(["station", "in", on_line or [""]])
	return cartons(FIELDS, conditions)


def footer(gap_minutes, truncated) -> str:
	message = _(
		"Active time is worked out from the closing times of the cartons: for each station or operator, "
		"item and day, a gap between two cartons of up to {0} minutes (the break gap in Pack Station "
		"Settings) counts as work and a longer gap is a break; the first carton of a day counts as one "
		"average gap. Days with a single carton add pieces but no active time, and are left out of "
		"pieces per hour. The figures are indicative."
	).format(gap_minutes)
	return f"{message} {truncated}" if truncated else message


def common_columns(first) -> list:
	return first + [
		{"fieldname": "item", "label": _("Item"), "fieldtype": "Link", "options": "Item", "width": 150},
		{"fieldname": "cartons", "label": _("Cartons"), "fieldtype": "Int", "width": 80},
		{"fieldname": "pieces", "label": _("Pieces"), "fieldtype": "Int", "width": 90},
		{"fieldname": "net_kg", "label": _("Net kg"), "fieldtype": "Float", "precision": 3, "width": 90},
		{"fieldname": "active_hours", "label": _("Active Hours"), "fieldtype": "Float", "precision": 2, "width": 100},
		{"fieldname": "pieces_per_hour", "label": _("Pieces / Hour"), "fieldtype": "Float", "precision": 1, "width": 100},
		{"fieldname": "target_per_hour", "label": _("Target / Hour"), "fieldtype": "Float", "precision": 1, "width": 100},
		{"fieldname": "percent_of_target", "label": _("% of Target"), "fieldtype": "Percent", "precision": 1, "width": 100},
	]


def station_columns() -> list:
	return common_columns([{"fieldname": "station", "label": _("Station"), "fieldtype": "Data", "width": 100}])


def operator_columns() -> list:
	return common_columns(
		[
			{"fieldname": "operator", "label": _("Operator"), "fieldtype": "Data", "width": 110},
			{"fieldname": "operator_name", "label": _("Name"), "fieldtype": "Data", "width": 160},
			{"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 130},
		]
	)


def station_report(filters=None):
	filters = frappe._dict(filters or {})
	frappe.only_for(REPORT_ROLES)
	rows, truncated = query(filters)
	gap = get_break_gap()
	targets = targets_by_station(row.station for row in rows)
	result = []
	for (station, item), entries in sorted(group_cartons(rows, lambda row: row.station).items()):
		summary = summarise(entries, gap)
		target = target_for(targets, station, item)
		result.append(
			{
				"station": station,
				"item": item,
				**summary,
				"target_per_hour": target,
				"percent_of_target": percent(summary["pieces_per_hour"], target),
			}
		)
	return station_columns(), escape_text(result, station_columns()), footer(gap, truncated)


def operator_report(filters=None):
	filters = frappe._dict(filters or {})
	frappe.only_for(MANAGER_ROLES)
	rows, truncated = query(filters, with_operator=True)
	gap = get_break_gap()
	targets = targets_by_station(row.station for row in rows)
	codes = [row.operator for row in rows if row.operator]
	names = operator_names(codes)
	employees = {}
	if codes:
		employees = dict(
			frappe.get_all(
				"Pack Operator",
				fields=["name", "employee"],
				filters={"name": ["in", list(set(codes))]},
				as_list=True,
			)
		)
	result = []
	groups = group_cartons(rows, lambda row: row.operator or NO_OPERATOR)
	for (operator, item), entries in sorted(groups.items()):
		summary = summarise(entries, gap)
		target = operator_target(targets, entries, item)
		real = operator != NO_OPERATOR
		result.append(
			{
				"operator": operator,
				"operator_name": names.get(operator) if real else None,
				"employee": employees.get(operator) or None,
				"item": item,
				**summary,
				"target_per_hour": target,
				"percent_of_target": percent(summary["pieces_per_hour"], target),
			}
		)
	return operator_columns(), escape_text(result, operator_columns()), footer(gap, truncated)


def operator_target(targets, entries, item) -> float | None:
	"""Pieces-weighted mean of the targets of the stations the operator packed the item on; none
	when any of those stations has no target for it (the figure would compare unlike things)."""
	weight = total = 0.0
	for station in {entry[4] for entry in entries}:
		target = target_for(targets, station, item)
		if target is None:
			return None
		pieces = sum(entry[2] for entry in entries if entry[4] == station) or 1
		weight += pieces
		total += pieces * target
	return flt(total / weight, 1) if weight else None


@frappe.whitelist()
def filter_options() -> dict:
	"""Choices for the station, line and item filters (Autocomplete fields: see reports.filter_options)."""
	frappe.only_for(REPORT_ROLES)
	stations = frappe.get_all("Pack Station", fields=["name", "workstation"], order_by="name asc", limit=ROW_LIMIT)
	codes = set(frappe.get_all("Pack Station", pluck="item", filters={"item": ["is", "set"]}))
	codes.update(
		frappe.get_all(
			"Pack Station Item", pluck="item", filters={"parenttype": "Pack Station", "item": ["is", "set"]}
		)
	)
	names = {}
	if codes:
		names = dict(
			frappe.get_all(
				"Item", fields=["name", "item_name"], filters={"name": ["in", list(codes)]}, as_list=True
			)
		)
	return {
		"stations": [row.name for row in stations],
		"lines": sorted({row.workstation for row in stations if row.workstation}),
		"items": [{"value": code, "label": label(code, names.get(code))} for code in sorted(codes)],
	}


@frappe.whitelist()
def operator_filter_options() -> list:
	"""Choices for the operator filter; manager roles only, like the report."""
	frappe.only_for(MANAGER_ROLES)
	return [
		{"value": row.name, "label": label(row.name, row.full_name)}
		for row in frappe.get_all("Pack Operator", fields=["name", "full_name"], order_by="name asc", limit=ROW_LIMIT)
	]
