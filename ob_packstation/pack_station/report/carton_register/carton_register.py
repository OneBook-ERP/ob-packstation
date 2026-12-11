"""Carton Register: every carton closed in a date range, with its label and stock status."""

import frappe
from frappe import _
from frappe.utils import cint

from ob_packstation.reports import (
	LABEL_STATUSES,
	STOCK_STATUSES,
	cartons,
	choice,
	day_range,
	equal_conditions,
	escape_text,
	range_conditions,
)

DEFAULT_DAYS = 7
FIELDS = [
	"name as carton",
	"closed_at",
	"station",
	"item",
	"operator",
	"status",
	"pack_count",
	"qty",
	"total_weight_grams",
	"gross_weight_grams",
	"box_weighed",
	"box_override",
	"override_reason",
	"override_supervisor",
	"is_partial",
	"label_status",
	"stock_status",
	"stock_entry",
	"work_order",
]


def execute(filters=None):
	filters = frappe._dict(filters or {})
	start, end = day_range(filters, DEFAULT_DAYS)
	choice(filters, "stock_status", STOCK_STATUSES)
	choice(filters, "label_status", LABEL_STATUSES)
	conditions = range_conditions(start, end) + equal_conditions(
		filters,
		{
			"station": "station",
			"item": "item",
			"operator": "operator",
			"stock_status": "stock_status",
			"label_status": "label_status",
		},
	)
	if cint(filters.get("box_override")):
		conditions.append(["box_override", "=", 1])
	rows, message = cartons(FIELDS, conditions)
	return columns(), escape_text(rows, columns()), message


def columns():
	return [
		{"fieldname": "carton", "label": _("Carton"), "fieldtype": "Link", "options": "Carton", "width": 170},
		{"fieldname": "closed_at", "label": _("Closed At"), "fieldtype": "Datetime", "width": 160},
		{"fieldname": "station", "label": _("Station"), "fieldtype": "Data", "width": 90},
		{"fieldname": "item", "label": _("Item"), "fieldtype": "Link", "options": "Item", "width": 150},
		{"fieldname": "operator", "label": _("Operator"), "fieldtype": "Data", "width": 110},
		{"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 80},
		{"fieldname": "pack_count", "label": _("Packs"), "fieldtype": "Int", "width": 70},
		{"fieldname": "qty", "label": _("Pieces"), "fieldtype": "Int", "width": 80},
		{"fieldname": "total_weight_grams", "label": _("Net (g)"), "fieldtype": "Int", "width": 100},
		{"fieldname": "gross_weight_grams", "label": _("Gross (g)"), "fieldtype": "Int", "width": 100},
		{"fieldname": "box_weighed", "label": _("Box Weighed"), "fieldtype": "Check", "width": 90},
		{"fieldname": "box_override", "label": _("Box Override"), "fieldtype": "Check", "width": 90},
		{"fieldname": "override_reason", "label": _("Override Reason"), "fieldtype": "Small Text", "width": 200},
		{"fieldname": "override_supervisor", "label": _("Override By"), "fieldtype": "Data", "width": 110},
		{"fieldname": "is_partial", "label": _("Partial"), "fieldtype": "Check", "width": 70},
		{"fieldname": "label_status", "label": _("Label"), "fieldtype": "Data", "width": 90},
		{"fieldname": "stock_status", "label": _("Stock Status"), "fieldtype": "Data", "width": 110},
		{
			"fieldname": "stock_entry",
			"label": _("Stock Entry"),
			"fieldtype": "Link",
			"options": "Stock Entry",
			"width": 150,
		},
		{
			"fieldname": "work_order",
			"label": _("Work Order"),
			"fieldtype": "Link",
			"options": "Work Order",
			"width": 150,
		},
	]
