import hashlib
import hmac

import frappe
from frappe.tests import IntegrationTestCase

from ob_packstation.api import get_station_operators, lookup_carton, receive_carton, set_badge, set_pin
from ob_packstation.tests.site_settings import use_default_settings

# Clearly fake test values; never real credentials.
TEST_PIN = "1357"
OTHER_TEST_PIN = "24680"
TEST_BADGE = "TEST-BADGE-0001"
HASH_FIELDS = ("pin_hash", "pin_salt", "badge_hash")
OPERATOR_KEYS = {"operator_id", "full_name", "role", "pin_salt", "pin_iterations", "pin_hash", "badge_hash"}


def pbkdf2(secret: str, salt_hex: str, iterations: int) -> str:
	return hashlib.pbkdf2_hmac("sha256", secret.encode(), bytes.fromhex(salt_hex), iterations).hex()


class TestPackOperators(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		use_default_settings(self)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")
		self.item = frappe.get_all("Item", limit=1, pluck="name")[0]
		self.user = self.make_user("station-op-t1@example.com")
		self.station = self.make_station("OP1", self.user)
		self.other_station = self.make_station("OP2", self.make_user("station-op-t2@example.com"))

	def make_user(self, email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Station", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		return email

	def make_station(self, code, user):
		return frappe.get_doc(
			{
				"doctype": "Pack Station",
				"station_code": code,
				"item": self.item,
				"target_weight_grams": 500,
				"tolerance_grams": 10,
				"packs_per_carton": 2,
				"items_per_pack": 1,
				"api_user": user,
			}
		).insert(ignore_permissions=True)

	def make_operator(self, operator_id, role="Operator", stations=None, enabled=1, pin=TEST_PIN):
		document = frappe.get_doc(
			{
				"doctype": "Pack Operator",
				"operator_id": operator_id,
				"full_name": f"Test {operator_id}",
				"role": role,
				"enabled": enabled,
				"all_stations": int(stations is None),
				"stations": [{"station": station} for station in stations or []],
			}
		).insert()
		if pin:
			set_pin(document.name, pin)
		return document.name

	def stored(self, operator):
		return frappe.db.get_value("Pack Operator", operator, [*HASH_FIELDS, "pin_iterations"], as_dict=True)

	def as_station(self):
		frappe.set_user(self.user)
		return get_station_operators()

	def test_set_pin_stores_a_salted_slow_hash_and_never_the_pin(self):
		operator = self.make_operator("OPT-1")
		row = self.stored(operator)
		self.assertGreaterEqual(row.pin_iterations, 200_000)
		self.assertGreaterEqual(len(bytes.fromhex(row.pin_salt)), 16)
		self.assertTrue(hmac.compare_digest(row.pin_hash, pbkdf2(TEST_PIN, row.pin_salt, row.pin_iterations)))
		values = frappe.db.get_value("Pack Operator", operator, "*", as_dict=True)
		self.assertNotIn(TEST_PIN, [str(value) for value in values.values()])
		self.assertTrue(values.pin_set)
		self.assertTrue(values.pin_changed_at)

	def test_each_pin_gets_its_own_salt(self):
		first = self.stored(self.make_operator("OPT-1"))
		second = self.stored(self.make_operator("OPT-2"))
		self.assertNotEqual(first.pin_salt, second.pin_salt)
		self.assertNotEqual(first.pin_hash, second.pin_hash)

	def test_set_pin_accepts_only_four_to_six_digits(self):
		operator = self.make_operator("OPT-1", pin=None)
		for bad in ("123", "1234567", "12a4", "12 34", "", None, 1234, "١٢٣٤"):
			with self.assertRaises(frappe.ValidationError, msg=repr(bad)):
				set_pin(operator, bad)
		set_pin(operator, OTHER_TEST_PIN)
		row = self.stored(operator)
		self.assertEqual(row.pin_hash, pbkdf2(OTHER_TEST_PIN, row.pin_salt, row.pin_iterations))

	def test_only_a_system_manager_may_set_a_pin_or_badge(self):
		operator = self.make_operator("OPT-1")
		frappe.set_user(self.user)
		with self.assertRaises(frappe.PermissionError):
			set_pin(operator, OTHER_TEST_PIN)
		with self.assertRaises(frappe.PermissionError):
			set_badge(operator, TEST_BADGE)
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			set_pin(operator, OTHER_TEST_PIN)

	def test_set_pin_of_unknown_operator_is_refused(self):
		with self.assertRaises(frappe.DoesNotExistError):
			set_pin("NO-SUCH-OPERATOR", TEST_PIN)

	def test_badge_is_stored_as_a_hash_unique_and_clearable(self):
		first = self.make_operator("OPT-1")
		second = self.make_operator("OPT-2")
		set_badge(first, TEST_BADGE)
		row = self.stored(first)
		self.assertTrue(row.badge_hash)
		self.assertNotIn(TEST_BADGE, str(frappe.db.get_value("Pack Operator", first, "*", as_dict=True)))
		with self.assertRaises(frappe.ValidationError):
			set_badge(second, TEST_BADGE)
		set_badge(first, "")
		self.assertFalse(self.stored(first).badge_hash)
		self.assertFalse(frappe.db.get_value("Pack Operator", first, "badge_set"))
		set_badge(second, TEST_BADGE)
		self.assertTrue(self.stored(second).badge_hash)

	def test_badge_codes_must_be_short_printable_text(self):
		operator = self.make_operator("OPT-1")
		for bad in ("abc", "1234567", "TB-0001", "x" * 65, "BADGE\n01", "BADGE 0001", 12345):
			with self.assertRaises(frappe.ValidationError, msg=repr(bad)):
				set_badge(operator, bad)
		set_badge(operator, "TB-00001")  # 8 characters is the shortest badge code
		self.assertTrue(self.stored(operator).badge_hash)

	def test_a_badge_taken_by_a_parallel_request_gets_the_friendly_refusal(self):
		from unittest.mock import patch

		first, second = self.make_operator("OPT-1"), self.make_operator("OPT-2")
		set_badge(first, TEST_BADGE)
		real_exists = frappe.db.exists

		def exists_without_badge_check(doctype, filters=None, *args, **kwargs):
			if isinstance(filters, dict) and "badge_hash" in filters:
				return None  # the other request had not committed yet when this one checked
			return real_exists(doctype, filters, *args, **kwargs)

		with patch.object(frappe.db, "exists", exists_without_badge_check):
			with self.assertRaisesRegex(frappe.ValidationError, "already belongs to another operator"):
				set_badge(second, TEST_BADGE)

	def test_the_badge_salt_is_the_same_whichever_request_makes_it(self):
		from frappe.cache_manager import clear_defaults_cache

		from ob_packstation import credentials

		def undo():  # roll back first, then drop the cached defaults, so no test salt lingers
			frappe.db.rollback()
			clear_defaults_cache("__global")

		self.addCleanup(undo)
		frappe.db.set_global(credentials.BADGE_SALT_KEY, "")
		first = credentials.badge_salt()
		frappe.db.set_global(credentials.BADGE_SALT_KEY, "")  # as if a parallel request made it too
		second = credentials.badge_salt()
		self.assertEqual(first, second)
		self.assertEqual(len(bytes.fromhex(first)), 16)
		self.assertEqual(frappe.db.get_global(credentials.BADGE_SALT_KEY), first)
		frappe.db.set_global(credentials.BADGE_SALT_KEY, "00" * 16)
		self.assertEqual(credentials.badge_salt(), "00" * 16)  # a stored salt always wins

	def test_the_operator_list_is_post_only(self):
		self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[get_station_operators], ["POST"])

	def test_station_gets_hashes_of_allowed_enabled_operators_and_can_verify_offline(self):
		everywhere = self.make_operator("OPT-ALL", role="Supervisor")
		here = self.make_operator("OPT-HERE", stations=["OP1"])
		self.make_operator("OPT-THERE", stations=["OP2"])
		self.make_operator("OPT-OFF", enabled=0)
		self.make_operator("OPT-NOPIN", pin=None)
		set_badge(here, TEST_BADGE)
		reply = self.as_station()
		# only this test's operators: a dev site's own operators may be allowed everywhere too
		operators = {row["operator_id"]: row for row in reply["operators"] if row["operator_id"].startswith("OPT-")}
		self.assertEqual(set(operators), {everywhere, here})
		for row in operators.values():
			self.assertEqual(set(row), OPERATOR_KEYS)
		self.assertEqual(operators[everywhere]["role"], "Supervisor")
		self.assertEqual(operators[here]["full_name"], "Test OPT-HERE")
		row = operators[here]
		self.assertEqual(row["pin_hash"], pbkdf2(TEST_PIN, row["pin_salt"], row["pin_iterations"]))
		self.assertIsNone(operators[everywhere]["badge_hash"])
		badge = pbkdf2(TEST_BADGE, reply["badge_salt"], reply["badge_iterations"])
		self.assertEqual(row["badge_hash"], badge)
		self.assertGreaterEqual(reply["badge_iterations"], 200_000)

	def test_an_operator_with_only_a_badge_is_listed_without_a_pin(self):
		operator = self.make_operator("OPT-BADGE", pin=None)
		set_badge(operator, TEST_BADGE)
		(row,) = [row for row in self.as_station()["operators"] if row["operator_id"] == operator]
		self.assertIsNone(row["pin_hash"])

	def test_operator_list_needs_a_station_user(self):
		self.make_operator("OPT-1")
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			get_station_operators()
		frappe.set_user("Administrator")
		with self.assertRaises(frappe.PermissionError):
			get_station_operators()

	def test_operator_list_touches_the_station(self):
		self.as_station()
		self.assertTrue(frappe.db.get_value("Pack Station", "OP1", "last_seen"))

	def test_operators_cannot_be_deleted_only_disabled(self):
		operator = self.make_operator("OPT-1")
		self.assertFalse([row for row in frappe.get_meta("Pack Operator").permissions if row.delete])
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc("Pack Operator", operator, ignore_permissions=True)
		self.assertTrue(frappe.db.exists("Pack Operator", operator))
		self.assertTrue(frappe.get_meta("Pack Operator").track_changes)

	def test_hash_fields_are_hidden_read_only_and_above_every_role(self):
		meta = frappe.get_meta("Pack Operator")
		levels = {row.permlevel for row in meta.permissions}
		for field in (*HASH_FIELDS, "pin_iterations"):
			df = meta.get_field(field)
			self.assertTrue(df.hidden and df.read_only, field)
			self.assertNotIn(df.permlevel, levels, field)

	def test_a_desk_save_cannot_write_the_hashes(self):
		operator = self.make_operator("OPT-1")
		before = self.stored(operator)
		document = frappe.get_doc("Pack Operator", operator)
		document.pin_hash = "00" * 32
		with self.assertRaises(frappe.ValidationError):
			document.save()
		self.assertEqual(self.stored(operator), before)

	def test_hashes_do_not_reach_the_version_history(self):
		operator = self.make_operator("OPT-1")
		set_pin(operator, OTHER_TEST_PIN)
		set_badge(operator, TEST_BADGE)
		document = frappe.get_doc("Pack Operator", operator)
		document.full_name = "Renamed Operator"
		document.save()
		row = self.stored(operator)
		for version in frappe.get_all("Version", filters={"ref_doctype": "Pack Operator", "docname": operator}, pluck="data"):
			for secret in (row.pin_hash, row.pin_salt, row.badge_hash):
				self.assertNotIn(secret, version)

	def test_operator_id_is_unique_and_fixed(self):
		operator = self.make_operator("OPT-1")
		with self.assertRaises(frappe.DuplicateEntryError):
			self.make_operator("OPT-1")
		document = frappe.get_doc("Pack Operator", operator)
		document.operator_id = "OPT-RENAMED"
		with self.assertRaises(frappe.ValidationError):
			document.save()

	def test_role_is_operator_or_supervisor(self):
		with self.assertRaises(frappe.ValidationError):
			self.make_operator("OPT-1", role="Boss")

	def test_a_station_is_listed_once(self):
		with self.assertRaises(frappe.ValidationError):
			self.make_operator("OPT-1", stations=["OP1", "OP1"])

	def carton(self, **extra):
		weights = (500, 500)
		return {
			"carton_code": "OP1-0001",
			"station_code": "OP1",
			"item": self.item,
			"pack_count": 2,
			"items_per_pack": 1,
			"qty": 2,
			"total_weight_grams": sum(weights),
			"target_weight_grams": 500,
			"tolerance_grams": 10,
			"is_partial": 0,
			"closed_at": "2026-12-08 10:30:00",
			"reprint_count": 0,
			"packs": [{"sequence": i + 1, "weight_grams": w} for i, w in enumerate(weights)],
			**extra,
		}

	def test_carton_records_who_packed_and_who_closed(self):
		packer = self.make_operator("OPT-PACK")
		closer = self.make_operator("OPT-CLOSE", role="Supervisor")
		frappe.set_user(self.user)
		receive_carton(self.carton(operator_id=packer, closed_by_id=closer))
		row = frappe.db.get_value("Carton", "OP1-0001", ["operator", "closed_by", "review_note"], as_dict=True)
		self.assertEqual((row.operator, row.closed_by), (packer, closer))
		self.assertFalse(row.review_note)
		self.assertNotIn("operator", lookup_carton("OP1-0001"))

	def test_carton_without_operators_from_an_older_station_is_accepted(self):
		frappe.set_user(self.user)
		self.assertTrue(receive_carton(self.carton())["created"])
		self.assertTrue(receive_carton(self.carton(carton_code="OP1-0002", operator_id=None, closed_by_id=None))["created"])
		self.assertFalse(frappe.db.get_value("Carton", "OP1-0001", "operator"))

	def test_unknown_operator_is_kept_out_of_the_link_and_noted_for_review(self):
		frappe.set_user(self.user)
		self.assertTrue(receive_carton(self.carton(operator_id="GHOST-1", closed_by_id="GHOST-2"))["created"])
		row = frappe.db.get_value("Carton", "OP1-0001", ["operator", "closed_by", "review_note"], as_dict=True)
		self.assertFalse(row.operator)
		self.assertFalse(row.closed_by)
		self.assertIn("GHOST-1", row.review_note)
		self.assertIn("GHOST-2", row.review_note)

	def test_operator_ids_must_be_text(self):
		frappe.set_user(self.user)
		with self.assertRaises(frappe.ValidationError):
			receive_carton(self.carton(operator_id=12))
		self.assertFalse(frappe.db.exists("Carton", "OP1-0001"))

	def test_carton_operators_are_read_only_and_cannot_be_changed(self):
		packer = self.make_operator("OPT-PACK")
		other = self.make_operator("OPT-OTHER")
		frappe.set_user(self.user)
		receive_carton(self.carton(operator_id=packer, closed_by_id=packer))
		frappe.set_user("Administrator")
		meta = frappe.get_meta("Carton")
		for field in ("operator", "closed_by"):
			self.assertTrue(meta.get_field(field).read_only, field)
			self.assertEqual(meta.get_field(field).options, "Pack Operator")
			document = frappe.get_doc("Carton", "OP1-0001")
			document.set(field, other)
			with self.assertRaises(frappe.ValidationError):
				document.save()
