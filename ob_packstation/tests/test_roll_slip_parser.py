import os

from frappe.tests import UnitTestCase

from ob_packstation.roll_slip_parser import SlipError, parse_jindal_slip, read_pdf_text

with open(os.path.join(os.path.dirname(__file__), "fixtures", "slips", "two_specs.txt")) as file:
	FIXTURE = file.read()


class TestRollSlipParser(UnitTestCase):
	def test_reads_header_and_rolls_with_their_specification(self):
		slip = parse_jindal_slip(FIXTURE)
		self.assertEqual(
			(slip["slip_no"], slip["slip_date"], slip["vehicle_no"], slip["dunnage_kg"]),
			("4000000001", "2026-11-28", "TN00XX0000", 60.0),
		)
		self.assertEqual([r["batch_no"] for r in slip["rolls"]], ["26KFO00001", "26KFO00002", "26KFO00003"])
		self.assertEqual(slip["rolls"][0]["section_code"], "93058006XXH24X0.0320X839.00")
		self.assertEqual(slip["rolls"][2]["section_code"], "93058006XXH24X0.0280X799.00")
		self.assertEqual(
			(slip["rolls"][1]["supplier_net_kg"], slip["rolls"][1]["supplier_gross_kg"]), (557.4, 557.6)
		)
		self.assertIn("0.032 MM", slip["rolls"][0]["description"])

	def test_refuses_a_slip_whose_rows_do_not_match_its_subtotal(self):
		with self.assertRaises(SlipError):
			parse_jindal_slip(
				FIXTURE.replace("2 26KFO00002 557.400 557.600 0001\n", "2 26KFO00002 557.400\n")
			)

	def test_refuses_text_without_slip_number_subtotal_or_rolls(self):
		for broken in (
			"",
			"hello",
			FIXTURE.replace("Loading Slip No:", "Ref:"),
			FIXTURE.replace("Subtotal", "Sum"),
		):
			with self.assertRaises(SlipError):
				parse_jindal_slip(broken)

	def test_refuses_a_batch_listed_twice(self):
		with self.assertRaises(SlipError):
			parse_jindal_slip(FIXTURE.replace("26KFO00002", "26KFO00001"))

	def test_refuses_bytes_that_are_not_a_pdf(self):
		with self.assertRaises(SlipError):
			read_pdf_text(b"not a pdf")
