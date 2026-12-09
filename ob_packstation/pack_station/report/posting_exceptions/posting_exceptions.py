"""Posting Exceptions: Failed and Held cartons, why, and a Repost action for managers.

No date range by default: an unresolved failure stays listed however old it is. The stock_status
index bounds the query, and a chosen range (at most MAX_DAYS) narrows it further."""

import frappe
from frappe import _

from ob_packstation.reports import (
	EXCEPTION_STATUSES,
	cartons,
	choice,
	day_range,
	equal_conditions,
	escape_text,
	range_conditions,
)

FIELDS = [
	"name as carton",
	"closed_at",
	"station",
	"item",
	"qty",
	"stock_status",
	"stock_attempts",
	"stock_error",
	"work_order",
	"modified",
]


def execute(filters=None):
	filters = frappe._dict(filters or {})
	status = choice(filters, "stock_status", EXCEPTION_STATUSES)
	conditions = [["stock_status", "in", [status] if status else list(EXCEPTION_STATUSES)]]
	if filters.get("from_date") or filters.get("to_date"):
		conditions += range_conditions(*day_range(filters, 30))
	conditions += equal_conditions(filters, {"station": "station", "item": "item"})
	rows, message = cartons(FIELDS, conditions)
	for row in rows:
		row.repost = row.carton
	return columns(), escape_text(rows, columns()), message


def columns():
	return [
		{"fieldname": "carton", "label": _("Carton"), "fieldtype": "Link", "options": "Carton", "width": 170},
		{"fieldname": "stock_status", "label": _("Stock Status"), "fieldtype": "Data", "width": 100},
		{"fieldname": "stock_error", "label": _("Error"), "fieldtype": "Small Text", "width": 320},
		{"fieldname": "stock_attempts", "label": _("Attempts"), "fieldtype": "Int", "width": 80},
		{"fieldname": "repost", "label": _("Action"), "fieldtype": "Data", "width": 230},
		{"fieldname": "closed_at", "label": _("Closed At"), "fieldtype": "Datetime", "width": 160},
		{"fieldname": "station", "label": _("Station"), "fieldtype": "Data", "width": 90},
		{"fieldname": "item", "label": _("Item"), "fieldtype": "Link", "options": "Item", "width": 150},
		{"fieldname": "qty", "label": _("Pieces"), "fieldtype": "Int", "width": 80},
		{
			"fieldname": "work_order",
			"label": _("Work Order"),
			"fieldtype": "Link",
			"options": "Work Order",
			"width": 150,
		},
		{"fieldname": "modified", "label": _("Last Changed"), "fieldtype": "Datetime", "width": 160},
	]
