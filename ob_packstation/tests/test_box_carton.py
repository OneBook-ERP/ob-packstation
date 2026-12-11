import json
from pathlib import Path

import frappe
from frappe.desk.query_report import run as query_report_run
from frappe.tests import IntegrationTestCase

from ob_packstation.api import BOX_KEYS, lookup_carton, receive_carton
from ob_packstation.tests.site_settings import use_default_settings
from ob_packstation.tests.test_shift_close import ShiftCloseFixtures

FIXTURES = Path(__file__).parent / "fixtures" / "box_contract"
BOX_FIELDS = (
	"box_weighed",
	"packing_weight_grams",
	"box_tolerance_grams",
	"expected_gross_grams",
	"gross_weight_grams",
	"box_override",
	"override_reason",
	"override_supervisor",
)


class TestBoxCarton(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		self.addCleanup(frappe.set_user, "Administrator")
		self.item = self.make_item("BOX-TEST-ITEM")
		self.user = self.make_user("station-box-t1@example.com")
		self.make_station("BOX1", self.user)
		if not frappe.db.exists("Pack Operator", "SUP1"):
			frappe.get_doc(
				{
					"doctype": "Pack Operator",
					"operator_id": "SUP1",
					"full_name": "Box Sup",
					"role": "Supervisor",
				}
			).insert(ignore_permissions=True)
		frappe.set_user(self.user)

	def make_item(self, code):
		item = {
			"doctype": "Item",
			"item_code": code,
			"item_name": code,
			"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
			"stock_uom": "Nos",
			"gst_hsn_code": frappe.db.get_value("GST HSN Code", {}, "name"),
		}
		return frappe.get_doc(item).insert(ignore_permissions=True).name

	def make_user(self, email):
		user = {"doctype": "User", "email": email, "first_name": "Station", "send_welcome_email": 0}
		frappe.get_doc(user).insert(ignore_permissions=True)
		return email

	def make_station(self, code, user):
		station = {
			"doctype": "Pack Station",
			"station_code": code,
			"item": self.item,
			"target_weight_grams": 1000,
			"tolerance_grams": 20,
			"packs_per_carton": 10,
			"items_per_pack": 100,
			"api_user": user,
		}
		frappe.get_doc(station).insert(ignore_permissions=True)

	def fixture(self, name="carton_box_weighed.json", code="BOX1-0001", **changes):
		"""A contract carton posted by the test station, without operators the site may not have."""
		carton = json.loads((FIXTURES / name).read_text())["carton"]
		for key in ("operator_id", "closed_by_id", "item_name"):
			carton.pop(key)
		return {**carton, "carton_code": code, "station_code": "BOX1", "item": self.item, **changes}

	def older_payload(self, code="BOX1-0002"):
		"""A carton as stations sent it before the box weigh: no box keys."""
		return {
			"carton_code": code,
			"station_code": "BOX1",
			"item": self.item,
			"pack_count": 2,
			"items_per_pack": 100,
			"qty": 200,
			"total_weight_grams": 1002,
			"is_partial": 1,
			"closed_at": "2026-12-12 10:30:00",
			"packs": [
				{"sequence": 1, "weight_grams": 500, "weighed_at": "2026-12-12 10:00:00"},
				{"sequence": 2, "weight_grams": 502, "weighed_at": "2026-12-12 10:01:00"},
			],
		}

	def stored(self, code="BOX1-0001"):
		fields = [*BOX_FIELDS, "total_weight_grams", "review_note"]
		return frappe.db.get_value("Carton", code, fields, as_dict=True)

	def test_the_contract_cartons_carry_every_box_key(self):
		for name in ("carton_box_weighed.json", "carton_box_override.json", "carton_not_box_weighed.json"):
			self.assertLessEqual(set(BOX_KEYS), set(self.fixture(name)))
		self.assertEqual(set(BOX_KEYS), set(BOX_FIELDS))

	def test_box_weighed_carton_stores_gross_expected_and_packing(self):
		receive_carton(self.fixture())
		carton = self.stored()
		self.assertEqual(carton.gross_weight_grams, 10362)
		self.assertEqual(carton.expected_gross_grams, 10350)
		self.assertEqual(carton.packing_weight_grams, 350)
		self.assertEqual(carton.box_tolerance_grams, 50)
		self.assertEqual(carton.total_weight_grams, 10000)
		self.assertEqual(carton.box_weighed, 1)
		self.assertEqual(carton.box_override, 0)
		self.assertFalse(carton.override_reason)
		self.assertFalse(carton.override_supervisor)
		self.assertFalse(carton.review_note)

	def test_override_carton_stores_reason_and_supervisor(self):
		receive_carton(self.fixture("carton_box_override.json"))
		carton = self.stored()
		self.assertEqual(carton.box_override, 1)
		self.assertEqual(carton.override_reason, "Different carton or cover used")
		self.assertEqual(carton.override_supervisor, "SUP1")
		self.assertEqual(carton.gross_weight_grams, 10480)
		self.assertFalse(carton.review_note)

	def test_override_by_an_unknown_supervisor_is_kept_and_noted(self):
		receive_carton(self.fixture("carton_box_override.json", override_supervisor="NO-SUCH-SUP"))
		carton = self.stored()
		self.assertEqual(carton.box_override, 1)
		self.assertFalse(carton.override_supervisor)
		self.assertIn("NO-SUCH-SUP", carton.review_note)

	def test_override_without_a_reason_is_refused(self):
		for reason in (None, "", "   "):
			with self.assertRaises(frappe.ValidationError):
				receive_carton(self.fixture("carton_box_override.json", override_reason=reason))
		self.assertFalse(frappe.db.exists("Carton", "BOX1-0001"))

	def test_gross_weight_must_be_a_positive_number_when_box_weighed(self):
		for gross in (0, "10362", None, -5, True):
			with self.assertRaises(frappe.ValidationError):
				receive_carton(self.fixture(gross_weight_grams=gross))
		self.assertFalse(frappe.db.exists("Carton", "BOX1-0001"))

	def test_box_numbers_must_be_finite_and_in_range(self):
		bad = {
			"gross_weight_grams": (float("nan"), float("inf"), 1_000_001),
			"expected_gross_grams": (float("nan"), float("-inf"), -1, 1_000_001),
			"packing_weight_grams": (float("inf"), -1, 1_000_001),
			"box_tolerance_grams": (float("nan"), -1, 1_000_001),
		}
		for field, values in bad.items():
			for value in values:
				with self.assertRaises(frappe.ValidationError, msg=f"{field}={value}"):
					receive_carton(self.fixture(**{field: value}))
		self.assertFalse(frappe.db.exists("Carton", "BOX1-0001"))

	def test_non_finite_pack_and_total_weights_are_refused(self):
		for value in (float("nan"), float("inf")):
			with self.assertRaises(frappe.ValidationError):
				receive_carton(self.fixture(total_weight_grams=value))
		self.assertFalse(frappe.db.exists("Carton", "BOX1-0001"))

	def test_weighed_box_without_an_expected_gross_does_not_say_none(self):
		for number, expected in enumerate((None, 0), start=1):
			code = f"BOX1-000{number}"
			receive_carton(self.fixture(code=code, expected_gross_grams=expected, gross_weight_grams=10362))
			note = self.stored(code).review_note or ""
			self.assertNotIn("None", note)
			self.assertIn("No expected box weight was sent", note)

	def test_override_without_a_supervisor_id_is_noted_as_such(self):
		receive_carton(self.fixture("carton_box_override.json", override_supervisor=None))
		note = self.stored().review_note
		self.assertIn("override without a supervisor id", note)
		self.assertNotIn("(none)", note)

	def test_box_flags_must_be_booleans(self):
		for flags in ({"box_weighed": 1}, {"box_weighed": "true"}, {"box_override": 0}):
			with self.assertRaises(frappe.ValidationError):
				receive_carton(self.fixture(**flags))
		self.assertFalse(frappe.db.exists("Carton", "BOX1-0001"))

	def test_box_outside_tolerance_without_override_is_noted_for_review(self):
		receive_carton(self.fixture(gross_weight_grams=10480))
		carton = self.stored()
		self.assertEqual(carton.gross_weight_grams, 10480)
		self.assertEqual(carton.box_override, 0)
		self.assertIn("10480", carton.review_note)

	def test_expected_not_net_plus_packing_is_noted_for_review(self):
		receive_carton(self.fixture(expected_gross_grams=10300, gross_weight_grams=10310))
		carton = self.stored()
		self.assertEqual(carton.expected_gross_grams, 10300)
		self.assertIn("10300", carton.review_note)

	def test_payload_of_an_older_station_without_box_fields_is_stored_as_not_box_weighed(self):
		receive_carton(self.older_payload())
		carton = self.stored("BOX1-0002")
		self.assertEqual(carton.box_weighed, 0)
		self.assertEqual(carton.gross_weight_grams, 1002)
		self.assertEqual(carton.total_weight_grams, 1002)
		self.assertEqual(carton.packing_weight_grams, 0)
		self.assertEqual(carton.box_override, 0)

	def test_not_box_weighed_fixture_stores_the_net_as_gross(self):
		receive_carton(self.fixture("carton_not_box_weighed.json"))
		carton = self.stored()
		self.assertEqual(carton.box_weighed, 0)
		self.assertEqual(carton.gross_weight_grams, 10000)
		self.assertFalse(carton.expected_gross_grams)
		self.assertFalse(carton.review_note)

	def test_receive_reply_reports_box_weighed(self):
		self.assertIs(receive_carton(self.fixture())["box_weighed"], True)
		self.assertIs(receive_carton(self.fixture())["box_weighed"], True)
		self.assertIs(receive_carton(self.older_payload())["box_weighed"], False)
		self.assertIs(receive_carton(self.older_payload())["box_weighed"], False)

	def test_box_fields_cannot_be_changed_after_insert(self):
		receive_carton(self.fixture("carton_box_override.json"))
		frappe.set_user("Administrator")
		for field, value in (("gross_weight_grams", 10350), ("box_override", 0), ("override_reason", "x")):
			carton = frappe.get_doc("Carton", "BOX1-0001")
			carton.set(field, value)
			with self.assertRaisesRegex(frappe.ValidationError, field):
				carton.save()

	def test_override_reason_markup_is_stripped(self):
		receive_carton(self.fixture("carton_box_override.json", override_reason="<b>x</b>"))
		self.assertEqual(self.stored().override_reason, "x")

	def test_patch_sets_gross_to_net_for_existing_cartons(self):
		from ob_packstation.patches import set_carton_gross_weights

		receive_carton(self.older_payload())
		receive_carton(self.fixture())
		frappe.db.set_value("Carton", "BOX1-0002", "gross_weight_grams", 0, update_modified=False)
		set_carton_gross_weights.execute()
		self.assertEqual(self.stored("BOX1-0002").gross_weight_grams, 1002)
		self.assertEqual(self.stored().gross_weight_grams, 10362)

	def test_lookup_shows_gross_and_box_weighed(self):
		receive_carton(self.fixture())
		receive_carton(self.older_payload())
		frappe.set_user("Guest")
		weighed = lookup_carton("BOX1-0001")
		self.assertEqual(weighed["gross_weight_grams"], 10362)
		self.assertEqual(weighed["total_weight_grams"], 10000)
		self.assertIs(weighed["box_weighed"], True)
		older = lookup_carton("BOX1-0002")
		self.assertEqual(older["gross_weight_grams"], 1002)
		self.assertIs(older["box_weighed"], False)

	def test_the_label_shows_the_box_weight(self):
		receive_carton(self.fixture())
		frappe.set_user("Administrator")
		html = frappe.get_print("Carton", "BOX1-0001", print_format="Carton Label")
		self.assertIn("10.362 kg", html)
		self.assertNotIn("10.00 kg", html)

	def test_the_label_falls_back_to_the_net_without_a_gross(self):
		receive_carton(self.older_payload())
		frappe.db.set_value("Carton", "BOX1-0002", "gross_weight_grams", 0, update_modified=False)
		frappe.set_user("Administrator")
		html = frappe.get_print("Carton", "BOX1-0002", print_format="Carton Label")
		self.assertIn("1.002 kg", html)


class TestNetWeightStaysNet(ShiftCloseFixtures, IntegrationTestCase):
	"""The gross weight is the label's; productivity, the shift run and stock follow the net."""

	BOX = {
		"total_weight_grams": 10000,
		"target_weight_grams": 5000,
		"packs": [{"sequence": 1, "weight_grams": 5000}, {"sequence": 2, "weight_grams": 5000}],
		"box_weighed": True,
		"packing_weight_grams": 350,
		"box_tolerance_grams": 50,
		"expected_gross_grams": 10350,
		"gross_weight_grams": 10480,
		"box_override": False,
	}

	def test_net_weight_feeds_shift_run_productivity_and_material_balance_not_gross(self):
		code = self.receive_at("2026-12-09 08:00:00", **self.BOX)[0]
		self.assertEqual(frappe.db.get_value("Carton", code, "gross_weight_grams"), 10480)
		run = self.run_doc(self.run_name(code))
		self.assertEqual(self.row_of(run.name).net_kg, 10.0)
		self.assertEqual(run.output_kg, 10.0)
		result = query_report_run("Productivity by Station", filters={"from_date": "2026-12-08", "to_date": "2026-12-10"})
		rows = [row for row in result["result"] if row["station"] == self.station]
		self.assertEqual(rows[0]["net_kg"], 10.0)

	def test_a_received_carton_posts_its_quantity_whatever_the_gross(self):
		self.enable(default_mode="Receive Finished Goods")
		plain = self.receive({**self.payload(), **self.BOX, "box_weighed": False, "gross_weight_grams": 10000})[0]
		heavy = self.receive({**self.payload(), **self.BOX})[0]
		quantities = [
			frappe.get_doc("Stock Entry", self.carton(reply["carton_code"]).stock_entry).items[0].qty
			for reply in (plain, heavy)
		]
		self.assertEqual(quantities, [1, 1])
