"""Roll Receipt Variance: our weight against the supplier's for each received roll, and the claim window.

The report is role gated, so Batches are read without the user's own Batch permissions.
"""

import frappe
from frappe import _
from frappe.utils import cint, date_diff, nowdate

from ob_packstation.reports import REPORT_ROLES, ROW_LIMIT, day_range, escape_text

DEFAULT_DAYS = 30

# fieldname, label, fieldtype, width
COLUMNS = (
	("batch", "Batch", "Link", 150),
	("supplier", "Supplier", "Data", 180),
	("loading_slip", "Loading Slip", "Link", 140),
	("received_on", "Received On", "Datetime", 160),
	("supplier_net_kg", "Supplier Net (kg)", "Float", 130),
	("our_net_kg", "Our Net (kg)", "Float", 120),
	("variance_kg", "Variance (kg)", "Float", 110),
	("flagged", "Beyond Tolerance", "Check", 100),
	("claim_by", "Claim By", "Date", 110),
	("days_left", "Days Left", "Int", 90),
	("claim_reported_on", "Claim Reported On", "Date", 130),
)
LINKS = {"batch": "Batch", "loading_slip": "Loading Slip"}


def columns() -> list:
	result = []
	for fieldname, label, fieldtype, width in COLUMNS:
		column = {"fieldname": fieldname, "label": _(label), "fieldtype": fieldtype, "width": width}
		if fieldname in LINKS:
			column["options"] = LINKS[fieldname]
		if fieldtype == "Float":
			column["precision"] = 3
		result.append(column)
	return result


def execute(filters=None):
	filters = frappe._dict(filters or {})
	start, end = day_range(filters, DEFAULT_DAYS)
	conditions = [["received_on", ">=", start], ["received_on", "<", end]]
	if filters.get("supplier"):
		conditions.append(["supplier", "=", filters.supplier])
	if cint(filters.get("open_claims_only")):
		conditions += [
			["receipt_flagged", "=", 1],
			["claim_reported_on", "is", "not set"],
			["claim_by", ">=", nowdate()],
		]
	rows = frappe.get_all(
		"Batch",
		fields=[
			"name as batch",
			"supplier",
			"loading_slip",
			"received_on",
			"supplier_net_kg",
			"our_net_kg",
			"receipt_variance_kg as variance_kg",
			"receipt_flagged as flagged",
			"claim_by",
			"claim_reported_on",
		],
		filters=conditions,
		order_by="received_on desc",
		limit=ROW_LIMIT,
	)
	for row in rows:
		row.days_left = date_diff(row.claim_by, nowdate()) if row.claim_by else None
	message = _("Showing the first {0} rolls; narrow the filters to see the rest").format(ROW_LIMIT)
	return columns(), escape_text(rows, columns()), message if len(rows) == ROW_LIMIT else None


@frappe.whitelist()
def supplier_options() -> list:
	"""Suppliers of received rolls: the filter cannot be a Link, which needs read on Supplier."""
	frappe.only_for(REPORT_ROLES)
	return frappe.get_all(
		"Batch",
		filters=[["received_on", "is", "set"], ["supplier", "is", "set"]],
		pluck="supplier",
		distinct=True,
		order_by="supplier asc",
		limit=ROW_LIMIT,
	)
