"""Receiving rolls at the door: scan, weigh, confirm. Each confirmed roll becomes a Batch."""

import math

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, getdate, now_datetime, nowdate

from ob_packstation.pack_station.doctype.loading_slip.loading_slip import EXPECTED, RECEIVED
from ob_packstation.reports import parse_date
from ob_packstation.stock_posting import MANAGER_ROLES

SLIP = "Loading Slip"
ROW = "Loading Slip Roll"
INWARD_ROLES = ("Pack Station User", *MANAGER_ROLES)
MISSING = "Missing"
# Further than this from the supplier's net, a weight is more likely mistyped than real.
UNUSUAL_SHARE = 0.05


class UnusualWeight(frappe.ValidationError):
	pass


def parse_kg(value) -> float:
	"""A weight as typed. A comma is refused: "511,4" would read as 5114."""
	text = cstr(value).strip()
	try:
		weight = float(text) if "," not in text else None
	except ValueError:
		weight = None
	if weight is None or not math.isfinite(weight) or weight <= 0:
		frappe.throw(_("Enter a weight in kg above 0, with a decimal point: {0}").format(text or "-"))
	return flt(weight, 3)


@frappe.whitelist()
def scan_roll(code: str) -> dict:
	frappe.only_for(INWARD_ROLES)
	row = find_roll(cstr(code).strip().upper())
	from ob_packstation.roll_weights import receipt_tolerance_kg

	return {
		"tolerance_kg": receipt_tolerance_kg(),
		"loading_slip": row.parent,
		"batch_no": row.batch_no,
		"item": row.item,
		"item_name": frappe.db.get_value("Item", row.item, "item_name"),
		"description": row.description,
		"supplier": frappe.db.get_value(SLIP, row.parent, "supplier"),
		"supplier_net_kg": row.supplier_net_kg,
		"status": row.status,
		"pending": pending(row.parent),
		"total": frappe.db.count(ROW, {"parent": row.parent}),
	}


def find_roll(code: str):
	"""The roll with this batch number, else the one expected roll whose number the barcode contains."""
	fields = ["name", "parent", "batch_no", "item", "description", "supplier_net_kg", "status"]
	rows = frappe.get_all(ROW, filters={"batch_no": code}, fields=fields) if code else []
	if not rows and code:
		expected = frappe.get_all(ROW, filters={"status": EXPECTED}, fields=fields)
		rows = [row for row in expected if row.batch_no.upper() in code]
	# A roll missing from one truck can be listed again on a later slip: that row is the live one.
	rows = [row for row in rows if row.status != MISSING] or rows
	if len(rows) != 1:
		problem = _("No loading slip has this roll: {0}") if not rows else _("More than one roll matches: {0}")
		frappe.throw(problem.format(code or "-"))
	return rows[0]


def pending(slip: str) -> int:
	return frappe.db.count(ROW, {"parent": slip, "status": EXPECTED})


def expected_row(slip: str, batch_no: str):
	"""The locked slip and its still-expected row: a second confirm waits here and then sees Received."""
	doc = frappe.get_doc(SLIP, slip, for_update=True)
	row = next((row for row in doc.rolls if row.batch_no.upper() == cstr(batch_no).strip().upper()), None)
	if not row:
		frappe.throw(_("Roll {0} is not on loading slip {1}").format(batch_no, slip))
	if row.status != EXPECTED:
		frappe.throw(_("Roll {0} is already {1}").format(row.batch_no, _(row.status)))
	return doc, row


@frappe.whitelist(methods=["POST"])
def confirm_roll(
	loading_slip: str,
	batch_no: str,
	our_gross_kg: str | float,
	our_net_kg: str | float,
	lot_no: str | None = None,
	confirm_unusual: int = 0,
) -> dict:
	frappe.only_for(INWARD_ROLES)
	gross, net = parse_kg(our_gross_kg), parse_kg(our_net_kg)
	if net > gross:
		frappe.throw(_("Net weight {0} kg cannot be above gross weight {1} kg").format(net, gross))
	slip, row = expected_row(loading_slip, batch_no)
	if not cint(confirm_unusual) and abs(net - row.supplier_net_kg) > UNUSUAL_SHARE * row.supplier_net_kg:
		frappe.throw(
			_("Our net {0} kg is far from the supplier's {1} kg. Check the figure.").format(
				net, row.supplier_net_kg
			),
			UnusualWeight,
		)
	now = now_datetime()
	batch = frappe.get_doc(
		{
			"doctype": "Batch",
			"batch_id": row.batch_no,
			"item": row.item,
			"supplier": slip.supplier,
			"loading_slip": slip.name,
			"lot_no": cstr(lot_no).strip(),
			"supplier_net_kg": row.supplier_net_kg,
			"supplier_gross_kg": row.supplier_gross_kg,
			"our_gross_kg": gross,
			"our_net_kg": net,
			"received_on": now,
			"received_by": frappe.session.user,
		}
	).insert(ignore_permissions=True)
	row.db_set("status", RECEIVED)
	slip.db_set({"status": "Receiving", "received_on": slip.received_on or now})
	return {
		"batch_no": batch.name,
		"variance_kg": batch.receipt_variance_kg,
		"flagged": batch.receipt_flagged,
		**after_change(slip),
	}


@frappe.whitelist(methods=["POST"])
def mark_missing(loading_slip: str, batch_no: str, reason: str) -> dict:
	frappe.only_for(MANAGER_ROLES)
	reason = cstr(reason).strip()
	if not reason:
		frappe.throw(_("Say why the roll is missing"))
	slip, row = expected_row(loading_slip, batch_no)
	row.db_set({"status": MISSING, "note": reason})
	slip.add_comment("Comment", _("Roll {0} marked missing: {1}").format(row.batch_no, reason))
	return after_change(slip)


@frappe.whitelist(methods=["POST"])
def mark_claim_reported(batch_no: str, reported_on: str | None = None) -> None:
	"""Record that the supplier has been told about this roll's weight."""
	frappe.only_for(MANAGER_ROLES)
	date = parse_date(reported_on or nowdate(), _("Reported On"))
	if date > getdate(nowdate()):
		frappe.throw(_("Reported On cannot be in the future"))
	frappe.get_doc("Batch", batch_no, for_update=True).db_set("claim_reported_on", date)


def after_change(slip) -> dict:
	"""What the screen needs after a roll changed. The last roll books the receipt.

	Counted from the locked slip: a plain query can still see the snapshot from before another
	user's confirm committed, and nobody would book the receipt."""
	from ob_packstation.roll_receipt import try_receipt

	statuses = [row.status for row in slip.rolls]
	left, receipt, error = statuses.count(EXPECTED), None, None
	if not left and RECEIVED in statuses:
		receipt, error = try_receipt(slip.name)
	return {"pending": left, "purchase_receipt": receipt, "receipt_error": error}
