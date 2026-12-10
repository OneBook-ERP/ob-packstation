import frappe


def execute():
	"""The sidebar was named "Pack Station", the route of the Pack Station doctype, so its links
	(/desk/pack-station/carton) opened a Pack Station called "carton". It is now "Packing"."""
	if frappe.db.exists("Sidebar", "Pack Station"):
		frappe.delete_doc("Sidebar", "Pack Station", force=True, ignore_permissions=True)
	frappe.clear_cache()
