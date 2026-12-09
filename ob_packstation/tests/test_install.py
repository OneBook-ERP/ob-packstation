import frappe
from frappe.tests import IntegrationTestCase


class TestInstall(IntegrationTestCase):
	def test_app_is_installed(self):
		self.assertIn("ob_packstation", frappe.get_installed_apps())

	def test_erpnext_is_a_required_app(self):
		self.assertIn("erpnext", frappe.get_hooks("required_apps", app_name="ob_packstation"))
