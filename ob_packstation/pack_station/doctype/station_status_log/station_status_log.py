import frappe
from frappe.model.document import Document


class StationStatusLog(Document):
	"""One stretch of a station state (online, offline, scale or printer state), written by the system only."""


def on_doctype_update():
	"""The open-row lookup of status_log.record_state reads (station, kind, open) with a lock: give it
	its own index so the lock covers only those rows, never the whole table."""
	from ob_packstation.status_log import OPEN_ROW_FIELDS, OPEN_ROW_INDEX

	frappe.db.add_index("Station Status Log", OPEN_ROW_FIELDS, OPEN_ROW_INDEX)
