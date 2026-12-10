"""Material Balance: the script report's query, its filter choices and the scrap number card.

Scrap is input minus output, so it includes containers not yet packed and rejects. Queries are
built with `frappe.qb` (values are parameters); Shift Runs are read with the session user's
permissions; dates are whole days in the site timezone, in which Frappe stores Date and Datetime
values; results stop at ROW_LIMIT runs.
"""

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import add_days, flt, getdate, nowdate

from ob_packstation.reports import REPORT_ROLES, ROW_LIMIT, day_range, escape_text, label
from ob_packstation.shift_run import get_io_ratio

RUN = "Shift Run"
# Runs with an input kg that the supervisor closed (an Open run has no input yet).
BALANCED_STATUSES = ("Closed", "Posting", "Posted", "Failed")
DEFAULT_DAYS = 7
PRECISION = 3
RUN_FIELDS = ["name", "shift_date", "shift", "line", "input_kg"]


def execute(filters=None):
	filters = frappe._dict(filters or {})
	frappe.only_for(REPORT_ROLES)
	start, end = day_range(filters, DEFAULT_DAYS)
	conditions = [
		["status", "in", BALANCED_STATUSES],
		["input_kg", ">", 0],
		["shift_date", ">=", start.date()],
		["shift_date", "<", end.date()],
	]
	for field in ("line", "shift"):
		if filters.get(field):
			conditions.append([field, "=", filters[field]])
	runs = frappe.qb.get_query(
		RUN,
		fields=RUN_FIELDS,
		filters=conditions,
		order_by="shift_date desc, shift asc, line asc, name asc",
		limit=ROW_LIMIT + 1,
		ignore_permissions=False,
	).run(as_dict=True)
	truncated = len(runs) > ROW_LIMIT
	rows = balance_rows(runs[:ROW_LIMIT], filters.get("item"))
	message = _(
		"Scrap is input minus output: it includes containers not yet packed and rejects, not only waste."
	)
	if truncated:
		message += " " + _("Showing the first {0} shift runs; narrow the filters to see the rest").format(
			ROW_LIMIT
		)
	return columns(), escape_text(rows, columns()), message


def balance_rows(runs, item=None) -> list:
	"""One row per item of each run: that item's allocated input against its weighed output."""
	if not runs:
		return []
	by_run = {run.name: run for run in runs}
	item_rows = frappe.get_all(
		"Shift Run Item",
		fields=["parent", "item", "net_kg", "input_kg_allocated", "idx"],
		filters={"parenttype": RUN, "parent": ["in", list(by_run)]},
		order_by="parent asc, idx asc",
		limit=0,
	)
	grouped = {}
	for row in item_rows:
		grouped.setdefault(row.parent, []).append(row)
	rows = []
	for run in runs:
		items = [row for row in grouped.get(run.name, []) if flt(row.net_kg) > 0]
		shares = allocated_input(run, items)
		for row in items:
			if item and row.item != item:
				continue
			rows.append(balance_row(run, row, shares[row.item]))
	return rows


def allocated_input(run, items) -> dict:
	"""{item: allocated input kg}; a run closed without recorded allocations is split by output kg."""
	shares = {}
	for row in items:
		shares[row.item] = shares.get(row.item, 0) + flt(row.input_kg_allocated)
	if items and not any(shares.values()):
		output = sum(flt(row.net_kg) for row in items)
		shares = {row.item: flt(run.input_kg) * flt(row.net_kg) / output for row in items}
	return shares


def balance_row(run, row, input_kg) -> dict:
	output = flt(row.net_kg)
	input_kg = flt(input_kg, PRECISION)
	standard = get_io_ratio(row.item)
	ratio = flt(input_kg / output, PRECISION) if output else 0
	allowed = output * standard
	variance = flt(input_kg - allowed, PRECISION)
	return {
		"shift_run": run.name,
		"date": run.shift_date,
		"shift": run.shift,
		"line": run.line,
		"item": row.item,
		"input_kg": input_kg,
		"output_kg": flt(output, PRECISION),
		"scrap_kg": flt(input_kg - output, PRECISION),
		"scrap_pct_of_input": flt((input_kg - output) / input_kg * 100, 2) if input_kg else 0,
		"ratio": ratio,
		"standard": flt(standard, PRECISION),
		"variance_kg": variance,
		"variance_pct": flt(variance / allowed * 100, 2) if allowed else 0,
		"above_standard": 1 if ratio > flt(standard, PRECISION) else 0,
	}


def columns():
	return [
		{"fieldname": "shift_run", "label": _("Shift Run"), "fieldtype": "Link", "options": "Shift Run", "width": 150},
		{"fieldname": "date", "label": _("Date"), "fieldtype": "Date", "width": 95},
		{"fieldname": "shift", "label": _("Shift"), "fieldtype": "Data", "width": 90},
		{"fieldname": "line", "label": _("Line"), "fieldtype": "Link", "options": "Workstation", "width": 120},
		{"fieldname": "item", "label": _("Item"), "fieldtype": "Link", "options": "Item", "width": 150},
		{"fieldname": "input_kg", "label": _("Input kg"), "fieldtype": "Float", "precision": 3, "width": 100},
		{"fieldname": "output_kg", "label": _("Output kg"), "fieldtype": "Float", "precision": 3, "width": 100},
		{"fieldname": "scrap_kg", "label": _("Scrap kg"), "fieldtype": "Float", "precision": 3, "width": 100},
		{"fieldname": "scrap_pct_of_input", "label": _("Scrap % of Input"), "fieldtype": "Percent", "precision": 2, "width": 120},
		{"fieldname": "ratio", "label": _("Input : Output"), "fieldtype": "Float", "precision": 3, "width": 100},
		{"fieldname": "standard", "label": _("Standard"), "fieldtype": "Float", "precision": 3, "width": 90},
		{"fieldname": "variance_kg", "label": _("Variance kg"), "fieldtype": "Float", "precision": 3, "width": 100},
		{"fieldname": "variance_pct", "label": _("Variance %"), "fieldtype": "Percent", "precision": 2, "width": 100},
		{"fieldname": "above_standard", "label": _("Above Standard"), "fieldtype": "Check", "width": 100},
	]


@frappe.whitelist()
def filter_options() -> dict:
	"""Choices for the line, shift and item filters.

	Pack Station Users read Shift Runs and this report but not workstations, items or the settings,
	so these filters are Autocomplete fields filled from here (see reports.filter_options)."""
	frappe.only_for(REPORT_ROLES)
	lines = frappe.get_all(RUN, pluck="line", distinct=True, order_by="line asc", limit=ROW_LIMIT)
	settings = frappe.get_cached_doc("Pack Station Settings")
	shifts = {row.shift_name for row in settings.get("shifts") or [] if row.shift_name}
	shifts.update(frappe.get_all(RUN, pluck="shift", distinct=True, limit=ROW_LIMIT))
	codes = set(
		frappe.get_all(
			"Shift Run Item", pluck="item", filters={"parenttype": RUN}, distinct=True, limit=ROW_LIMIT
		)
	)
	names = {}
	if codes:
		names = dict(
			frappe.get_all(
				"Item", fields=["name", "item_name"], filters={"name": ["in", list(codes)]}, as_list=True
			)
		)
	items = [{"value": code, "label": label(code, names.get(code))} for code in sorted(codes)]
	return {"lines": [line for line in lines if line], "shifts": sorted(shifts), "items": items}


@frappe.whitelist()
def scrap_percent_today(filters=None) -> dict:
	"""Number card: scrap as a percent of input over the runs closed today (site timezone)."""
	frappe.only_for(REPORT_ROLES)
	run = frappe.qb.DocType(RUN)
	today = getdate(nowdate())
	total = (
		frappe.qb.from_(run)
		.select(Sum(run.input_kg).as_("input_kg"), Sum(run.scrap_kg).as_("scrap_kg"))
		.where(run.status.isin(BALANCED_STATUSES))
		.where(run.input_kg > 0)
		.where(run.closed_at >= today)
		.where(run.closed_at < add_days(today, 1))
		.run(as_dict=True)[0]
	)
	input_kg = flt(total.input_kg)
	value = flt(flt(total.scrap_kg) / input_kg * 100, 2) if input_kg else 0
	return {"value": value, "fieldtype": "Percent", "route": ["query-report", "Material Balance"]}
