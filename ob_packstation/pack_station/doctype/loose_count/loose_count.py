from frappe.model.document import Document


class LooseCount(Document):
	"""Loose packs and pieces left at the end of a shift: the next shift's opening balance."""
