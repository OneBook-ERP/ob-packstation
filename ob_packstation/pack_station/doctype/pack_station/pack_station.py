import frappe
from frappe import _
from frappe.model.document import Document

from ob_packstation.stock_posting import effective_basis, effective_mode, get_settings, validate_item_posting


class PackStation(Document):
	"""A weighing station: a default item, plus further items the operator may switch to."""

	def validate(self):
		if not self.is_new() and self.station_code != frappe.db.get_value(
			"Pack Station", self.name, "station_code"
		):
			frappe.throw(_("Station Code cannot be changed"), frappe.CannotChangeConstantError)
		if (self.packs_per_carton or 0) <= 0:
			frappe.throw(_("Packs per Carton must be greater than zero"))
		if (self.items_per_pack or 0) <= 0:
			frappe.throw(_("Items per Pack must be greater than zero"))
		if (self.target_weight_grams or 0) <= 0:
			frappe.throw(_("Target Weight must be greater than zero"))
		if not 0 < (self.tolerance_grams or 0) < self.target_weight_grams:
			frappe.throw(_("Tolerance must be greater than zero and below the target"))
		self.validate_items()
		self.validate_stock_posting()

	def validate_stock_posting(self):
		"""The default item posts with the site defaults; listed items check their own overrides."""
		settings = get_settings()
		validate_item_posting(self.item, effective_mode(None, settings), effective_basis(None, settings))
		for row in self.items:
			row.validate()

	def validate_items(self):
		"""Each listed item once (the default included), with settings a station can weigh against."""
		seen = {self.item}
		for row in self.items:
			label = _("Items row {0} ({1})").format(row.idx, row.item)
			if row.item in seen:
				frappe.throw(_("{0}: the item is already listed for this station").format(label))
			seen.add(row.item)
			if not frappe.db.exists("Item", row.item):
				frappe.throw(_("{0}: the item does not exist").format(label))
			target = row.target_weight_grams or 0
			tolerance = row.tolerance_grams or 0
			if target <= 0:
				frappe.throw(_("{0}: Target Weight must be greater than zero").format(label))
			if not 0 < tolerance < target:
				frappe.throw(_("{0}: Tolerance must be greater than zero and below the target").format(label))
			if (row.items_per_pack or 0) <= 0:
				frappe.throw(_("{0}: Items per Pack must be greater than zero").format(label))
			if (row.packs_per_carton or 0) <= 0:
				frappe.throw(_("{0}: Packs per Carton must be greater than zero").format(label))
