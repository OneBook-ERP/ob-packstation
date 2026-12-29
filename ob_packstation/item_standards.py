"""Per-item weighing standards: packing weight, box tolerance and hold times, with site defaults."""

import frappe
from frappe import _
from frappe.utils import cint

from ob_packstation.stock_posting import get_settings

DEFAULT_PACK_HOLD_SECONDS = 10
DEFAULT_BOX_HOLD_SECONDS = 3
PACK_HOLD_RANGE = (1, 60)
BOX_HOLD_RANGE = (1, 30)
PACKING_WEIGHT_RANGE = (0, 20000)
BOX_TOLERANCE_RANGE = (10, 2000)  # 0 = box weigh off
BOX_LIMIT_MAX = 100_000


def weighing_standards(items: list[str]) -> dict[str, dict]:
	"""Per item: packing weight, box tolerance, pack hold and box hold, resolved to usable values."""
	settings = get_settings()
	pack_default = cint(settings.get("default_pack_hold_seconds")) or DEFAULT_PACK_HOLD_SECONDS
	box_default = cint(settings.get("default_box_hold_seconds")) or DEFAULT_BOX_HOLD_SECONDS
	rows = {row.item: row for row in settings.get("item_standards") or []}
	found = {}
	for item in items:
		row = rows.get(item) or frappe._dict()
		found[item] = {
			"packing_weight_grams": cint(row.get("packing_weight_grams")),
			"box_tolerance_grams": cint(row.get("box_tolerance_grams")),
			"pack_hold_seconds": cint(row.get("pack_hold_seconds")) or pack_default,
			"box_hold_seconds": cint(row.get("box_hold_seconds")) or box_default,
		}
		if cint(row.get("pack_max_weight_grams")):
			found[item]["pack_min_weight_grams"] = cint(row.get("pack_min_weight_grams"))
			found[item]["pack_max_weight_grams"] = cint(row.get("pack_max_weight_grams"))
		# A fixed box limit is only sent for an item that has one.
		if cint(row.get("box_max_weight_grams")):
			found[item]["box_min_weight_grams"] = cint(row.get("box_min_weight_grams"))
			found[item]["box_max_weight_grams"] = cint(row.get("box_max_weight_grams"))
	return found


def box_tolerance_problem(box_tolerance: int, target: int, tolerance: int) -> str | None:
	"""A box tolerance must stay below the lightest accepted pack, else a box missing a pack passes."""
	lightest = target - tolerance
	if box_tolerance > 0 and box_tolerance >= lightest:
		return _("Box Tolerance {0} g must be below the lightest accepted pack ({1} g)").format(
			box_tolerance, lightest
		)
	return None


def throw_unless_within(value, bounds, label, zero_allowed=True):
	low, high = bounds
	if (zero_allowed and not value) or low <= value <= high:
		return
	zero = _(" (or 0)") if zero_allowed else ""
	frappe.throw(_("{0} must be between {1} and {2}{3}").format(label, low, high, zero))


def validate_standard_rows(settings) -> None:
	"""Ranges per Pack Item Standard row and for the site hold defaults."""
	pack_default = cint(settings.get("default_pack_hold_seconds")) or DEFAULT_PACK_HOLD_SECONDS
	box_default = cint(settings.get("default_box_hold_seconds")) or DEFAULT_BOX_HOLD_SECONDS
	throw_unless_within(pack_default, PACK_HOLD_RANGE, _("Default Pack Hold (s)"), zero_allowed=False)
	throw_unless_within(box_default, BOX_HOLD_RANGE, _("Default Box Hold (s)"), zero_allowed=False)
	checks = (
		("packing_weight_grams", PACKING_WEIGHT_RANGE, _("Packing Weight (g)")),
		("box_tolerance_grams", BOX_TOLERANCE_RANGE, _("Box Tolerance (g)")),
		("pack_hold_seconds", PACK_HOLD_RANGE, _("Pack Hold (s)")),
		("box_hold_seconds", BOX_HOLD_RANGE, _("Box Hold (s)")),
	)
	for row in settings.get("item_standards") or []:
		for field, bounds, label in checks:
			throw_unless_within(cint(row.get(field)), bounds, _("{0}: {1}").format(row.item, label))
		for kind, label in (("box", _("Box")), ("pack", _("Pack"))):
			low, high = cint(row.get(f"{kind}_min_weight_grams")), cint(row.get(f"{kind}_max_weight_grams"))
			if (low or high) and not 0 < low < high <= BOX_LIMIT_MAX:
				frappe.throw(
					_("{0}: give both {1} Min Weight and {1} Max Weight, the minimum below the maximum").format(
						row.item, label
					)
				)


def box_tolerances(settings) -> dict[str, int]:
	return {
		row.item: cint(row.get("box_tolerance_grams"))
		for row in settings.get("item_standards") or []
		if cint(row.get("box_tolerance_grams")) > 0
	}


def check_station_items(station, tolerances: dict[str, int]) -> None:
	"""The header item and each enabled row of one station against the box tolerances."""
	pairs = [(station.item, station.target_weight_grams, station.tolerance_grams)]
	pairs += [
		(row.item, row.target_weight_grams, row.tolerance_grams)
		for row in station.get("items") or []
		if cint(row.enabled)
	]
	for item, target, tolerance in pairs:
		problem = box_tolerance_problem(tolerances.get(item, 0), cint(target), cint(tolerance))
		if problem:
			frappe.throw(_("Station {0}, item {1}: {2}").format(station.station_code, item, problem))


def validate_standards_against_stations(settings) -> None:
	"""Every enabled station that packs an item with a box tolerance must accept packs above it."""
	tolerances = box_tolerances(settings)
	if not tolerances:
		return
	for name in frappe.get_all("Pack Station", filters={"enabled": 1}, pluck="name"):
		check_station_items(frappe.get_doc("Pack Station", name), tolerances)


def validate_station_against_standards(station) -> None:
	"""A saved station's items against the stored box tolerances; a disabled station is skipped."""
	if not cint(station.enabled):
		return
	tolerances = box_tolerances(get_settings())
	if tolerances:
		check_station_items(station, tolerances)
