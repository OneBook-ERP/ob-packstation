"""Shared code of the Pack Station script reports, and the number card that is not a plain count.

Queries are built with `frappe.qb` (values are parameters, never pasted into SQL). Carton queries
apply the session user's permissions; dates are whole days in the site timezone, the timezone
Frappe stores Datetime fields in; date ranges are bounded and listed results stop at ROW_LIMIT
rows. Views that add cartons up (productivity, floor plan) read up to AGGREGATE_LIMIT cartons,
newest first, and say so when there were more.
"""

import datetime

import frappe
from frappe import _
from frappe.utils import add_days, escape_html, get_datetime, getdate, now_datetime, nowdate

REPORT_ROLES = ("Pack Station Manager", "Pack Station User", "System Manager")
MAX_DAYS = 366
ROW_LIMIT = 5000
AGGREGATE_LIMIT = 200_000
ONLINE_MINUTES = 5
STOCK_STATUSES = ("Not Applicable", "Pending", "Draft", "Posted", "Failed", "Held", "Cancelled")
EXCEPTION_STATUSES = ("Failed", "Held")
LABEL_STATUSES = ("Pending", "Printed", "Skipped")
TEXT_FIELDTYPES = ("Data", "Small Text", "Text")


def day_range(filters, default_days: int) -> tuple[datetime.datetime, datetime.datetime]:
	"""[start, end) covering the whole From and To days; defaults to the last `default_days` days."""
	to_date = parse_date(filters.get("to_date") or nowdate(), _("To Date"))
	from_date = parse_date(filters.get("from_date") or add_days(to_date, 1 - default_days), _("From Date"))
	if from_date > to_date:
		frappe.throw(_("From Date must be on or before To Date"))
	if (to_date - from_date).days + 1 > MAX_DAYS:
		frappe.throw(_("Choose a date range of at most {0} days").format(MAX_DAYS))
	return get_datetime(from_date), get_datetime(add_days(to_date, 1))


def parse_date(value, label: str) -> datetime.date:
	"""The date, or a clear message for a value that is not one (a zero date, text, month 13)."""
	try:
		date = getdate(value)
	except Exception:
		date = None
	if not date:
		frappe.throw(_("{0} {1} is not a valid date").format(label, frappe.bold(escape_html(str(value)))))
	return date


def escape_text(rows, columns) -> list:
	"""Escape the text cells: the report grid renders cell values as HTML, and some of this text was
	typed on a station (a skip reason) or reported by it (device states, version)."""
	fields = [column["fieldname"] for column in columns if column.get("fieldtype") in TEXT_FIELDTYPES]
	for row in rows:
		for field in fields:
			if isinstance(row.get(field), str):
				row[field] = escape_html(row[field])
	return rows


def range_conditions(start, end) -> list:
	return [["closed_at", ">=", start], ["closed_at", "<", end]]


def choice(filters, field: str, allowed) -> str | None:
	value = filters.get(field)
	if value and value not in allowed:
		frappe.throw(
			_("{0} is not a valid {1}").format(frappe.utils.escape_html(value), frappe.unscrub(field))
		)
	return value or None


def equal_conditions(filters, mapping: dict) -> list:
	"""[[column, "=", value]] for each filter that is set (filter name -> Carton column)."""
	return [[column, "=", filters[name]] for name, column in mapping.items() if filters.get(name)]


def cartons(fields, conditions, order_by="closed_at desc", limit=None) -> tuple[list, str | None]:
	"""Cartons the session user may read, newest first, at most `limit` (ROW_LIMIT), with a note if cut."""
	limit = limit or ROW_LIMIT
	rows = frappe.qb.get_query(
		"Carton",
		fields=fields,
		filters=conditions,
		order_by=order_by,
		limit=limit + 1,
		ignore_permissions=False,
	).run(as_dict=True)
	if len(rows) > limit:
		message = _("Showing the first {0} cartons; narrow the filters to see the rest")
		return rows[:limit], message.format(limit)
	return rows, None


def aggregate_cartons(fields, conditions) -> tuple[list, str | None]:
	"""Cartons to add up: newest first, at most AGGREGATE_LIMIT, with a note when older ones were left out."""
	limit = AGGREGATE_LIMIT
	rows, truncated = cartons(fields, conditions, order_by="closed_at desc", limit=limit)
	if truncated:
		truncated = _(
			"Only the newest {0} cartons are counted; older ones in the range are left out, so narrow the filters"
		).format(limit)
	return rows, truncated


def online_since() -> datetime.datetime:
	return now_datetime() - datetime.timedelta(minutes=ONLINE_MINUTES)


@frappe.whitelist()
def stations_online(filters=None) -> dict:
	"""Number card: enabled stations that called the server in the last ONLINE_MINUTES minutes."""
	frappe.only_for(REPORT_ROLES)
	count = frappe.db.count("Pack Station", {"enabled": 1, "last_seen": [">=", online_since()]})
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
