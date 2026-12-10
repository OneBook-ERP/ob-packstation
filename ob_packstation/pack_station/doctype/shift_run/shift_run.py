import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from ob_packstation.shift_run import OPEN, RUN, apply_balance, run_key


class ShiftRun(Document):
	"""One line's tally for one shift. Created and totalled by the server as cartons arrive."""

	def validate(self):
		self.validate_editable()
		# The unique key behind "one run per line, shift and date", whoever creates the run.
		self.run_key = run_key(self.line, self.shift, self.shift_date)
		apply_balance(self)

	def validate_editable(self):
		"""Once closed, a run is the close engine's: a Desk or API save could write back a stale copy
		of the item rows (where each posted document is recorded). Its line, shift and date never
		change (they are its unique key). The engine writes with db.set_value, not save."""
		if self.is_new():
			return
		stored = frappe.db.get_value(
			RUN, self.name, ["status", "line", "shift", "shift_date"], as_dict=True, for_update=True
		)
		if not stored:
			return
		if (stored.status or OPEN) != OPEN:
			frappe.throw(
				_("Shift Run {0} is {1}: it can no longer be changed").format(self.name, stored.status)
			)
		if (stored.line, stored.shift, getdate(stored.shift_date)) != (
			self.line,
			self.shift,
			getdate(self.shift_date),
		):
			frappe.throw(_("The line, shift and date of Shift Run {0} cannot be changed").format(self.name))
