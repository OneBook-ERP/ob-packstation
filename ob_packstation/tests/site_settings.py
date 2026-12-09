"""Test isolation for the Pack Station documents the running site caches.

Tests run against the live dev site and share its Redis. A test transaction is rolled back, but a
cached copy read inside it is not, so every test that touches these documents clears their cache
before it starts and again after its rollback (see isolate_cached_documents)."""

import frappe

SETTINGS = "Pack Station Settings"
# Documents whose cached copy a test may change: the settings single and the stations (with
# their item rows, cached as part of the station).
CACHED_DOCTYPES = (SETTINGS, "Pack Station", "Pack Station Item")


def clear_cached_documents():
	for doctype in CACHED_DOCTYPES:
		frappe.db.value_cache.pop(doctype, None)
		frappe.clear_document_cache(doctype, SETTINGS if doctype == SETTINGS else None)


def isolate_cached_documents(case):
	"""Clear the cached Pack Station documents now, and after the test: roll back first, then
	clear, so nothing read inside the test transaction outlives it. Safe to call more than once."""

	def restore():
		frappe.db.rollback()
		clear_cached_documents()

	case.addCleanup(restore)
	clear_cached_documents()


def use_default_settings(case):
	"""Remove the stored Pack Station Settings inside the test transaction, so the doctype defaults
	apply (as on a site that never saved them), with the cache isolation above.

	The removal is rolled back with the rest of the test: the site keeps what it stores (a default
	target warehouse, posting turned on, ...). Call it after the test registered its rollback."""
	isolate_cached_documents(case)
	frappe.db.delete("Singles", {"doctype": SETTINGS})
	frappe.db.value_cache.pop(SETTINGS, None)
