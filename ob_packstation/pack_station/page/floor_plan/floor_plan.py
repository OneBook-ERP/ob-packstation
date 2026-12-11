"""Floor Plan page: one live tile per enabled Pack Station that has a position on the floor grid.

All decisions are made here; the page only draws them. Floor X / Floor Y count from 1 (Frappe
stores an empty Int as 0, so 0 means "not placed"). Disabled stations are never returned.
"""

import frappe
from frappe import _
from frappe.utils import flt, now_datetime, time_diff_in_seconds

from ob_packstation.productivity import (
	group_cartons,
	summarise,
	target_for,
	targets_by_station,
)
from ob_packstation.reports import (
	ONLINE_MINUTES,
	REPORT_ROLES,
	cartons,
	day_range,
	label,
	online_since,
	operator_names,
	range_conditions,
)
from ob_packstation.shift_run import get_break_gap

HEALTHY = ("connected", "simulated")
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

	A device that has reported nothing yet (empty state) is not a fault."""
	if not row.last_seen or row.last_seen < since:
		if not row.last_seen:
			return "Offline", _("Never seen")
		minutes = int(time_diff_in_seconds(now, row.last_seen) // 60)
		return "Offline", _("Not seen for {0} minutes").format(minutes)
	if row.scale_state and row.scale_state not in HEALTHY:
		return "Scale fault", _("Scale: {0}").format(row.scale_state)
	if row.printer_state and row.printer_state not in HEALTHY:
		return "Printer fault", _("Printer: {0}").format(row.printer_state)
	return "Online", _("Seen in the last {0} minutes, scale and printer fine").format(ONLINE_MINUTES)


def today_figures(codes) -> dict:
	"""{station: {operator, cartons, pieces, target, percent}; the target is the item targets weighted by active hours} from today's closed cartons (site timezone)."""
	if not codes:
		return {}
	start, end = day_range({}, 1)
	rows, _truncated = cartons(
		["station", "item", "operator", "qty", "total_weight_grams", "closed_at"],
		range_conditions(start, end) + [["status", "=", "Closed"], ["station", "in", list(codes)]],
		order_by="closed_at asc",
	)
	gap = get_break_gap()
	targets = targets_by_station(codes)
	names = operator_names([row.operator for row in rows])
	figures = {}
	for code in codes:
		mine = [row for row in rows if row.station == code]
		last = mine[-1].operator if mine else None
		per_item = []
		for (_station, item), entries in group_cartons(mine, lambda row: row.station).items():
			summary = summarise(entries, gap)
			per_item.append((summary, target_for(targets, code, item)))
		hours = sum(s["active_hours"] for s, t in per_item if s["pieces_per_hour"] is not None and t)
		rated = sum(s["pieces_per_hour"] * s["active_hours"] for s, t in per_item if s["pieces_per_hour"] is not None and t)
		wanted = sum(t * s["active_hours"] for s, t in per_item if s["pieces_per_hour"] is not None and t)
		figures[code] = {
			"operator": label(last, names.get(last)) if last else None,
			"cartons": len(mine),
			"pieces": sum(row.qty or 0 for row in mine),
			"percent": flt(rated / wanted * 100, 1) if hours > 0 and wanted > 0 else None,
			"target": flt(wanted / hours, 1) if hours > 0 and wanted > 0 else None,
		}
	return figures


@frappe.whitelist()
def get_floor_plan() -> dict:
	"""Placed stations (position, state, today's figures) and the enabled stations without a position."""
	frappe.only_for(REPORT_ROLES)
	now, since = now_datetime(), online_since()
	rows = frappe.get_all(
		"Pack Station", fields=STATION_FIELDS, filters={"enabled": 1}, order_by="name asc", limit=0
	)
	placed = [row for row in rows if (row.floor_x or 0) >= 1 and (row.floor_y or 0) >= 1]
	figures = today_figures([row.name for row in placed])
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
		{"code": row.name, "state": station_state(row, since, now)[0]}
		for row in rows
		if row not in placed
	]
	return {"stations": stations, "unplaced": unplaced, "generated_at": str(now)}
