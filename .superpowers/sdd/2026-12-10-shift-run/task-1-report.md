# Task 1 report: settings, links, serial-per-carton proof

Status: DONE_WITH_CONCERNS

## Built
- Pack Station Settings: `shifts` (Pack Shift), `default_io_ratio` (1.15), `item_standards` (Pack Item Standard), `scrap_item` (default Aluminium Scrap), `scrap_warehouse`; `default_mode` gains "Shift Close". Validation (in `ob_packstation/shift_run.py`, called from settings validate): unique shift names, no zero-length shift, no overlap (midnight aware), ratios >= 1, no duplicate item standard.
- `production_mode` option "Shift Close" on Pack Station and Pack Station Item.
- Pack Operator `employee` (Link Employee). Carton `shift_run` (Link Shift Run, read-only), `late_for_shift` (Check, read-only), stock_status option "Awaiting Shift Close".
- New child doctypes Pack Shift, Pack Item Standard.
- `ob_packstation/shift_run.py`: `get_shift_for(dt) -> (shift_name, shift_date)` (boundary minute belongs to the shift starting then; night shift dated the day it started; raises ValidationError "No shift ..." when none/uncovered), `get_io_ratio(item)`.
- Tests: `tests/test_shift_settings.py` (12). Four existing tests that asserted exact option lists were updated for the new options.

## Serial-per-carton spike (worked first time, rolled back, script deleted)
Item "Round 500ML T/T" (has_serial_no=1, Box). Inside a transaction: Material Receipt of 50 kg foil to Stores - SPPI; submitted BOM (1 foil per unit); Work Order qty 3 (skip_transfer=1, source Stores, wip, fg), `get_items_and_operations_from_bom()`, insert, submit. Then:

    from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry
    e = frappe.get_doc(make_stock_entry(wo.name, "Manufacture", 3))
    fin = [x for x in e.items if x.is_finished_item][0]
    fin.serial_no = "\n".join(codes)        # 3 carton codes, newline separated
    fin.use_serial_batch_fields = 1
    fin.allow_zero_valuation_rate = 0
    for x in e.items:                        # actual foil 3.5 kg instead of BOM 3
        if x.s_warehouse: x.qty = 3.5; x.transfer_qty = 3.5
    e.append("items", {"item_code": "Aluminium Scrap", "t_warehouse": fg, "qty": 0.5,
        "basic_rate": 0, "allow_zero_valuation_rate": 1, "secondary_item_type": "Scrap"})
    e.insert(); e.submit()

Result: submitted; finished row got a Serial and Batch Bundle (Inward, total_qty 3) with 3 entries (the carton codes, qty 1 each); the 3 Serial Nos Active in Finished Goods - SPPI; Work Order Completed, produced 3; scrap row kept (0.5, Scrap). Same approach as the engine's per-carton `finished.serial_no` / `use_serial_batch_fields` in `make_manufacture`, just with a newline-joined list. No bundle needs building by hand. Verified no SPIKE serials left.

## Tests
Full suite: 368 tests (356 existing + 12 new), OK.

## Concerns
- Carton.shift_run links to "Shift Run", which does not exist until Task 2 (migrate succeeded; the Carton form link field will not resolve until then).
- Engine `make_entry` has no Shift Close branch: a station set to Shift Close before Task 2 would fall through to `make_receipt`. Task 2 must intercept Shift Close before posting (carton goes to "Awaiting Shift Close").
- I wrote the tests and implementation in one pass and did not separately observe the red run for the new tests (the module import would have failed).

## Review fix (Critical + minor)
- shift_run.py: `apply_defaults` fills unset default_io_ratio (1.15) and scrap_item ("Aluminium Scrap"); used by validate_ratios, get_io_ratio, new get_scrap_item(). Only an entered value below 1 is refused.
- Confirmed on dev site (rolled back): real settings loaded ratio None / scrap None, `.save()` now succeeds and sets the defaults.
- carton.json modified moved forward to 11:00. Added tests: pre-existing-settings save, entered 0 refused, overlap opposite order and containment, item override of exactly 1. Full suite 372 OK.
