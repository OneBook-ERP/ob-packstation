"""Station Downtime: when stations were offline or had a scale or printer fault (Station Status Log).

Rows are clipped to the chosen days (whole days in the site timezone); a row that is still open
counts until now, and nothing after now is counted. Online rows are not downtime (they only bound
the Offline rows) and a Scale or Printer row is downtime unless the device was healthy
(connected, or simulated) or the printer was only untested (`untested`, or `searching` in rows
written before that word: a Bluetooth printer is looked for only on its first print or Test). A
Scale or Printer row shorter than GRACE_SECONDS is not shown either: a station reports passing
states for a few seconds after every restart. The first rows are one Total row per station with
the minutes by kind; the kinds can overlap in time, so the total is their sum, not the time the
station was unusable.
"""

import frappe
from frappe import _
from frappe.utils import flt, get_datetime, now_datetime

from ob_packstation.reports import REPORT_ROLES, ROW_LIMIT, choice, day_range, escape_text
from ob_packstation.status_log import UNTESTED

KINDS = ("Offline", "Scale", "Printer")
HEALTHY_STATES = ("connected", "simulated")
UNTESTED_PRINTER_STATES = (UNTESTED, "searching")
GRACE_SECONDS = 60
DEFAULT_DAYS = 7
TOTAL = "Total"
LOG = "Station Status Log"
KIND_FIELDS = {"Offline": "offline_minutes", "Scale": "scale_minutes", "Printer": "printer_minutes"}


def columns() -> list:
	minutes = {"fieldtype": "Float", "precision": 2, "width": 100}
	return [
		{"fieldname": "station", "label": _("Station"), "fieldtype": "Data", "width": 100},
		{"fieldname": "kind", "label": _("Kind"), "fieldtype": "Data", "width": 80},
		{"fieldname": "state", "label": _("State"), "fieldtype": "Data", "width": 110},
		{"fieldname": "from_time", "label": _("From"), "fieldtype": "Datetime", "width": 160},
		{"fieldname": "to_time", "label": _("To"), "fieldtype": "Datetime", "width": 160},
		{"fieldname": "minutes", "label": _("Minutes"), **minutes},
		{"fieldname": "offline_minutes", "label": _("Offline Minutes"), **minutes},
		{"fieldname": "scale_minutes", "label": _("Scale Minutes"), **minutes},
		{"fieldname": "printer_minutes", "label": _("Printer Minutes"), **minutes},
	]


def footer(truncated) -> str:
	message = _(
		"Rows are cut to the chosen days and a row that is still open counts until now. Online time is not "
		"downtime; a scale or printer counts as down unless it reported connected or simulated, a printer "
		"that is not tested yet is not down, and a scale or printer state that lasted under a minute is "
		"left out. The Total "
		"row of a station adds the minutes of its kinds, which can overlap in time."
	)
	return f"{message} {truncated}" if truncated else message


def clipped_rows(start, end, filters, now) -> tuple[list, str | None]:
	"""Downtime rows of the range as dicts, clipped to [start, min(end, now)), ordered by station and start."""
	end = min(end, now)
	kinds = [filters["kind"]] if filters.get("kind") else list(KINDS)
	conditions = [["status_kind", "in", kinds], ["started_at", "<", end]]
	if filters.get("station"):
		conditions.append(["station", "=", filters["station"]])
	found = frappe.get_list(
		LOG,
		fields=["station", "status_kind", "state", "started_at", "ended_at"],
		filters=conditions,
		or_filters=[["ended_at", "is", "not set"], ["ended_at", ">", start]],
		order_by="station asc, started_at asc",
		limit=ROW_LIMIT + 1,
	)
	truncated = None
	if len(found) > ROW_LIMIT:
		found = found[:ROW_LIMIT]
		truncated = _("Showing the first {0} rows; narrow the filters to see the rest").format(ROW_LIMIT)
	rows = []
	for row in found:
		if not is_downtime(row, now):
			continue
		begin = max(get_datetime(row.started_at), start)
		finish = min(get_datetime(row.ended_at) if row.ended_at else end, end)
		minutes = flt((finish - begin).total_seconds() / 60, 2)
		if minutes <= 0:
			continue
		rows.append(
			{
				"station": row.station,
				"kind": row.status_kind,
				"state": row.state or row.status_kind,
				"from_time": begin,
				"to_time": finish,
				"minutes": minutes,
			}
		)
	return rows, truncated


def is_downtime(row, now) -> bool:
	"""Offline always; a device row unless healthy, an untested printer, or shorter than the grace."""
	if row.status_kind == "Offline":
		return True
	if row.state in HEALTHY_STATES or (row.status_kind == "Printer" and row.state in UNTESTED_PRINTER_STATES):
		return False
	ended = get_datetime(row.ended_at) if row.ended_at else now
	return (ended - get_datetime(row.started_at)).total_seconds() >= GRACE_SECONDS


def total_rows(rows) -> list:
	totals = {}
	for row in rows:
		total = totals.setdefault(
			row["station"],
			{
				"station": row["station"],
				"kind": None,
				"state": TOTAL,
				"from_time": None,
				"to_time": None,
				"minutes": 0,
				**dict.fromkeys(KIND_FIELDS.values(), 0),
			},
		)
		total[KIND_FIELDS[row["kind"]]] = flt(total[KIND_FIELDS[row["kind"]]] + row["minutes"], 2)
		total["minutes"] = flt(total["minutes"] + row["minutes"], 2)
	return [totals[station] for station in sorted(totals)]


def execute(filters=None):
	filters = frappe._dict(filters or {})
	frappe.only_for(REPORT_ROLES)
	start, end = day_range(filters, DEFAULT_DAYS)
	choice(filters, "kind", KINDS)
	rows, truncated = clipped_rows(start, end, filters, now_datetime())
	data = total_rows(rows) + rows
	return columns(), escape_text(data, columns()), footer(truncated)


@frappe.whitelist()
def filter_options() -> dict:
	"""Choices for the station filter (an Autocomplete field: a Pack Station User cannot read stations)."""
	frappe.only_for(REPORT_ROLES)
	return {"stations": frappe.get_all("Pack Station", pluck="name", order_by="name asc", limit=ROW_LIMIT)}
