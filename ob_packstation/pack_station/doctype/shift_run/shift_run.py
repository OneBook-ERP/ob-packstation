import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from ob_packstation.shift_run import KG_PRECISION, OPEN, apply_balance, run_key


class ShiftRun(Document):
	"""One line's tally for one shift. Created and totalled by the server as cartons arrive."""

	def validate(self):
		# The unique key behind "one run per line, shift and date", whoever creates the run.
		self.run_key = run_key(self.line, self.shift, self.shift_date)
		self.validate_closed_input()
		apply_balance(self)

	def validate_closed_input(self):
		"""Once closed, the input kg and its split are what the posting uses: a Desk save may not
		change them."""
		before = self.get_doc_before_save()
		if not before or (before.status or OPEN) == OPEN:
			return

		def kg(document):
			return [
				flt(document.input_kg, KG_PRECISION),
				*sorted((row.item or "", flt(row.input_kg_allocated, KG_PRECISION)) for row in document.items),
			]

		if kg(self) != kg(before):
			frappe.throw(
				_("Shift Run {0} is {1}: its input kg and allocation can no longer be changed").format(
					self.name, before.status
				)
			)
