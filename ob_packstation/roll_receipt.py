"""One Purchase Receipt for the rolls of a Loading Slip, at the supplier's net weight."""

import frappe
from frappe import _
from frappe.utils import cstr, flt

from ob_packstation.pack_station.doctype.loading_slip.loading_slip import EXPECTED, RECEIVED
from ob_packstation.roll_inward import INWARD_ROLES, SLIP
from ob_packstation.stock_posting import is_retryable, run_as

RECEIPT = "Purchase Receipt"
IN_STORE = "In Store"


@frappe.whitelist(methods=["POST"])
def make_receipt(loading_slip: str) -> str:
	"""The slip's receipt, made now if it has none yet."""
	frappe.only_for(INWARD_ROLES)
	slip = frappe.get_doc(SLIP, loading_slip, for_update=True)
	if slip.purchase_receipt:
		return slip.purchase_receipt
	rows = [row for row in slip.rolls if row.status == RECEIVED]
	if any(row.status == EXPECTED for row in slip.rolls) or not rows:
		frappe.throw(_("Every roll must be received or marked missing first"))
	# ERPNext checks the session user's own rights while building a receipt, which floor users lack:
	# book it as the Posting User, as carton posting does. Who received each roll is on its Batch.
	posting_user = frappe.db.get_single_value("Pack Station Settings", "posting_user") or "Administrator"
	with run_as(posting_user):
		receipt = build_receipt(slip, rows)
		receipt.flags.ignore_permissions = True
		receipt.insert()
		receipt.submit()
	for row in rows:
		frappe.db.set_value("Batch", row.batch_no, "roll_status", IN_STORE)
	slip.db_set({"purchase_receipt": receipt.name, "status": "Received", "receipt_error": None})
	return receipt.name


def build_receipt(slip, rows):
	warehouse = frappe.db.get_single_value("Pack Station Settings", "foil_warehouse")
	if not warehouse:
		frappe.throw(_("Set the Foil Warehouse in Pack Station Settings"))
	ordered = order_rows(slip)
	items = []
	for row in rows:
		order_row = ordered.get(row.item)
		rate = flt(order_row.rate) if order_row else flt(slip.rate_per_kg)
		if not rate:
			frappe.throw(_("No rate for {0}: set Rate per kg on the slip or link a Purchase Order").format(row.item))
		item = {
			"item_code": row.item,
			"qty": row.supplier_net_kg,
			"rate": rate,
			"warehouse": warehouse,
			"use_serial_batch_fields": 1,
			"batch_no": row.batch_no,
		}
		if order_row:
			item.update(purchase_order=slip.purchase_order, purchase_order_item=order_row.name)
		items.append(item)
	return frappe.get_doc(
		{
			"doctype": RECEIPT,
			"supplier": slip.supplier,
			"company": frappe.db.get_value("Warehouse", warehouse, "company"),
			"supplier_delivery_note": slip.slip_no,
			"items": items,
		}
	)


def order_rows(slip) -> dict:
	"""The linked Purchase Order's row for each item (the first, when an item is ordered twice)."""
	if not slip.purchase_order:
		return {}
	order = frappe.get_doc("Purchase Order", slip.purchase_order)
	if order.docstatus != 1 or order.supplier != slip.supplier:
		frappe.throw(_("Purchase Order {0} is not a submitted order of {1}").format(order.name, slip.supplier))
	rows = {}
	for row in order.items:
		rows.setdefault(row.item_code, row)
	return rows


def try_receipt(loading_slip: str) -> tuple[str | None, str | None]:
	"""(receipt, error). A failure is recorded on the slip and leaves the received rolls as they are."""
	frappe.db.savepoint("roll_receipt")
	try:
		return make_receipt(loading_slip), None
	except Exception as error:
		if is_retryable(error):
			raise
		frappe.db.rollback(save_point="roll_receipt")
		frappe.clear_messages()
		message = cstr(error)[:1000] or type(error).__name__
		frappe.db.set_value(SLIP, loading_slip, {"status": "Receipt Failed", "receipt_error": message})
		return None, message


def on_receipt_cancel(doc, method=None):
	"""A cancelled receipt reopens its slip, so it can be made again."""
	slip = frappe.db.get_value(SLIP, {"purchase_receipt": doc.name})
	if not slip:
		return
	frappe.db.set_value(SLIP, slip, {"purchase_receipt": None, "status": "Receiving"})
	# ERPNext clears the batch numbers on a cancelled receipt's rows, so take them from the slip.
	for batch_no in frappe.get_all("Loading Slip Roll", {"parent": slip, "status": RECEIVED}, pluck="batch_no"):
		if frappe.db.exists("Batch", batch_no):
			frappe.db.set_value("Batch", batch_no, "roll_status", "")
