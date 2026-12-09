"""A test that changes Pack Station Settings or a Pack Station must not leave its uncommitted copy
in the document cache: the cache is shared with the running site, whose forms read it."""

import io
import unittest

import frappe
from frappe.model.document import get_document_cache_key
from frappe.tests import IntegrationTestCase

from ob_packstation.tests.site_settings import SETTINGS, isolate_cached_documents

FLAG = "enable_stock_posting"


def stored_flag() -> int:
	return frappe.utils.cint(frappe.db.get_single_value(SETTINGS, FLAG, cache=False))


class TestCacheIsolation(IntegrationTestCase):
	def setUp(self):
		isolate_cached_documents(self)
		self.station = frappe.db.get_value("Pack Station", {}, "name")

	def run_nested(self, body):
		"""Run `body` as its own test case (with the shared isolation helper) and return the result."""

		class Mutating(unittest.TestCase):
			def test_mutate(inner):
				isolate_cached_documents(inner)
				body()

		result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(
			unittest.defaultTestLoader.loadTestsFromTestCase(Mutating)
		)
		self.assertTrue(result.wasSuccessful(), result.errors + result.failures)

	def cached(self, doctype, name):
		return frappe.cache.get_value(get_document_cache_key(doctype, name))

	def test_settings_changed_in_a_test_are_not_left_in_the_cache(self):
		before = stored_flag()

		def body():
			frappe.db.set_single_value(SETTINGS, FLAG, 1 - before)
			# a cached read inside the test puts the uncommitted value into the shared cache
			self.assertEqual(frappe.get_cached_doc(SETTINGS).get(FLAG), 1 - before)

		self.run_nested(body)
		self.assertEqual(stored_flag(), before)
		cached = self.cached(SETTINGS, SETTINGS)
		self.assertTrue(cached is None or cached.get(FLAG) == before)
		self.assertEqual(frappe.utils.cint(frappe.get_cached_doc(SETTINGS).get(FLAG)), before)

	def test_a_station_changed_in_a_test_is_not_left_in_the_cache(self):
		if not self.station:
			self.skipTest("the site has no Pack Station")
		before = frappe.db.get_value("Pack Station", self.station, "tolerance_grams")

		def body():
			frappe.db.set_value("Pack Station", self.station, "tolerance_grams", (before or 0) + 7)
			self.assertEqual(
				frappe.get_cached_doc("Pack Station", self.station).tolerance_grams, (before or 0) + 7
			)

		self.run_nested(body)
		cached = self.cached("Pack Station", self.station)
		self.assertTrue(cached is None or cached.tolerance_grams == before)

	def test_posting_settings_are_read_from_the_database_not_a_stale_cache(self):
		# What the controller saw: a cached copy said posting was on while the site stored off.
		from ob_packstation.stock_posting import get_settings, posting_summary

		before = stored_flag()
		stale = frappe.get_doc(SETTINGS)
		stale.set(FLAG, 1 - before)
		frappe.cache.set_value(get_document_cache_key(SETTINGS, SETTINGS), stale)
		self.assertEqual(frappe.utils.cint(get_settings().get(FLAG)), before)
		self.assertEqual(posting_summary()["enabled"], before)
