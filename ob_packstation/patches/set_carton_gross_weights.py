import frappe


def execute():
	"""Cartons received before the box weigh were never box weighed: their label weight, the gross, is the net."""
	frappe.db.sql(
		"""update `tabCarton` set gross_weight_grams = total_weight_grams
		where coalesce(box_weighed, 0) = 0 and coalesce(gross_weight_grams, 0) = 0"""
	)
