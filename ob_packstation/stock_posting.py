"""Stock posting for received cartons: settings, effective mode and basis, and the checks they need."""

import frappe
from frappe import _
from frappe.utils import cint, flt

RECEIVE = "Receive Finished Goods"
COMPLETE = "Complete Work Order"
SITE_DEFAULT = "Use Site Default"
CARTON = "Carton"


def get_settings():
	"""The site's Pack Station Settings (defaults apply until a manager saves them)."""
	return frappe.get_cached_doc("Pack Station Settings")


def effective_mode(item_row, settings) -> str:
	"""The production mode for a Pack Station Item row; None means the station's default item."""
	mode = item_row.get("production_mode") if item_row else None
	if mode and mode != SITE_DEFAULT:
		return mode
	return settings.get("default_mode") or RECEIVE


def effective_basis(item_row, settings) -> str:
	"""The stock quantity basis for a Pack Station Item row; None means the station's default item."""
	basis = item_row.get("stock_basis") if item_row else None
	if basis and basis != SITE_DEFAULT:
		return basis
	return settings.get("default_stock_basis") or CARTON


def validate_station_items(settings):
	"""Check every station's default item and listed items against these settings; name every problem."""
	if settings.get("default_mode") == COMPLETE:
		validate_mode_a()
	problems = []
	for station in frappe.get_all(
		"Pack Station", filters={"enabled": 1}, fields=["name", "item"], order_by="name"
	):
		rows = [frappe._dict(item=station.item, row=None)] + [
			frappe._dict(item=row.item, row=row)
			for row in frappe.get_all(
				"Pack Station Item",
				filters={"parent": station.name, "parenttype": "Pack Station", "enabled": 1},
				fields=["item", "production_mode", "stock_basis"],
				order_by="idx",
			)
		]
		for entry in rows:
			problem = item_posting_problem(
				entry.item, effective_mode(entry.row, settings), effective_basis(entry.row, settings)
			)
			if problem and problem not in problems:
				problems.append(problem)
	if problems:
		frappe.throw("<br>".join(problems))


def validate_item_posting(item_code, mode, basis):
	"""Refuse a mode and basis this item cannot post with."""
	problem = item_posting_problem(item_code, mode, basis)
	if problem:
		frappe.throw(problem)


def item_posting_problem(item_code, mode, basis) -> str | None:
	"""Why this item cannot post with this mode and basis, or None. A disabled item is not checked."""
	if not item_code:
		return None
	item = frappe.db.get_value(
		"Item", item_code, ["stock_uom", "variant_of", "has_serial_no", "disabled"], as_dict=True
	)
	if not item or cint(item.disabled):
		return None
	if mode == COMPLETE and mode_a_blocked():
		return mode_a_message()
	if basis == CARTON:
		return None
	if cint(item.has_serial_no):
		return _(
			"Serial tracking needs the Carton basis: item {0} has serial numbers, so it cannot post by {1}"
		).format(item_code, basis)
	factor = posting_conversion(item_code, item, basis)
	if factor is None:
		return _("Missing UOM conversion {0} for item {1}").format(basis, item_code)
	if cint(frappe.db.get_value("UOM", item.stock_uom, "must_be_whole_number")) and not is_whole(factor):
		return _(
			"Stock UOM {0} must be a whole number, but 1 {1} is {2} {0} for item {3}: "
			"use the Carton basis or a whole-number conversion"
		).format(item.stock_uom, basis, factor, item_code)
	return None


def mode_a_message() -> str:
	return _(
		"Turn off 'Make Serial No / Batch from Work Order' in Manufacturing Settings "
		"to use Complete Work Order: it would replace the carton codes as serial numbers"
	)


def mode_a_blocked() -> bool:
	"""Work Orders that make their own serial numbers would replace the carton codes."""
	return bool(
		cint(
			frappe.db.get_single_value(
				"Manufacturing Settings", "make_serial_no_batch_from_work_order", cache=False
			)
		)
	)


def validate_mode_a():
	if mode_a_blocked():
		frappe.throw(mode_a_message())


def posting_conversion(item_code, item, uom) -> float | None:
	"""Stock units in one `uom`, from the item's own UOM Conversion table (or its template's).

	ERPNext's get_conversion_factor falls back to the global UOM Conversion Factor and then to 1.0;
	this does not, so a missing row is refused instead of posting one stock unit per piece.
	"""
	if uom == item.stock_uom:
		return 1.0
	for code in filter(None, (item_code, item.variant_of)):
		factor = frappe.db.get_value(
			"UOM Conversion Detail",
			{"parent": code, "parenttype": "Item", "uom": uom},
			"conversion_factor",
		)
		if flt(factor) > 0:
			return flt(factor)
	return None


def is_whole(value) -> bool:
	return abs(flt(value) - round(flt(value))) < 1e-9
