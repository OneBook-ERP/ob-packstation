import frappe
from frappe.tests import IntegrationTestCase


class TestCartonLabelWeight(IntegrationTestCase):
	def render(self, grams):
		html = frappe.db.get_value("Print Format", "Carton Label", "html")
		doc = frappe.get_doc(
			{"doctype": "Carton", "carton_code": "C1", "item": "X", "gross_weight_grams": grams}
		)
		return frappe.render_template(html, {"doc": doc})

	def test_below_a_kilogram_prints_grams(self):
		self.assertIn(">250 g</td>", self.render(250))

	def test_a_kilogram_and_more_prints_kilograms(self):
		self.assertIn(">4.520 kg</td>", self.render(4520))
