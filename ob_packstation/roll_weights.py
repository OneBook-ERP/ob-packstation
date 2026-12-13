"""What a Batch's roll weights imply: variance, flag and claim date, and the guard on rewriting them."""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate

from ob_packstation.roll_fields import WEIGHT_FIELDS

SETTINGS = "Pack Station Settings"
DEFAULT_TOLERANCE_KG = 2.0
DEFAULT_CLAIM_DAYS = 3


def receipt_tolerance_kg() -> float:
	return flt(frappe.db.get_single_value(SETTINGS, "receipt_tolerance_kg")) or DEFAULT_TOLERANCE_KG


def claim_days() -> int:
	return cint(frappe.db.get_single_value(SETTINGS, "claim_days")) or DEFAULT_CLAIM_DAYS


def validate_batch(doc, method=None):
	guard_recorded_weights(doc)
	supplier, ours = flt(doc.get("supplier_net_kg")), flt(doc.get("our_net_kg"))
	doc.receipt_variance_kg = flt(ours - supplier, 3) if supplier and ours else 0
	doc.receipt_flagged = cint(abs(doc.receipt_variance_kg) > receipt_tolerance_kg())
	if doc.get("received_on"):
		doc.claim_by = add_days(getdate(doc.received_on), claim_days())


def guard_recorded_weights(doc):
	"""A weight once recorded changes only together with a new reason (kept in the version history)."""
	before = doc.get_doc_before_save()
	if not before:
		return
	rewritten = [f for f in WEIGHT_FIELDS if flt(before.get(f)) and flt(before.get(f), 3) != flt(doc.get(f), 3)]
	reason = (doc.get("weight_change_reason") or "").strip()
	if rewritten and (not reason or reason == (before.get("weight_change_reason") or "").strip()):
		frappe.throw(_("Give a new Reason for Weight Change to alter a recorded weight"))
