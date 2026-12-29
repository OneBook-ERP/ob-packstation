import frappe
from frappe import _

COLUMNS = (
	("station", "Station", "Link", "Pack Station", 110),
	("counted_at", "Counted At", "Datetime", None, 160),
	("operator", "Counted By", "Link", "Pack Operator", 110),
	("item", "Item", "Link", "Item", 140),
	("opening_packs_g", "Opening Packs (g)", "Int", None, 130),
	("opening_pieces_g", "Opening Pieces (g)", "Int", None, 130),
	("boxes", "Boxes Since", "Int", None, 100),
	("box_weight_g", "Box Weight (g)", "Int", None, 120),
	("closing_packs_g", "Closing Packs (g)", "Int", None, 130),
	("closing_pieces_g", "Closing Pieces (g)", "Int", None, 130),
)


def execute(filters=None):
	"""One row per shift-end count: what it opened with (the count before), the boxes packed in
	between and what was left loose. Newest first."""
	filters = frappe._dict(filters or {})
	columns = [
		{"fieldname": name, "label": _(label), "fieldtype": kind, "options": options, "width": width}
		for name, label, kind, options, width in COLUMNS
	]
	wanted = {"station": filters.station} if filters.station else {}
	counts = frappe.get_list(
		"Loose Count",
		filters=wanted,
		fields=["station", "counted_at", "operator", "item", "packs_weight_g", "pieces_weight_g"],
		order_by="station asc, counted_at asc",
		limit=0,
	)
	rows, previous = [], {}
	for count in counts:
		before = previous.get(count.station)
		cartons = []
		if before:
			cartons = frappe.get_all(
				"Carton",
				filters=[
					["station", "=", count.station],
					["closed_at", ">", before.counted_at],
					["closed_at", "<=", count.counted_at],
				],
				pluck="total_weight_grams",
			)
		rows.append(
			{
				"station": count.station,
				"counted_at": count.counted_at,
				"operator": count.operator,
				"item": count.item,
				"opening_packs_g": before.packs_weight_g if before else 0,
				"opening_pieces_g": before.pieces_weight_g if before else 0,
				"boxes": len(cartons),
				"box_weight_g": sum(cartons),
				"closing_packs_g": count.packs_weight_g,
				"closing_pieces_g": count.pieces_weight_g,
			}
		)
		previous[count.station] = count
	rows.sort(key=lambda row: row["counted_at"], reverse=True)
	return columns, rows
