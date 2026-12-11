"""Station Status Log: when a station was online, offline, or reported a scale or printer state.

Written only by the system: the telemetry of the station's config pull (record_state) and a
scheduled sweep for the stations that went quiet (mark_offline_stations). There is one open row
(no ended_at) per (station, kind). Callers serialise on the Pack Station row, so two requests for
one station can never open two rows."""

import datetime

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime, time_diff_in_seconds

LOG = "Station Status Log"
KINDS = ("Online", "Offline", "Scale", "Printer")
ONLINE, OFFLINE = "Online", "Offline"
OFFLINE_MINUTES = 5


def record_state(station: str, kind: str, state: str | None, at: datetime.datetime | None = None) -> None:
	"""Note that `station` is in `state` for `kind` from `at` (now by default).

	No change: nothing happens. A change closes the open row of that (station, kind) and opens a new
	one; a None state only closes. The Pack Station row is locked first, and the open row is read with
	a locking read, which sees committed work even where this transaction's snapshot is older."""
	if kind not in KINDS:
		raise ValueError(f"Unknown status kind {kind}")
	at = get_datetime(at) if at else now_datetime()
	if not frappe.db.get_value("Pack Station", station, "name", for_update=True):
		return
	open_row = frappe.db.get_value(
		LOG,
		{"station": station, "status_kind": kind, "ended_at": ["is", "not set"]},
		["name", "state", "started_at"],
		as_dict=True,
		for_update=True,
		order_by="started_at desc",
	)
	if open_row and open_row.state == state:
		return
	if open_row:
		close_row(open_row, at)
	if state is not None:
		frappe.get_doc(
			{"doctype": LOG, "station": station, "status_kind": kind, "state": state, "started_at": at}
		).insert(ignore_permissions=True)


def close_row(row, at: datetime.datetime):
	"""End an open row; a time before its start counts as zero minutes."""
	ended = max(at, get_datetime(row.started_at))
	minutes = round(time_diff_in_seconds(ended, row.started_at) / 60, 2)
	frappe.db.set_value(LOG, row.name, {"ended_at": ended, "duration_minutes": minutes}, update_modified=False)


def set_online(station: str, online: bool, at: datetime.datetime | None = None) -> bool:
	"""Switch a station between its Online and Offline rows; True when something changed."""
	at = get_datetime(at) if at else now_datetime()
	if not frappe.db.get_value("Pack Station", station, "name", for_update=True):
		return False
	closing, opening = (OFFLINE, ONLINE) if online else (ONLINE, OFFLINE)
	changed = False
	if frappe.db.exists(LOG, {"station": station, "status_kind": closing, "ended_at": ["is", "not set"]}):
		record_state(station, closing, None, at)
		changed = True
	if not frappe.db.exists(LOG, {"station": station, "status_kind": opening, "ended_at": ["is", "not set"]}):
		record_state(station, opening, opening, at)
		changed = True
	return changed


def note_contact(station: str) -> None:
	"""The station just called the server: it is online (closes an Offline row, opens Online)."""
	set_online(station, True)


def mark_offline_stations() -> int:
	"""Scheduler entry. Enabled stations not heard from for OFFLINE_MINUTES go Offline (from their last
	contact); stations heard from again are brought back Online. A station that never called is
	skipped. Safe to run again at any time; the number of stations changed."""
	cutoff = add_to_date(now_datetime(), minutes=-OFFLINE_MINUTES)
	changed = 0
	for station in frappe.get_all(
		"Pack Station", filters={"enabled": 1, "last_seen": ["is", "set"]}, fields=["name", "last_seen"]
	):
		seen = get_datetime(station.last_seen)
		online = seen >= cutoff
		if set_online(station.name, online, None if online else seen):
			changed += 1
	return changed
