import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr, flt, get_datetime, getdate

from ob_packstation.shift_run import OPEN, RUN, apply_balance, desk_state, run_key


class ShiftRun(Document):
	"""One line's tally for one shift. Created and totalled by the server as cartons arrive."""

	def onload(self):
		"""What the form offers (buttons, indicator, error), decided here."""
		self.set_onload("desk", desk_state(self))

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
		self.validate_open_edit()

	def validate_open_edit(self):
		"""While Open, the server owns every tally (cartons, kg, ratios, the item and operator rows):
		a Desk save may change only the input kg and each item's allocated input kg. A form that was
		loaded earlier is already refused by Frappe's modified check."""
		stored = frappe.get_doc(RUN, self.name)
		for field in self.meta.fields:
			if field.fieldtype in frappe.model.no_value_fields or field.fieldname in ("input_kg", "run_key"):
				continue
			if _same(field, stored.get(field.fieldname), self.get(field.fieldname)):
				continue
			frappe.throw(_("{0} cannot be edited: the server keeps the tallies of an Open run").format(_(field.label)))
		for table in ("items", "operators"):
			label = _(self.meta.get_field(table).label)
			old = {row.name: row for row in stored.get(table)}
			rows = self.get(table)
			if len(rows) != len(old) or {row.name for row in rows} != set(old):
				frappe.throw(_("{0} rows cannot be added or removed: the server keeps them").format(label))
			for row in rows:
				for field in row.meta.fields:
					if field.fieldtype in frappe.model.no_value_fields or (
						table == "items" and field.fieldname == "input_kg_allocated"
					):
						continue
					if not _same(field, old[row.name].get(field.fieldname), row.get(field.fieldname)):
						frappe.throw(
							_("{0}: {1} cannot be edited: the server keeps the tallies of an Open run").format(
								label, _(field.label)
							)
						)


def _same(field, before, after) -> bool:
	"""Two values of a field are the same (empty, zero and rounding differences do not count)."""
	if field.fieldtype in ("Float", "Int", "Percent", "Currency"):
		return flt(before, 6) == flt(after, 6)
	if field.fieldtype == "Date":
		return (getdate(before) if before else None) == (getdate(after) if after else None)
	if field.fieldtype == "Datetime":
		return (get_datetime(before) if before else None) == (get_datetime(after) if after else None)
	return cstr(before) == cstr(after)
