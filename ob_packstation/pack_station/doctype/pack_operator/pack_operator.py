import frappe
from frappe import _
from frappe.model.document import Document

CREDENTIAL_FIELDS = ("pin_hash", "pin_salt", "pin_iterations", "badge_hash")


class PackOperator(Document):
	"""A person who packs at the stations; the PIN and badge are only ever stored as hashes.

	Operators are never deleted (cartons link to them): disable one instead."""

	def validate(self):
		if not self.is_new() and self.operator_id != self.name:
			frappe.throw(_("Operator ID cannot be changed"), frappe.CannotChangeConstantError)
		self.validate_credentials_unchanged()
		self.validate_stations()

	def validate_credentials_unchanged(self):
		"""Hashes are written only by set_pin and set_badge, never by a form save or an import."""
		before = self.get_doc_before_save()
		for field in CREDENTIAL_FIELDS:
			stored = before.get(field) if before else None
			if (self.get(field) or None) != (stored or None):
				frappe.throw(_("Use Set PIN or Set Badge to change the login of an operator"))

	def validate_stations(self):
		seen = set()
		for row in self.stations:
			if row.station in seen:
				frappe.throw(_("Allowed Stations row {0}: {1} is already listed").format(row.idx, row.station))
			seen.add(row.station)

	def on_trash(self):
		frappe.throw(_("Pack Operators cannot be deleted; untick Enabled instead"))
