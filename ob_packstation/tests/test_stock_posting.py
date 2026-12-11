from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from ob_packstation import hooks, stock_posting
from ob_packstation.api import receive_carton
from ob_packstation.stock_posting import (
	StaleCarton,
	StaleWorkOrder,
	enqueue_posting,
	on_stock_entry_after_insert,
	on_stock_entry_cancel,
	on_stock_entry_submit,
	on_stock_entry_trash,
	on_stock_entry_validate,
	post_carton,
	record,
	repost_carton,
	stock_quantity,
	sweep_pending,
)
from ob_packstation.tests.site_settings import use_default_settings

RECEIVE = "Receive Finished Goods"
ZERO_RATE_MESSAGE = "Item has no valuation rate"
JOB = "ob_packstation.stock_posting.post_carton"


class PostingFixtures:
	"""Site fixtures for stock posting tests: company warehouses, a serial item and station PSP1.
	Everything is created inside the test transaction and rolled back."""

	def setUp(self):
		# Cleanups run last-in first-out: roll back first, then drop the cached singles and user.
		for single in ("Pack Station Settings", "Stock Settings"):
			self.addCleanup(frappe.clear_document_cache, single, single)
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		frappe.set_user("Administrator")
		self.company = frappe.get_all("Company", limit=1, pluck="name")[0]
		abbr = frappe.db.get_value("Company", self.company, "abbr")
		parent = frappe.db.get_value("Warehouse", {"company": self.company, "is_group": 1}, "name")
		self.default_warehouse = self.make_warehouse("PSP Default", parent)
		self.station_warehouse = self.make_warehouse("PSP Station", parent)
		self.assertTrue(self.default_warehouse.endswith(abbr))
		for uom in ("Pack", "Piece"):
			if not frappe.db.exists("UOM", uom):
				frappe.get_doc({"doctype": "UOM", "uom_name": uom, "must_be_whole_number": 1}).insert()
		frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
		frappe.clear_document_cache("Stock Settings", "Stock Settings")
		self.item = self.make_item("PSP-SERIAL", serial=1, rate=12.5)
		self.user = self.make_user("psp-station@example.com")
		self.station = self.make_station("PSP1", self.item, self.user)
		self.sequence = 0

	# -- fixtures ---------------------------------------------------------------

	def make_warehouse(self, name, parent):
		return (
			frappe.get_doc(
				{
					"doctype": "Warehouse",
					"warehouse_name": name,
					"company": self.company,
					"parent_warehouse": parent,
				}
			)
			.insert()
			.name
		)

	def make_item(self, code, serial=0, rate=0, stock_uom="Nos", conversions=()):
		item = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": stock_uom,
				"is_stock_item": 1,
				"has_serial_no": serial,
				"valuation_rate": rate,
				"uoms": [{"uom": uom, "conversion_factor": factor} for uom, factor in conversions],
			}
		)
		if item.meta.has_field("gst_hsn_code"):
			item.gst_hsn_code = frappe.db.get_value("GST HSN Code", {}, "name")
		return item.insert().name

	def make_user(self, email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Station", "send_welcome_email": 0}
		).insert()
		return email

	def make_station(self, code, item, user=None, warehouse=None):
		return (
			frappe.get_doc(
				{
					"doctype": "Pack Station",
					"station_code": code,
					"item": item,
					"target_weight_grams": 500,
					"tolerance_grams": 10,
					"packs_per_carton": 2,
					"items_per_pack": 24,
					"api_user": user,
					"target_warehouse": warehouse,
				}
			)
			.insert()
			.name
		)

	def add_row(self, item, **values):
		station = frappe.get_doc("Pack Station", self.station)
		station.append(
			"items",
			{
				"item": item,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 2,
				"items_per_pack": 24,
				**values,
			},
		)
		station.save()

	def enable(self, **values):
		settings = frappe.get_doc("Pack Station Settings")
		settings.update(
			{
				"enable_stock_posting": 1,
				"default_target_warehouse": self.default_warehouse,
				"auto_submit": 1,
				"max_attempts": 5,
				**values,
			}
		)
		settings.save()

	def payload(self, item=None, packs=2, code=None):
		self.sequence += 1
		weights = [500] * packs
		return {
			"carton_code": code or f"PSP1-{self.sequence:04d}",
			"station_code": "PSP1",
			"item": item or self.item,
			"pack_count": packs,
			"items_per_pack": 24,
			"qty": packs * 24,
			"total_weight_grams": sum(weights),
			"target_weight_grams": 500,
			"tolerance_grams": 10,
			"is_partial": 0,
			"closed_at": "2026-12-09 10:30:00",
			"reprint_count": 0,
			"packs": [
				{"sequence": index + 1, "weight_grams": weight} for index, weight in enumerate(weights)
			],
		}

	def receive(self, payload, run_job=True, enqueue_error=None):
		"""Receive as the station, then run the after-commit callbacks as the commit would; the
		enqueued job runs inline (or not)."""
		calls, callbacks = [], []

		def enqueue(method, **kwargs):
			calls.append((method, kwargs))
			if enqueue_error:
				raise enqueue_error
			if run_job:
				frappe.get_attr(method)(kwargs["code"])

		frappe.set_user(self.user)
		try:
			with (
				patch("ob_packstation.stock_posting.after_commit", side_effect=callbacks.append),
				patch("frappe.enqueue", side_effect=enqueue),
			):
				reply = receive_carton(payload)
				# Nothing is queued before the request commits.
				self.assertEqual(calls, [])
				for callback in callbacks:
					callback()
		finally:
			frappe.set_user("Administrator")
		return reply, calls

	def carton(self, code):
		return frappe.get_doc("Carton", code)

	def entries(self, code):
		return frappe.get_all(
			"Stock Entry", filters={"remarks": ["like", f"%{code}%"]}, fields=["name", "docstatus"]
		)

	def set_station_warehouse(self, warehouse):
		frappe.db.set_value("Pack Station", self.station, "target_warehouse", warehouse)


class TestStockPosting(PostingFixtures, IntegrationTestCase):
	# -- posting ----------------------------------------------------------------

	def test_receiving_a_carton_posts_one_material_receipt_with_the_carton_serial(self):
		self.enable()
		self.set_station_warehouse(self.station_warehouse)
		reply, calls = self.receive(self.payload())
		code = reply["carton_code"]
		self.assertEqual(calls[0][0], JOB)
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, "Posted")
		self.assertEqual(carton.stock_mode_used, RECEIVE)
		self.assertTrue(carton.stock_posted_at)
		self.assertEqual(carton.stock_attempts, 1)
		self.assertFalse(carton.stock_error)
		self.assertEqual(carton.warehouse, self.station_warehouse)
		self.assertEqual(carton.company, self.company)
		entry = frappe.get_doc("Stock Entry", carton.stock_entry)
		self.assertEqual(entry.docstatus, 1)
		self.assertEqual(entry.purpose, "Material Receipt")
		self.assertEqual(entry.owner, "Administrator")
		self.assertIn(code, entry.remarks)
		self.assertIn("PSP1", entry.remarks)
		self.assertEqual(len(entry.items), 1)
		row = entry.items[0]
		self.assertEqual((row.item_code, row.qty, row.transfer_qty), (self.item, 1, 1))
		self.assertEqual(row.t_warehouse, self.station_warehouse)
		self.assertEqual(row.basic_rate, 12.5)
		serial = frappe.get_doc("Serial No", code)
		self.assertEqual(serial.item_code, self.item)
		self.assertEqual(serial.warehouse, self.station_warehouse)

	def test_without_a_station_warehouse_the_default_target_is_used(self):
		self.enable()
		reply, _calls = self.receive(self.payload())
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Posted")
		self.assertEqual(carton.warehouse, self.default_warehouse)
		self.assertEqual(frappe.db.get_value("Serial No", carton.name, "warehouse"), self.default_warehouse)

	def test_resending_the_same_carton_creates_nothing(self):
		self.enable()
		payload = self.payload()
		self.receive(payload)
		reply, calls = self.receive(payload)
		self.assertFalse(reply["created"])
		self.assertEqual(calls, [])
		self.assertEqual(len(self.entries(payload["carton_code"])), 1)

	def test_posting_repeatedly_in_one_transaction_creates_one_entry(self):
		# Sequential: a second call (or a second worker after the first committed) sees the link.
		self.enable()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		self.assertEqual(self.carton(code).stock_status, "Pending")
		self.assertEqual(post_carton(code), "Posted")
		self.assertEqual(post_carton(code), "Posted")
		frappe.db.savepoint("second_worker")
		self.assertEqual(post_carton(code), "Posted")
		self.assertEqual(len(self.entries(code)), 1)
		self.assertEqual(frappe.db.count("Serial No", {"name": code}), 1)

	def test_post_carton_holds_a_row_lock_that_blocks_a_second_connection(self):
		# Concurrency: a second worker on its own connection cannot read the carton for update
		# while the first holds it. Uses an existing (committed) carton and writes nothing:
		# with posting off post_carton returns right after taking the lock.
		code = frappe.get_all("Carton", limit=1, pluck="name")
		if not code:
			self.skipTest("needs one committed carton")
		self.assertEqual(post_carton(code[0]), frappe.db.get_value("Carton", code[0], "stock_status"))
		from frappe.database import get_db

		conf = frappe.conf
		other = get_db(
			socket=conf.db_socket,
			host=conf.db_host,
			port=conf.db_port,
			user=conf.db_user or conf.db_name,
			password=conf.db_password,
			cur_db_name=conf.db_name,
		)
		other.connect()
		try:
			other.sql("set session innodb_lock_wait_timeout = 1")
			with self.assertRaises(Exception) as raised:
				other.sql("select name from `tabCarton` where name = %s for update", code[0])
			self.assertIn("1205", str(raised.exception))  # lock wait timeout
		finally:
			other.rollback()
			other.close()

	# -- valuation and the station's default item -------------------------------------

	def test_flag_on_with_a_real_rate_posts_at_that_rate(self):
		item = self.make_item("PSP-RATED", rate=12.5)
		self.add_row(item, allow_zero_valuation_rate=1)
		self.enable()
		reply, _calls = self.receive(self.payload(item=item))
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
		row = frappe.get_doc("Stock Entry", carton.stock_entry).items[0]
		self.assertEqual((row.allow_zero_valuation_rate, row.basic_rate), (0, 12.5))

	def test_the_default_item_may_allow_a_zero_rate(self):
		item = self.make_item("PSP-ZERO")
		frappe.db.set_value("Pack Station", self.station, {"item": item, "allow_zero_valuation_rate": 1})
		self.enable()
		reply, _calls = self.receive(self.payload(item=item))
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
		row = frappe.get_doc("Stock Entry", carton.stock_entry).items[0]
		self.assertEqual((row.allow_zero_valuation_rate, row.basic_rate), (1, 0))

	def test_the_default_item_uses_its_own_mode_and_basis(self):
		item = self.make_item("PSP-PACK", rate=2, conversions=[("Pack", 24)])
		station = frappe.get_doc("Pack Station", self.station)
		station.item = item
		station.stock_basis = "Pack"
		station.production_mode = RECEIVE
		station.save()
		self.enable()
		reply, _calls = self.receive(self.payload(item=item, packs=2))
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
		row = frappe.get_doc("Stock Entry", carton.stock_entry).items[0]
		self.assertEqual((row.qty, row.uom, row.transfer_qty), (2, "Pack", 48))
		station.production_mode = "Complete Work Order"
		station.save()
		reply, _calls = self.receive(self.payload(item=item, packs=2))
		self.assertEqual(self.carton(reply["carton_code"]).stock_status, "Held")

	def test_default_item_overrides_are_validated_only_when_they_change(self):
		station = frappe.get_doc("Pack Station", self.station)
		self.assertTrue(frappe.db.get_value("Item", station.item, "has_serial_no"))
		station.stock_basis = "Pack"
		with self.assertRaisesRegex(frappe.ValidationError, "Serial tracking needs the Carton basis"):
			station.save()
		# A legacy invalid override does not block an unrelated save, nor saving it disabled.
		frappe.db.set_value("Pack Station", self.station, "stock_basis", "Pack")
		station = frappe.get_doc("Pack Station", self.station)
		station.tolerance_grams = 20
		station.save()
		station.enabled = 0
		station.save()

	def test_settings_check_the_default_item_overrides_when_posting_is_turned_on(self):
		frappe.db.set_value("Pack Station", self.station, "stock_basis", "Pack")
		with self.assertRaisesRegex(frappe.ValidationError, "Serial tracking needs the Carton basis"):
			self.enable()

	def test_station_has_default_item_overrides(self):
		meta = frappe.get_meta("Pack Station")
		self.assertEqual(
			meta.get_field("production_mode").options.split("\n"),
			["Use Site Default", RECEIVE, "Complete Work Order", "Shift Close"],
		)
		self.assertEqual(
			meta.get_field("stock_basis").options.split("\n"), ["Use Site Default", "Carton", "Pack", "Piece"]
		)
		self.assertEqual(meta.get_field("allow_zero_valuation_rate").fieldtype, "Check")
		station = frappe.get_doc("Pack Station", self.station)
		self.assertEqual(
			(station.production_mode, station.stock_basis, station.allow_zero_valuation_rate),
			("Use Site Default", "Use Site Default", 0),
		)

	def test_pack_basis_posts_the_pack_count_with_its_conversion(self):
		item = self.make_item("PSP-PACK", rate=2, conversions=[("Pack", 24)])
		self.add_row(item, stock_basis="Pack")
		self.enable()
		reply, _calls = self.receive(self.payload(item=item, packs=2))
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
		row = frappe.get_doc("Stock Entry", carton.stock_entry).items[0]
		self.assertEqual((row.qty, row.uom, row.conversion_factor), (2, "Pack", 24))
		self.assertEqual((row.transfer_qty, row.stock_uom), (48, "Nos"))
		self.assertFalse(row.serial_no)
		self.assertFalse(frappe.db.exists("Serial No", carton.name))

	def test_piece_basis_posts_the_piece_quantity(self):
		item = self.make_item("PSP-PIECE", rate=2, stock_uom="Box", conversions=[("Piece", 2)])
		self.add_row(item, stock_basis="Piece")
		self.enable()
		reply, _calls = self.receive(self.payload(item=item, packs=1))
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
		row = frappe.get_doc("Stock Entry", carton.stock_entry).items[0]
		self.assertEqual((row.qty, row.uom, row.transfer_qty, row.stock_uom), (24, "Piece", 48, "Box"))

	def test_stock_quantity_by_basis(self):
		carton = frappe._dict(pack_count=3, qty=72)
		self.assertEqual(stock_quantity(carton, "Carton"), 1)
		self.assertEqual(stock_quantity(carton, "Pack"), 3)
		self.assertEqual(stock_quantity(carton, "Piece"), 72)

	def test_zero_valuation_without_the_flag_fails_with_no_entry(self):
		item = self.make_item("PSP-ZERO")
		self.add_row(item)
		self.enable()
		reply, _calls = self.receive(self.payload(item=item))
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Failed")
		self.assertTrue(carton.stock_error.startswith(ZERO_RATE_MESSAGE), carton.stock_error)
		self.assertEqual(carton.stock_attempts, 1)
		self.assertFalse(carton.stock_entry)
		self.assertEqual(self.entries(carton.name), [])

	def test_zero_valuation_with_the_flag_posts(self):
		item = self.make_item("PSP-ZERO")
		self.add_row(item, allow_zero_valuation_rate=1)
		self.enable()
		reply, _calls = self.receive(self.payload(item=item))
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Posted", carton.stock_error)
		row = frappe.get_doc("Stock Entry", carton.stock_entry).items[0]
		self.assertEqual((row.allow_zero_valuation_rate, row.basic_rate), (1, 0))

	def test_a_missing_target_warehouse_fails(self):
		self.enable(default_target_warehouse=None)
		reply, _calls = self.receive(self.payload())
		carton = self.carton(reply["carton_code"])
		self.assertEqual(carton.stock_status, "Failed")
		self.assertIn("warehouse", carton.stock_error)

	# -- drafts and stock entry events --------------------------------------------

	def test_without_auto_submit_a_draft_blocks_a_second_entry_and_follows_its_entry(self):
		self.enable(auto_submit=0)
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, "Draft")
		self.assertFalse(carton.stock_posted_at)
		self.assertEqual(frappe.db.get_value("Stock Entry", carton.stock_entry, "docstatus"), 0)
		self.assertEqual(post_carton(code), "Draft")
		self.assertEqual(len(self.entries(code)), 1)
		entry = frappe.get_doc("Stock Entry", carton.stock_entry)
		entry.submit()
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, "Posted")
		self.assertTrue(carton.stock_posted_at)
		self.assertEqual(frappe.db.get_value("Serial No", code, "warehouse"), self.default_warehouse)
		entry.reload()
		entry.cancel()
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, "Cancelled")
		self.assertFalse(carton.stock_entry)
		self.assertIn(entry.name, carton.stock_error)

	def test_deleting_a_draft_returns_the_carton_to_pending(self):
		self.enable(auto_submit=0)
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		entry = self.carton(code).stock_entry
		frappe.delete_doc("Stock Entry", entry)
		carton = self.carton(code)
		self.assertEqual(carton.stock_status, "Pending")
		self.assertFalse(carton.stock_entry)
		self.assertIn(entry, carton.stock_error)

	def test_stock_entry_events_are_registered(self):
		events = hooks.doc_events["Stock Entry"]
		self.assertEqual(events["on_submit"], "ob_packstation.stock_posting.on_stock_entry_submit")
		self.assertEqual(events["on_cancel"], "ob_packstation.stock_posting.on_stock_entry_cancel")
		self.assertEqual(events["on_trash"], "ob_packstation.stock_posting.on_stock_entry_trash")
		self.assertEqual(events["validate"], "ob_packstation.stock_posting.on_stock_entry_validate")
		self.assertEqual(events["after_insert"], "ob_packstation.stock_posting.on_stock_entry_after_insert")
		self.assertIn(
			"ob_packstation.stock_posting.sweep_pending", hooks.scheduler_events["cron"]["*/5 * * * *"]
		)
		# The handlers ignore entries that no carton links to.
		other = frappe._dict(name="MAT-STE-NOT-A-CARTON", amended_from=None)
		for handler in (
			on_stock_entry_submit,
			on_stock_entry_cancel,
			on_stock_entry_trash,
			on_stock_entry_validate,
			on_stock_entry_after_insert,
		):
			handler(other, None)

	def test_a_cancelled_carton_reposts_into_a_new_entry(self):
		self.enable()
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		first = self.carton(code).stock_entry
		frappe.get_doc("Stock Entry", first).cancel()
		self.assertEqual(self.carton(code).stock_status, "Cancelled")
		self.assertEqual(repost_carton(code), "Posted")
		carton = self.carton(code)
		self.assertNotEqual(carton.stock_entry, first)
		self.assertEqual(frappe.db.get_value("Stock Entry", carton.stock_entry, "docstatus"), 1)
		self.assertEqual(frappe.db.get_value("Serial No", code, "warehouse"), self.default_warehouse)
		self.assertEqual([e.docstatus for e in self.entries(code) if e.name == first], [2])

	def test_an_amended_entry_relinks_its_cancelled_carton(self):
		self.enable()
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		first = frappe.get_doc("Stock Entry", self.carton(code).stock_entry)
		first.cancel()
		amended = frappe.copy_doc(first)
		amended.amended_from = first.name
		amended.docstatus = 0
		amended.insert()
		amended.submit()
		carton = self.carton(code)
		self.assertEqual((carton.stock_status, carton.stock_entry), ("Posted", amended.name))
		with self.assertRaises(frappe.ValidationError):
			repost_carton(code)

	def pack_carton_with_cancelled_entry(self):
		"""A non-serial (Pack basis) carton whose receipt was cancelled; the cancelled entry."""
		item = self.make_item("PSP-PACK", rate=2, conversions=[("Pack", 24)])
		self.add_row(item, stock_basis="Pack")
		self.enable()
		reply, _calls = self.receive(self.payload(item=item))
		code = reply["carton_code"]
		first = frappe.get_doc("Stock Entry", self.carton(code).stock_entry)
		first.cancel()
		return code, first

	def amend(self, entry):
		amended = frappe.copy_doc(entry)
		amended.amended_from = entry.name
		amended.docstatus = 0
		return amended

	def test_cancelling_keeps_the_cancelled_entry_on_a_hidden_field(self):
		code, first = self.pack_carton_with_cancelled_entry()
		carton = self.carton(code)
		self.assertEqual((carton.stock_status, carton.stock_entry), ("Cancelled", None))
		self.assertEqual(carton.cancelled_stock_entry, first.name)
		field = carton.meta.get_field("cancelled_stock_entry")
		self.assertEqual((field.fieldtype, field.options), ("Link", "Stock Entry"))
		self.assertTrue(field.read_only and field.hidden and field.no_copy)

	def test_a_draft_amendment_links_a_non_serial_carton_and_blocks_a_repost(self):
		code, first = self.pack_carton_with_cancelled_entry()
		amended = self.amend(first)
		amended.insert()
		carton = self.carton(code)
		self.assertEqual((carton.stock_status, carton.stock_entry), ("Draft", amended.name))
		with self.assertRaises(frappe.ValidationError):
			repost_carton(code)
		self.assertEqual(post_carton(code), "Draft")
		amended.submit()
		carton = self.carton(code)
		self.assertEqual((carton.stock_status, carton.stock_entry), ("Posted", amended.name))
		self.assertEqual(len([e for e in self.entries(code) if e.docstatus < 2]), 1)

	def test_an_amendment_after_a_repost_is_refused_for_a_non_serial_carton(self):
		code, first = self.pack_carton_with_cancelled_entry()
		self.assertEqual(repost_carton(code), "Posted")
		with self.assertRaisesRegex(frappe.ValidationError, code):
			self.amend(first).insert()
		self.assertEqual(len([e for e in self.entries(code) if e.docstatus < 2]), 1)

	def test_an_amendment_while_a_reposted_draft_exists_is_refused(self):
		code, first = self.pack_carton_with_cancelled_entry()
		self.enable(auto_submit=0)
		self.assertEqual(repost_carton(code), "Draft")
		with self.assertRaisesRegex(frappe.ValidationError, code):
			self.amend(first).insert()
		self.assertEqual(len([e for e in self.entries(code) if e.docstatus < 2]), 1)

	# -- failures, retries and repost ---------------------------------------------

	def test_failures_are_retried_by_the_sweeper_up_to_max_attempts(self):
		item = self.make_item("PSP-ZERO")
		self.add_row(item)
		self.enable(max_attempts=3)
		reply, _calls = self.receive(self.payload(item=item))
		code = reply["carton_code"]
		self.assertEqual(self.carton(code).stock_attempts, 1)
		with patch("frappe.enqueue", side_effect=lambda method, **kw: frappe.get_attr(method)(kw["code"])):
			# Backoff: a carton that failed a moment ago waits.
			self.assertEqual(sweep_pending(), 0)
			later = add_to_date(now_datetime(), hours=2)
			self.assertEqual(sweep_pending(now=later), 1)
			self.assertEqual(self.carton(code).stock_attempts, 2)
			self.assertEqual(sweep_pending(now=add_to_date(later, hours=2)), 1)
			self.assertEqual(self.carton(code).stock_attempts, 3)
			self.assertEqual(sweep_pending(now=add_to_date(later, hours=4)), 0)
		carton = self.carton(code)
		self.assertEqual((carton.stock_status, carton.stock_attempts), ("Failed", 3))
		self.assertEqual(post_carton(code), "Failed")
		self.assertEqual(self.carton(code).stock_attempts, 3)

	def test_the_sweeper_posts_pending_cartons_and_does_nothing_with_posting_off(self):
		self.enable()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		with patch("frappe.enqueue") as enqueue:
			self.enable(enable_stock_posting=0)
			self.assertEqual(sweep_pending(), 0)
			enqueue.assert_not_called()
			self.enable()
			self.assertEqual(sweep_pending(), 1)
		self.assertEqual(enqueue.call_args.args[0], JOB)
		self.assertEqual(enqueue.call_args.kwargs["code"], code)

	def test_repost_after_fixing_the_cause_posts_once(self):
		item = self.make_item("PSP-ZERO")
		self.add_row(item)
		self.enable(max_attempts=1)
		reply, _calls = self.receive(self.payload(item=item))
		code = reply["carton_code"]
		self.assertEqual(self.carton(code).stock_status, "Failed")
		frappe.db.set_value("Item", item, "valuation_rate", 3)
		self.assertEqual(repost_carton(code), "Posted")
		carton = self.carton(code)
		self.assertEqual(carton.stock_attempts, 1)
		self.assertEqual(len(self.entries(code)), 1)
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{"reference_doctype": "Carton", "reference_name": code, "content": ["like", "%Repost%"]},
			)
		)

	def test_repost_only_from_failed_held_or_cancelled_and_only_by_a_manager(self):
		self.enable()
		reply, _calls = self.receive(self.payload())
		code = reply["carton_code"]
		with self.assertRaises(frappe.ValidationError):
			repost_carton(code)
		reader = self.make_user("psp-reader@example.com")
		frappe.get_doc("User", reader).add_roles("Pack Station User")
		frappe.db.set_value("Carton", code, "stock_status", "Failed")
		frappe.set_user(reader)
		with self.assertRaises(frappe.PermissionError):
			repost_carton(code)

	def test_a_carton_voided_while_pending_is_skipped(self):
		self.enable()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		frappe.db.set_value("Carton", code, "status", "Voided")
		self.assertEqual(post_carton(code), "Not Applicable")
		carton = self.carton(code)
		self.assertFalse(carton.stock_entry)
		self.assertIn("voided", carton.stock_error.lower())
		self.assertEqual(self.entries(code), [])

	# -- a carton changed after the job's snapshot -----------------------------------------

	def test_a_carton_voided_after_the_jobs_snapshot_is_not_posted_nor_flipped_back(self):
		# REPEATABLE READ: the job's plain read of the carton can predate a manager's void that
		# committed before the job took the row lock. It must not post that view, nor save it.
		self.enable()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		before = self.carton(code)  # what the job's snapshot shows
		frappe.db.set_value("Carton", code, "status", "Voided")  # what the lock shows
		with patch("ob_packstation.stock_posting.carton_snapshot", return_value=before):
			with self.assertRaises(StaleCarton) as raised:
				post_carton(code)
		self.assertIsInstance(raised.exception, frappe.RetryBackgroundJobError)
		self.assertIn(code, str(raised.exception))
		carton = self.carton(code)
		self.assertEqual((carton.status, carton.stock_status), ("Voided", "Pending"))
		self.assertEqual(self.entries(code), [])
		# The retry runs in a fresh transaction and sees the void.
		self.assertEqual(post_carton(code), "Not Applicable")
		self.assertEqual(self.carton(code).status, "Voided")
		self.assertEqual(self.entries(code), [])

	def test_a_carton_unchanged_since_the_snapshot_posts(self):
		self.enable()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		before = self.carton(code)
		with patch("ob_packstation.stock_posting.carton_snapshot", return_value=before):
			self.assertEqual(post_carton(code), "Posted")

	def test_a_deadlock_while_recording_is_handed_to_the_job_runner(self):
		self.enable()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		frappe.db.set_value("Carton", code, "status", "Voided")
		for error in (frappe.QueryDeadlockError("1213"), frappe.QueryTimeoutError("1205")):
			with patch("ob_packstation.stock_posting.save_carton", side_effect=error):
				with self.assertRaises(frappe.RetryBackgroundJobError):
					post_carton(code)
				with self.assertRaises(frappe.RetryBackgroundJobError):
					record(code, {"stock_error": "x"})
			self.assertEqual(self.carton(code).stock_status, "Pending")

	def test_a_web_repost_explains_a_retry_instead_of_failing(self):
		self.enable()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		cases = (
			(StaleWorkOrder("MFG-WO-PSP"), "The Work Order changed while posting - post it again"),
			(frappe.QueryDeadlockError("1213"), "busy with this carton or its Work Order - post it again"),
			(frappe.QueryTimeoutError("1205"), "busy with this carton or its Work Order - post it again"),
		)
		for error, message in cases:
			frappe.db.set_value("Carton", code, "stock_status", "Failed")
			with patch("ob_packstation.stock_posting.make_entry", side_effect=error):
				with self.assertRaisesRegex(frappe.ValidationError, message):
					repost_carton(code)

	def test_a_web_repost_explains_a_carton_that_changed(self):
		self.enable()
		reply, _calls = self.receive(self.payload(), run_job=False)
		code = reply["carton_code"]
		frappe.db.set_value("Carton", code, "stock_status", "Failed")
		before = self.carton(code)
		frappe.db.set_value("Carton", code, "review_note", "changed")
		with patch("ob_packstation.stock_posting.carton_snapshot", return_value=before):
			with self.assertRaisesRegex(
				frappe.ValidationError, "The carton changed while posting - post it again"
			):
				repost_carton(code)

	def test_a_stale_work_order_reads_as_a_sentence(self):
		error = StaleWorkOrder("MFG-WO-PSP")
		self.assertEqual(
			str(error), "Work Order MFG-WO-PSP changed while this carton was being posted; post it again"
		)
		self.assertEqual(error.args[0], 1020)
		self.assertTrue(frappe.db.is_deadlocked(error))

	# -- receive_carton -------------------------------------------------------------

	def test_receive_reply_is_unchanged_and_the_job_runs_after_commit(self):
		reply_off, calls = self.receive(self.payload(code="PSP1-OFF"))
		self.assertEqual(calls, [])
		self.assertEqual(self.carton("PSP1-OFF").stock_status, "Not Applicable")
		self.enable()
		# receive() checks that nothing is queued until the after-commit callbacks run.
		reply_on, calls = self.receive(self.payload(code="PSP1-ON"), run_job=False)
		self.assertEqual(set(reply_on), set(reply_off))
		self.assertEqual((reply_on["created"], reply_on["label_status"]), (True, "Pending"))
		self.assertEqual(calls[0][0], JOB)
		self.assertEqual(self.carton("PSP1-ON").stock_status, "Pending")

	def test_receive_reply_is_unchanged_when_queueing_fails_at_commit(self):
		self.enable()
		reply, calls = self.receive(
			self.payload(code="PSP1-BOOM"), enqueue_error=ConnectionError("redis unreachable")
		)
		self.assertEqual(len(calls), 1)
		self.assertEqual(
			reply,
			{"carton_code": "PSP1-BOOM", "created": True, "label_status": "Pending", "box_weighed": False},
		)
		self.assertEqual(self.carton("PSP1-BOOM").stock_status, "Pending")

	def test_receive_reply_is_unchanged_when_enqueue_posting_itself_fails(self):
		self.enable()
		frappe.set_user(self.user)
		try:
			with patch(
				"ob_packstation.stock_posting.get_settings", side_effect=RuntimeError("settings broken")
			):
				reply = receive_carton(self.payload(code="PSP1-BROKEN"))
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(
			reply,
			{"carton_code": "PSP1-BROKEN", "created": True, "label_status": "Pending", "box_weighed": False},
		)
		self.assertTrue(frappe.db.exists("Carton", "PSP1-BROKEN"))

	def test_enqueue_posting_with_posting_off_changes_nothing(self):
		reply, _calls = self.receive(self.payload())
		with patch("frappe.enqueue") as enqueue:
			enqueue_posting(reply["carton_code"])
		enqueue.assert_not_called()
		self.assertEqual(self.carton(reply["carton_code"]).stock_status, "Not Applicable")


class TestCartonSnapshot(IntegrationTestCase):
	"""lock_carton against a real second connection: a Carton row committed by another connection
	after this transaction's snapshot is not trusted. Uses a throwaway raw row that only this test
	commits and deletes (stock status Not Applicable, so no sweeper touches it)."""

	NAME = "PSP-CARTON-SNAPSHOT-TEST"

	def connect(self):
		from frappe.database import get_db

		conf = frappe.conf
		other = get_db(
			socket=conf.db_socket,
			host=conf.db_host,
			port=conf.db_port,
			user=conf.db_user or conf.db_name,
			password=conf.db_password,
			cur_db_name=conf.db_name,
		)
		other.connect()
		return other

	def test_a_carton_changed_by_another_connection_is_detected(self):
		other = self.connect()
		self.addCleanup(other.close)

		def drop():
			frappe.db.rollback()  # releases this connection's row lock first
			other.sql("delete from `tabCarton` where name = %s", self.NAME)
			other.commit()

		self.addCleanup(drop)
		other.sql(
			"insert into `tabCarton` (name, carton_code, status, stock_status, modified) "
			"values (%s, %s, 'Closed', 'Not Applicable', '2026-01-01 00:00:00')",
			(self.NAME, self.NAME),
		)
		other.commit()
		frappe.db.rollback()  # a fresh transaction, then fix its snapshot
		self.assertEqual(frappe.db.get_value("Carton", self.NAME, "status"), "Closed")
		_state, carton = stock_posting.lock_carton(self.NAME)  # unchanged: no error
		self.assertEqual(carton.status, "Closed")
		frappe.db.rollback()
		self.assertEqual(frappe.db.get_value("Carton", self.NAME, "status"), "Closed")
		other.sql(
			"update `tabCarton` set status = 'Voided', modified = '2026-01-01 00:00:01' where name = %s",
			self.NAME,
		)
		other.commit()
		# The snapshot still says Closed (REPEATABLE READ); the locked row says Voided.
		self.assertEqual(frappe.db.get_value("Carton", self.NAME, "status"), "Closed")
		with self.assertRaises(StaleCarton):
			stock_posting.lock_carton(self.NAME)
