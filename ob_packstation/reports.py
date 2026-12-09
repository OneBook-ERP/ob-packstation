"""Shared code of the Pack Station script reports, and the number card that is not a plain count.

Queries are built with `frappe.qb` (values are parameters, never pasted into SQL). Carton queries
apply the session user's permissions; dates are whole days in the site timezone, the timezone
Frappe stores Datetime fields in; date ranges are bounded and results stop at ROW_LIMIT rows.
"""

import datetime

import frappe
from frappe import _
from frappe.utils import add_days, get_datetime, getdate, now_datetime, nowdate

REPORT_ROLES = ("Pack Station Manager", "Pack Station User", "System Manager")
MAX_DAYS = 366
ROW_LIMIT = 5000
ONLINE_MINUTES = 5
STOCK_STATUSES = ("Not Applicable", "Pending", "Draft", "Posted", "Failed", "Held", "Cancelled")
EXCEPTION_STATUSES = ("Failed", "Held")
LABEL_STATUSES = ("Pending", "Printed", "Skipped")


def day_range(filters, default_days: int) -> tuple[datetime.datetime, datetime.datetime]:
	"""[start, end) covering the whole From and To days; defaults to the last `default_days` days."""
	to_date = getdate(filters.get("to_date") or nowdate())
	from_date = getdate(filters.get("from_date") or add_days(to_date, 1 - default_days))
	if from_date > to_date:
		frappe.throw(_("From Date must be on or before To Date"))
	if (to_date - from_date).days + 1 > MAX_DAYS:
		frappe.throw(_("Choose a date range of at most {0} days").format(MAX_DAYS))
	return get_datetime(from_date), get_datetime(add_days(to_date, 1))


def range_conditions(start, end) -> list:
	return [["closed_at", ">=", start], ["closed_at", "<", end]]


def choice(filters, field: str, allowed) -> str | None:
	value = filters.get(field)
	if value and value not in allowed:
		frappe.throw(_("{0} is not a valid {1}").format(value, frappe.unscrub(field)))
	return value or None


def equal_conditions(filters, mapping: dict) -> list:
	"""[[column, "=", value]] for each filter that is set (filter name -> Carton column)."""
	return [[column, "=", filters[name]] for name, column in mapping.items() if filters.get(name)]


def cartons(fields, conditions, order_by="closed_at desc") -> tuple[list, str | None]:
	"""Cartons the session user may read, newest first, at most ROW_LIMIT, with a note if cut."""
	rows = frappe.qb.get_query(
		"Carton",
		fields=fields,
		filters=conditions,
		order_by=order_by,
		limit=ROW_LIMIT + 1,
		ignore_permissions=False,
	).run(as_dict=True)
	if len(rows) > ROW_LIMIT:
		message = _("Showing the first {0} cartons; narrow the filters to see the rest")
		return rows[:ROW_LIMIT], message.format(ROW_LIMIT)
	return rows, None


def online_since() -> datetime.datetime:
	return now_datetime() - datetime.timedelta(minutes=ONLINE_MINUTES)


@frappe.whitelist()
def stations_online(filters=None) -> dict:
	"""Number card: stations that called the server in the last ONLINE_MINUTES minutes."""
	frappe.only_for(REPORT_ROLES)
	count = frappe.db.count("Pack Station", {"last_seen": [">=", online_since()]})
	return {"value": count, "fieldtype": "Int", "route": ["query-report", "Station Health"]}


@frappe.whitelist()
def filter_options() -> dict:
	"""Choices for the station, item and operator filters of the reports.

	Pack Station Users read cartons and reports but not stations, items or operators, so the report
	filters are Autocomplete fields filled from here rather than Link fields (a Link filter needs
	read access to the linked record)."""
	frappe.only_for(REPORT_ROLES)
	stations = frappe.get_all("Pack Station", pluck="name", order_by="name asc", limit=ROW_LIMIT)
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
	items = [{"value": code, "label": label(code, names.get(code))} for code in sorted(codes)]
	operators = [
		{"value": row.name, "label": label(row.name, row.full_name)}
		for row in frappe.get_all(
			"Pack Operator", fields=["name", "full_name"], order_by="name asc", limit=ROW_LIMIT
		)
	]
	return {"stations": stations, "items": items, "operators": operators}


def label(code: str, name: str | None) -> str:
	return f"{code}: {name}" if name and name != code else code


def operator_names(codes) -> dict:
	codes = [code for code in set(codes) if code]
	if not codes:
		return {}
	return dict(
		frappe.get_all(
			"Pack Operator", fields=["name", "full_name"], filters={"name": ["in", codes]}, as_list=True
		)
	)
