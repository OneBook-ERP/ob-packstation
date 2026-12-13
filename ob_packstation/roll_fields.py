"""The roll fields this app adds to ERPNext's Batch. A roll is a Batch named by the supplier's number."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

ROLL_STATUSES = "\nIn Store\nIssued\nConsumed\nReturned to Store"
CLAIM_NOTIFICATION = "Roll Claim Window Closing"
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
	setup_claim_notification()


def setup_claim_notification() -> None:
	"""Remind the managers the day before a flagged roll's claim window closes. A site may edit or
	disable it, so it is only created when absent."""
	if frappe.db.exists("Notification", CLAIM_NOTIFICATION):
		return
	frappe.get_doc(
		{
			"doctype": "Notification",
			"name": CLAIM_NOTIFICATION,
			"subject": "Claim window closes tomorrow for roll {{ doc.name }}",
			"document_type": "Batch",
			"event": "Days Before",
			"date_changed": "claim_by",
			"days_in_advance": 1,
			"channel": "System Notification",
			"recipients": [{"receiver_by_role": "Pack Station Manager"}],
			"condition_type": "Python",
			"condition": "doc.receipt_flagged and not doc.claim_reported_on",
			"message": "Roll {{ doc.name }}: our weight differs from the supplier's by "
			"{{ doc.receipt_variance_kg }} kg. Report it by {{ doc.claim_by }}.",
		}
	).insert(ignore_permissions=True)
