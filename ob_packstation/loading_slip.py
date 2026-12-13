"""Make a Loading Slip from the supplier's PDF, matching each section code to an Item."""

import frappe
from frappe import _
from frappe.utils import cstr

from ob_packstation.roll_slip_parser import parse_jindal_slip, read_pdf_text
from ob_packstation.stock_posting import MANAGER_ROLES

SLIP = "Loading Slip"


def match_item(supplier: str, section_code: str) -> str | None:
	"""The Item whose Supplier Part No for this supplier is the section code (Item > Supplier Items)."""
	items = frappe.get_all(
		"Item Supplier",
		filters={"supplier": supplier, "supplier_part_no": section_code, "parenttype": "Item"},
		pluck="parent",
	)
	items = frappe.get_all("Item", filters={"name": ("in", items), "disabled": 0}, pluck="name") if items else []
	if len(set(items)) > 1:
		frappe.throw(_("Section code {0} is on more than one item: {1}").format(section_code, ", ".join(items)))
	return items[0] if items else None


def create_from_slip(data: dict, supplier: str, **values) -> str:
	"""A slip in the parser's shape becomes a Loading Slip, or nothing does."""
	items = {code: match_item(supplier, code) for code in {roll["section_code"] for roll in data["rolls"]}}
	unknown = sorted(code for code, item in items.items() if not item)
	if unknown:
		frappe.throw(
			_("No item has these as its Supplier Part No for {0}: {1}").format(supplier, ", ".join(unknown))
		)
	slip = frappe.new_doc(SLIP)
	slip.update({"supplier": supplier, **{k: v for k, v in values.items() if v}})
	for field in ("slip_no", "slip_date", "vehicle_no", "dunnage_kg"):
		slip.set(field, data.get(field))
	for roll in data["rolls"]:
		slip.append("rolls", {**roll, "item": items[roll["section_code"]]})
	return slip.insert().name


@frappe.whitelist(methods=["POST"])
def create_from_pdf(
	file_url: str, supplier: str, purchase_order: str | None = None, rate_per_kg: float | None = None
) -> str:
	frappe.only_for(MANAGER_ROLES)
	file = frappe.get_doc("File", {"file_url": file_url})
	file.check_permission("read")
	content = file.get_content()
	data = parse_jindal_slip(read_pdf_text(content.encode() if isinstance(content, str) else content))
	return create_from_slip(
		data, supplier, purchase_order=purchase_order, rate_per_kg=rate_per_kg, source_file=file_url
	)


@frappe.whitelist(methods=["POST"])
def add_roll(loading_slip: str, batch_no: str, item: str, supplier_net_kg: str | float, reason: str) -> None:
	"""A roll on the truck but not on the slip, added by a manager who says why."""
	from ob_packstation.roll_inward import parse_kg

	frappe.only_for(MANAGER_ROLES)
	if not cstr(reason).strip():
		frappe.throw(_("Say why the roll is being added"))
	slip = frappe.get_doc(SLIP, loading_slip, for_update=True)
	if slip.purchase_receipt:
		frappe.throw(_("This slip already has a Purchase Receipt: enter the roll on a new slip"))
	slip.append(
		"rolls",
		{
			"batch_no": batch_no,
			"item": item,
			"supplier_net_kg": parse_kg(supplier_net_kg),
			"added_manually": 1,
			"note": cstr(reason).strip(),
		},
	)
	slip.save()
