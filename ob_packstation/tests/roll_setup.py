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


def user_with_role(role: str) -> str:
	email = f"roll-{frappe.scrub(role)}@example.com"
	if not frappe.db.exists("User", email):
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Roll Test", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		user.add_roles(role)
	return email


def slip_data(slip_no="4000000001", batches=("26KFO00001", "26KFO00002"), section_code=PART_NO) -> dict:
	nets = (509.0, 557.4, 446.2)
	return {
		"slip_no": slip_no,
		"slip_date": "2026-11-28",
		"vehicle_no": "TN00XX0000",
		"dunnage_kg": 60.0,
		"rolls": [
			{
				"batch_no": batch,
				"section_code": section_code,
				"description": "0.032 MM- Aluminium Foil",
				"supplier_net_kg": nets[n % 3],
				"supplier_gross_kg": nets[n % 3] + 0.2,
			}
			for n, batch in enumerate(batches)
		],
	}
