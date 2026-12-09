"""Station Health: when each station last called the server, and what it reported then.

Online means enabled and seen in the last ONLINE_MINUTES minutes, as on the Stations Online card."""

import frappe
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils import add_days, get_datetime, getdate, now_datetime

from ob_packstation import reports
from ob_packstation.reports import escape_text, online_since

FIELDS = [
	"name as station",
	"enabled",
	"item",
	"last_seen",
	"sync_pending",
	"scale_state",
	"printer_state",
	"software_version",
]


def execute(filters=None):
	"""One row per station. The report's roles gate it: Pack Station Users may run it although they
	cannot open Pack Station records, so stations are read without the doctype permission."""
	stations = frappe.qb.get_query(
		"Pack Station", fields=FIELDS, order_by="name asc", limit=reports.ROW_LIMIT + 1
	).run(as_dict=True)
	if not stations:
		return columns(), []
	message = None
	if len(stations) > reports.ROW_LIMIT:
		stations = stations[: reports.ROW_LIMIT]
		message = _("Showing the first {0} stations").format(reports.ROW_LIMIT)
	now = now_datetime()
	since = online_since()
	today = cartons_today()
	for row in stations:
		seen = get_datetime(row.last_seen) if row.last_seen else None
		row.minutes_since_seen = round((now - seen).total_seconds() / 60, 1) if seen else None
		row.online = int(bool(row.enabled and seen and seen >= since))
		row.cartons_today = today.get(row.station, 0)
	return columns(), escape_text(stations, columns()), message


def cartons_today() -> dict:
	"""Closed cartons per station since midnight in the site timezone (uses the closed_at index)."""
	carton = frappe.qb.DocType("Carton")
	start = get_datetime(getdate())
	rows = (
		frappe.qb.from_(carton)
		.select(carton.station, Count("*"))
		.where(
			(carton.closed_at >= start)
			& (carton.closed_at < get_datetime(add_days(start, 1)))
			& (carton.status == "Closed")
		)
		.groupby(carton.station)
	).run()
	return dict(rows)


def columns():
	return [
		{"fieldname": "station", "label": _("Station"), "fieldtype": "Data", "width": 100},
		{"fieldname": "enabled", "label": _("Enabled"), "fieldtype": "Check", "width": 80},
		{"fieldname": "online", "label": _("Online"), "fieldtype": "Check", "width": 80},
		{"fieldname": "last_seen", "label": _("Last Seen"), "fieldtype": "Datetime", "width": 160},
		{
			"fieldname": "minutes_since_seen",
			"label": _("Minutes Since Seen"),
			"fieldtype": "Float",
			"precision": 1,
			"width": 140,
		},
		{"fieldname": "sync_pending", "label": _("Waiting to Sync"), "fieldtype": "Int", "width": 120},
		{"fieldname": "scale_state", "label": _("Scale"), "fieldtype": "Data", "width": 110},
		{"fieldname": "printer_state", "label": _("Printer"), "fieldtype": "Data", "width": 110},
		{"fieldname": "software_version", "label": _("Version"), "fieldtype": "Data", "width": 100},
		{"fieldname": "cartons_today", "label": _("Cartons Today"), "fieldtype": "Int", "width": 110},
		{
			"fieldname": "item",
			"label": _("Default Item"),
			"fieldtype": "Link",
			"options": "Item",
			"width": 150,
		},
	]
