import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from ob_packstation.item_standards import validate_standard_rows, validate_standards_against_stations
from ob_packstation.shift_run import (
	settings_shift_hint,
	validate_break_gap,
	validate_ratios,
	validate_shifts,
)
from ob_packstation.stock_posting import CARTON, RECEIVE, serial_batch_active, validate_station_items


class PackStationSettings(Document):
	"""Site defaults for posting received cartons to stock."""

	def onload(self):
		# The form shows "Activate serial numbers" only while the Stock Settings switch is off.
		self.set_onload("serial_batch_active", serial_batch_active())
		self.set_onload("shift_close_hint", settings_shift_hint(self))

	def validate(self):
		if cint(self.max_attempts) < 1:
			frappe.throw(_("Max Attempts must be at least 1"))
		validate_shifts(self)
		validate_ratios(self)
		validate_break_gap(self)
		validate_standard_rows(self)
		validate_standards_against_stations(self)
		if self.stock_rules_changed():
			validate_station_items(self)

	def stock_rules_changed(self) -> bool:
		"""Only a change that feeds the posting rules re-checks the stations; turning posting off never does."""
		# A Single never saved (or partly stored) may have no before-image: compare with the defaults.
		before = self.get_doc_before_save() or frappe._dict()

		def changed(field, default):
			# A partly stored Single reads missing values as empty: compare what the rules would use.
			return (before.get(field) or default) != (self.get(field) or default)

		return (
			changed("default_mode", RECEIVE)
			or changed("default_stock_basis", CARTON)
			or bool(cint(self.enable_stock_posting) and not cint(before.enable_stock_posting))
		)
