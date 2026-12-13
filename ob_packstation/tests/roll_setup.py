"""Test data for the roll inward: a foil item, its supplier and the store warehouse."""

import frappe

from ob_packstation.tests.site_settings import SETTINGS

PART_NO = "SEC-TEST-0320"
HSN = "76071991"


def enable_batches():
	frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)


def foil_supplier() -> str:
	name = "Test Foil Mill"
	if not frappe.db.exists("Supplier", name):
		frappe.get_doc({"doctype": "Supplier", "supplier_name": name}).insert(ignore_permissions=True)
	return name


def foil_item(part_no: str = PART_NO) -> str:
	enable_batches()
	code = f"TEST-FOIL-{part_no}"
	if not frappe.db.exists("Item", code):
		item = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}),
				"stock_uom": "Kg",
				"is_stock_item": 1,
				"has_batch_no": 1,
				"create_new_batch": 0,
				"supplier_items": [{"supplier": foil_supplier(), "supplier_part_no": part_no}],
			}
		)
		if item.meta.has_field("gst_hsn_code"):
			item.gst_hsn_code = HSN
		item.insert(ignore_permissions=True)
	return code


def company() -> str:
	return frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {})


def store_warehouse() -> str:
	warehouse = frappe.db.get_value("Warehouse", {"is_group": 0, "company": company(), "disabled": 0})
	frappe.db.set_single_value(SETTINGS, "foil_warehouse", warehouse)
	return warehouse
