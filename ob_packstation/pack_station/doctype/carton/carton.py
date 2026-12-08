import frappe
from frappe import _
from frappe.model.document import Document


class Carton(Document):
	"""A closed carton of weighed packs."""

	def validate(self):
		self.validate_totals()

	def validate_totals(self):
		expected_total = sum(pack.weight_grams or 0 for pack in self.packs)
		if self.total_weight_grams != expected_total:
			frappe.throw(_("Total weight {0} g does not match packs total {1} g").format(self.total_weight_grams, expected_total))
		if self.pack_count != len(self.packs):
			frappe.throw(_("Pack count {0} does not match {1} pack rows").format(self.pack_count, len(self.packs)))
