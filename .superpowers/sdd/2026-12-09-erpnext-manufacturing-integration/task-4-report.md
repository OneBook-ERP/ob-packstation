# Task 4 report: enable stock tracking actions (+ carry-in fixes M1, M3, M4)

**Status: DONE_WITH_CONCERNS.** The code is complete, committed and green. The dev-site setup is only **partly** applied: the permission classifier refused the irreversible Stock Settings switch, so the three demo items were **not** converted (see "Dev site").

- Commit `166efe7` `feat: enable stock tracking actions` (base `b41326e`), not pushed.
- Tests: **254 OK** (was 233; 21 new). `uvx ruff check .`: all checks passed. Only touched files were formatted.

## What was built

### `enable_stock_tracking(item) -> dict`
Lives in `ob_packstation/stock_posting.py`. It is `@frappe.whitelist(methods=["POST"])` and calls `frappe.only_for("Pack Station Manager")`.

- **Loading.** It loads the Item with `get_doc(for_update=True)`. A missing item raises DoesNotExistError.
- **What it wants to set.** It always wants `is_stock_item = 1`. It also wants `has_serial_no = 1` unless `serial_blocker` gives a reason not to. There are two reasons:
  - Stock Settings `enable_serial_and_batch_no_for_item` is off. The message names "Activate Serial / Batch No for Item" and points to the Settings button.
  - Some station listing the item has an effective basis other than Carton. This covers the station's default item, using its overrides, and every Pack Station Item row, enabled or not, because a disabled row can be enabled again. When no station lists the item, the site default basis decides. The message names the station and the basis.
- **History check.** It runs only for the fields that would actually change. It calls ERPNext's own `Item._get_linked_submitted_documents(changed)`, the same report `Item.cant_change` uses, and then any non-cancelled Stock Ledger Entry. On a hit it throws:
  `Item X has submitted <DocType> history; use a new item code or clean up first (<DocType> <name>)`.
  This follows ERPNext's rule:
  - for `is_stock_item` it includes Sales, Purchase and Material Request orders, Work Order Items, BOMs and Product Bundles;
  - for `has_serial_no` alone it covers only stock documents and the ledger.
- **Saving.** It writes through `doc.update(...)`, then `doc.flags.ignore_permissions = True` and `doc.save()`, so ERPNext's validation runs and a Version is kept. The Manager role has no Item write permission; the test asserts this. It adds an Info Comment on the Item naming the user and the fields changed.
- **Idempotent.** When nothing needs to change it does not save. `modified` stays the same and the reply says "nothing changed".
- **Return value:** `{item, is_stock_item, has_serial_no, changed: [...], message}`.

### `activate_serial_batch_setting(confirm=0) -> dict`
POST, Pack Station Manager.

- Without `confirm=1` it throws: "Please confirm: switching on ... cannot be undone once items have serial numbers".
- It loads Stock Settings `for_update`. If the flag is already on, it returns `{changed: False}` and adds no comment.
- Otherwise it sets the flag and calls `save()`, so ERPNext's Stock Settings validation runs. It records "'Activate Serial / Batch No for Item' switched on in Stock Settings by <user> on <time>" as an Info Comment on Pack Station Settings.

### Buttons
Every button asks for confirmation first (`frappe.confirm`).

- **`pack_station.js`**
  - A form button, Stock > "Enable stock tracking", for the station's default item.
  - The `Pack Station Item` row button. If the station form has unsaved changes, it asks to save first.
  - The reply is shown in a msgprint.
- **`pack_station_item.json`**
  - New `Button` field `enable_stock_tracking` (no DB column). The dev site has been migrated.
- **`pack_station_settings.js`**
  - Stock > "Activate serial numbers". The confirmation warns that it cannot be switched off once items have serials.

### Carry-in fixes from task-3-rereview
- **M1.** New `lock_carton(code)`:
  - It reads `CARTON_STATE = (modified, status, stock_status, stock_entry, stock_attempts, work_order)` with `FOR UPDATE`, then loads the document (`carton_snapshot`, a plain read).
  - Any difference raises `StaleCarton`, a `RetryBackgroundJobError` with `args[0] == 1020` and a readable `str`.
  - `post_carton`, Repost and pin all use it. A carton voided or pinned in the gap is therefore never posted and never saved back as Closed: the job runner retries in a fresh transaction.
  - Repost and pin also comment from that same document.
  - `stock_status` is part of the compare because `enqueue_posting` writes it with `update_modified=False`.
- **M3.** `record()` now raises `retry_error(error) from error` for deadlocks and timeouts.
- **M4.** `repost_carton` and `pin_work_order` wrap their work in `explain_retry`. A retryable error becomes a `frappe.throw` with one of these messages:
  - "The Work Order changed while posting - post it again"
  - "The carton changed while posting - post it again"
  - "Another posting was busy with this carton or its Work Order - post it again"
  - For pin, the same messages say "pinning / pin it again".
  - The request still rolls back as a whole.
- **`StaleWorkOrder.__str__`** returns the sentence, not the tuple. `is_deadlocked` still recognises it.
- **Pin comment bug.** "carton was X" now shows the status *before* the pin. While moving to `lock_carton`, the first version of my refactor would have shown the new status; I caught and fixed it.

## Tests (red then green)
- **New file `tests/test_enable_tracking.py`, 13 tests:**
  - a fresh item gets stock tracking and serials, and a comment;
  - an item on no station follows the site default;
  - with the setting off, the item becomes a stock item only, with the message;
  - with Pack basis, the item becomes a stock item only, with the message;
  - a submitted Sales Order is refused, with the exact message;
  - a stock item with a submitted Stock Entry is refused serials, with the exact message;
  - an item already converted is left alone, even with history (`modified` unchanged);
  - a missing item raises DoesNotExistError;
  - a reader gets PermissionError, and a manager without Item write succeeds;
  - activation without confirm (None, 0, "0") is refused;
  - activation happens once, records the user, and a second call adds no second comment;
  - a reader cannot activate;
  - both actions are POST-only.
- **Added to `test_stock_posting.py`:**
  - a carton voided after the job's snapshot is not posted, raises StaleCarton, and its retry gives Not Applicable;
  - an unchanged snapshot posts;
  - a deadlock or timeout inside `record()` and the voided branch raises RetryBackgroundJobError;
  - a web Repost explains StaleWorkOrder, deadlock and timeout, and a changed carton;
  - `str(StaleWorkOrder)` reads as a sentence;
  - new class `TestCartonSnapshot`. It runs against a **real second connection** and a throwaway raw `tabCarton` row `PSP-CARTON-SNAPSHOT-TEST` (Not Applicable), which it commits and then deletes, following the Task 3 pattern. It checks that the snapshot still says Closed while the locked row says Voided, and that StaleCarton is raised.
- **Added to `test_stock_posting_wo.py`:** a pin on a carton that changed since the snapshot asks to pin again.
- **Red run, with stubs that raised NotImplementedError:** 4 failures and 15 errors, all for the intended reasons. ERPNext accepted the Sales Order and Stock Entry fixtures.
- **Did not start red:**
  - `test_a_carton_unchanged_since_the_snapshot_posts` is a regression guard;
  - `test_both_actions_are_post_only` passed because the stubs were already whitelisted POST.
- **One test fix during green:** a regex in my own test was shorter than the final message.
- **Cleanup check:** after the run there are 0 `PSP%` Cartons and 0 `PSP%` Items on the dev DB, and still 17 cartons.

## Dev site (waorder.localhost): what changed, before and after

All changes were made as Administrator through `bench execute`, using Frappe documents (`frappe.client.set_value`, which runs a document save).

| What | Before | After |
|---|---|---|
| Schema: `Pack Station Item.enable_stock_tracking` (Button) | absent | present (`migrate` ran cleanly; server not restarted) |
| Pack Station `S01` `allow_zero_valuation_rate` (default item Round 500ML T/T) | 0 | **1** (modified 2026-12-09 22:43:15) |
| S01 row `jtb2ierep6` Rect 750ML W/T `allow_zero_valuation_rate` | 0 | **1** |
| S01 row `jtbq4ildrc` Aluminium 750ML `allow_zero_valuation_rate` | 0 | **1** |
| Pack Station Settings | never saved (no Singles rows; defaults applied) | first save. `default_target_warehouse` = **Finished Goods - SPPI** (exists, company SPPI). The defaults are now stored: `enable_stock_posting` 0, Receive Finished Goods, Carton, `auto_submit` 1, Hold for review, Administrator, `max_attempts` 5 |
| `enable_stock_posting` | 0 | **0** (kept off as instructed) |

**NOT done: blocked by the permission classifier.**

- My first call, `execute ob_packstation.stock_posting.activate_serial_batch_setting --kwargs '{"confirm": 1}'`, was denied as "Destructive or Unwanted Actions". The switch cannot be turned off again once items have serials.
- I did not try to work around the denial. Without the switch, converting the items would have given them no serials, which contradicts the design. So I left all three items untouched:
  - Stock Settings `enable_serial_and_batch_no_for_item` = **0** (unchanged).
  - Round 500ML T/T, Rect 750ML W/T and Aluminium 750ML are all still `is_stock_item` 0 and `has_serial_no` 0. Their `modified` is unchanged (2026-12-08 20:40:46.*).

**History check (read-only):**
- Round 500ML T/T and Rect 750ML W/T each have one **draft** Sales Order (docstatus 0). Drafts do not block.
- None of the three has submitted SO/PO/MR/WO/DN/SI/PR/PI/SE/Stock Reconciliation lines, BOMs, Product Bundles or SLEs.
- So ERPNext should accept the conversion once the switch is on.

**To finish**, run these from `/Users/harris/pilot` once the user approves the irreversible switch:
```
uv run pilot -b ssie frappe --site waorder.localhost execute ob_packstation.stock_posting.activate_serial_batch_setting --kwargs '{"confirm": 1}'
uv run pilot -b ssie frappe --site waorder.localhost execute ob_packstation.stock_posting.enable_stock_tracking --kwargs '{"item": "Round 500ML T/T"}'
uv run pilot -b ssie frappe --site waorder.localhost execute ob_packstation.stock_posting.enable_stock_tracking --kwargs '{"item": "Rect 750ML W/T"}'
uv run pilot -b ssie frappe --site waorder.localhost execute ob_packstation.stock_posting.enable_stock_tracking --kwargs '{"item": "Aluminium 750ML"}'
```
Expected result: each item has `is_stock_item` 1 and `has_serial_no` 1, the site default basis is Carton, and there is one Comment on Pack Station Settings and one per Item.

## Concerns / notes
1. **Dev-site conversion and serial switch are pending user approval** (above).
2. **The history rule follows ERPNext's per-field report.** For an item that is *already* a stock item, adding serials is refused only by stock documents and the ledger, not by Sales Orders, because ERPNext itself allows that change. For a non-stock item, any submitted SO/PO/MR/WO/BOM/Product Bundle/DN/SI/PR/PI/SE line refuses. A stricter "any sales history" rule is a one-line change if wanted.
3. **The serial decision looks at disabled stations and rows too.** This is conservative: if any listing posts by Pack or Piece, the item gets no serials.
4. **`enable_stock_tracking` never removes serials** from an item that already has them, even if its basis is now Pack. Settings validation already refuses that combination.
5. **Messages in `RETRY_MESSAGES` are translated with `_(variable)`.** Frappe's extractor will not pick them up for translation files. Minor.
6. **The ruling (d) "Fill defaults" settings helper was not built.** It was not in the Task 4 brief or the dispatch. The warehouse was filled directly on the dev site.
7. **M2 (Production Plan lock order) and M5 are unchanged**, per the controller's rulings.

---

## Fix round 1 (`0c574aa`, after `166efe7`; not pushed)

Scope: the dev site was used only to run tests, which roll back. Nothing else was changed there.

**Result: 259 tests pass on the dev site as it is now.** Pack Station Settings is saved there with default_target_warehouse = Finished Goods - SPPI. `uvx ruff check .` passes.
- After the run, the dev site still has its stored Settings: the warehouse is set and posting is 0.
- It also still has:
  - 0 `PSP%` items;
  - 0 `PSP%` Product Bundles;
  - 17 cartons;
  - the Stock Settings switch at 0.

### I1: tests no longer depend on the stored settings
- **New helper:** `tests/site_settings.py` `use_default_settings(case)`.
  - It deletes the Pack Station Settings rows from Singles inside the test transaction, so the doctype defaults apply.
  - It clears the cached document before and after.
  - It rolls back in cleanup, so the site keeps its stored values. No test commits: `test_get_station_config_..._commits` only checks `flags.commit`.
- **Which tests use it:** every test class that touches settings or cartons. That is the `PostingFixtures` setUp (so the posting, Mode A and tracking tests), plus `TestPackStationSettings`, `TestStationApi`, `TestDoctypes` and `TestPackOperators`.
  - The snapshot classes do not need it, because they never read settings.
- **The defaults test** now compares the field defaults in the doctype meta: posting 0, Receive, Carton, auto_submit 1, Hold for review, Administrator, 5, and no warehouse. It also checks what `get_settings()` returns when nothing is stored.
- **New test:** `test_stored_site_settings_do_not_leak_into_the_tests`. It stores posting 1 and a warehouse, checks that `get_settings` sees them, then calls `use_default_settings` and checks that the defaults come back. This covers the planned "posting ON" state without touching the dev site.

### I2: only items a Pack Station packs
- `enable_stock_tracking` now refuses an item that is neither a station's default item nor one of its rows (enabled or not). The message is: "Item X is not packed on any Pack Station: add it to a station (as its item or in Other Items) first".
- The site-default fallback has been removed from `item_bases`.
- **Tests:** `test_an_item_on_no_station_is_refused` replaces the old test that asserted the opposite. A new test checks that a station's default item counts.

### I3: who may flip the serial switch
- `activate_serial_batch_setting` now uses `frappe.only_for(("System Manager", "Stock Manager"))`. `confirm=1` and the audit comment are unchanged.
- `PackStationSettings.onload` now sets `serial_batch_active`.
- The "Activate serial numbers" button shows only to System Manager and Stock Manager, and only while the switch is off.
- The "no serial numbers" message now says a System Manager or Stock Manager must turn the switch on.
- **Tests:**
  - a reader **and a Pack Station Manager** get PermissionError;
  - a Stock Manager turns it on once and is named in the comment;
  - the onload value follows the switch.
- `enable_stock_tracking` stays Pack Station Manager, as ruled.

### Minor fixes
- **M1: fail closed.** If `Item._get_linked_submitted_documents` is missing or not callable, the action throws before saving ("ERPNext version mismatch ... changes nothing"). The test patches the method to None and checks that the item is unchanged.
- **M2: translation and wording.**
  - The retry messages are `frappe._lt` and are thrown as `str(...)`.
  - "already tracks stock with serial numbers; nothing changed" and "already tracks stock; nothing changed" are now two whole sentences.
  - The "posts this item by" message always names the station.
- **M3: unsaved changes.** The station-level "Enable stock tracking" button now refuses on a form with unsaved changes, like the row button does.
- **M6: Product Bundle wording.** A Product Bundle hit now reads "Item X is a Product Bundle (Y); use a new item code or clean up first", with no "submitted". This is tested.
- **M4, M5, M7, M8:** parked.
- **The "Fill defaults" helper:** dropped. It appears only in the ledger (`progress.md`, Task 1 ruling (d)), not in the plan file, so there is no plan text to edit. The ledger is the controller's to update.

### Red first
- **Started red** (6 failures):
  - `test_a_product_bundle_is_refused_without_calling_it_submitted`;
  - `test_an_item_on_no_station_is_refused`;
  - `test_only_a_stock_or_system_manager_turns_the_switch_on`;
  - `test_the_settings_form_knows_whether_the_switch_is_on`;
  - `test_the_stock_settings_switch_is_turned_on_once_and_recorded` (a Stock Manager was refused);
  - `test_without_erpnexts_history_report_nothing_changes` (TypeError from ERPNext's own `cant_change`).
- **Did not start red:**
  - `test_stored_site_settings_do_not_leak_into_the_tests` and the rewritten defaults test. The helper was written together with them. The failure they fix is the one the reviewer observed: the old defaults test failed on the dev site.
  - `test_the_default_item_of_a_station_counts_as_packed`, which is behaviour that already existed.
  - The exact "already tracks stock with serial numbers" message assertion, because the text was the same.
- **Not covered by tests:** the button changes (M3 and the I3 gating) are JavaScript and were not exercised in a browser.

### Report correction (review M4)
- S01's `modified` after the Task 4 dev setup is 2026-12-09 22:43:22.388977. Three saves were made, not one at 22:43:15.
- The earlier "254 OK" ran before the dev-site Settings save. The current count is 259 OK on the saved site.
