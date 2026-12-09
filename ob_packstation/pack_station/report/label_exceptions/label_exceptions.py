"""Label Exceptions: cartons whose label was skipped, who skipped it and why."""

import frappe
from frappe import _

from ob_packstation.reports import (
	cartons,
	day_range,
	equal_conditions,
	escape_text,
	operator_names,
	range_conditions,
)

# Today and the 30 days before: the same window as the Labels Skipped card (Frappe's "last 30 days").
DEFAULT_DAYS = 31
FIELDS = [
	"name as carton",
	"closed_at",
	"station",
	"item",
	"operator",
	"label_skipped_by",
	"label_skip_reason",
	"reprint_count",
]


def execute(filters=None):
	filters = frappe._dict(filters or {})
	conditions = [["label_status", "=", "Skipped"], *range_conditions(*day_range(filters, DEFAULT_DAYS))]
	conditions += equal_conditions(filters, {"station": "station", "skipped_by": "label_skipped_by"})
	rows, message = cartons(FIELDS, conditions)
	names = operator_names(row.label_skipped_by for row in rows)
	for row in rows:
		row.skipped_by_name = names.get(row.label_skipped_by)
	return columns(), escape_text(rows, columns()), message


def columns():
	return [
		{"fieldname": "carton", "label": _("Carton"), "fieldtype": "Link", "options": "Carton", "width": 170},
		{"fieldname": "closed_at", "label": _("Closed At"), "fieldtype": "Datetime", "width": 160},
		{"fieldname": "station", "label": _("Station"), "fieldtype": "Data", "width": 90},
		{"fieldname": "label_skipped_by", "label": _("Skipped By"), "fieldtype": "Data", "width": 110},
		{"fieldname": "skipped_by_name", "label": _("Skipped By Name"), "fieldtype": "Data", "width": 150},
		{"fieldname": "label_skip_reason", "label": _("Reason"), "fieldtype": "Small Text", "width": 280},
		{"fieldname": "operator", "label": _("Packed By"), "fieldtype": "Data", "width": 110},
		{"fieldname": "item", "label": _("Item"), "fieldtype": "Link", "options": "Item", "width": 150},
		{"fieldname": "reprint_count", "label": _("Reprints"), "fieldtype": "Int", "width": 80},
	]
