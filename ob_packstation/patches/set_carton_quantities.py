import frappe


def execute():
	"""Records made before quantities existed count one item per pack."""
	frappe.db.sql("update `tabPack Station` set items_per_pack = 1 where coalesce(items_per_pack, 0) <= 0")
	frappe.db.sql("update `tabCarton` set items_per_pack = 1 where coalesce(items_per_pack, 0) <= 0")
	frappe.db.sql("update `tabCarton` set qty = pack_count * items_per_pack where coalesce(qty, 0) = 0")
