from unittest.mock import patch

import frappe
from frappe.exceptions import ValidationError
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, flt, now_datetime

from ob_packstation.api import get_station_config, receive_carton
from ob_packstation.roll_run import board, close_run, open_job_cards, start_run
from ob_packstation.stock_posting import post_carton
from ob_packstation.tests import roll_setup
from ob_packstation.tests.test_stock_posting_wo import WorkOrderFixtures

ROLL = "26KFO09100"


class TestJobCardBasis(WorkOrderFixtures, IntegrationTestCase):
	def setUp(self):
		super().setUp()
		foil = roll_setup.foil_item()
		store = self.make_warehouse("PSP Foil", frappe.db.get_value("Warehouse", {"company": self.company, "is_group": 1}))
		self.set_single(
			"Pack Station Settings", foil_warehouse=store, enable_stock_posting=1, auto_submit=1,
			default_target_warehouse=self.default_warehouse, packing_basis="Job Card",
		)
		self.set_single("Manufacturing Settings", disable_capacity_planning=1)
		self.machine = frappe.get_doc({"doctype": "Workstation", "workstation_name": "PSP Press JC"}).insert().name
		operation = frappe.get_doc(
			{"doctype": "Operation", "name": "PSP Forming", "workstation": self.machine}
		).insert()
		bom = self.make_bom(
			self.item, rm_qty=1,
			operation={"operation": operation.name, "workstation": self.machine, "time_in_mins": 1},
		)
		self.order = self.make_work_order(qty=500, bom=bom)
		self.card = frappe.db.get_value("Job Card", {"work_order": self.order})
		self.foil = foil
		frappe.db.set_value("Pack Station", self.station, "workstation", self.machine)
		frappe.clear_document_cache("Pack Station", self.station)

	def start(self, **values):
		return start_run(ROLL, self.machine, self.item, weight_kg="100", foil_item=self.foil, **values)["run"]

	def as_station(self, call, *args):
		frappe.set_user(self.user)
		try:
			return call(*args)
		finally:
			frappe.set_user("Administrator")

	def send_box(self):
		stamp = add_to_date(now_datetime(), seconds=1).strftime("%Y-%m-%dT%H:%M:%S")
		packs = [{"sequence": n, "weight_grams": 500, "weighed_at": stamp} for n in (1, 2)]
		with patch("ob_packstation.stock_posting.start_job"):
			self.as_station(receive_carton, {
				"carton_code": "PSP1-900001", "station_code": "PSP1", "item": self.item, "pack_count": 2,
				"packs_per_carton": 2, "items_per_pack": 24, "qty": 48, "total_weight_grams": 1000,
				"target_weight_grams": 500, "tolerance_grams": 10, "is_partial": 0, "closed_at": stamp,
				"packs": packs,
			})

	def test_the_machine_lists_its_open_job_cards(self):
		cards = open_job_cards(self.machine)
		self.assertEqual([(card.name, card.production_item) for card in cards], [(self.card, self.item)])
		self.assertEqual(board()["basis"], "Job Card")

	def test_a_roll_cannot_start_without_an_open_job_card(self):
		with self.assertRaises(ValidationError):
			self.start()

	def test_the_station_and_its_boxes_carry_the_job_card(self):
		station = self.as_station(get_station_config)
		self.assertTrue(station["needs_job_card"])
		self.assertIsNone(station["roll"])

		self.start(job_card=self.card)
		self.assertEqual(self.as_station(get_station_config)["roll"]["job_card"], self.card)
		self.send_box()
		self.assertEqual(frappe.db.get_value("Carton", "PSP1-900001", "job_card"), self.card)

	def test_closing_the_roll_reports_the_boxed_quantity_to_the_job_card(self):
		run = self.start(job_card=self.card)
		self.send_box()
		post_carton("PSP1-900001")
		result = close_run(run, core_kg="4")
		self.assertIsNone(result.get("job_card_error"))
		self.assertEqual(flt(frappe.db.get_value("Job Card", self.card, "total_completed_qty")), 48)
