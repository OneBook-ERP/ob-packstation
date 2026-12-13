import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr, flt

EXPECTED = "Expected"
RECEIVED = "Received"
# What a row states about the roll that arrived: fixed once it is received.
RECEIVED_FIELDS = ("batch_no", "item", "supplier_net_kg", "supplier_gross_kg", "status")


class LoadingSlip(Document):
	"""The rolls a supplier says are on one truck. Measured weights live on each roll's Batch."""

	def validate(self):
		self.check_slip_number()
		self.check_received_rows()
		self.check_rolls()
		self.compare_invoice()

	def on_trash(self):
		if any(row.status == RECEIVED for row in self.rolls):
			frappe.throw(_("Rolls of this slip have been received, so it cannot be deleted"))

	def check_slip_number(self):
		other = frappe.db.get_value(
			"Loading Slip",
			{"supplier": self.supplier, "slip_no": self.slip_no, "name": ("!=", self.name or "")},
		)
		if other:
			frappe.throw(_("Loading slip {0} of {1} is already entered: {2}").format(self.slip_no, self.supplier, other))

	def check_received_rows(self):
		before = self.get_doc_before_save()
		if not before:
			return
		rows = {row.name: row for row in self.rolls}
		for old in before.rolls:
			if old.status != RECEIVED:
				continue
			new = rows.get(old.name)
			if not new or any(cstr(old.get(f)) != cstr(new.get(f)) for f in RECEIVED_FIELDS):
				frappe.throw(_("Roll {0} has been received: its row cannot change").format(old.batch_no))

	def check_rolls(self):
		seen = set()
		for row in self.rolls:
			row.batch_no = cstr(row.batch_no).strip()
			key = row.batch_no.upper()
			if key in seen:
				frappe.throw(_("Roll {0} is listed twice").format(row.batch_no))
			seen.add(key)
			if flt(row.supplier_net_kg) <= 0:
				frappe.throw(_("Roll {0} needs a supplier net weight above 0").format(row.batch_no))
			if row.status == EXPECTED:
				self.check_new_roll(row)

	def check_new_roll(self, row):
		if not frappe.db.get_value("Item", row.item, "has_batch_no"):
			frappe.throw(_("Item {0} needs batch tracking (Has Batch No) to receive rolls").format(row.item))
		other = frappe.db.get_value(
			"Loading Slip Roll",
			{"batch_no": row.batch_no, "parent": ("!=", self.name or ""), "status": ("!=", "Missing")},
			"parent",
		)
		if other:
			frappe.throw(_("Roll {0} is already on loading slip {1}").format(row.batch_no, other))
		if frappe.db.exists("Batch", row.batch_no):
			frappe.throw(_("Batch {0} already exists, so this roll was received before").format(row.batch_no))

	def compare_invoice(self):
		total = flt(sum(flt(row.supplier_net_kg) for row in self.rolls), 3)
		if flt(self.invoice_qty_kg) and abs(flt(self.invoice_qty_kg) - total) > 0.001:
			frappe.msgprint(
				_("The invoice says {0} kg but the rolls of this slip add up to {1} kg").format(
					flt(self.invoice_qty_kg, 3), total
				),
				indicator="orange",
			)
