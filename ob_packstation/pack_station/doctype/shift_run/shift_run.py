from frappe.model.document import Document

from ob_packstation.shift_run import apply_balance, run_key


class ShiftRun(Document):
	"""One line's tally for one shift. Created and totalled by the server as cartons arrive."""

	def validate(self):
		# The unique key behind "one run per line, shift and date", whoever creates the run.
		self.run_key = run_key(self.line, self.shift, self.shift_date)
		apply_balance(self)
