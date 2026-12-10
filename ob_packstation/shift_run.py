"""Shift Run: shift lookup and the input to output standard.

The shift list and the standards live in Pack Station Settings."""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import get_datetime, get_time

from ob_packstation.stock_posting import get_settings

DAY_SECONDS = 24 * 3600
DEFAULT_IO_RATIO = 1.15
DEFAULT_SCRAP_ITEM = "Aluminium Scrap"


def apply_defaults(settings):
	"""Give unset values their documented defaults: a Single saved before a field existed loads it as None."""
	if settings.get("default_io_ratio") in (None, ""):
		settings.default_io_ratio = DEFAULT_IO_RATIO
	if not settings.get("scrap_item"):
		settings.scrap_item = DEFAULT_SCRAP_ITEM
	return settings


def seconds_of(value) -> int:
	"""Seconds since midnight for a Time value (string, time or timedelta)."""
	if isinstance(value, timedelta):
		return int(value.total_seconds()) % DAY_SECONDS
	moment = get_time(value)
	return moment.hour * 3600 + moment.minute * 60 + moment.second


def shift_span(shift) -> tuple[int, int]:
	"""(start, length) in seconds; a shift that ends at or before its start ends the next day."""
	start, end = seconds_of(shift.from_time), seconds_of(shift.to_time)
	return start, (end - start) % DAY_SECONDS


def validate_shifts(settings):
	"""Names unique, no zero-length shift, no two shifts overlapping (midnight crossing included)."""
	names = set()
	spans = []
	for row in settings.get("shifts") or []:
		name = (row.shift_name or "").strip()
		if name.lower() in names:
			frappe.throw(_("Shift {0} is listed twice").format(name))
		names.add(name.lower())
		start, length = shift_span(row)
		if not length:
			frappe.throw(_("Shift {0} starts and ends at the same time").format(name))
		spans.append((name, start, length))
	for i, (name_a, start_a, length_a) in enumerate(spans):
		for name_b, start_b, length_b in spans[i + 1 :]:
			if (start_b - start_a) % DAY_SECONDS < length_a or (start_a - start_b) % DAY_SECONDS < length_b:
				frappe.throw(_("Shifts {0} and {1} overlap").format(name_a, name_b))


def validate_ratios(settings):
	apply_defaults(settings)
	if settings.default_io_ratio < 1:
		frappe.throw(_("Default Input to Output Ratio must be at least 1"))
	seen = set()
	for row in settings.get("item_standards") or []:
		if (row.ratio or 0) < 1:
			frappe.throw(_("Ratio for {0} must be at least 1").format(row.item))
		if row.item in seen:
			frappe.throw(_("Item {0} has two standards").format(row.item))
		seen.add(row.item)


def get_shift_for(dt) -> tuple[str, "datetime.date"]:
	"""(shift name, shift date) for a moment. The boundary minute belongs to the shift that starts
	then; a shift that crosses midnight is dated the day it started."""
	moment = get_datetime(dt)
	shifts = get_settings().get("shifts") or []
	if not shifts:
		frappe.throw(_("No shift is set up: add the shifts in Pack Station Settings"))
	now = moment.hour * 3600 + moment.minute * 60 + moment.second
	for shift in shifts:
		start, length = shift_span(shift)
		offset = (now - start) % DAY_SECONDS
		if offset < length:
			started = moment.date() if now >= start else moment.date() - timedelta(days=1)
			return shift.shift_name, started
	frappe.throw(_("No shift covers {0}: check the shifts in Pack Station Settings").format(moment.time()))


def get_io_ratio(item: str) -> float:
	"""Standard kg in per kg out for an item: its override, else the default."""
	settings = apply_defaults(get_settings())
	for row in settings.get("item_standards") or []:
		if row.item == item:
			return float(row.ratio)
	return float(settings.default_io_ratio)


def get_scrap_item() -> str:
	return apply_defaults(get_settings()).scrap_item
