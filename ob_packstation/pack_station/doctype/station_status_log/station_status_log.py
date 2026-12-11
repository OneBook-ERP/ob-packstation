from frappe.model.document import Document


class StationStatusLog(Document):
	"""One stretch of a station state (online, offline, scale or printer state), written by the system only."""
