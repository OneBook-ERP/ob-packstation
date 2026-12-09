from frappe.model.document import Document

from ob_packstation.stock_posting import validate_station_items


class PackStationSettings(Document):
	"""Site defaults for posting received cartons to stock."""

	def validate(self):
		validate_station_items(self)
