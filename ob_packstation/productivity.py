"""Productivity by Station and by Operator: pieces per active hour against a target.

Output is measured from closed Cartons (station, item, operator, qty, weight, closed_at). Active
time is a convention, not a clock (spec Decision 3): for one station (or operator) and calendar
day (site timezone) the carton times of all items are sorted; a gap longer than the break gap is
a break and is not counted, a gap at or below it is; active hours are the counted gaps plus one
average counted gap for the first carton. Each counted gap is credited to the item of the carton
that ends it (the first carton's average to its item), so the per-item rows add up to the
station's or operator's time and interleaved items never count the same minutes twice. Days are
computed one by one and summed, so a break across midnight is never counted. Queries run with the
session user's permissions through reports.aggregate_cartons (newest first, with a note when cut).
"""

from itertools import pairwise

import frappe
from frappe import _
from frappe.utils import flt

from ob_packstation import reports
from ob_packstation.reports import (
	REPORT_ROLES,
	ROW_LIMIT,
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
		for seconds in ((later - earlier).total_seconds() for earlier, later in pairwise(moments))
		if seconds <= limit
	]
	if not counted:
		return 0.0
	return (sum(counted) + sum(counted) / len(counted)) / 3600


def credited_hours(timeline, gap_minutes) -> dict:
	"""{item: active hours} of one timeline: the (closed_at, item) of one station or operator on one day.

	The timeline holds every item, so time is never counted twice: each carton after the first is
	credited the gap before it when that gap is counted (at most `gap_minutes`), and the first carton
	the average counted gap. The values add up to active_hours of the same times. An item whose
	cartons got no counted time is absent."""
	ordered = sorted(timeline, key=lambda entry: entry[0])
	limit = gap_minutes * 60
	credit = {}
	counted = []
	for (earlier, _item), (later, item) in pairwise(ordered):
		seconds = (later - earlier).total_seconds()
		if seconds <= limit:
			counted.append(seconds)
			credit[item] = credit.get(item, 0) + seconds
	if not counted:
		return {}
	first_item = ordered[0][1]
	credit[first_item] = credit.get(first_item, 0) + sum(counted) / len(counted)
	return {item: seconds / 3600 for item, seconds in credit.items()}


def summarise_groups(rows, key_of, gap_minutes) -> dict:
	"""{(key, item): (summary, entries)} for rows of closed cartons; entries are
	(day, closed_at, pieces, grams, station).

	Active time comes from one timeline per (key, day) over all items (credited_hours), so a
	station or operator switching items is never credited the same minutes twice; days are computed
	one by one and summed, so a break across midnight is never counted. The rate uses only the
	pieces of the days on which the item got active time: a lone carton adds its pieces to the
	totals but no time, so it must not inflate the rate."""
	groups = {}
	timelines = {}
	for row in rows:
		moment = row.closed_at
		if not moment:
			continue
		key = key_of(row)
		entry = (moment.date(), moment, row.qty or 0, row.total_weight_grams or 0, row.station)
		groups.setdefault((key, row.item), []).append(entry)
		timelines.setdefault((key, moment.date()), []).append((moment, row.item))
	hours = {}
	rated_days = set()
	for (key, day), timeline in timelines.items():
		for item, item_hours in credited_hours(timeline, gap_minutes).items():
			if item_hours > 0:
				hours[(key, item)] = hours.get((key, item), 0.0) + item_hours
				rated_days.add((key, item, day))
	result = {}
	for (key, item), entries in groups.items():
		total_hours = hours.get((key, item), 0.0)
		rated_pieces = sum(entry[2] for entry in entries if (key, item, entry[0]) in rated_days)
		summary = {
			"cartons": len(entries),
			"pieces": sum(entry[2] for entry in entries),
			"net_kg": flt(sum(entry[3] for entry in entries) / 1000, 3),
			"active_hours": flt(total_hours, 2),
			"pieces_per_hour": flt(rated_pieces / total_hours, 1) if total_hours > 0 else None,
		}
		result[(key, item)] = (summary, entries)
	return result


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
	conditions = [*range_conditions(start, end), ["status", "=", "Closed"]]
	for name in ("station", "item") + (("operator",) if with_operator else ()):
		if filters.get(name):
			conditions.append([name, "=", filters[name]])
	if filters.get("line"):
		on_line = frappe.get_all("Pack Station", pluck="name", filters={"workstation": filters["line"]}, limit=0)
		conditions.append(["station", "in", on_line or [""]])
	return reports.aggregate_cartons(FIELDS, conditions)


def footer(gap_minutes, truncated) -> str:
	message = _(
		"Active time is worked out from the closing times of the cartons: for each station or operator "
		"and day, a gap between two cartons of up to {0} minutes (the break gap in Pack Station "
		"Settings) counts as work and a longer gap is a break; the first carton of a day counts as one "
		"average gap. Each gap counts for the item of the carton that ends it, so the item rows add up "
		"to the station's or operator's time. Days with a single carton add pieces but no active time, "
		"and are left out of pieces per hour. The figures are indicative."
	).format(gap_minutes)
	return f"{message} {truncated}" if truncated else message


def common_columns(first) -> list:
	return [
		*first,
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
	for (station, item), (summary, _entries) in sorted(summarise_groups(rows, lambda row: row.station, gap).items()):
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
	groups = summarise_groups(rows, lambda row: row.operator or NO_OPERATOR, gap)
	for (operator, item), (summary, entries) in sorted(groups.items()):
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
