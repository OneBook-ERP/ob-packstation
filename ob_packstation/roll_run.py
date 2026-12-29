"""One roll on one machine: issue it, turn it into boxes, close it on the core."""

import frappe
from erpnext.stock.doctype.batch.batch import get_batch_qty
from frappe import _
from frappe.utils import cint, cstr, flt, now_datetime

from ob_packstation.roll_inward import parse_kg
from ob_packstation.stock_posting import (
	MANAGER_ROLES,
	finished_row,
	posted_values,
	receipt_warehouse,
	remarks,
	run_as,
	stock_quantity,
)

RUN = "Roll Run"
RUNNING, CLOSED = "Running", "Closed"
RUN_ROLES = ("Pack Station User", *MANAGER_ROLES)
UNPOSTED = ("Pending", "Failed", "Held")
ROLL_MODE = "Roll Run"


def reconcile(our_net, core, boxes, loose_packets=0.0, loose_pieces=0.0) -> dict:
	"""The paper sheet: what the roll held, what came out, and the scrap between them."""
	usable = flt(flt(our_net) - flt(core), 3)
	output = flt(flt(boxes) + flt(loose_packets) + flt(loose_pieces), 3)
	scrap = flt(usable - output, 3)
	return {
		"usable_kg": usable,
		"output_kg": output,
		"scrap_kg": scrap,
		"scrap_percent": flt(scrap / usable * 100, 2) if usable > 0 else 0,
	}


def optional_kg(value) -> float:
	"""A close-entry weight; blank or 0 means there was none."""
	text = cstr(value).strip()
	return 0.0 if text in ("", "0", "0.0") else parse_kg(text)


def settings_value(field):
	return frappe.db.get_single_value("Pack Station Settings", field)


@frappe.whitelist()
def scan_roll(code: str) -> dict:
	"""The roll behind a barcode: an existing Batch, or a new one still to be weighed."""
	frappe.only_for(RUN_ROLES)
	code = cstr(code).strip().upper()
	name = frappe.db.exists("Batch", code)
	if not name:
		held = frappe.get_all("Batch", filters={"roll_status": "In Store"}, pluck="name")
		matches = [batch for batch in held + running_rolls() if batch.upper() in code]
		name = matches[0] if len(set(matches)) == 1 else None
	if not name:
		return {"batch_no": code, "known": False}
	batch = frappe.db.get_value(
		"Batch", name, ["item", "roll_status", "our_net_kg", "supplier_net_kg"], as_dict=True
	)
	return {"batch_no": name, "known": True, **batch}


def running_rolls() -> list[str]:
	return frappe.get_all(RUN, filters={"status": RUNNING}, pluck="batch_no")


def needs_job_card() -> bool:
	return settings_value("packing_basis") == "Job Card"


@frappe.whitelist()
def open_job_cards(workstation: str) -> list:
	"""The job cards a roll on this machine may be packed against. Read here because floor users
	have no manufacturing rights."""
	frappe.only_for(RUN_ROLES)
	return frappe.get_all(
		"Job Card",
		filters={
			"workstation": workstation,
			"docstatus": 0,
			"status": ["not in", ["Completed", "Cancelled", "On Hold"]],
		},
		fields=["name", "production_item", "work_order", "for_quantity", "total_completed_qty"],
		order_by="creation asc",
	)


def report_to_job_card(run, qty: float) -> str | None:
	"""Add the boxed quantity to the roll's job card as a time log. A refusal (more than the card
	allows, say) is returned as text: it never keeps the roll from closing."""
	if not run.job_card or not qty:
		return None
	frappe.db.savepoint("job_card")
	try:
		with run_as(posting_user()):
			card = frappe.get_doc("Job Card", run.job_card)
			card.append(
				"time_logs", {"from_time": run.started_on, "to_time": now_datetime(), "completed_qty": qty}
			)
			card.save()
	except Exception as error:
		frappe.db.rollback(save_point="job_card")
		frappe.clear_messages()
		return cstr(error)
	return None


@frappe.whitelist(methods=["POST"])
def start_run(
	batch_no: str,
	workstation: str,
	item: str,
	weight_kg: str | float | None = None,
	foil_item: str | None = None,
	job_card: str | None = None,
) -> dict:
	frappe.only_for(RUN_ROLES)
	batch_no = cstr(batch_no).strip().upper()
	if not batch_no:
		frappe.throw(_("Scan the roll"))
	if not cint(settings_value("enable_stock_posting")):
		frappe.throw(_("Turn on stock posting in Pack Station Settings first"))
	warehouse = settings_value("foil_warehouse")
	if not warehouse:
		frappe.throw(_("Set the Foil Warehouse in Pack Station Settings first"))
	# Locked so two tablets cannot put two rolls on one machine.
	frappe.db.get_value("Workstation", workstation, "name", for_update=True)
	busy = frappe.db.get_value(RUN, {"workstation": workstation, "status": RUNNING}, "batch_no")
	if busy:
		frappe.throw(_("{0} is still running roll {1}; close it first").format(workstation, busy))
	if frappe.db.exists(RUN, {"batch_no": batch_no}):
		frappe.throw(_("Roll {0} has already been run").format(batch_no))
	if needs_job_card():
		card = next((row for row in open_job_cards(workstation) if row.name == job_card), None)
		if not card:
			frappe.throw(_("Choose an open job card of {0}").format(workstation))
		item = card.production_item
	else:
		job_card = None
	entered = optional_kg(weight_kg)
	if frappe.db.exists("Batch", batch_no):
		foil_item = frappe.db.get_value("Batch", batch_no, "item")
		if roll_stock(batch_no, warehouse, foil_item) <= 0:
			frappe.throw(_("Roll {0} has no stock in {1}").format(batch_no, warehouse))
	else:
		stock_new_roll(batch_no, foil_item, entered, warehouse)
	batch = frappe.db.get_value("Batch", batch_no, ["our_net_kg", "supplier_net_kg"], as_dict=True)
	our_net = entered or flt(batch.our_net_kg)
	if not our_net:
		frappe.throw(_("Enter the roll's weight"))
	run = frappe.get_doc(
		{
			"doctype": RUN,
			"status": RUNNING,
			"batch_no": batch_no,
			"workstation": workstation,
			"item": item,
			"job_card": job_card,
			"foil_item": foil_item,
			"warehouse": warehouse,
			"our_net_kg": our_net,
			"supplier_net_kg": flt(batch.supplier_net_kg),
			"started_on": now_datetime(),
			"started_by": frappe.session.user,
		}
	).insert(ignore_permissions=True)
	frappe.db.set_value("Batch", batch_no, "roll_status", "Issued")
	return {"run": run.name}


def posting_user() -> str:
	return settings_value("posting_user") or "Administrator"


def roll_stock(batch_no: str, warehouse: str, item: str) -> float:
	"""The kg of this roll in stock; read as the posting user, floor users have no stock rights."""
	with run_as(posting_user()):
		return flt(get_batch_qty(batch_no, warehouse, item), 3)


def stock_new_roll(batch_no: str, foil_item: str | None, weight: float, warehouse: str):
	"""A roll never received through Roll Inward: make its Batch and take it into stock."""
	if frappe.db.exists("Loading Slip Roll", {"batch_no": batch_no, "status": "Expected"}):
		frappe.throw(_("Roll {0} is on a loading slip: receive it in Roll Inward first").format(batch_no))
	if not foil_item:
		frappe.throw(_("Choose the foil item for this new roll"))
	if not weight:
		frappe.throw(_("Enter the roll's weight"))
	frappe.get_doc(
		{"doctype": "Batch", "batch_id": batch_no, "item": foil_item, "our_net_kg": weight}
	).insert(ignore_permissions=True)
	entry = new_entry("Material Receipt", warehouse, _("Roll {0} taken into stock at issue").format(batch_no))
	entry.append("items", roll_row(foil_item, batch_no, weight, t_warehouse=warehouse))
	submit(entry)


def new_entry(purpose: str, warehouse: str, note: str):
	entry = frappe.new_doc("Stock Entry")
	entry.purpose = purpose
	entry.company = frappe.db.get_value("Warehouse", warehouse, "company")
	entry.remarks = note
	return entry


def roll_row(item: str, batch_no: str, qty: float, **warehouses) -> dict:
	return {
		"item_code": item,
		"qty": qty,
		"batch_no": batch_no,
		"use_serial_batch_fields": 1,
		"allow_zero_valuation_rate": cint(not flt(frappe.db.get_value("Item", item, "valuation_rate"))),
		**warehouses,
	}


def submit(entry):
	"""Floor users have no stock rights: the entry is made as the posting user, as box postings are."""
	with run_as(posting_user()):
		entry.set_stock_entry_type()
		entry.insert()
		entry.submit()


def run_for_carton(station, item: str, closed_at) -> tuple[str | None, str | None]:
	"""The run whose roll this carton came from, and a review note when it cannot be told."""
	if not station.get("workstation") or not closed_at:
		return None, None
	# By the time the box closed, so a carton synced late still finds its own roll.
	found = frappe.get_all(
		RUN,
		filters={"workstation": station.workstation, "started_on": ["<=", closed_at]},
		fields=["name", "item", "closed_on"],
		order_by="started_on desc",
		limit=1,
	)
	if not found or (found[0].closed_on and found[0].closed_on < frappe.utils.get_datetime(closed_at)):
		return None, None
	run = found[0]
	if run.item != item:
		return None, _("Not put on Roll Run {0}: it makes {1}, this carton is {2}").format(
			run.name, run.item, item
		)
	return run.name, None


def make_repack(posting) -> dict:
	"""One carton: its foil leaves the roll and the box enters stock, in one Stock Entry."""
	carton, settings, item = posting.carton, posting.settings, posting.item
	run = frappe.get_doc(RUN, carton.roll_run, for_update=True)
	if run.status != RUNNING:
		frappe.throw(_("Roll Run {0} is closed; its roll is used up").format(run.name))
	warehouse = receipt_warehouse(posting.station, settings)
	if not warehouse:
		frappe.throw(_("Set a target warehouse on the station or in Pack Station Settings"))
	entry = new_entry("Repack", warehouse, remarks(carton, posting.station))
	entry.append(
		"items",
		roll_row(run.foil_item, run.batch_no, flt(carton.total_weight_grams / 1000, 3), s_warehouse=run.warehouse),
	)
	uom = item.stock_uom if posting.basis == "Carton" else posting.basis
	qty = stock_quantity(carton, posting.basis)
	entry.append(
		"items",
		{
			"item_code": carton.item,
			"t_warehouse": warehouse,
			"qty": qty,
			"uom": uom,
			"stock_uom": item.stock_uom,
			"conversion_factor": posting.factor,
			"transfer_qty": qty * posting.factor,
			"is_finished_item": 1,
			"serial_no": posting.serial,
			"use_serial_batch_fields": 1 if posting.serial else 0,
		},
	)
	entry.set_stock_entry_type()
	entry.insert()
	finished = finished_row(entry, carton.item)
	# A roll with no value gives a box with no value: the quantity still has to be right.
	if not flt(finished.basic_rate):
		finished.allow_zero_valuation_rate = 1
		entry.save()
	if cint(settings.auto_submit):
		entry.submit()
	values = posted_values(entry, ROLL_MODE)
	values.update(warehouse=warehouse, company=entry.company, work_order=None)
	return values


@frappe.whitelist(methods=["POST"])
def close_run(
	run: str,
	core_kg: str | float,
	loose_packets_kg: str | float | None = None,
	loose_pieces_kg: str | float | None = None,
	cup_waste_kg: str | float | None = None,
) -> dict:
	frappe.only_for(RUN_ROLES)
	doc = frappe.get_doc(RUN, run, for_update=True)
	if doc.status != RUNNING:
		frappe.throw(_("Roll Run {0} is already closed").format(run))
	core = parse_kg(core_kg)
	loose_packets, loose_pieces = optional_kg(loose_packets_kg), optional_kg(loose_pieces_kg)
	cartons = frappe.get_all(
		"Carton",
		filters={"roll_run": run, "status": "Closed"},
		fields=["name", "total_weight_grams", "stock_status", "qty"],
	)
	waiting = [carton.name for carton in cartons if carton.stock_status in UNPOSTED]
	if waiting:
		frappe.throw(
			_("{0} boxes are not in stock yet ({1}); post them, then close the roll").format(
				len(waiting), ", ".join(waiting[:5])
			)
		)
	box_kg = flt(sum(carton.total_weight_grams for carton in cartons) / 1000, 3)
	result = reconcile(doc.our_net_kg, core, box_kg, loose_packets, loose_pieces)
	if result["scrap_kg"] < 0:
		frappe.throw(
			_("Output {0} kg is more than the roll held ({1} kg). Check the weights.").format(
				result["output_kg"], result["usable_kg"]
			)
		)
	doc.update(
		{
			**result,
			"status": CLOSED,
			"boxes": len(cartons),
			"box_kg": box_kg,
			"core_kg": core,
			"loose_packets_kg": loose_packets,
			"loose_pieces_kg": loose_pieces,
			"cup_waste_kg": optional_kg(cup_waste_kg),
			"close_entry": issue_remainder(doc),
			"closed_on": now_datetime(),
			"closed_by": frappe.session.user,
		}
	)
	doc.save(ignore_permissions=True)
	frappe.db.set_value("Batch", doc.batch_no, "roll_status", "Consumed")
	closed = doc.as_dict()
	closed["job_card_error"] = report_to_job_card(doc, sum(cint(carton.qty) for carton in cartons))
	return closed


def issue_remainder(run) -> str | None:
	"""What the boxes did not use (core, scrap, loose) leaves stock, so the roll ends at zero."""
	left = roll_stock(run.batch_no, run.warehouse, run.foil_item)
	if left <= 0:
		return None
	entry = new_entry("Material Issue", run.warehouse, _("Core and scrap of Roll Run {0}").format(run.name))
	entry.append("items", roll_row(run.foil_item, run.batch_no, left, s_warehouse=run.warehouse))
	submit(entry)
	return entry.name


@frappe.whitelist()
def board() -> dict:
	"""What the Roll Run page shows: rolls on machines now, and the last ones closed."""
	frappe.only_for(RUN_ROLES)
	fields = ["name", "status", "batch_no", "workstation", "item", "our_net_kg", "core_kg", "usable_kg",
		"boxes", "box_kg", "loose_packets_kg", "loose_pieces_kg", "output_kg", "scrap_kg", "scrap_percent"]
	running = frappe.get_all(RUN, filters={"status": RUNNING}, fields=fields, order_by="workstation")
	for row in running:
		weights = frappe.get_all(
			"Carton", filters={"roll_run": row.name, "status": "Closed"}, pluck="total_weight_grams"
		)
		row.boxes, row.box_kg = len(weights), flt(sum(weights) / 1000, 3)
	closed = frappe.get_all(
		RUN, filters={"status": CLOSED}, fields=fields, order_by="closed_on desc", limit=5
	)
	# The machines a pack station works on. Sent here because floor users cannot search Workstation.
	machines = frappe.get_all(
		"Pack Station", filters={"enabled": 1, "workstation": ["is", "set"]}, pluck="workstation"
	)
	basis = settings_value("packing_basis") or "Item"
	return {"running": running, "closed": closed, "machines": sorted(set(machines)), "basis": basis}
