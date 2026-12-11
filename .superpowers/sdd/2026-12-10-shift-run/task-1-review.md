# Task 1 review (dc65e34)

Verdicts: SPEC COMPLIANCE: PASS (helpers, fields, defaults, option strings, midnight/boundary semantics all match). CODE QUALITY: FAIL until the Critical finding is fixed.
Module tests: 12/12 OK (run).

## Critical
1. ob_packstation/shift_run.py:50 (validate_ratios) + pack_station_settings.py:validate: on any existing site whose Pack Station Settings Single was saved before this change, `default_io_ratio` is absent from tabSingles and loads as None (Frappe applies field defaults only for new docs). `(None or 0) < 1` throws, so EVERY save of the settings (turning posting on, changing mode, warehouse) fails with "Default Input to Output Ratio must be at least 1". Reproduced on waorder.localhost (stored singles have no default_io_ratio/scrap_item; `frappe.get_doc("Pack Station Settings").save()` -> ValidationError, rolled back). Tests miss it because `use_default_settings` deletes all Singles rows (new-doc path), never the partial-row path. Fix: in validate treat None/unset as the 1.15 default (set it) and validate only a value actually entered (<1 and not None), plus a test that deletes only the `default_io_ratio` row and saves. Same partial-row issue: `scrap_item` loads None (default "Aluminium Scrap" not applied); Task 3 must fall back to it.

## Important
none beyond the above.

## Minor
- carton.json:5 `modified` went backwards (2026-12-10 10:00 -> 09:00). Works today because DocType import uses migration_hash, but the rule is to bump; use a value later than the previous one (and later than 12-10 10:00 in all files for consistency).
- test_shift_settings.py: overlap tests only exercise "b starts inside a" ordering; add a reversed-order case (e.g. [Mid, DAY], [Early, NIGHT]) and a containment case so the second condition in validate_shifts is pinned. No test for an item override of exactly 1 (code is correct: allowed, returned as 1.0) and ratio rows with no ratio.
- test_touching_shifts_are_fine_and_zero_length_refused: name says touching, but the touching assertion is just the successful first save; acceptable, rename or assert explicitly.
- Station/settings set to "Shift Close" before Task 2 falls through to make_receipt in the engine (author noted); validate_station_items/item_posting_problem also do not apply the Complete-Work-Order serial-setting guard to Shift Close. Task 2/3 must handle.
- Carton.shift_run links to a doctype that does not exist until Task 2; fine for migrate, but the branch is not shippable at this commit.
