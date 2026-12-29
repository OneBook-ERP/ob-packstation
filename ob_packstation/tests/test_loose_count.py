import frappe
from frappe.exceptions import PermissionError as FrappePermissionError
from frappe.tests import IntegrationTestCase

from ob_packstation.api import receive_loose
from ob_packstation.pack_station.report.loose_carry_forward.loose_carry_forward import execute
from ob_packstation.tests.test_stock_posting import PostingFixtures


class TestLooseCount(PostingFixtures, IntegrationTestCase):
	def post(self, uid, packs, pieces, counted_at):
		frappe.set_user(self.user)
		try:
			return receive_loose(
				{
					"uid": uid, "station_code": "PSP1", "counted_at": counted_at, "item": self.item,
					"operator_id": "nobody", "roll_run": None, "packs_weight_g": packs, "pieces_weight_g": pieces,
				}
			)
		finally:
			frappe.set_user("Administrator")

	def test_a_count_is_stored_once(self):
		self.post("PSP1-1", 350, 40, "2026-12-29T14:30:00+00:00")
		self.post("PSP1-1", 350, 40, "2026-12-29T14:30:00+00:00")
		rows = frappe.get_all("Loose Count", fields=["packs_weight_g", "pieces_weight_g", "station"])
		self.assertEqual(rows, [{"packs_weight_g": 350, "pieces_weight_g": 40, "station": self.station}])

	def test_the_report_opens_with_the_previous_closing(self):
		self.post("PSP1-1", 350, 40, "2026-12-28T14:30:00+00:00")
		self.post("PSP1-2", 100, 0, "2026-12-29T14:30:00+00:00")
		_columns, rows = execute({"station": self.station})
		latest, first = rows
		self.assertEqual((latest["opening_packs_g"], latest["opening_pieces_g"]), (350, 40))
		self.assertEqual((latest["closing_packs_g"], latest["closing_pieces_g"]), (100, 0))
		self.assertEqual((first["opening_packs_g"], first["boxes"]), (0, 0))

	def test_a_count_for_another_station_is_refused(self):
		frappe.set_user(self.user)
		try:
			with self.assertRaises(FrappePermissionError):
				receive_loose({"uid": "X-1", "station_code": "X", "counted_at": "2026-12-29T14:30:00+00:00"})
		finally:
			frappe.set_user("Administrator")
