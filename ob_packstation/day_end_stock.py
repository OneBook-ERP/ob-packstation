"""Day-End Stock: finished goods, raw material and scrap as at the end of a date, from the stock ledger.

Quantities are the sum of the non-cancelled Stock Ledger Entries of the company up to and including
the date (never the current Bin, which only knows today). The items are the ones the packing
stations make (header item and Pack Station Item rows), the raw material on their default BOMs
(the foil) and the scrap item of the Pack Station Settings; only items that hold stock are listed.
A warehouse is listed when the item has stock there at the date, and always when it is one of the
configured warehouses (so an empty store shows 0, not nothing). The Cartons rows count cartons as
of now (status) and cartons packed on the date. The report is role gated, so the stock itself is
read without the user's own stock permissions.
"""

import frappe
from frappe import _
from frappe.query_builder.functions import Count, Sum
from frappe.utils import flt, nowdate

from ob_packstation.reports import REPORT_ROLES, ROW_LIMIT, escape_text, parse_date
from ob_packstation.shift_run import apply_defaults, get_scrap_item
from ob_packstation.stock_posting import get_settings

FINISHED, RAW, SCRAP, CARTONS = "Finished goods", "Raw material", "Scrap", "Cartons"
STATUS_ROWS = ("Awaiting Shift Close", "Pending", "Held", "Failed")
PACKED_CARTONS = "Packed on the date: cartons"
PACKED_PIECES = "Packed on the date: pieces"


def default_company() -> str | None:
	from erpnext import get_default_company

	return get_default_company()


def columns() -> list:
	return [
		{"fieldname": "section", "label": _("Section"), "fieldtype": "Data", "width": 130},
		{"fieldname": "item", "label": _("Item"), "fieldtype": "Data", "width": 220},
		{"fieldname": "warehouse", "label": _("Warehouse"), "fieldtype": "Data", "width": 200},
		{"fieldname": "qty", "label": _("Quantity"), "fieldtype": "Float", "precision": 3, "width": 110},
		{"fieldname": "uom", "label": _("UOM"), "fieldtype": "Data", "width": 80},
	]


def footer() -> str:
	return _(
		"Quantities are the stock ledger up to the end of the chosen date, for the company chosen. Work in "
		"process before the packing table (foil on the line, press output not yet packed) is not captured. "
		"The carton counts Awaiting Shift Close, Pending, Held and Failed are current, as of now, whatever "
		"the date; Packed on the date counts the cartons closed that day."
	)


def stations_items() -> dict:
	"""{item: True} of every Pack Station (header item and item rows), in a stable order."""
	codes = frappe.get_all("Pack Station", pluck="item", filters={"item": ["is", "set"]}, order_by="name asc", limit=0)
	codes += frappe.get_all(
		"Pack Station Item",
		pluck="item",
		filters={"parenttype": "Pack Station", "item": ["is", "set"]},
		order_by="parent asc, idx asc",
		limit=0,
	)
	return dict.fromkeys(codes)


def stock_items(codes) -> dict:
	"""{item: stock_uom} of the items that hold stock."""
	codes = list(codes)
	if not codes:
		return {}
	return dict(
		frappe.get_all(
			"Item",
			fields=["name", "stock_uom"],
			filters={"name": ["in", codes], "is_stock_item": 1},
			as_list=True,
			limit=0,
		)
	)


def company_warehouses(company, names) -> set:
	names = [name for name in set(names) if name]
	if not names:
		return set()
	return set(frappe.get_all("Warehouse", pluck="name", filters={"name": ["in", names], "company": company}))


def default_boms(items, company) -> list:
	return frappe.get_all(
		"BOM",
		fields=["name", "item", "default_source_warehouse", "default_target_warehouse"],
		filters={"item": ["in", list(items)], "is_default": 1, "is_active": 1, "docstatus": 1, "company": company},
		limit=0,
	)


def plan(company, settings) -> tuple[dict, dict]:
	"""({section: {item: set of configured warehouses}}, {item: stock uom}) of the finished goods, raw
	material and scrap that hold stock."""
	made = stations_items()
	company_fg = frappe.db.get_value("Company", company, "default_fg_warehouse")
	fg_defaults = {
		settings.get("fg_warehouse") or company_fg,
		settings.get("default_target_warehouse"),
	}
	boms = default_boms(made, company) if made else []
	target_of = {bom.item: bom.default_target_warehouse for bom in boms}
	raw_of = {}
	if boms:
		for row in frappe.get_all(
			"BOM Item",
			fields=["parent", "item_code", "source_warehouse"],
			filters={"parent": ["in", [bom.name for bom in boms]], "parenttype": "BOM"},
			limit=0,
		):
			bom = next(bom for bom in boms if bom.name == row.parent)
			raw_of.setdefault(row.item_code, set()).update(
				{row.source_warehouse or bom.default_source_warehouse or settings.get("foil_warehouse")}
			)
	scrap = get_scrap_item()
	sections = {
		FINISHED: {item: {*fg_defaults, target_of.get(item)} for item in made},
		RAW: raw_of,
		SCRAP: {scrap: {settings.get("scrap_warehouse") or settings.get("fg_warehouse") or company_fg}},
	}
	holds = stock_items({item for items in sections.values() for item in items})
	planned = {
		section: {item: company_warehouses(company, warehouses) for item, warehouses in items.items() if item in holds}
		for section, items in sections.items()
	}
	return planned, holds


def balances(items, company, date) -> dict:
	"""{(item, warehouse): qty} as at the end of `date` from the stock ledger, nonzero only."""
	if not items:
		return {}
	entry = frappe.qb.DocType("Stock Ledger Entry")
	rows = (
		frappe.qb.from_(entry)
		.select(entry.item_code, entry.warehouse, Sum(entry.actual_qty))
		.where(entry.company == company)
		.where(entry.is_cancelled == 0)
		.where(entry.posting_date <= date)
		.where(entry.item_code.isin(list(items)))
		.groupby(entry.item_code, entry.warehouse)
		.run()
	)
	return {(item, warehouse): flt(qty, 6) for item, warehouse, qty in rows if flt(qty, 6)}


def stock_rows(company, date, settings) -> list:
	sections, holds = plan(company, settings)
	items = {item for found in sections.values() for item in found}
	history = balances(items, company, date)
	rows = []
	for section, found in sections.items():
		for item, configured in found.items():
			warehouses = configured | {warehouse for (code, warehouse) in history if code == item}
			for warehouse in sorted(warehouses):
				rows.append(
					{
						"section": section,
						"item": item,
						"warehouse": warehouse,
						"qty": flt(history.get((item, warehouse), 0), 3),
						"uom": holds[item],
					}
				)
	return rows


def carton_rows(date) -> list:
	rows = []
	for status in STATUS_ROWS:
		count = frappe.db.count("Carton", {"status": "Closed", "stock_status": status})
		rows.append(carton_row(status, count))
	start = frappe.utils.get_datetime(date)
	end = frappe.utils.get_datetime(frappe.utils.add_days(date, 1))
	carton = frappe.qb.DocType("Carton")
	cartons, pieces = (
		frappe.qb.from_(carton)
		.select(Count(carton.name), Sum(carton.qty))
		.where(carton.status == "Closed")
		.where(carton.closed_at >= start)
		.where(carton.closed_at < end)
		.run()[0]
	)
	rows.append(carton_row(PACKED_CARTONS, cartons or 0, "Carton"))
	rows.append(carton_row(PACKED_PIECES, pieces or 0, "Piece"))
	return rows


def carton_row(label, qty, uom="Carton") -> dict:
	return {"section": CARTONS, "item": label, "warehouse": None, "qty": flt(qty, 3), "uom": uom}


def execute(filters=None):
	filters = frappe._dict(filters or {})
	frappe.only_for(REPORT_ROLES)
	date = parse_date(filters.get("date") or nowdate(), _("Date"))
	company = filters.get("company") or default_company()
	if company and not frappe.db.exists("Company", company):
		frappe.throw(_("{0} is not a valid Company").format(frappe.bold(frappe.utils.escape_html(company))))
	if not company:
		frappe.throw(_("Choose a company"))
	settings = apply_defaults(get_settings())
	rows = stock_rows(company, date, settings)[:ROW_LIMIT] + carton_rows(date)
	return columns(), escape_text(rows, columns()), footer()


@frappe.whitelist()
def filter_options() -> dict:
	"""Choices for the company filter (Autocomplete: a Pack Station User cannot read Company) and its default."""
	frappe.only_for(REPORT_ROLES)
	return {
		"companies": frappe.get_all("Company", pluck="name", order_by="name asc", limit=ROW_LIMIT),
		"company": default_company(),
	}
