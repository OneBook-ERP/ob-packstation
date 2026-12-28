import frappe
from frappe import _
from frappe.model import no_value_fields
from frappe.model.document import Document
from frappe.utils import cint, get_datetime

# The closed box as the station weighed it (spec 4.5); a carton not box weighed has its net as gross.
BOX_FIELDS = [
	"box_weighed",
	"packing_weight_grams",
	"box_tolerance_grams",
	"expected_gross_grams",
	"gross_weight_grams",
	"box_override",
	"override_reason",
	"override_supervisor",
]
IMMUTABLE_FIELDS = [
	"carton_code",
	"station",
	"item",
	"pack_count",
	"packs_per_carton",
	"items_per_pack",
	"qty",
	"total_weight_grams",
	"target_weight_grams",
	"tolerance_grams",
	"is_partial",
	"closed_at",
	"received_at",
	"operator",
	"closed_by",
	"roll_run",
	*BOX_FIELDS,
]
IMMUTABLE_PACK_FIELDS = ["sequence", "weight_grams", "weighed_at"]
# Set once, when the station reports the label printed or skipped; fixed from then on.
LABEL_FIELDS = ["label_status", "label_printed_at", "label_skipped_by", "label_skip_reason"]
# Written only by the stock posting job (a save with flags.stock_posting set), never by a Desk save.
STOCK_FIELDS = [
	"stock_status",
	"stock_entry",
	"stock_mode_used",
	"stock_error",
	"stock_posted_at",
	"stock_attempts",
	"cancelled_stock_entry",
]
# The only fields the posting job may change. A manager may pin the last three before posting.
# Set by the server when the carton joins a Shift Run (see ob_packstation.shift_run).
SHIFT_FIELDS = ["shift_run", "late_for_shift"]
STOCK_POSTING_FIELDS = [*STOCK_FIELDS, *SHIFT_FIELDS, "work_order", "warehouse", "company"]
# Stock statuses with a Stock Entry behind them: the carton's stock context is fixed.
POSTED_STATUSES = ("Draft", "Posted")


class Carton(Document):
	"""A closed carton of weighed packs; the proof record cannot be edited after creation."""

	def onload(self):
		"""The form's posting banner (on or off, mode, basis) and the carton's Serial No, if any."""
		from ob_packstation.stock_posting import posting_summary

		self.set_onload("posting", posting_summary(self))
		self.set_onload("serial_no", frappe.db.exists("Serial No", self.name) or None)
		from ob_packstation.shift_run import shift_info

		self.set_onload("shift", shift_info(self))

	def before_insert(self):
		"""A new carton has no stock posting yet, whatever the caller sent."""
		self.stock_status = "Not Applicable"
		for field in STOCK_FIELDS[1:]:
			self.set(field, 0 if field == "stock_attempts" else None)

	def on_update(self):
		"""A carton voided (or restored) while it sits in a Shift Run changes that run's totals."""
		before = self.get_doc_before_save()
		if self.shift_run and before and before.status != self.status:
			from ob_packstation.shift_run import refresh_totals

			refresh_totals(self.shift_run)

	def validate(self):
		self.validate_quantity()
		self.validate_totals()
		if self.is_new():
			self.validate_box()
		self.validate_sequences()
		self.validate_unchanged()
		self.validate_shift_run_open()

	def validate_totals(self):
		expected_total = sum(pack.weight_grams or 0 for pack in self.packs)
		if self.total_weight_grams != expected_total:
			frappe.throw(
				_("Total weight {0} g does not match packs total {1} g").format(
					self.total_weight_grams, expected_total
				)
			)
		if self.pack_count != len(self.packs):
			frappe.throw(
				_("Pack count {0} does not match {1} pack rows").format(self.pack_count, len(self.packs))
			)

	def validate_box(self):
		"""A weighed box has a gross above zero and an override a reason; any other carton's gross is its net."""
		if not cint(self.box_weighed):
			self.gross_weight_grams = self.total_weight_grams
			return
		if cint(self.gross_weight_grams) <= 0:
			frappe.throw(_("A weighed box needs a gross weight above 0 g"))
		if cint(self.box_override) and not (self.override_reason or "").strip():
			frappe.throw(_("A box accepted by a supervisor needs a reason"))

	def validate_quantity(self):
		"""Quantity is packs times items per pack; a new carton without one gets it computed."""
		if cint(self.items_per_pack) <= 0:
			frappe.throw(_("Items per Pack must be greater than zero"))
		expected = cint(self.pack_count) * cint(self.items_per_pack)
		if self.is_new() and not self.qty:
			self.qty = expected
		if cint(self.qty) != expected:
			frappe.throw(
				_("Quantity {0} does not match {1} packs of {2} items").format(
					self.qty, self.pack_count, self.items_per_pack
				)
			)

	def validate_sequences(self):
		sequences = sorted(pack.sequence for pack in self.packs)
		if not sequences or sequences != list(range(1, len(sequences) + 1)):
			frappe.throw(_("Pack sequence numbers must run 1 to {0} without gaps").format(len(self.packs)))

	def validate_unchanged(self):
		"""Reject edits to the weighing record of an existing carton."""
		before = self.get_doc_before_save()
		if before is None or frappe.flags.in_install or frappe.flags.in_patch or frappe.flags.in_migrate:
			return
		changed = [
			field
			for field in IMMUTABLE_FIELDS
			if self.normalize(self, field) != self.normalize(before, field)
		]
		if self.pack_rows(self) != self.pack_rows(before):
			changed.append("packs")
		if (before.label_status or "Pending") != "Pending":
			changed += self.changed_fields(before, LABEL_FIELDS)
		if self.flags.stock_posting:
			changed += self.changed_fields(before, self.data_fieldnames(), exclude=STOCK_POSTING_FIELDS)
		else:
			changed += self.changed_fields(before, [*STOCK_FIELDS, *SHIFT_FIELDS])
			if before.stock_entry or before.stock_status in POSTED_STATUSES:
				changed += self.changed_fields(before, ["status", "work_order", "warehouse", "company"])
		if changed:
			changed = list(dict.fromkeys(changed))
			frappe.throw(_("A closed carton cannot be changed: {0}").format(", ".join(changed)))

	def validate_shift_run_open(self):
		"""A carton counted in a closed Shift Run stays as it was posted: no void or restore."""
		before = self.get_doc_before_save()
		if not before or not self.shift_run or self.flags.stock_posting or before.status == self.status:
			return
		status = frappe.db.get_value("Shift Run", self.shift_run, "status", for_update=True)
		if status and status != "Open":
			frappe.throw(
				_(
					"Carton {0} is in Shift Run {1}, which is {2}: it can no longer be voided or restored"
				).format(self.name, self.shift_run, status)
			)

	def changed_fields(self, before, fields, exclude=()):
		return [
			field
			for field in fields
			if field not in exclude and self.normalize(self, field) != self.normalize(before, field)
		]

	def data_fieldnames(self):
		"""Every value field (tables are compared by pack_rows)."""
		return [df.fieldname for df in self.meta.fields if df.fieldtype not in no_value_fields]

	@staticmethod
	def normalize(document, field):
		value = document.get(field)
		fieldtype = document.meta.get_field(field).fieldtype
		if fieldtype in ("Int", "Check"):
			return cint(value)
		if fieldtype == "Datetime":
			return get_datetime(value) if value else None
		return value or ""

	@staticmethod
	def pack_rows(document):
		return [
			(
				cint(pack.sequence),
				cint(pack.weight_grams),
				get_datetime(pack.weighed_at) if pack.weighed_at else None,
			)
			for pack in document.packs
		]
