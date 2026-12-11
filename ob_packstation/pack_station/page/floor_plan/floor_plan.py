"""Floor Plan page: one live tile per enabled Pack Station that has a position on the floor grid.

All decisions are made here; the page only draws them. Floor X / Floor Y count from 1 (Frappe
stores an empty Int as 0, so 0 means "not placed"). Disabled stations are never returned.
"""

import frappe
from frappe import _
from frappe.utils import flt, now_datetime, time_diff_in_seconds

from ob_packstation import reports
from ob_packstation.productivity import summarise_groups, target_for, targets_by_station
from ob_packstation.reports import (
	ONLINE_MINUTES,
	REPORT_ROLES,
	day_range,
	label,
	online_since,
	operator_names,
	range_conditions,
)
from ob_packstation.shift_run import get_break_gap

HEALTHY = ("connected", "simulated")
# A printer `searching` has not been tested since the station started (a Bluetooth printer is
# only looked for on its first print or Test): not a fault. A scale `searching` is.
UNTESTED_PRINTER = "searching"
STATION_FIELDS = [
	"name",
	"floor_x",
	"floor_y",
	"floor_zone",
	"item",
	"last_seen",
	"scale_state",
	"printer_state",
	"target_pieces_per_hour",
]


def station_state(row, since, now) -> tuple[str, str]:
	"""(state, reason): Offline if not seen for ONLINE_MINUTES (or never), else a device fault, else Online.

	A device that has reported nothing yet (empty state) is not a fault, nor is a printer that is
	not tested yet (Online, with that as the reason)."""
	if not row.last_seen or row.last_seen < since:
		if not row.last_seen:
			return "Offline", _("Never seen")
		minutes = int(time_diff_in_seconds(now, row.last_seen) // 60)
		return "Offline", _("Not seen for {0} minutes").format(minutes)
	if row.scale_state and row.scale_state not in HEALTHY:
		return "Scale fault", _("Scale: {0}").format(row.scale_state)
	if row.printer_state == UNTESTED_PRINTER:
		return "Online", _("Printer not tested yet")
	if row.printer_state and row.printer_state not in HEALTHY:
		return "Printer fault", _("Printer: {0}").format(row.printer_state)
	return "Online", _("Seen in the last {0} minutes, scale and printer fine").format(ONLINE_MINUTES)


def today_conditions(codes) -> list:
	start, end = day_range({}, 1)
	return [*range_conditions(start, end), ["status", "=", "Closed"], ["station", "in", list(codes)]]


def today_counts(codes) -> dict:
	"""{station: (cartons, pieces)} of today's closed cartons, counted by the database (never capped)."""
	rows = frappe.qb.get_query(
		"Carton",
		fields=["station", {"COUNT": "*", "as": "cartons"}, {"SUM": "qty", "as": "pieces"}],
		filters=today_conditions(codes),
		group_by="station",
		ignore_permissions=False,
	).run(as_dict=True)
	return {row.station: (int(row.cartons or 0), int(row.pieces or 0)) for row in rows}


def latest_operators(codes) -> dict:
	"""{station: operator of the carton it closed last today} (one row per station)."""
	latest = {}
	for code in codes:
		rows = frappe.qb.get_query(
			"Carton",
			fields=["operator"],
			filters=today_conditions([code]),
			order_by="closed_at desc",
			limit=1,
			ignore_permissions=False,
		).run(as_dict=True)
		if rows:
			latest[code] = rows[0].operator
	return latest


def today_figures(codes) -> tuple[dict, str | None]:
	"""({station: {operator, cartons, pieces, target, percent}}, note) for today (site timezone).

	Counts come from the database; the operator is the one of the station's latest carton; the
	percent of target uses pieces per active hour per item (one timeline per station, see
	productivity), the target being the item targets weighted by active hours. Active time reads at
	most AGGREGATE_LIMIT cartons, the newest first; the note says when older ones were left out."""
	if not codes:
		return {}, None
	counts = today_counts(codes)
	latest = latest_operators(codes)
	rows, note = reports.aggregate_cartons(
		["station", "item", "qty", "total_weight_grams", "closed_at"], today_conditions(codes)
	)
	gap = get_break_gap()
	targets = targets_by_station(codes)
	names = operator_names([code for code in latest.values() if code])
	per_station = {}
	for (station, item), (summary, _entries) in summarise_groups(rows, lambda row: row.station, gap).items():
		per_station.setdefault(station, []).append((summary, target_for(targets, station, item)))
	figures = {}
	for code in codes:
		rated = [(s, t) for s, t in per_station.get(code, []) if s["pieces_per_hour"] is not None and t]
		hours = sum(s["active_hours"] for s, _t in rated)
		made = sum(s["pieces_per_hour"] * s["active_hours"] for s, _t in rated)
		wanted = sum(t * s["active_hours"] for s, t in rated)
		last = latest.get(code)
		cartons, pieces = counts.get(code, (0, 0))
		figures[code] = {
			"operator": label(last, names.get(last)) if last else None,
			"cartons": cartons,
			"pieces": pieces,
			"percent": flt(made / wanted * 100, 1) if hours > 0 and wanted > 0 else None,
			"target": flt(wanted / hours, 1) if hours > 0 and wanted > 0 else None,
		}
	return figures, note


@frappe.whitelist()
def get_floor_plan() -> dict:
	"""Placed stations (position, state, today's figures) and the enabled stations without a position."""
	frappe.only_for(REPORT_ROLES)
	now, since = now_datetime(), online_since()
	rows = frappe.get_all(
		"Pack Station", fields=STATION_FIELDS, filters={"enabled": 1}, order_by="name asc", limit=0
	)
	placed = [row for row in rows if (row.floor_x or 0) >= 1 and (row.floor_y or 0) >= 1]
	figures, note = today_figures([row.name for row in placed])
	stations = []
	for row in placed:
		state, reason = station_state(row, since, now)
		data = figures[row.name]
		target = data["target"] or flt(row.target_pieces_per_hour) or None
		stations.append(
			{
				"code": row.name,
				"zone": row.floor_zone or "",
				"x": row.floor_x,
				"y": row.floor_y,
				"state": state,
				"reason": reason,
				"operator": data["operator"],
				"cartons": data["cartons"],
				"pieces": data["pieces"],
				"target_pieces_per_hour": target,
				"percent_of_target": data["percent"],
				"item": row.item,
			}
		)
	unplaced = [
		{"code": row.name, "state": station_state(row, since, now)[0]} for row in rows if row not in placed
	]
	return {"stations": stations, "unplaced": unplaced, "generated_at": str(now), "note": note}
