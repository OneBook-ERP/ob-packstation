from frappe.model.document import Document

from ob_packstation.stock_posting import effective_basis, effective_mode, get_settings, validate_item_posting


class PackStationItem(Document):
	"""Another item a station may pack, with its own weight, count and stock posting settings."""

	def validate(self):
		"""Called by Pack Station.validate (Frappe does not run child validate on its own)."""
		settings = get_settings()
		validate_item_posting(self.item, effective_mode(self, settings), effective_basis(self, settings))
