from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from ob_packstation.stock_posting import activate_serial_batch_setting, enable_stock_tracking
from ob_packstation.tests.test_stock_posting import PostingFixtures

SERIAL_SETTING = "enable_serial_and_batch_no_for_item"
SWITCH_COMMENT = {"reference_doctype": "Pack Station Settings", "comment_type": "Info"}


class TestEnableStockTracking(PostingFixtures, IntegrationTestCase):
	"""Making an item a stock item (with carton serial numbers) from Pack Station, and the one-time
	Stock Settings switch serial numbers need. All inside the test transaction, rolled back."""

	# -- fixtures ---------------------------------------------------------------

	def make_plain_item(self, code, conversions=()):
		"""A non-stock item, as SPPI's items are before they are tracked."""
		item = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": "Nos",
				"is_stock_item": 0,
				"uoms": [{"uom": uom, "conversion_factor": factor} for uom, factor in conversions],
			}
		)
		if item.meta.has_field("gst_hsn_code"):
			item.gst_hsn_code = frappe.db.get_value("GST HSN Code", {}, "name")
		return item.insert().name

	def tracking(self, item):
		return frappe.db.get_value("Item", item, ["is_stock_item", "has_serial_no"])

	def set_serial_setting(self, value):
		frappe.db.set_single_value("Stock Settings", SERIAL_SETTING, value)
		frappe.clear_document_cache("Stock Settings", "Stock Settings")

	def as_manager(self):
		manager = self.make_user("psp-manager@example.com")
		frappe.get_doc("User", manager).add_roles("Pack Station Manager")
		return manager

	def as_stock_manager(self):
		user = self.make_user("psp-stock@example.com")
		frappe.get_doc("User", user).add_roles("Stock Manager")
		return user

	def as_reader(self):
		reader = self.make_user("psp-reader@example.com")
		frappe.get_doc("User", reader).add_roles("Pack Station User")
		return reader

	def submit_sales_order(self, item):
		customer = frappe.get_doc(
			{"doctype": "Customer", "customer_name": "PSP Customer", "customer_type": "Company"}
		).insert()
		order = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"customer": customer.name,
				"company": self.company,
				"transaction_date": nowdate(),
				"delivery_date": add_days(nowdate(), 7),
				"items": [{"item_code": item, "qty": 1, "rate": 10}],
			}
		)
		order.insert()
		order.submit()
		return order.name

	def receive_stock(self, item, qty=1, rate=5):
		entry = frappe.new_doc("Stock Entry")
		entry.purpose = "Material Receipt"
		entry.company = self.company
		entry.append(
			"items",
			{"item_code": item, "t_warehouse": self.default_warehouse, "qty": qty, "basic_rate": rate},
		)
		entry.set_stock_entry_type()
		entry.insert()
		entry.submit()
		return entry.name

	# -- enable_stock_tracking ----------------------------------------------------------

	def test_a_fresh_item_becomes_a_stock_item_with_carton_serials(self):
		item = self.make_plain_item("PSP-FRESH")
		self.add_row(item)
		result = enable_stock_tracking(item)
		self.assertEqual(self.tracking(item), (1, 1))
		self.assertEqual(result["is_stock_item"], 1)
		self.assertEqual(result["has_serial_no"], 1)
		self.assertEqual(sorted(result["changed"]), ["has_serial_no", "is_stock_item"])
		self.assertIn(item, result["message"])
		# Who did it is on the item (Frappe skips Version records while testing).
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{
					"reference_doctype": "Item",
					"reference_name": item,
					"content": ["like", "%stock tracking%"],
				},
			)
		)

	def test_an_item_on_no_station_is_refused(self):
		item = self.make_plain_item("PSP-NOWHERE")
		with self.assertRaisesRegex(frappe.ValidationError, f"Item {item} is not packed on any Pack Station"):
			enable_stock_tracking(item)
		self.assertEqual(self.tracking(item), (0, 0))

	def test_the_default_item_of_a_station_counts_as_packed(self):
		item = self.make_plain_item("PSP-DEFAULT")
		frappe.db.set_value("Pack Station", self.station, "item", item)
		enable_stock_tracking(item)
		self.assertEqual(self.tracking(item), (1, 1))

	def test_a_product_bundle_is_refused_without_calling_it_submitted(self):
		item = self.make_plain_item("PSP-BUNDLE")
		self.add_row(item)
		frappe.get_doc(
			{
				"doctype": "Product Bundle",
				"new_item_code": item,
				"items": [{"item_code": self.item, "qty": 1}],
			}
		).insert()
		with self.assertRaisesRegex(
			frappe.ValidationError,
			f"Item {item} is a Product Bundle .*; use a new item code or clean up first",
		) as raised:
			enable_stock_tracking(item)
		self.assertNotIn("submitted", str(raised.exception))
		self.assertEqual(self.tracking(item), (0, 0))

	def test_without_erpnexts_history_report_nothing_changes(self):
		# Fail closed: the check is ERPNext's own (private) report; if an upgrade removes it, say so.
		item = self.make_plain_item("PSP-NOREPORT")
		self.add_row(item)
		with patch("erpnext.stock.doctype.item.item.Item._get_linked_submitted_documents", None, create=True):
			with self.assertRaisesRegex(frappe.ValidationError, "ERPNext version"):
				enable_stock_tracking(item)
		self.assertEqual(self.tracking(item), (0, 0))

	def test_without_the_stock_settings_switch_only_stock_tracking_is_enabled(self):
		self.set_serial_setting(0)
		item = self.make_plain_item("PSP-NOSWITCH")
		self.add_row(item)
		result = enable_stock_tracking(item)
		self.assertEqual(self.tracking(item), (1, 0))
		self.assertEqual(result["changed"], ["is_stock_item"])
		self.assertIn("Activate Serial / Batch No for Item", result["message"])

	def test_an_item_posted_by_pack_gets_no_serial_numbers(self):
		item = self.make_plain_item("PSP-BYPACK", conversions=[("Pack", 24)])
		self.add_row(item, stock_basis="Pack")
		result = enable_stock_tracking(item)
		self.assertEqual(self.tracking(item), (1, 0))
		self.assertIn("Carton basis", result["message"])
		self.assertIn("Pack", result["message"])

	def test_an_item_with_a_submitted_sales_order_is_refused(self):
		item = self.make_plain_item("PSP-SOLD")
		self.add_row(item)
		self.submit_sales_order(item)
		with self.assertRaisesRegex(
			frappe.ValidationError,
			f"Item {item} has submitted Sales Order history; use a new item code or clean up first",
		):
			enable_stock_tracking(item)
		self.assertEqual(self.tracking(item), (0, 0))

	def test_a_stock_item_with_stock_transactions_is_refused_serial_numbers(self):
		item = self.make_item("PSP-HISTORY", rate=5)
		self.add_row(item)
		self.receive_stock(item)
		with self.assertRaisesRegex(
			frappe.ValidationError,
			f"Item {item} has submitted Stock Entry history; use a new item code or clean up first",
		):
			enable_stock_tracking(item)
		self.assertEqual(self.tracking(item), (1, 0))

	def test_an_item_already_tracked_is_left_alone(self):
		item = self.make_plain_item("PSP-TWICE")
		self.add_row(item)
		enable_stock_tracking(item)
		modified = frappe.db.get_value("Item", item, "modified")
		# Its history no longer matters: there is nothing left to change.
		self.receive_stock_serial(item)
		result = enable_stock_tracking(item)
		self.assertEqual(result["changed"], [])
		self.assertEqual(self.tracking(item), (1, 1))
		self.assertEqual(frappe.db.get_value("Item", item, "modified"), modified)
		self.assertEqual(
			result["message"], f"Item {item} already tracks stock with serial numbers; nothing changed"
		)

	def receive_stock_serial(self, item):
		entry = frappe.new_doc("Stock Entry")
		entry.purpose = "Material Receipt"
		entry.company = self.company
		entry.append(
			"items",
			{
				"item_code": item,
				"t_warehouse": self.default_warehouse,
				"qty": 1,
				"basic_rate": 5,
				"serial_no": "PSP-TWICE-0001",
				"use_serial_batch_fields": 1,
			},
		)
		entry.set_stock_entry_type()
		entry.insert()
		entry.submit()

	def test_a_missing_item_is_not_found(self):
		with self.assertRaises(frappe.DoesNotExistError):
			enable_stock_tracking("PSP-NO-SUCH-ITEM")

	def test_only_a_pack_station_manager_enables_tracking(self):
		item = self.make_plain_item("PSP-ROLES")
		self.add_row(item)
		frappe.set_user(self.as_reader())
		with self.assertRaises(frappe.PermissionError):
			enable_stock_tracking(item)
		frappe.set_user("Administrator")
		self.assertEqual(self.tracking(item), (0, 0))
		manager = self.as_manager()
		frappe.set_user(manager)
		self.assertFalse(frappe.has_permission("Item", "write", item))
		enable_stock_tracking(item)
		frappe.set_user("Administrator")
		self.assertEqual(self.tracking(item), (1, 1))

	def test_a_system_manager_without_the_pack_station_role_enables_tracking(self):
		item = self.make_plain_item("PSP-SYSMGR")
		self.add_row(item)
		system_manager = self.make_user("psp-sysmgr@example.com")
		frappe.get_doc("User", system_manager).add_roles("System Manager")
		self.assertNotIn("Pack Station Manager", frappe.get_roles(system_manager))
		frappe.set_user(system_manager)
		enable_stock_tracking(item)
		frappe.set_user("Administrator")
		self.assertEqual(self.tracking(item), (1, 1))

	# -- activate_serial_batch_setting -------------------------------------------------------

	def test_the_stock_settings_switch_needs_a_confirmation(self):
		self.set_serial_setting(0)
		for confirm in (None, 0, "0"):
			with self.assertRaisesRegex(frappe.ValidationError, "confirm"):
				activate_serial_batch_setting(
					confirm
				) if confirm is not None else activate_serial_batch_setting()
		self.assertEqual(frappe.db.get_single_value("Stock Settings", SERIAL_SETTING), 0)

	def test_the_stock_settings_switch_is_turned_on_once_and_recorded(self):
		self.set_serial_setting(0)
		manager = self.as_stock_manager()
		frappe.set_user(manager)
		result = activate_serial_batch_setting(1)
		frappe.set_user("Administrator")
		self.assertTrue(result["changed"])
		self.assertEqual(frappe.db.get_single_value("Stock Settings", SERIAL_SETTING), 1)
		comments = frappe.get_all(
			"Comment",
			filters={**SWITCH_COMMENT, "content": ["like", f"%{manager}%"]},
			pluck="content",
		)
		self.assertEqual(len(comments), 1)
		self.assertIn(manager, comments[0])
		self.assertIn("Activate Serial / Batch No for Item", comments[0])
		again = activate_serial_batch_setting(1)
		self.assertFalse(again["changed"])
		self.assertEqual(
			frappe.db.count("Comment", {**SWITCH_COMMENT, "content": ["like", f"%{manager}%"]}),
			1,
		)

	def test_only_a_stock_or_system_manager_turns_the_switch_on(self):
		self.set_serial_setting(0)
		for user in (self.as_reader(), self.as_manager()):
			frappe.set_user(user)
			with self.assertRaises(frappe.PermissionError):
				activate_serial_batch_setting(1)
			frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_single_value("Stock Settings", SERIAL_SETTING), 0)

	def test_both_actions_are_post_only(self):
		for method in (enable_stock_tracking, activate_serial_batch_setting):
			self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[method], ["POST"])

	def test_the_settings_form_knows_whether_the_switch_is_on(self):
		for value in (0, 1):
			self.set_serial_setting(value)
			settings = frappe.get_doc("Pack Station Settings")
			settings.run_method("onload")
			self.assertEqual(settings.get_onload().get("serial_batch_active"), value)
