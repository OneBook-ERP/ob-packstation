"""Repost all: a manager releases every Held (or Failed) carton matching the Posting Exceptions
filters in one bounded batch, through the same lock and queue path as a single Repost."""

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.handler import is_valid_http_method
from frappe.tests import IntegrationTestCase

from ob_packstation import stock_posting
from ob_packstation.stock_posting import repost_all
from ob_packstation.tests.test_stock_posting_wo import WorkOrderFixtures


class TestRepostAll(WorkOrderFixtures, IntegrationTestCase):
	def held_cartons(self, count, item=None):
		"""Cartons Held for want of a Work Order (Complete Work Order mode, none open)."""
		codes = [self.receive(self.payload(item=item))[0]["carton_code"] for _ in range(count)]
		for code in codes:
			self.assertEqual(self.carton(code).stock_status, "Held")
		return codes

	def run_repost_all(self, *args, **kwargs):
		"""Repost all, with the after-commit callbacks collected (not run)."""
		callbacks = []
		with patch.object(stock_posting, "after_commit", side_effect=callbacks.append):
			reply = repost_all(*args, **kwargs)
		return reply, callbacks

	def queued_codes(self, callbacks):
		"""The carton codes the collected callbacks would queue."""
		codes = []
		with patch("frappe.enqueue", side_effect=lambda method, **kw: codes.append(kw["code"])):
			for callback in callbacks:
				callback()
		return codes

	def test_is_a_post_only_manager_action(self):
		self.assertIn(repost_all, frappe.whitelisted)
		self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[repost_all], ["POST"])
		with (
			patch.object(frappe.local, "request", SimpleNamespace(method="GET"), create=True),
			self.assertRaises(frappe.PermissionError),
		):
			is_valid_http_method(repost_all)
		self.enable_mode_a()
		(code,) = self.held_cartons(1)
		reader = self.make_user("psp-reader@example.com")
		frappe.get_doc("User", reader).add_roles("Pack Station User")
		frappe.set_user(reader)
		with self.assertRaises(frappe.PermissionError):
			repost_all("Held")
		frappe.set_user("Administrator")
		self.assertEqual(self.carton(code).stock_status, "Held")

	def test_held_cartons_are_requeued_once_a_work_order_exists(self):
		self.enable_mode_a()
		codes = self.held_cartons(3)
		order = self.make_work_order(qty=5)
		manager = self.as_manager()
		frappe.set_user(manager)
		reply, callbacks = self.run_repost_all("Held", station=self.station)
		frappe.set_user("Administrator")
		self.assertEqual(reply, {"count": 3, "more": False})
		for code in codes:
			carton = self.carton(code)
			self.assertEqual((carton.stock_status, carton.stock_attempts), ("Pending", 0))
			self.assertTrue(
				frappe.db.exists(
					"Comment",
					{
						"reference_doctype": "Carton",
						"reference_name": code,
						"content": ["like", f"%Repost all by {manager}%"],
					},
				)
			)
		# Each carton is queued exactly once, after commit; the job then posts it.
		self.assertEqual(sorted(self.queued_codes(callbacks)), sorted(codes))
		for code in codes:
			self.assertEqual(stock_posting.post_carton(code), "Posted")
		self.assertEqual(self.produced(order), 3)

	def test_a_second_run_queues_nothing_again(self):
		self.enable_mode_a()
		codes = self.held_cartons(2)
		first, callbacks = self.run_repost_all("Held", station=self.station)
		self.assertEqual(first["count"], 2)
		self.assertEqual(len(callbacks), 2)
		second, callbacks = self.run_repost_all("Held", station=self.station)
		self.assertEqual(second, {"count": 0, "more": False})
		self.assertEqual(callbacks, [])
		self.assertEqual({self.carton(code).stock_status for code in codes}, {"Pending"})

	def test_the_batch_is_bounded_and_says_when_more_remain(self):
		self.enable_mode_a()
		self.held_cartons(3)
		with patch.object(stock_posting, "REPOST_ALL_LIMIT", 2):
			first, callbacks = self.run_repost_all("Held", station=self.station)
			self.assertEqual((first, len(callbacks)), ({"count": 2, "more": True}, 2))
			second, callbacks = self.run_repost_all("Held", station=self.station)
			self.assertEqual((second, len(callbacks)), ({"count": 1, "more": False}, 1))
		self.assertEqual(stock_posting.REPOST_ALL_LIMIT, 200)

	def test_only_the_chosen_status_station_and_item_are_reposted(self):
		zero = self.make_item("PSP-ZERO")
		self.add_row(zero, production_mode="Receive Finished Goods")
		self.enable_mode_a()
		held = self.held_cartons(1)[0]
		failed = self.receive(self.payload(item=zero))[0]["carton_code"]
		self.assertEqual(self.carton(failed).stock_status, "Failed")
		reply, _callbacks = self.run_repost_all("Failed", station=self.station, item=self.item)
		self.assertEqual(reply["count"], 0)  # the failed carton is of another item
		reply, _callbacks = self.run_repost_all("Failed", station=self.station, item=zero)
		self.assertEqual(reply["count"], 1)
		self.assertEqual(self.carton(failed).stock_status, "Pending")
		self.assertEqual(self.carton(held).stock_status, "Held")
		other_station = self.make_station("PSP2", self.item)
		reply, _callbacks = self.run_repost_all("Held", station=other_station)
		self.assertEqual(reply["count"], 0)
		self.assertEqual(self.carton(held).stock_status, "Held")

	def test_a_carton_with_a_live_stock_entry_is_skipped(self):
		self.enable_mode_a()
		held, linked = self.held_cartons(2)
		# A Held carton that somehow carries an entry (e.g. a desk amendment) is never requeued.
		entry = frappe.get_all("Stock Entry", limit=1, pluck="name")
		frappe.db.set_value("Carton", linked, "stock_entry", entry[0] if entry else None)
		if not entry:
			self.skipTest("needs one Stock Entry")
		reply, callbacks = self.run_repost_all("Held", station=self.station)
		self.assertEqual(reply["count"], 1)
		self.assertEqual(self.queued_codes(callbacks), [held])
		self.assertEqual(self.carton(linked).stock_status, "Held")

	def test_other_statuses_and_unknown_stations_are_refused_with_escaped_text(self):
		self.enable_mode_a()
		for status in ("Cancelled", "Pending", "Posted", "", None, "<b>Held</b>"):
			with self.assertRaises(frappe.ValidationError) as raised:
				repost_all(status)
			self.assertNotIn("<b>", str(raised.exception))
		with self.assertRaises(frappe.ValidationError) as raised:
			repost_all("Held", station="<img src=x onerror=alert(1)>")
		self.assertNotIn("<img", str(raised.exception))
		self.assertIn("&lt;img", str(raised.exception))

	def test_refused_while_posting_is_off(self):
		with self.assertRaisesRegex(frappe.ValidationError, "turned off"):
			repost_all("Held")
