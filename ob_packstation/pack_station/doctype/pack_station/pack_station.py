import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from ob_packstation.item_standards import validate_station_against_standards
from ob_packstation.stock_posting import (
	DEFAULT_ITEM_OVERRIDES,
	default_item_row,
	effective_basis,
	effective_mode,
	get_settings,
	inherit_shift_close,
	validate_item_posting,
)

# Row fields that feed the stock posting rules; a change to any of them re-checks the row.
POSTING_ROW_FIELDS = ("item", "production_mode", "stock_basis", "allow_zero_valuation_rate", "enabled")


class PackStation(Document):
	"""A weighing station: a default item, plus further items the operator may switch to."""

	def onload(self):
		"""A hint when the station packs in Shift Close mode but has no line."""
		from ob_packstation.shift_run import station_shift_hint

		self.set_onload("shift_close_hint", station_shift_hint(self))
		self.set_onload("floor_plan_hint", self.floor_plan_hint())

	def floor_plan_hint(self) -> str | None:
		"""An enabled station with no Floor X / Floor Y does not appear on the Floor Plan grid."""
		if not self.enabled or ((self.floor_x or 0) >= 1 and (self.floor_y or 0) >= 1):
			return None
		return _(
			"This station has no position on the Floor Plan: set Floor X and Floor Y (counting from 1) "
			"to show it on the grid."
		)

	def validate(self):
		if not self.is_new() and self.station_code != frappe.db.get_value(
			"Pack Station", self.name, "station_code"
		):
			frappe.throw(_("Station Code cannot be changed"), frappe.CannotChangeConstantError)
		if (self.packs_per_carton or 0) <= 0:
			frappe.throw(_("Packs per Carton must be greater than zero"))
		if (self.items_per_pack or 0) <= 0:
			frappe.throw(_("Items per Pack must be greater than zero"))
		if (self.target_weight_grams or 0) <= 0:
			frappe.throw(_("Target Weight must be greater than zero"))
		if not 0 < (self.tolerance_grams or 0) < self.target_weight_grams:
			frappe.throw(_("Tolerance must be greater than zero and below the target"))
		self.validate_items()
		validate_station_against_standards(self)
		self.validate_stock_posting()

	def validate_stock_posting(self):
		"""Check what this save changes: a new or re-enabled station, a changed default item, changed rows.

		Disabled stations and rows are skipped, and unchanged rows are not re-checked, so a legacy row
		made invalid by a later change elsewhere never blocks an unrelated save (the posting job refuses
		it at run time).
		"""
		if not cint(self.enabled):
			return
		before = self.get_doc_before_save()
		recheck_all = before is None or not cint(before.enabled)
		settings = get_settings()
		if recheck_all or any(
			(before.get(field) or "") != (self.get(field) or "")
			for field in ("item", *DEFAULT_ITEM_OVERRIDES)
		):
			own = default_item_row(self)
			validate_item_posting(self.item, effective_mode(own, settings), effective_basis(own, settings))
		# Rows left on Use Site Default follow a Shift Close station: a change of the station's mode
		# re-checks them all.
		recheck_all = recheck_all or (before.get("production_mode") or "") != (
			self.get("production_mode") or ""
		)
		before_rows = {row.name: row for row in before.items} if before else {}
		for row in self.items:
			if not cint(row.enabled):
				continue
			old = before_rows.get(row.name)
			if (
				recheck_all
				or old is None
				or any((old.get(field) or "") != (row.get(field) or "") for field in POSTING_ROW_FIELDS)
			):
				validate_item_posting(
					row.item,
					effective_mode(inherit_shift_close(self, row, row.item), settings),
					effective_basis(row, settings),
				)

	def validate_items(self):
		"""Each listed item once (the default included), with settings a station can weigh against."""
		seen = {self.item}
		for row in self.items:
			label = _("Items row {0} ({1})").format(row.idx, row.item)
			if row.item in seen:
				frappe.throw(_("{0}: the item is already listed for this station").format(label))
			seen.add(row.item)
			if not frappe.db.exists("Item", row.item):
				frappe.throw(_("{0}: the item does not exist").format(label))
			target = row.target_weight_grams or 0
			tolerance = row.tolerance_grams or 0
			if target <= 0:
				frappe.throw(_("{0}: Target Weight must be greater than zero").format(label))
			if not 0 < tolerance < target:
				frappe.throw(_("{0}: Tolerance must be greater than zero and below the target").format(label))
			if (row.items_per_pack or 0) <= 0:
				frappe.throw(_("{0}: Items per Pack must be greater than zero").format(label))
			if (row.packs_per_carton or 0) <= 0:
				frappe.throw(_("{0}: Packs per Carton must be greater than zero").format(label))
