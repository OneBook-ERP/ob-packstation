"""Tests run against the doctype defaults of Pack Station Settings, whatever the site stores."""

import frappe

SETTINGS = "Pack Station Settings"


def use_default_settings(case):
	"""Remove the stored Pack Station Settings inside the test transaction, so the doctype defaults
	apply (as on a site that never saved them), and drop the cached copy before and after.

	The removal is rolled back with the rest of the test: the site keeps what it stores (a default
	target warehouse, posting turned on, ...). Call it after the test registered its rollback."""

	def restore():
		frappe.db.rollback()
		frappe.clear_document_cache(SETTINGS, SETTINGS)

	case.addCleanup(restore)
	frappe.db.delete("Singles", {"doctype": SETTINGS})
	frappe.db.value_cache.pop(SETTINGS, None)
	frappe.clear_document_cache(SETTINGS, SETTINGS)
