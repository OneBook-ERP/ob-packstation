"""The roll fields this app adds to ERPNext's Batch. A roll is a Batch named by the supplier's number."""

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

ROLL_STATUSES = "\nIn Store\nIssued\nConsumed\nReturned to Store"
WEIGHT_FIELDS = ("supplier_net_kg", "supplier_gross_kg", "our_gross_kg", "our_net_kg")

# fieldname, fieldtype, label, extra
BATCH_FIELDS = (
	("roll_section", "Section Break", "Roll", {}),
	("roll_status", "Select", "Roll Status", {"options": ROLL_STATUSES}),
	("loading_slip", "Link", "Loading Slip", {"options": "Loading Slip"}),
	("lot_no", "Data", "Lot No", {}),
	("supplier_net_kg", "Float", "Supplier Net (kg)", {"precision": "3"}),
	("supplier_gross_kg", "Float", "Supplier Gross (kg)", {"precision": "3"}),
	("our_gross_kg", "Float", "Our Gross (kg)", {"precision": "3"}),
	("our_net_kg", "Float", "Our Net (kg)", {"precision": "3"}),
	("receipt_variance_kg", "Float", "Receipt Variance (kg)", {"precision": "3"}),
	("receipt_flagged", "Check", "Beyond Tolerance", {}),
	("received_on", "Datetime", "Received On", {}),
	("received_by", "Link", "Received By", {"options": "User"}),
	("claim_by", "Date", "Claim By", {}),
	("claim_reported_on", "Date", "Claim Reported On", {"read_only": 0}),
	("weight_change_reason", "Small Text", "Reason for Weight Change", {"read_only": 0}),
)


def setup_roll_fields() -> None:
	"""Create or update the custom fields. Safe to run on every migrate."""
	fields, after = [], "description"
	for fieldname, fieldtype, label, extra in BATCH_FIELDS:
		fields.append(
			{
				"fieldname": fieldname,
				"fieldtype": fieldtype,
				"label": label,
				"insert_after": after,
				"read_only": 1,
				"no_copy": 1,
				**extra,
			}
		)
		after = fieldname
	create_custom_fields({"Batch": fields})
