import frappe
from frappe.utils import add_to_date, now_datetime

from ob_packstation import telemetry
from ob_packstation.api import get_station_config
from ob_packstation.tests import test_api

HEALTHY = {
	"cpu_temp_c": "52.1",
	"under_voltage": "0",
	"throttled": "0",
	"mem_free_mb": "6718",
	"disk_free_mb": "50000",
	"load_1m": "1.18",
	"uptime_s": "3600",
	"wifi_dbm": "-55",
}


class TestStationHealth(test_api.TestStationApi.__bases__[0]):
	setUp = test_api.TestStationApi.setUp
	make_item = test_api.TestStationApi.make_item
	make_user = test_api.TestStationApi.make_user
	make_station = test_api.TestStationApi.make_station

	def latest(self):
		return frappe.db.get_value("Pack Station", "API1", list(HEALTHY), as_dict=True)

	def samples(self):
		return frappe.get_all(
			"Station Telemetry", {"station": "API1"}, ["cpu_temp_c", "under_voltage"], order_by="recorded_at"
		)

	def alerts(self):
		return frappe.db.count("Notification Log", {"document_type": "Pack Station", "document_name": "API1"})

	def make_manager(self):
		frappe.set_user("Administrator")
		user = self.make_user("station-health-manager@example.com")
		frappe.get_doc("User", user).add_roles("Pack Station Manager")
		frappe.set_user(self.user)

	def test_readings_are_stored_on_the_station_and_in_the_history(self):
		get_station_config(**HEALTHY)

		self.assertEqual(self.latest().cpu_temp_c, 52.1)
		self.assertEqual(self.latest().wifi_dbm, -55)
		self.assertEqual(self.latest().disk_free_mb, 50000)
		self.assertEqual([row.cpu_temp_c for row in self.samples()], [52.1])

	def test_the_history_keeps_one_row_per_five_minutes(self):
		get_station_config(**HEALTHY)
		get_station_config(**{**HEALTHY, "cpu_temp_c": "60"})
		self.assertEqual(len(self.samples()), 1)
		self.assertEqual(self.latest().cpu_temp_c, 60)

		frappe.db.set_value(
			"Station Telemetry", {"station": "API1"}, "recorded_at", add_to_date(now_datetime(), minutes=-6)
		)
		get_station_config(**HEALTHY)
		self.assertEqual(len(self.samples()), 2)

	def test_bad_readings_are_left_out_and_an_old_station_writes_no_history(self):
		reply = get_station_config(cpu_temp_c="nan", mem_free_mb="-1", wifi_dbm="<b>", under_voltage="7")

		self.assertEqual(reply["station_code"], "API1")
		self.assertEqual(self.samples(), [])

	def test_the_manager_is_told_once_when_the_power_drops(self):
		self.make_manager()
		get_station_config(**HEALTHY)
		self.assertEqual(self.alerts(), 0)

		get_station_config(**{**HEALTHY, "under_voltage": "1"})
		first = self.alerts()
		get_station_config(**{**HEALTHY, "under_voltage": "1"})

		self.assertGreaterEqual(first, 1)
		self.assertEqual(self.alerts(), first)

	def test_a_hot_station_raises_an_alert(self):
		self.make_manager()
		get_station_config(**{**HEALTHY, "cpu_temp_c": "76"})

		self.assertGreaterEqual(self.alerts(), 1)

	def test_history_older_than_thirty_days_is_removed(self):
		get_station_config(**HEALTHY)
		frappe.db.set_value(
			"Station Telemetry", {"station": "API1"}, "recorded_at", add_to_date(now_datetime(), days=-31)
		)

		telemetry.clear_old_samples()

		self.assertEqual(self.samples(), [])
