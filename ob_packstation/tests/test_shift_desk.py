"""The supervisor's desk: the close preview, the Open-run edit guard, and the server-side decisions
behind the form, list and banners (their JS only draws what these return)."""

import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from ob_packstation.shift_run import close_shift_run, get_close_preview
from ob_packstation.tests.test_shift_close import AWAITING, ShiftCloseFixtures


class DeskFixtures(ShiftCloseFixtures):
	def two_items(self):
		other = self.make_item("PSP-SERIAL-2", serial=1, rate=10)
		self.add_row(other)
		self.make_shift_bom(other, foil_qty=1.15)
		return other

	def two_item_run(self):
		other = self.two_items()
		first, second = self.operators
		run = self.run_name(self.carton_at("2026-12-09 07:00:00", first))
		self.carton_at("2026-12-09 07:10:00", first)
		self.carton_at("2026-12-09 07:20:00", first)
		self.carton_at("2026-12-09 10:00:00", second, item=other)
		return run, other

	def preview(self, run, input_kg=None, allocation=None):
		return get_close_preview(run, input_kg, allocation)

	def as_manager_user(self):
		frappe.set_user("Administrator")  # users are made as the administrator
		frappe.set_user(self.as_manager())

	def as_reader_user(self):
		frappe.set_user("Administrator")
		user = self.make_user("psp-desk-reader@example.com")
		frappe.get_doc("User", user).add_roles("Pack Station User")
		frappe.set_user(user)

	def snapshot(self, run):
		"""What a read-only call must leave alone."""
		return (
			frappe.db.get_value("Shift Run", run, ["status", "input_kg", "modified", "scrap_kg"]),
			frappe.db.sql(
				"select name, input_kg_allocated, modified from `tabShift Run Item` where parent = %s order by idx",
				run,
			),
			frappe.db.count("Comment", {"reference_doctype": "Shift Run", "reference_name": run}),
			frappe.db.count("Version", {"ref_doctype": "Shift Run", "docname": run}),
		)


class TestClosePreview(DeskFixtures, IntegrationTestCase):
	def test_preview_of_one_item_shows_the_close_in_numbers(self):
		run, _codes = self.two_operator_run()
		before = self.snapshot(run)
		result = self.preview(run, 4.6)
		self.assertEqual(self.snapshot(run), before)
		self.assert_nothing_created(run)
		self.assertEqual(result["problems"], [])
		self.assertTrue(result["can_close"])
		self.assertEqual(result["status"], "Open")
		self.assertEqual(
			(result["input_kg"], result["output_kg"], result["scrap_kg"], result["io_ratio"]),
			(4.6, 4.0, 0.6, 1.15),
		)
		self.assertEqual(result["allocation"], {self.item: 4.6})
		self.assertEqual(result["default_allocation"], {self.item: 4.6})
		(row,) = result["items"]
		self.assertEqual(row["item"], self.item)
		self.assertEqual(
			(row["cartons"], row["net_kg"], row["allocated"], row["scrap_kg"]), (4, 4.0, 4.6, 0.6)
		)
		self.assertEqual((row["io_ratio"], row["standard_ratio"], row["variance_kg"]), (1.15, 1.15, 0))
		self.assertEqual(row["operators"], 2)
		self.assertEqual(
			result["creates"],
			{
				"work_orders": 1,
				"job_cards": 1,
				"time_logs": 2,
				"material_transfers": 1,
				"manufacture_entries": 1,
			},
		)

	def test_preview_with_a_given_allocation_and_the_default_beside_it(self):
		run, other = self.two_item_run()
		result = self.preview(run, 4.6, json.dumps({self.item: 3.5, other: 1.1}))
		self.assertEqual(result["problems"], [])
		self.assertEqual(result["allocation"], {self.item: 3.5, other: 1.1})
		# 3 kg and 1 kg of output: each item's output plus its share of the 0.6 kg scrap.
		self.assertEqual(result["default_allocation"], {self.item: 3.45, other: 1.15})
		rows = {row["item"]: row for row in result["items"]}
		self.assertEqual(rows[self.item]["scrap_kg"], 0.5)
		self.assertEqual(rows[other]["scrap_kg"], 0.1)
		self.assertEqual(rows[other]["operators"], 1)
		self.assertEqual(result["creates"]["work_orders"], 2)
		self.assertEqual(result["creates"]["manufacture_entries"], 2)

	def test_preview_without_input_lists_the_items_and_asks_for_it(self):
		run, _codes = self.two_operator_run()
		for blank in (None, "", 0):
			result = self.preview(run, blank)
			self.assertFalse(result["can_close"])
			self.assertTrue(any("Enter the input kg" in problem for problem in result["problems"]))
			self.assertEqual([row["net_kg"] for row in result["items"]], [4.0])
			self.assertEqual(result["allocation"], {})

	def test_preview_names_what_the_close_would_refuse(self):
		"""Every problem the preview names is a problem the close itself refuses with (parity)."""
		run, _codes = self.two_operator_run()
		frappe.db.set_value("Pack Operator", self.operators[1], "employee", None)
		frappe.db.set_value("BOM", self.shift_bom, "with_operations", 0)
		result = self.preview(run, 4.6)
		self.assertFalse(result["can_close"])
		self.assertEqual(len(result["problems"]), 2)
		with self.assertRaises(frappe.ValidationError) as caught:
			close_shift_run(run, 4.6)
		for problem in result["problems"]:
			self.assertIn(problem, str(caught.exception))
		self.assertIn(f"Operator {self.operators[1]} has no Employee", "".join(result["problems"]))

	def test_preview_matches_the_close_refusals(self):
		run, _codes = self.two_operator_run()
		for input_kg, allocation, text in (
			(3.9, None, "Input 3.9 kg is less than the output 4 kg: scrap cannot be negative"),
			(4.6, json.dumps({self.item: 4}), "adds up to 4 kg, not the input 4.6 kg"),
			(4.6, "not json", "not a valid allocation"),
			(-3, None, "Enter the input kg"),
		):
			result = self.preview(run, input_kg, allocation)
			self.assertFalse(result["can_close"], text)
			self.assertEqual(len(result["problems"]), 1, result["problems"])
			self.assertIn(text, result["problems"][0])
			with self.assertRaisesRegex(frappe.ValidationError, text):
				close_shift_run(run, input_kg, allocation)

	def test_preview_of_an_allocation_below_an_items_output(self):
		run, other = self.two_item_run()
		result = self.preview(run, 4.6, json.dumps({self.item: 2.5, other: 2.1}))
		self.assertFalse(result["can_close"])
		self.assertIn("give each item at least its output", result["problems"][0])

	def test_preview_wants_capacity_for_items_packed_at_once(self):
		other = self.two_items()
		first, second = self.operators
		run = self.run_name(self.carton_at("2026-12-09 07:00:00", first))
		self.carton_at("2026-12-09 08:00:00", first)
		self.carton_at("2026-12-09 07:30:00", second, item=other)
		self.carton_at("2026-12-09 08:30:00", second, item=other)
		result = self.preview(run, 4.6)
		self.assertFalse(result["can_close"])
		self.assertIn(
			f"Set Production Capacity of workstation {self.line} to at least 2", "".join(result["problems"])
		)
		frappe.db.set_value("Workstation", self.line, "production_capacity", 3)
		frappe.clear_document_cache("Workstation", self.line)
		self.assertEqual(self.preview(run, 4.6)["problems"], [])

	def test_preview_of_missing_foil_and_missing_bom(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_value("BOM", self.shift_bom, "is_default", 0)
		result = self.preview(run, 4.6)
		self.assertIn(f"Item {self.item} has no default BOM", "".join(result["problems"]))
		frappe.db.set_value("BOM", self.shift_bom, "is_default", 1)
		frappe.db.set_value("Bin", {"item_code": self.foil, "warehouse": self.stores}, "actual_qty", 1)
		result = self.preview(run, 4.6)
		self.assertIn("only 1 kg is there", "".join(result["problems"]))

	def test_preview_when_posting_is_off_or_the_run_is_not_open(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_single_value("Pack Station Settings", "enable_stock_posting", 0)
		result = self.preview(run, 4.6)
		self.assertFalse(result["posting_enabled"])
		self.assertIn("Stock posting is turned off", result["problems"][0])
		frappe.db.set_single_value("Pack Station Settings", "enable_stock_posting", 1)
		self.close(run, 4.6)
		result = self.preview(run, 4.6)
		self.assertFalse(result["can_close"])
		self.assertIn("is Closed: only an Open run can be closed", result["problems"][0])
		self.assertEqual(result["status"], "Closed")

	def test_preview_of_a_run_without_cartons(self):
		run = frappe.get_doc(
			{"doctype": "Shift Run", "line": self.line, "shift": "Day", "shift_date": "2026-12-09"}
		).insert()
		result = self.preview(run.name, 4.6)
		self.assertFalse(result["can_close"])
		self.assertEqual(result["items"], [])
		self.assertIn("has no cartons to post", result["problems"][0])

	def test_preview_is_for_managers_only(self):
		run, _codes = self.two_operator_run()
		self.as_reader_user()
		with self.assertRaises(frappe.PermissionError):
			self.preview(run, 4.6)
		frappe.set_user(self.user)
		with self.assertRaises(frappe.PermissionError):
			self.preview(run, 4.6)
		self.as_manager_user()
		self.assertTrue(self.preview(run, 4.6)["can_close"])
		frappe.set_user("Administrator")

	def test_preview_of_a_missing_run(self):
		with self.assertRaises(frappe.DoesNotExistError):
			self.preview("SR-0000-99999", 4.6)

	def test_preview_is_a_post_call_like_the_close(self):
		self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[get_close_preview], ["POST"])

	def test_the_close_still_closes_after_a_preview(self):
		run, _codes = self.two_operator_run()
		self.preview(run, 4.6)
		self.assertEqual(self.close(run, 4.6)["status"], "Closed")


class TestOpenRunEditGuard(DeskFixtures, IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.run, _codes = self.two_operator_run()

	def open_doc(self):
		return self.run_doc(self.run)

	def test_the_supervisor_may_save_the_input_and_the_allocation(self):
		doc = self.open_doc()
		doc.input_kg = 4.6
		doc.items[0].input_kg_allocated = 4.6
		doc.save()
		doc.reload()
		self.assertEqual((doc.input_kg, doc.items[0].input_kg_allocated), (4.6, 4.6))
		# Still the engine's numbers after the save.
		self.assertEqual((doc.output_kg, doc.cartons, doc.scrap_kg), (4.0, 4, 0.6))

	def assert_refused(self, doc, message="cannot be edited"):
		with self.assertRaisesRegex(frappe.ValidationError, message):
			doc.save()
		doc.reload()
		self.assertEqual((doc.cartons, doc.output_kg, doc.items[0].net_kg), (4, 4.0, 4.0))

	def test_an_item_tally_cannot_be_edited(self):
		for field, value in (("net_kg", 99), ("cartons", 99), ("pieces", 1), ("item", self.foil)):
			doc = self.open_doc()
			doc.items[0].set(field, value)
			self.assert_refused(doc, f"{doc.items[0].meta.get_label(field)}")

	def test_the_totals_cannot_be_edited(self):
		for field, value in (
			("output_kg", 99),
			("scrap_kg", 1),
			("cartons", 99),
			("pieces", 99),
			("io_ratio", 1),
			("status", "Posted"),
			("error", "x"),
		):
			doc = self.open_doc()
			doc.set(field, value)
			self.assert_refused(doc, doc.meta.get_label(field))

	def test_rows_cannot_be_added_removed_or_changed(self):
		doc = self.open_doc()
		doc.append("items", {"item": self.foil, "cartons": 1, "net_kg": 1})
		self.assert_refused(doc, "Items")
		doc = self.open_doc()
		doc.set("items", [])
		self.assert_refused(doc, "Items")
		doc = self.open_doc()
		doc.operators[0].cartons = 99
		self.assert_refused(doc, "Operators")
		doc = self.open_doc()
		doc.set("operators", [])
		self.assert_refused(doc, "Operators")
		doc = self.open_doc()
		doc.items[0].work_order = "WO-X"
		self.assert_refused(doc, "Work Order")

	def test_a_refused_save_changes_nothing(self):
		doc = self.open_doc()
		before = self.snapshot(doc.name)
		doc.items[0].net_kg = 99
		doc.input_kg = 7
		with self.assertRaises(frappe.ValidationError):
			doc.save()
		self.assertEqual(self.snapshot(doc.name), before)

	def test_a_new_run_made_by_the_server_is_not_refused(self):
		run = frappe.get_doc(
			{"doctype": "Shift Run", "line": self.line, "shift": "Day", "shift_date": "2026-12-08"}
		).insert()
		self.assertEqual(run.status, "Open")

	def test_the_engine_writes_its_totals_without_the_guard(self):
		"""A carton arriving changes the tallies by the engine's own path; saves of the form after it
		still work once the form is reloaded."""
		doc = self.open_doc()
		self.carton_at("2026-12-09 11:00:00", self.operators[0])
		doc.reload()
		self.assertEqual(doc.cartons, 5)
		doc.input_kg = 6
		doc.save()


class TestDeskState(DeskFixtures, IntegrationTestCase):
	"""What the form shows, decided on the server (Shift Run onload)."""

	def state_for(self, run):
		doc = self.run_doc(run)
		doc.run_method("onload")
		return doc.get_onload("desk")

	def test_an_open_run_with_cartons_offers_the_close_to_managers(self):
		run, _codes = self.two_operator_run()
		state = self.state_for(run)
		self.assertTrue(state["can_close"])
		self.assertFalse(state["can_repost"])
		self.assertTrue(state["posting_enabled"])
		self.assertEqual(state["indicator"], ["Open", "blue"])
		self.as_manager_user()
		self.assertTrue(self.state_for(run)["can_close"])
		self.as_reader_user()
		state = self.state_for(run)
		self.assertFalse(state["can_close"])
		self.assertFalse(state["can_repost"])

	def test_an_open_run_without_cartons_has_no_close(self):
		run = frappe.get_doc(
			{"doctype": "Shift Run", "line": self.line, "shift": "Day", "shift_date": "2026-12-09"}
		).insert()
		self.assertFalse(self.state_for(run.name)["can_close"])

	def test_close_is_off_while_posting_is_off(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_single_value("Pack Station Settings", "enable_stock_posting", 0)
		state = self.state_for(run)
		self.assertFalse(state["posting_enabled"])
		self.assertFalse(state["can_close"])

	def test_indicators_follow_the_status(self):
		run, _codes = self.two_operator_run()
		expected = {
			"Open": "blue",
			"Closed": "orange",
			"Posting": "orange",
			"Posted": "green",
			"Failed": "red",
		}
		for status, colour in expected.items():
			frappe.db.set_value("Shift Run", run, "status", status)
			self.assertEqual(self.state_for(run)["indicator"], [status, colour])

	def test_failed_closed_and_posting_runs_can_be_reposted(self):
		run, _codes = self.two_operator_run()
		for status, can in (
			("Open", False),
			("Closed", True),
			("Posting", True),
			("Posted", False),
			("Failed", True),
		):
			frappe.db.set_value("Shift Run", run, "status", status)
			state = self.state_for(run)
			self.assertEqual(state["can_repost"], can, status)
			self.assertEqual(state["can_close"], status == "Open", status)
		self.as_reader_user()
		frappe.db.set_value("Shift Run", run, "status", "Failed")
		self.assertFalse(self.state_for(run)["can_repost"])

	def test_a_failed_run_shows_its_error(self):
		run, _codes = self.two_operator_run()
		frappe.db.set_value("Shift Run", run, {"status": "Failed", "error": "Work Order for item X failed"})
		self.assertEqual(self.state_for(run)["error"], "Work Order for item X failed")

	def test_the_run_is_editable_only_while_open(self):
		run, _codes = self.two_operator_run()
		self.assertTrue(self.state_for(run)["editable"])
		frappe.db.set_value("Shift Run", run, "status", "Closed")
		self.assertFalse(self.state_for(run)["editable"])

	def test_list_columns_and_filters_exist(self):
		meta = frappe.get_meta("Shift Run")
		listed = [field.fieldname for field in meta.fields if field.in_list_view]
		for field in (
			"line",
			"shift",
			"shift_date",
			"status",
			"input_kg",
			"output_kg",
			"scrap_kg",
			"io_ratio",
		):
			self.assertIn(field, listed)
		filters = [field.fieldname for field in meta.fields if field.in_standard_filter]
		for field in ("status", "line", "shift", "shift_date"):
			self.assertIn(field, filters)


class TestBanners(DeskFixtures, IntegrationTestCase):
	"""Carton, Pack Station and Pack Station Settings hints, decided on the server."""

	def test_an_awaiting_carton_names_its_run(self):
		run, codes = self.two_operator_run()
		doc = self.carton(codes[0])
		doc.run_method("onload")
		info = doc.get_onload("shift")
		self.assertEqual(doc.stock_status, AWAITING)
		self.assertEqual(
			(info["name"], info["status"], info["shift"], info["line"], info["late"]),
			(run, "Open", "Day", self.line, False),
		)

	def test_a_late_carton_is_flagged_with_the_run_it_joined(self):
		run, _codes = self.two_operator_run()
		self.close(run, 4.6)
		late = self.carton_at("2026-12-09 09:30:00", self.operators[0])
		doc = self.carton(late)
		doc.run_method("onload")
		info = doc.get_onload("shift")
		self.assertTrue(info["late"])
		self.assertEqual(info["name"], doc.shift_run)
		self.assertNotEqual(info["name"], run)

	def test_a_carton_outside_shift_close_has_no_shift_info(self):
		frappe.db.set_value("Pack Station", self.station, "production_mode", "Receive Finished Goods")
		code, _calls = self.receive_at("2026-12-09 10:30:00")
		doc = self.carton(code)
		doc.run_method("onload")
		self.assertIsNone(doc.get_onload("shift"))

	def test_a_station_in_shift_close_mode_without_a_line_gets_the_hint(self):
		station = frappe.get_doc("Pack Station", self.station)
		station.run_method("onload")
		self.assertIsNone(station.get_onload("shift_close_hint"))
		frappe.db.set_value("Pack Station", self.station, "workstation", None)
		station = frappe.get_doc("Pack Station", self.station)
		station.run_method("onload")
		self.assertIn("no line", station.get_onload("shift_close_hint"))

	def test_the_station_hint_follows_the_effective_mode(self):
		frappe.db.set_value("Pack Station", self.station, "workstation", None)
		frappe.db.set_value("Pack Station", self.station, "production_mode", "Receive Finished Goods")
		station = frappe.get_doc("Pack Station", self.station)
		station.run_method("onload")
		self.assertIsNone(station.get_onload("shift_close_hint"))
		# A listed item in Shift Close counts.
		other = self.make_item("PSP-SERIAL-2", serial=1, rate=10)
		self.add_row(other, production_mode="Shift Close")
		station = frappe.get_doc("Pack Station", self.station)
		station.run_method("onload")
		self.assertIn("no line", station.get_onload("shift_close_hint"))

	def test_settings_hint_when_shift_close_has_no_shifts(self):
		self.settings_with_shifts(shifts=[], default_mode="Shift Close")
		settings = frappe.get_doc("Pack Station Settings")
		settings.run_method("onload")
		self.assertIn("no shifts", settings.get_onload("shift_close_hint"))
		self.settings_with_shifts()
		settings = frappe.get_doc("Pack Station Settings")
		settings.run_method("onload")
		self.assertIsNone(settings.get_onload("shift_close_hint"))

	def test_settings_hint_counts_a_station_in_shift_close(self):
		# Other stations on the site (a demo station in Shift Close) must not decide this test.
		frappe.db.sql("update `tabPack Station` set enabled = 0 where name != %s", self.station)
		self.settings_with_shifts(shifts=[], default_mode="Receive Finished Goods")
		settings = frappe.get_doc("Pack Station Settings")
		settings.run_method("onload")
		self.assertIsNone(settings.get_onload("shift_close_hint"))
		frappe.db.set_value("Pack Station", self.station, "production_mode", "Shift Close")
		settings = frappe.get_doc("Pack Station Settings")
		settings.run_method("onload")
		self.assertIn("no shifts", settings.get_onload("shift_close_hint"))

	def test_release_held_is_a_manager_post_action(self):
		from ob_packstation.shift_run import release_shift_held_cartons

		self.assertEqual(
			frappe.allowed_http_methods_for_whitelisted_func[release_shift_held_cartons], ["POST"]
		)
		self.as_reader_user()
		with self.assertRaises(frappe.PermissionError):
			release_shift_held_cartons()
		frappe.set_user("Administrator")


class TestNoDataLeft(DeskFixtures, IntegrationTestCase):
	def test_preview_never_calls_the_job_queue(self):
		run, _codes = self.two_operator_run()
		with patch("frappe.enqueue") as enqueue, patch("ob_packstation.stock_posting.after_commit") as queued:
			self.preview(run, 4.6)
		enqueue.assert_not_called()
		queued.assert_not_called()
