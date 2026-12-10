import frappe
from frappe.exceptions import ValidationError
from frappe.tests import IntegrationTestCase

from ob_packstation.stock_posting import effective_basis, effective_mode, get_settings
from ob_packstation.tests.site_settings import use_default_settings

RECEIVE = "Receive Finished Goods"
COMPLETE = "Complete Work Order"
SITE_DEFAULT = "Use Site Default"
STOCK_FIELDS = (
	"stock_status",
	"stock_entry",
	"stock_mode_used",
	"stock_error",
	"stock_posted_at",
	"stock_attempts",
)
SERIAL_MESSAGE = "Serial tracking needs the Carton basis"
MODE_A_MESSAGE = "Turn off 'Make Serial No / Batch from Work Order'"
ROLES = ("Pack Station Manager", "Pack Station User")


class TestPackStationSettings(IntegrationTestCase):
	def setUp(self):
		# Cleanups run last-in first-out: roll back first, then drop the cached settings.
		self.addCleanup(frappe.clear_document_cache, "Pack Station Settings", "Pack Station Settings")
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		self.item = frappe.get_all("Item", limit=1, pluck="name")[0]
		self.station = frappe.get_doc(
			{
				"doctype": "Pack Station",
				"station_code": "TS1",
				"item": self.item,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 12,
				"items_per_pack": 24,
			}
		).insert()

	# -- helpers --------------------------------------------------------------

	def ensure_uom(self, name, whole=1):
		if not frappe.db.exists("UOM", name):
			frappe.get_doc({"doctype": "UOM", "uom_name": name, "must_be_whole_number": whole}).insert()
		else:
			frappe.db.set_value("UOM", name, "must_be_whole_number", whole)

	def make_item(self, code, stock_uom="Box", serial=0, conversions=()):
		self.ensure_uom(stock_uom, frappe.db.get_value("UOM", stock_uom, "must_be_whole_number") or 0)
		for uom, _factor in conversions:
			self.ensure_uom(uom)
		item = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": "All Item Groups",
				"stock_uom": stock_uom,
				"is_stock_item": 1,
				"uoms": [{"uom": uom, "conversion_factor": factor} for uom, factor in conversions],
			}
		)
		# Regional apps (India Compliance) make an HSN code mandatory: borrow an existing item's.
		if item.meta.has_field("gst_hsn_code"):
			item.gst_hsn_code = frappe.db.get_value("Item", {"gst_hsn_code": ["is", "set"]}, "gst_hsn_code")
		item.insert()
		if serial:
			frappe.db.set_value("Item", code, "has_serial_no", 1)
		return code

	def add_row(self, item, **values):
		row = {
			"item": item,
			"target_weight_grams": 4500,
			"tolerance_grams": 100,
			"packs_per_carton": 6,
			"items_per_pack": 24,
		}
		row.update(values)
		station = frappe.get_doc("Pack Station", self.station.name)
		station.append("items", row)
		return station

	def make_carton(self, code):
		return frappe.get_doc(
			{
				"doctype": "Carton",
				"carton_code": code,
				"station": self.station.name,
				"item": self.item,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"pack_count": 1,
				"total_weight_grams": 500,
				"status": "Closed",
				"packs": [{"sequence": 1, "weight_grams": 500}],
			}
		).insert()

	def set_mode_a_serial_switch(self, value):
		frappe.db.set_single_value("Manufacturing Settings", "make_serial_no_batch_from_work_order", value)

	# -- settings ---------------------------------------------------------------

	def test_settings_is_a_single_with_safe_defaults(self):
		meta = frappe.get_meta("Pack Station Settings")
		self.assertTrue(meta.issingle)
		# The doctype's own defaults, whatever this site stores.
		defaults = {
			"enable_stock_posting": "0",
			"default_mode": RECEIVE,
			"default_stock_basis": "Carton",
			"auto_submit": "1",
			"if_no_work_order": "Hold for review",
			"posting_user": "Administrator",
			"max_attempts": "5",
			"default_target_warehouse": None,
		}
		self.assertEqual({field: meta.get_field(field).default for field in defaults}, defaults)
		# What the posting code reads when the site stores nothing.
		settings = get_settings()
		self.assertEqual(settings.enable_stock_posting, 0)
		self.assertEqual(settings.default_mode, RECEIVE)
		self.assertEqual(settings.default_stock_basis, "Carton")
		self.assertEqual(settings.auto_submit, 1)
		self.assertEqual(settings.if_no_work_order, "Hold for review")
		self.assertEqual(settings.posting_user, "Administrator")
		self.assertEqual(settings.max_attempts, 5)
		self.assertFalse(settings.default_target_warehouse)
		self.assertEqual(meta.get_field("default_mode").options.split("\n"), [RECEIVE, COMPLETE, "Shift Close"])
		self.assertEqual(
			meta.get_field("default_stock_basis").options.split("\n"), ["Carton", "Pack", "Piece"]
		)
		self.assertEqual(
			meta.get_field("if_no_work_order").options.split("\n"),
			["Hold for review", "Receive as finished goods"],
		)
		self.assertEqual(meta.get_field("default_target_warehouse").options, "Warehouse")
		self.assertEqual(meta.get_field("posting_user").options, "User")

	def test_stored_site_settings_do_not_leak_into_the_tests(self):
		# The site may store a warehouse and posting on; use_default_settings hides both.
		frappe.db.set_single_value(
			"Pack Station Settings",
			{
				"enable_stock_posting": 1,
				"default_target_warehouse": frappe.get_all("Warehouse", limit=1, pluck="name")[0],
			},
		)
		frappe.clear_document_cache("Pack Station Settings", "Pack Station Settings")
		self.assertEqual(get_settings().enable_stock_posting, 1)
		use_default_settings(self)
		settings = get_settings()
		self.assertEqual((settings.enable_stock_posting, settings.default_target_warehouse), (0, None))

	def test_settings_with_defaults_save(self):
		settings = frappe.get_doc("Pack Station Settings")
		settings.max_attempts = 7
		settings.save()
		self.assertEqual(frappe.db.get_single_value("Pack Station Settings", "max_attempts"), 7)

	# -- schema -----------------------------------------------------------------

	def test_station_item_has_mode_basis_and_zero_rate_overrides(self):
		meta = frappe.get_meta("Pack Station Item")
		self.assertEqual(
			meta.get_field("production_mode").options.split("\n"), [SITE_DEFAULT, RECEIVE, COMPLETE, "Shift Close"]
		)
		self.assertEqual(meta.get_field("production_mode").default, SITE_DEFAULT)
		self.assertEqual(
			meta.get_field("stock_basis").options.split("\n"), [SITE_DEFAULT, "Carton", "Pack", "Piece"]
		)
		self.assertEqual(meta.get_field("stock_basis").default, SITE_DEFAULT)
		self.assertEqual(meta.get_field("allow_zero_valuation_rate").fieldtype, "Check")
		station = self.add_row(self.make_item("_TS Plain Item"))
		station.save()
		row = station.items[0]
		self.assertEqual(
			(row.production_mode, row.stock_basis, row.allow_zero_valuation_rate),
			(SITE_DEFAULT, SITE_DEFAULT, 0),
		)

	def test_station_has_warehouse_workstation_and_read_only_telemetry(self):
		meta = frappe.get_meta("Pack Station")
		self.assertEqual(meta.get_field("target_warehouse").options, "Warehouse")
		self.assertEqual(meta.get_field("workstation").options, "Workstation")
		for field, fieldtype in (
			("sync_pending", "Int"),
			("scale_state", "Data"),
			("printer_state", "Data"),
			("software_version", "Data"),
		):
			self.assertEqual(meta.get_field(field).fieldtype, fieldtype, field)
			self.assertTrue(meta.get_field(field).read_only, field)

	def test_station_with_telemetry_still_saves(self):
		frappe.db.set_value(
			"Pack Station",
			self.station.name,
			{
				"sync_pending": 6,
				"scale_state": "ok",
				"printer_state": "paper out",
				"software_version": "1.4.0",
			},
			update_modified=False,
		)
		station = frappe.get_doc("Pack Station", self.station.name)
		station.enabled = 0
		station.save()
		self.assertEqual(
			frappe.db.get_value(
				"Pack Station", self.station.name, ["sync_pending", "software_version", "enabled"]
			),
			(6, "1.4.0", 0),
		)

	def test_carton_stock_fields_are_read_only_with_their_options(self):
		meta = frappe.get_meta("Carton")
		for field in STOCK_FIELDS:
			self.assertTrue(meta.get_field(field).read_only, field)
		self.assertEqual(
			meta.get_field("stock_status").options.split("\n"),
			["Not Applicable", "Pending", "Draft", "Posted", "Failed", "Held", "Cancelled", "Awaiting Shift Close"],
		)
		self.assertEqual(meta.get_field("stock_status").default, "Not Applicable")
		self.assertEqual(meta.get_field("stock_entry").options, "Stock Entry")
		self.assertEqual(
			[meta.get_field(field).fieldtype for field in STOCK_FIELDS],
			["Select", "Link", "Data", "Small Text", "Datetime", "Int"],
		)

	def test_new_carton_is_not_applicable(self):
		self.assertEqual(self.make_carton("TS1-0001").stock_status, "Not Applicable")

	# -- carton immutability -------------------------------------------------------

	def test_desk_save_cannot_change_stock_fields(self):
		self.make_carton("TS1-0002")
		for field, value in (
			("stock_status", "Posted"),
			("stock_mode_used", RECEIVE),
			("stock_error", "made up"),
			("stock_posted_at", "2026-12-09 10:00:00"),
			("stock_attempts", 3),
		):
			carton = frappe.get_doc("Carton", "TS1-0002")
			carton.set(field, value)
			with self.assertRaises(ValidationError, msg=field):
				carton.save()
		self.assertEqual(frappe.db.get_value("Carton", "TS1-0002", "stock_status"), "Not Applicable")

	def test_posting_path_may_change_only_the_allow_list(self):
		self.make_carton("TS1-0003")
		warehouse = frappe.get_all("Warehouse", filters={"is_group": 0}, limit=1, pluck="name")[0]
		company = frappe.db.get_value("Warehouse", warehouse, "company")
		carton = frappe.get_doc("Carton", "TS1-0003")
		carton.flags.stock_posting = True
		carton.update(
			{
				"stock_status": "Failed",
				"stock_mode_used": RECEIVE,
				"stock_error": "Item has no valuation rate",
				"stock_posted_at": "2026-12-09 10:00:00",
				"stock_attempts": 1,
				"warehouse": warehouse,
				"company": company,
			}
		)
		carton.save()
		self.assertEqual(
			frappe.db.get_value("Carton", "TS1-0003", ["stock_status", "stock_attempts", "warehouse"]),
			("Failed", 1, warehouse),
		)
		for field, value in (("status", "Voided"), ("review_note", "job wrote this"), ("qty", 9)):
			carton = frappe.get_doc("Carton", "TS1-0003")
			carton.flags.stock_posting = True
			carton.set(field, value)
			with self.assertRaises(ValidationError, msg=field):
				carton.save()

	def test_a_manager_may_pin_a_warehouse_before_posting_but_not_after(self):
		self.make_carton("TS1-0004")
		warehouses = frappe.get_all("Warehouse", filters={"is_group": 0}, limit=2, pluck="name")
		carton = frappe.get_doc("Carton", "TS1-0004")
		carton.warehouse = warehouses[0]
		carton.save()
		frappe.db.set_value("Carton", "TS1-0004", "stock_status", "Posted", update_modified=False)
		for field, value in (
			("warehouse", warehouses[-1] if len(warehouses) > 1 else None),
			("status", "Voided"),
		):
			carton = frappe.get_doc("Carton", "TS1-0004")
			carton.set(field, value)
			with self.assertRaises(ValidationError, msg=field):
				carton.save()

	# -- validation -------------------------------------------------------------

	def test_serial_item_with_pack_or_piece_override_is_refused(self):
		item = self.make_item("_TS Serial Item", serial=1, conversions=(("Pack", 1), ("Piece", 1)))
		for basis in ("Pack", "Piece"):
			with self.assertRaisesRegex(ValidationError, SERIAL_MESSAGE, msg=basis):
				self.add_row(item, stock_basis=basis).save()
		self.add_row(item, stock_basis="Carton").save()

	def test_serial_item_refused_when_the_site_default_becomes_pack(self):
		item = self.make_item("_TS Serial Default", serial=1, conversions=(("Pack", 1),))
		self.add_row(item).save()
		settings = frappe.get_doc("Pack Station Settings")
		settings.default_stock_basis = "Pack"
		with self.assertRaisesRegex(ValidationError, SERIAL_MESSAGE):
			settings.save()

	def test_serial_default_item_of_a_station_follows_the_site_default(self):
		item = self.make_item("_TS Serial Station Default", serial=1, conversions=(("Piece", 1),))
		frappe.db.set_value("Pack Station", self.station.name, "item", item)
		settings = frappe.get_doc("Pack Station Settings")
		settings.default_stock_basis = "Piece"
		with self.assertRaisesRegex(ValidationError, SERIAL_MESSAGE):
			settings.save()

	def test_pack_or_piece_basis_needs_a_uom_conversion(self):
		self.ensure_uom("Piece")
		item = self.make_item("_TS No Conversion")
		with self.assertRaises(ValidationError) as caught:
			self.add_row(item, stock_basis="Piece").save()
		self.assertIn(f"Missing UOM conversion Piece for item {item}", str(caught.exception))
		with self.assertRaisesRegex(ValidationError, f"Missing UOM conversion Pack for item {item}"):
			self.add_row(item, stock_basis="Pack").save()

	def test_fractional_conversion_refused_for_a_whole_number_stock_uom(self):
		self.ensure_uom("Box", 1)
		item = self.make_item("_TS Fraction", stock_uom="Box", conversions=(("Piece", 0.25), ("Pack", 6)))
		with self.assertRaisesRegex(ValidationError, "whole number"):
			self.add_row(item, stock_basis="Piece").save()
		self.add_row(item, stock_basis="Pack").save()

	def test_fractional_conversion_allowed_when_the_stock_uom_allows_fractions(self):
		self.ensure_uom("_TS Kilogram", 0)
		item = self.make_item("_TS Kilo Item", stock_uom="_TS Kilogram", conversions=(("Piece", 0.25),))
		self.add_row(item, stock_basis="Piece").save()

	def test_piece_basis_where_piece_is_the_stock_uom_needs_no_conversion(self):
		self.ensure_uom("Piece", 1)
		item = self.make_item("_TS Piece Stock", stock_uom="Piece")
		self.add_row(item, stock_basis="Piece").save()

	def test_settings_refuse_a_default_basis_an_item_cannot_convert(self):
		self.ensure_uom("Pack")
		item = self.make_item("_TS Default No Conversion")
		self.add_row(item).save()
		settings = frappe.get_doc("Pack Station Settings")
		settings.default_stock_basis = "Pack"
		with self.assertRaisesRegex(ValidationError, f"Missing UOM conversion Pack for item {item}"):
			settings.save()

	def test_mode_a_refused_while_work_orders_make_serials(self):
		self.set_mode_a_serial_switch(1)
		settings = frappe.get_doc("Pack Station Settings")
		settings.default_mode = COMPLETE
		with self.assertRaisesRegex(ValidationError, MODE_A_MESSAGE):
			settings.save()
		item = self.make_item("_TS Mode A Item")
		with self.assertRaisesRegex(ValidationError, MODE_A_MESSAGE):
			self.add_row(item, production_mode=COMPLETE).save()
		self.add_row(item, production_mode=RECEIVE).save()

	def test_mode_a_allowed_with_the_work_order_serial_switch_off(self):
		self.set_mode_a_serial_switch(0)
		item = self.make_item("_TS Mode A Off")
		self.add_row(item, production_mode=COMPLETE).save()
		settings = frappe.get_doc("Pack Station Settings")
		settings.default_mode = COMPLETE
		settings.save()

	# -- fix round 1: validation scope (I1) ----------------------------------------

	def make_legacy_invalid_station(self):
		"""Station TS1 with two rows that were valid when saved and are invalid now."""
		self.set_mode_a_serial_switch(0)
		mode_a = self.make_item("_TS Legacy Mode A")
		serial = self.make_item("_TS Legacy Serial", serial=1, conversions=(("Pack", 1),))
		station = self.add_row(mode_a, production_mode=COMPLETE)
		station.append(
			"items",
			{
				"item": serial,
				"target_weight_grams": 4500,
				"tolerance_grams": 100,
				"packs_per_carton": 6,
				"items_per_pack": 24,
			},
		)
		station.save()
		frappe.db.set_value("Pack Station Item", station.items[1].name, "stock_basis", "Pack")
		self.set_mode_a_serial_switch(1)
		with self.assertRaises(ValidationError):  # the legacy data really is invalid now
			self.add_row(self.make_item("_TS Legacy Probe"), production_mode=COMPLETE).save()
		return station.name

	def posting_enabled_settings(self):
		"""Posting turned on while the data was valid, then the legacy rows went bad."""
		settings = frappe.get_doc("Pack Station Settings")
		settings.enable_stock_posting = 1
		settings.save()
		self.make_legacy_invalid_station()
		return frappe.get_doc("Pack Station Settings")

	def test_turning_posting_off_ignores_invalid_legacy_rows(self):
		settings = self.posting_enabled_settings()
		settings.enable_stock_posting = 0
		settings.save()
		self.assertEqual(frappe.db.get_single_value("Pack Station Settings", "enable_stock_posting"), 0)

	def test_changing_max_attempts_ignores_invalid_legacy_rows(self):
		settings = self.posting_enabled_settings()
		settings.max_attempts = 9
		settings.save()

	def test_a_partly_stored_settings_record_ignores_invalid_legacy_rows(self):
		self.make_legacy_invalid_station()
		frappe.db.set_single_value("Pack Station Settings", "enable_stock_posting", 1)
		frappe.clear_document_cache("Pack Station Settings", "Pack Station Settings")
		settings = frappe.get_doc("Pack Station Settings")
		settings.enable_stock_posting = 0
		settings.max_attempts = 5
		settings.save()

	def test_disabling_a_station_ignores_its_invalid_rows(self):
		name = self.make_legacy_invalid_station()
		station = frappe.get_doc("Pack Station", name)
		station.enabled = 0
		station.save()
		self.assertEqual(frappe.db.get_value("Pack Station", name, "enabled"), 0)

	def test_changing_a_tolerance_ignores_unchanged_invalid_rows(self):
		name = self.make_legacy_invalid_station()
		station = frappe.get_doc("Pack Station", name)
		station.tolerance_grams = 12
		station.save()
		self.assertEqual(frappe.db.get_value("Pack Station", name, "tolerance_grams"), 12)

	def test_a_changed_row_is_still_checked(self):
		name = self.make_legacy_invalid_station()
		station = frappe.get_doc("Pack Station", name)
		station.items[1].tolerance_grams = 90
		station.save()  # an unrelated row field: not re-checked
		station = frappe.get_doc("Pack Station", name)
		station.items[1].stock_basis = "Piece"
		with self.assertRaisesRegex(ValidationError, SERIAL_MESSAGE):
			station.save()

	def test_re_enabling_a_station_checks_its_rows(self):
		name = self.make_legacy_invalid_station()
		frappe.db.set_value("Pack Station", name, "enabled", 0)
		station = frappe.get_doc("Pack Station", name)
		station.enabled = 1
		with self.assertRaises(ValidationError):
			station.save()

	def test_turning_posting_on_checks_enabled_stations(self):
		self.make_legacy_invalid_station()
		settings = frappe.get_doc("Pack Station Settings")
		settings.enable_stock_posting = 1
		with self.assertRaisesRegex(ValidationError, MODE_A_MESSAGE):
			settings.save()

	def test_disabled_rows_and_disabled_items_are_not_checked(self):
		serial = self.make_item("_TS Disabled Row Serial", serial=1, conversions=(("Pack", 1),))
		self.add_row(serial, stock_basis="Pack", enabled=0).save()
		retired = self.make_item("_TS Retired Serial", serial=1, conversions=(("Pack", 1),))
		frappe.db.set_value("Item", retired, "disabled", 1)
		self.add_row(retired, stock_basis="Pack").save()

	def test_settings_skip_disabled_stations_rows_and_items(self):
		self.set_mode_a_serial_switch(1)
		frappe.db.set_value("Pack Station", {"name": ["is", "set"]}, "enabled", 0)
		mode_a = self.make_item("_TS Skipped Mode A")
		self.set_mode_a_serial_switch(0)
		self.add_row(mode_a, production_mode=COMPLETE).save()
		self.set_mode_a_serial_switch(1)
		settings = frappe.get_doc("Pack Station Settings")
		settings.enable_stock_posting = 1
		settings.save()

	def test_max_attempts_must_be_at_least_one(self):
		settings = frappe.get_doc("Pack Station Settings")
		settings.max_attempts = 0
		with self.assertRaisesRegex(ValidationError, "Max Attempts must be at least 1"):
			settings.save()

	# -- fix round 1: carton (M1, M3) ------------------------------------------------

	def test_a_new_carton_always_starts_without_stock(self):
		carton = frappe.get_doc(
			{
				"doctype": "Carton",
				"carton_code": "TS1-0101",
				"station": self.station.name,
				"item": self.item,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"pack_count": 1,
				"total_weight_grams": 500,
				"packs": [{"sequence": 1, "weight_grams": 500}],
				"stock_status": "Posted",
				"stock_entry": "MAT-STE-FAKE-0001",
				"stock_mode_used": RECEIVE,
				"stock_error": "sent by the caller",
				"stock_posted_at": "2026-12-09 10:00:00",
				"stock_attempts": 3,
			}
		)
		carton.flags.stock_posting = True
		carton.flags.ignore_links = True  # as if the caller named a real Stock Entry
		carton.insert()
		self.assertEqual(
			frappe.db.get_value("Carton", "TS1-0101", list(STOCK_FIELDS)),
			("Not Applicable", None, None, None, None, 0),
		)

	def test_desk_save_cannot_set_a_stock_entry(self):
		self.make_carton("TS1-0102")
		carton = frappe.get_doc("Carton", "TS1-0102")
		carton.stock_entry = "MAT-STE-FAKE-0002"
		carton.flags.ignore_links = True  # as if the caller named a real Stock Entry
		with self.assertRaisesRegex(ValidationError, "stock_entry"):
			carton.save()

	def test_work_order_and_company_change_through_the_posting_path_only_once_posted(self):
		current = self.make_carton("TS1-0103").company  # new docs take the user's default company
		company = None if current else frappe.get_all("Company", limit=1, pluck="name")[0]
		frappe.db.set_value("Carton", "TS1-0103", "stock_status", "Posted", update_modified=False)
		for field, value in (("work_order", "MFG-WO-FAKE-0001"), ("company", company)):
			carton = frappe.get_doc("Carton", "TS1-0103")
			carton.set(field, value)
			carton.flags.ignore_links = True  # no Work Order exists on the dev site
			with self.assertRaisesRegex(ValidationError, field):
				carton.save()
			carton = frappe.get_doc("Carton", "TS1-0103")
			carton.flags.stock_posting = True
			carton.flags.ignore_links = True  # no Work Order exists on the dev site
			carton.set(field, value)
			carton.save()
			self.assertEqual(frappe.db.get_value("Carton", "TS1-0103", field), value)

	def test_a_stock_entry_link_locks_the_stock_context(self):
		self.make_carton("TS1-0104")
		frappe.db.set_value(
			"Carton",
			"TS1-0104",
			{"stock_status": "Pending", "stock_entry": "MAT-STE-FAKE-0003"},
			update_modified=False,
		)
		carton = frappe.get_doc("Carton", "TS1-0104")
		carton.warehouse = frappe.get_all("Warehouse", filters={"is_group": 0}, limit=1, pluck="name")[0]
		carton.flags.ignore_links = True  # the stored Stock Entry is a stand-in
		with self.assertRaisesRegex(ValidationError, "warehouse"):
			carton.save()

	def test_a_flags_key_sent_through_the_api_is_ignored(self):
		from frappe.client import save

		self.make_carton("TS1-0105")
		values = frappe.get_doc("Carton", "TS1-0105").as_dict()
		values.update({"stock_status": "Posted", "flags": {"stock_posting": 1}})
		with self.assertRaisesRegex(ValidationError, "stock_status"):
			save(values)
		self.assertEqual(frappe.db.get_value("Carton", "TS1-0105", "stock_status"), "Not Applicable")

	# -- effective values -------------------------------------------------------

	def test_effective_mode_and_basis_resolve_the_site_default(self):
		settings = frappe._dict(default_mode=COMPLETE, default_stock_basis="Pack")
		self.assertEqual(effective_mode(None, settings), COMPLETE)
		self.assertEqual(effective_basis(None, settings), "Pack")
		site = frappe._dict(production_mode=SITE_DEFAULT, stock_basis=SITE_DEFAULT)
		self.assertEqual(effective_mode(site, settings), COMPLETE)
		self.assertEqual(effective_basis(site, settings), "Pack")
		blank = frappe._dict(production_mode=None, stock_basis="")
		self.assertEqual(
			(effective_mode(blank, settings), effective_basis(blank, settings)), (COMPLETE, "Pack")
		)
		own = frappe._dict(production_mode=RECEIVE, stock_basis="Piece")
		self.assertEqual((effective_mode(own, settings), effective_basis(own, settings)), (RECEIVE, "Piece"))

	# -- roles ------------------------------------------------------------------

	def test_roles_are_created_idempotently(self):
		from ob_packstation.patches.create_roles import execute

		execute()
		execute()
		for role in ROLES:
			self.assertEqual(frappe.db.count("Role", {"name": role}), 1, role)
			self.assertEqual(frappe.db.get_value("Role", role, "desk_access"), 1, role)

	def perms(self, doctype, role):
		rows = [row for row in frappe.get_meta(doctype).permissions if row.role == role and not row.permlevel]
		self.assertEqual(len(rows), 1, f"{doctype} {role}")
		return rows[0]

	def test_manager_and_user_permissions(self):
		for doctype in ("Pack Station Settings", "Pack Station", "Pack Operator"):
			row = self.perms(doctype, "Pack Station Manager")
			self.assertTrue(row.read and row.write, doctype)
			self.assertFalse(row.delete, doctype)
		for doctype in ("Pack Station", "Pack Operator"):
			self.assertTrue(self.perms(doctype, "Pack Station Manager").create, doctype)
		manager = self.perms("Carton", "Pack Station Manager")
		self.assertTrue(manager.read and manager.report)
		self.assertFalse(manager.delete or manager.create)
		user = self.perms("Carton", "Pack Station User")
		self.assertTrue(user.read and user.report)
		self.assertFalse(user.write or user.create or user.delete)
		for doctype in ("Pack Station Settings", "Pack Station", "Pack Operator"):
			self.assertFalse(
				[row for row in frappe.get_meta(doctype).permissions if row.role == "Pack Station User"],
				doctype,
			)
		self.assertFalse([row for row in frappe.get_meta("Carton").permissions if row.delete])
