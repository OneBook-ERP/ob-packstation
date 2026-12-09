import frappe

ROLES = ("Pack Station Manager", "Pack Station User")


def execute():
	"""Create the Pack Station roles; their permissions live in the doctype files."""
	for role in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
				ignore_permissions=True
			)
