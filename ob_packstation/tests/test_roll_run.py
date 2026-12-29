from unittest.mock import patch

import frappe
from erpnext.stock.doctype.batch.batch import get_batch_qty
from frappe.exceptions import ValidationError
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from ob_packstation.api import get_station_config, receive_carton
from ob_packstation.roll_run import board, close_run, reconcile, scan_roll, start_run
from ob_packstation.stock_posting import post_carton
from ob_packstation.tests import roll_setup
from ob_packstation.tests.test_stock_posting import PostingFixtures

ROLL = "26KFO09001"


class TestRollRun(PostingFixtures, IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.foil = roll_setup.foil_item()
		self.store = self.make_warehouse("PSP Foil", frappe.db.get_value("Warehouse", {"company": self.company, "is_group": 1}))
		frappe.db.set_single_value("Pack Station Settings", "foil_warehouse", self.store)
		frappe.db.set_single_value("Pack Station Settings", "enable_stock_posting", 1)
		frappe.db.set_single_value("Pack Station Settings", "auto_submit", 1)
		frappe.db.set_single_value("Pack Station Settings", "default_target_warehouse", self.default_warehouse)
		self.machine = self.make_machine("PSP Press 1")
		frappe.db.set_value("Pack Station", self.station, "workstation", self.machine)
		frappe.clear_document_cache("Pack Station", self.station)

	def make_machine(self, name):
		if not frappe.db.exists("Workstation", name):
			frappe.get_doc({"doctype": "Workstation", "workstation_name": name}).insert()
		return name

	def start(self, roll=ROLL, weight="100"):
		return start_run(roll, self.machine, self.item, weight_kg=weight, foil_item=self.foil)["run"]

	def send_box(self, grams=(500, 500), first_pack=None):
		self.sequence += 1
		code = f"PSP1-{self.sequence:06d}"
		stamp = add_to_date(now_datetime(), seconds=1).strftime("%Y-%m-%dT%H:%M:%S")
		packs = [{"sequence": n + 1, "weight_grams": g, "weighed_at": stamp} for n, g in enumerate(grams)]
		packs[0].update(first_pack or {})
		frappe.set_user(self.user)
		with patch("ob_packstation.stock_posting.start_job"):
			receive_carton(
				{
					"carton_code": code, "station_code": "PSP1", "item": self.item, "pack_count": len(grams),
					"packs_per_carton": 2, "items_per_pack": 24, "qty": 24 * len(grams),
					"total_weight_grams": sum(grams), "target_weight_grams": 500, "tolerance_grams": 10,
					"is_partial": 0, "closed_at": stamp, "packs": packs,
				}
			)
		frappe.set_user("Administrator")
		return code

	def foil_left(self, roll=ROLL):
		return get_batch_qty(roll, self.store, self.foil) or 0

	def test_the_sample_sheet_reconciles(self):
		result = reconcile(our_net=509.9, core=4.4, boxes=432.18, loose_packets=3.528, loose_pieces=0.307)
		self.assertEqual(
			(result["usable_kg"], result["output_kg"], result["scrap_kg"], result["scrap_percent"]),
			(505.5, 436.015, 69.485, 13.75),
		)

	def test_starting_a_new_roll_stocks_it_with_the_entered_weight(self):
		run = frappe.get_doc("Roll Run", self.start())
		self.assertEqual((run.status, run.batch_no, run.workstation, run.item), ("Running", ROLL, self.machine, self.item))
		self.assertEqual(self.foil_left(), 100)
		self.assertEqual(frappe.db.get_value("Batch", ROLL, "roll_status"), "Issued")

	def test_one_machine_runs_one_roll_and_one_roll_runs_once(self):
		self.start()
		with self.assertRaises(ValidationError):
			self.start("26KFO09002")
		self.machine = self.make_machine("PSP Press 2")
		with self.assertRaises(ValidationError):
			self.start()

	def test_each_box_adds_stock_and_uses_the_roll(self):
		run = self.start()
		code = self.send_box()
		self.assertEqual(frappe.db.get_value("Carton", code, "roll_run"), run)
		post_carton(code)
		self.assertEqual(frappe.db.get_value("Carton", code, "stock_error"), None)
		self.assertEqual(self.foil_left(), 99)
		self.assertEqual(frappe.db.get_value("Serial No", code, "warehouse"), self.default_warehouse)
		entry = frappe.get_doc("Stock Entry", frappe.db.get_value("Carton", code, "stock_entry"))
		self.assertEqual(entry.purpose, "Repack")

	def test_a_box_of_another_product_is_not_put_on_the_run(self):
		run = self.start()
		frappe.db.set_value("Roll Run", run, "item", self.make_item("PSP-OTHER"))
		code = self.send_box()
		self.assertFalse(frappe.db.get_value("Carton", code, "roll_run"))
		self.assertIn(run, frappe.db.get_value("Carton", code, "review_note"))

	def test_closing_uses_up_the_roll_and_works_out_scrap(self):
		run = self.start()
		code = self.send_box()
		with self.assertRaises(ValidationError):
			close_run(run, core_kg="4")  # the box has not reached stock yet
		post_carton(code)
		result = close_run(run, core_kg="4", loose_packets_kg="0.5", loose_pieces_kg="0.1", cup_waste_kg="0.2")
		self.assertEqual((result["boxes"], result["box_kg"], result["output_kg"], result["scrap_kg"]), (1, 1.0, 1.6, 94.4))
		self.assertEqual(self.foil_left(), 0)
		self.assertEqual(frappe.db.get_value("Roll Run", run, "status"), "Closed")
		self.assertEqual(frappe.db.get_value("Batch", ROLL, "roll_status"), "Consumed")
		with self.assertRaises(ValidationError):
			close_run(run, core_kg="4")

	def test_a_barcode_that_holds_the_roll_number_finds_the_roll(self):
		self.start()
		self.assertEqual(scan_roll(f"XX{ROLL}|100")["batch_no"], ROLL)
		self.assertEqual(scan_roll("26KFO09999"), {"batch_no": "26KFO09999", "known": False})

	def test_a_floor_user_can_start_and_close_a_roll(self):
		"""The floor user has no stock rights; the entries are made as the posting user."""
		user = roll_setup.user_with_role("Pack Station User")
		frappe.set_user(user)
		run = self.start()
		close_run(run, core_kg="4")
		self.assertEqual(frappe.session.user, user)
		frappe.set_user("Administrator")
		self.assertEqual(self.foil_left(), 0)

	def test_the_board_lists_the_machines_with_a_station(self):
		frappe.set_user(roll_setup.user_with_role("Pack Station User"))
		self.assertIn(self.machine, board()["machines"])

	def test_the_station_is_told_its_limits_and_the_open_roll(self):
		frappe.db.set_single_value("Pack Station Settings", "allow_weight_per_roll", 3)
		frappe.db.set_single_value("Pack Station Settings", "allow_weight_extra_g", 25)
		frappe.db.set_single_value("Pack Station Settings", "reprint_limit_per_shift", 2)
		frappe.clear_document_cache("Pack Station Settings", "Pack Station Settings")
		run = self.start()
		frappe.set_user(self.user)
		message = get_station_config()
		frappe.set_user("Administrator")
		self.assertEqual(
			(message["allow_weight_per_roll"], message["allow_weight_extra_g"], message["reprint_limit_per_shift"]),
			(3, 25, 2),
		)
		self.assertEqual(message["roll"], {"name": run, "batch_no": ROLL, "job_card": None})
		self.assertIsInstance(message["shifts"], list)

	def test_no_roll_on_the_machine_is_told_as_none(self):
		frappe.set_user(self.user)
		message = get_station_config()
		frappe.set_user("Administrator")
		self.assertIsNone(message["roll"])

	def test_a_pack_allowed_outside_the_range_is_kept_with_its_reason(self):
		self.start()
		frappe.get_doc(
			{"doctype": "Pack Operator", "operator_id": "PSP-SUP", "full_name": "Sup", "role": "Supervisor"}
		).insert(ignore_permissions=True, ignore_mandatory=True)
		code = self.send_box(
			grams=(525, 500),
			first_pack={"override_reason": "Material variation", "override_supervisor": "PSP-SUP"},
		)
		allowed, ordinary = frappe.get_doc("Carton", code).packs
		self.assertEqual(
			(allowed.allowed, allowed.allowed_reason, allowed.allowed_supervisor),
			(1, "Material variation", "PSP-SUP"),
		)
		self.assertEqual((ordinary.allowed, ordinary.allowed_reason or ""), (0, ""))
