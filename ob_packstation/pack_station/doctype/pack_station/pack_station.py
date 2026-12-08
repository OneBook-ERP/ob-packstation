import frappe
from frappe import _
from frappe.model.document import Document


class PackStation(Document):
	"""A weighing station fixed to one item."""

	def validate(self):
		if not self.is_new() and self.station_code != frappe.db.get_value("Pack Station", self.name, "station_code"):
			frappe.throw(_("Station Code cannot be changed"), frappe.CannotChangeConstantError)
		if (self.packs_per_carton or 0) <= 0:
			frappe.throw(_("Packs per Carton must be greater than zero"))
		if (self.items_per_pack or 0) <= 0:
			frappe.throw(_("Items per Pack must be greater than zero"))
		if (self.target_weight_grams or 0) <= 0:
			frappe.throw(_("Target Weight must be greater than zero"))
		if (self.tolerance_grams or 0) < 0:
			frappe.throw(_("Tolerance cannot be negative"))
