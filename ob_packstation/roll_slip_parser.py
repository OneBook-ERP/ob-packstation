"""Read Jindal's Material Dispatch Detail (the loading slip) from its PDF text. No database.

A slip is refused as a whole when anything does not add up: a shorter list of rolls than the truck
carries would go unnoticed."""

import io
import re
from datetime import datetime

import frappe
from frappe import _

SECTION = re.compile(r"^(\S+X[\d.]+X[\d.]+)\s+-\s+(.+)$")
# The first roll under a specification has no serial number in front of it.
ROLL = re.compile(r"^(?:\d+\s+)?([A-Z0-9-]{8,})\s+([\d,]+\.\d{3})\s+([\d,]+\.\d{3})\s+\d{4}$")
SUBTOTAL = re.compile(r"^Subtotal\s+(\d+)\s+([\d,]+\.\d{3})\s+([\d,]+\.\d{3})\b", re.M)


class SlipError(frappe.ValidationError):
	pass


def read_pdf_text(content: bytes) -> str:
	from pypdf import PdfReader

	try:
		text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(content)).pages)
	except Exception:
		frappe.throw(_("This file could not be read as a PDF"), SlipError)
	if not text.strip():
		frappe.throw(_("The PDF holds no text. A scanned slip must be entered by hand"), SlipError)
	return text


def parse_jindal_slip(text: str) -> dict:
	rolls = parse_rolls(text)
	check_subtotal(text, rolls)
	date = header(text, r"Document Date:\s*(\d{2}\.\d{2}\.\d{4})", _("Document Date"))
	return {
		"slip_no": header(text, r"Loading Slip No:\s*(\S+)", _("Loading Slip No")),
		"slip_date": datetime.strptime(date, "%d.%m.%Y").strftime("%Y-%m-%d"),
		"vehicle_no": header(text, r"Vehicle No:\s*(\S+)", _("Vehicle No")),
		"dunnage_kg": kg(header(text, r"Dunnage Weight:\s*([\d,]+\.\d+)", _("Dunnage Weight"))),
		"rolls": rolls,
	}


def parse_rolls(text: str) -> list[dict]:
	rolls, section = [], None
	for line in text.splitlines():
		line = line.strip()
		if found := SECTION.match(line):
			section = found
		elif found := ROLL.match(line):
			if not section:
				frappe.throw(_("Roll {0} has no specification line above it").format(found[1]), SlipError)
			rolls.append(
				{
					"batch_no": found[1],
					"section_code": section[1],
					"description": section[2],
					"supplier_net_kg": kg(found[2]),
					"supplier_gross_kg": kg(found[3]),
				}
			)
	batches = [roll["batch_no"] for roll in rolls]
	if not rolls:
		frappe.throw(_("No rolls found: this is not a loading slip this app can read"), SlipError)
	if len(set(batches)) != len(batches):
		frappe.throw(_("A batch number is listed twice on this slip"), SlipError)
	return rolls


def check_subtotal(text: str, rolls: list[dict]) -> None:
	found = SUBTOTAL.search(text)
	if not found:
		frappe.throw(_("The slip has no Subtotal line to check the rolls against"), SlipError)
	sums = (
		len(rolls),
		round(sum(r["supplier_net_kg"] for r in rolls), 3),
		round(sum(r["supplier_gross_kg"] for r in rolls), 3),
	)
	if sums != (int(found[1]), kg(found[2]), kg(found[3])):
		frappe.throw(
			_("The rows read ({0} rolls, {1} kg) do not match the slip's Subtotal ({2} rolls, {3} kg)").format(
				sums[0], sums[1], found[1], found[2]
			),
			SlipError,
		)


def header(text: str, pattern: str, label: str) -> str:
	found = re.search(pattern, text)
	if not found:
		frappe.throw(_("The slip has no {0}").format(label), SlipError)
	return found[1]


def kg(value: str) -> float:
	return float(value.replace(",", ""))
