# Task 4 review: enable stock tracking actions + carry-ins M1/M3/M4 (b41326e..166efe7)

Reviewer: read-only (spec compliance and code quality). Inputs: task-4-brief.md, task-4-report.md, the review diff, task-3-rereview.md, spec sections 5 and 14 (decisions A and B), plan Global Constraints, ERPNext v16 source on the bench, and the dev DB (read with SELECTs only).

## Verdicts

- **Spec: PASS.** Everything in the brief is built. Step 3 (converting the demo items, the serial switch) is only partly applied, and that is legitimate: it waits for the user's explicit yes on the irreversible switch.
- **Quality: PASS WITH FIXES.** Three Important findings:
  - I1: the suite is red on the dev site after the Task 4 setup.
  - I2: a Pack Station Manager can convert any item on the site.
  - I3: the role allowed to flip the site-wide switch (needs a ruling).

Counts: **Critical 0, Important 3, Minor 8.**

## Checks run

- **App suite:** `uv run pilot -b ssie frappe --site waorder.localhost run-tests --app ob_packstation` gives **254 tests, FAILED (failures=1)**. The failure is `test_settings.TestPackStationSettings.test_settings_is_a_single_with_safe_defaults`, line 117:
  - It asserts `assertFalse(settings.default_target_warehouse)` but gets `'Finished Goods - SPPI'`.
  - See I1. The report's "254 OK" must predate the dev-site Settings save.
- **Lint:** `uvx ruff check .` passes all checks.
- **Commit and tree:** commit `166efe7`; the working tree is clean; the attribution line matches the plan.
- **Dev DB after the run:**
  - 17 cartons; 0 `PSP%` cartons and 0 `PSP%` items;
  - 0 Stock Entries and 0 Serial Nos;
  - Stock Settings switch still 0; no Error Log and no Comment since 22:00.

## Focus answers

### (1) `enable_stock_tracking`: does it follow ERPNext's rule exactly?

**Yes. It neither refuses wrongly nor allows wrongly.**

How it decides:
- `changed` holds only the fields that would actually change, which mirrors `Item.cant_change` (item.py:1203).
- `item_history` calls ERPNext's own `_get_linked_submitted_documents(changed)` (item.py:1310), then checks for any non-cancelled SLE.

The SLE check adds nothing to ERPNext's rule:
- **`has_serial_no` alone.** ERPNext's own loop already returns *any* non-cancelled SLE when it reaches `Purchase Invoice Item` / `Sales Invoice Item` (item.py:1347-1362, whatever the voucher type). The extra check gives the same answer.
- **`is_stock_item`.** A non-stock item cannot have SLEs.

So the pre-check gives the same result as ERPNext. It cannot allow wrongly either: `doc.save()` runs `cant_change` again, along with `validate_serial_and_batch_no_enabled_in_stock_settings` (item.py:1382) and `validate_item_type`.

Other points confirmed:
- **No raw SQL.** It uses `get_doc(for_update)`, `get_value` and `get_all` only.
- **Message.** It names the first blocking doctype and document: `Item X has submitted Sales Order history; use a new item code or clean up first (Sales Order SO-…)`. The brief's sentence is its prefix.
- **When serials are added.** Only when the Stock Settings switch is on (read uncached) and every listing has an effective basis of Carton:
  - the station's default item, with its overrides;
  - every row, enabled or disabled;
  - the site default when no station lists the item.
- **Idempotent.** It does not save when nothing changes.

Demo items, read-only check:
- All three: not templates, have an HSN code, no batch tracking, stock UOM Box.
- Only draft Sales Orders exist (SAL-ORD-2026-00002, docstatus 0), so ERPNext will accept the conversion.

### (2) `activate_serial_batch_setting`

These all hold:
- POST-only (`methods=["POST"]`, tested). Frappe's handler enforces it before the function runs, so a GET cannot get past the role check.
- `only_for` runs before anything else.
- `confirm` is checked with `cint`, so None, 0 and "0" are all refused.
- It reads `Stock Settings` with `for_update`, then `save()`, so ERPNext's own validation runs.
- It adds an Info Comment on Pack Station Settings naming the user and the time.
- A second call is a no-op and adds no comment.

On the role, see **I3**.

### (3) Form buttons

- All three buttons use `frappe.confirm`.
- Success replies show the server's message: escaped in the msgprint, and as an alert for the switch.
- Refusals arrive as server `frappe.throw` messages, which Frappe shows by default.
- The row button refuses on a dirty form.
- See M3 for gaps.

### (4) `lock_carton` / `StaleCarton`

**The logic is sufficient:**
- `CARTON_STATE` holds `modified` plus `stock_status`. The latter is needed because `enqueue_posting` writes it with `update_modified=False`.
- It compares with `cstr`, so None and "" are equal.
- `StaleCarton` is a `RetryBackgroundJobError` with args[0] 1020, so the job runner retries it in a fresh transaction.
- In a retried job, `get_settings` usually hits the cache, so the snapshot is taken after the lock and the comparison passes.

**All three entry points use it:**

| Entry point | What happens |
|---|---|
| `post_carton` | Locks the carton before any write. |
| `repost` | Locks the carton, then `record`, then `post_carton`. The second lock re-reads the transaction's own writes, so there is no false positive. |
| `pin` | Saves the very document it compared, so `check_if_latest` holds. The comment now shows the status before the pin. |

**Lock order: no deadlock found.**
- Every app path takes Carton then Work Order: the job, Repost and Mode A's `lock_work_order`. Pin never locks the Work Order (`work_order_problem` is a plain read).
- The only reverse order is a desk Stock Entry submit or cancel: ERPNext locks the Work Order, then our hook `record()`s the *linked* carton.
  - A posting path that locks that same carton returns early because `stock_entry` is set, or throws on Repost, without asking for the Work Order. So no cycle forms.
  - Cartons with different rows cannot cycle either.
- M2 from Task 3 (Production Plan before Work Order) is unchanged, as ruled.

**Retries:**
- Jobs: up to 5 retries in `execute_job`. After that the carton is Pending or Failed exactly as before, and the sweeper picks it up.
- Web: `explain_retry` turns the error into a readable `frappe.throw`, and the whole request rolls back.

### (5) `record()` wrapping and readable messages

- **`record()`.** It now raises `retry_error(error) from error`, so a deadlock or timeout while recording reaches the job runner as `RetryBackgroundJobError` and is retried. This is tested for both error kinds.
- **`explain_retry`.** It inspects both the error and `__cause__`, so it catches a wrapped `StaleWorkOrder` / `StaleCarton` and a plain deadlock.
- **`StaleWorkOrder.__str__`** is now a sentence, and `is_deadlocked` still recognises it (tested).
- **Translation.** See M2 for the `_(variable)` problem.

### (6) Migration safety, and dev-site changes

**The `Button` field is migration-safe.** A Button has no DB column; `SHOW COLUMNS ... LIKE 'enable%'` on `tabPack Station Item` shows only `enabled`. It is not in the list view, and there is no data impact.

**Dev-site changes match the report.** Read from `tabVersion` and Singles:

| Version time | What changed |
|---|---|
| 22:43:16 | S01 `allow_zero_valuation_rate` 0→1 |
| 22:43:21 | S01 row `jtb2ierep6` (Rect 750ML W/T) 0→1 |
| 22:43:22 | S01 row `jtbq4ildrc` (Aluminium 750ML) 0→1 |
| 22:43:23 | Pack Station Settings `default_target_warehouse` "" → Finished Goods - SPPI |

- `Finished Goods - SPPI` exists, belongs to company SPPI, is not a group and is not disabled.
- Pack Station Settings now stores its defaults: posting 0, Receive, Carton, auto_submit 1, Hold for review, Administrator, max_attempts 5.

**Nothing else changed:**
- No Item has been modified today. The three demo items are still at 0/0 with `modified` 2026-12-08 20:40:46.
- Stock Settings `modified` is still 2026-12-02 and the switch is 0.
- No Comments or Error Logs.
- DocType `Pack Station Item` modified is 2026-12-09 23:00 (the migrate).

**One trivial discrepancy:** the report gives S01's `modified` as 22:43:15. The real value is 22:43:22.388977, because three saves were made (M4).

### (7) The "Fill defaults" helper (Task 1 ruling (d))

**Not needed now.**
- Mode A uses the Work Order's own warehouse.
- In Mode B a missing warehouse fails the carton with a clear message: "No target warehouse: set one on Pack Station {0} or in Pack Station Settings" (stock_posting.py:745). Posting is off by default, so a manager sets the field once at setup.

**Recommendation:** drop the helper from ruling (d), and document "set Default Target Warehouse before enabling posting" in the README (Task 8). Optionally, have the settings validator refuse `enable_stock_posting = 1` while Mode B has no warehouse at all (see M7).

## Findings

### Important

**I1. The suite is red on the dev site: a test asserts live site state.**
- `test_settings_is_a_single_with_safe_defaults` reads `get_settings()` and asserts the *stored* site values:
  - `default_target_warehouse` empty;
  - and also `enable_stock_posting == 0`, `default_mode`, and so on.
- The Task 4 dev-site step saved the warehouse, so the test now fails. It will fail again for `enable_stock_posting` as soon as posting is turned on for the Mode B demo, which the brief plans.
- **Fix:** assert the doctype defaults instead of the site's values, for example `meta.get_field(f).default`, or `frappe.new_doc("Pack Station Settings")` values. Alternatively, reset the Singles inside the test, which the test transaction rolls back.
- Then re-run the suite on the dev site as it is now.

**I2. `enable_stock_tracking` lets a Pack Station Manager convert *any* Item on the site, bypassing Item write permission.**
- It saves with `ignore_permissions`, which is deliberate and tested ("manager without Item write succeeds").
- But it accepts any item code. An item on no station follows the site default, which the test `test_an_item_on_no_station_follows_the_site_default_basis` asserts.
- Spec section 5 scopes the action to "a button on Pack Station Item", that is, items the pack station packs.
- The history check limits the damage to items with no submitted history. Still, the action is a permission escalation beyond the app's scope: it makes items stock and serialised, which is irreversible in practice once stock posts.
- **Fix:**
  - refuse an item that is not the default item or a row of at least one Pack Station, with a message like "Item X is not packed on any Pack Station";
  - or, when it is not, require `frappe.has_permission("Item", "write", item)`;
  - and update that test.

**I3. Role for `activate_serial_batch_setting`: recommend System Manager / Stock Manager rather than Pack Station Manager.**
- The brief and the plan say Pack Station Manager; spec decision A says "an explicit manager action". So this is a **ruling for the controller or user**, not a deviation.
- Judgement: the switch is site-wide and affects every company and every item form. It cannot be undone once any Serial and Batch Bundle is submitted or any item has serials (stock_settings.py:145-165).
  - In ERPNext only **Stock Manager** has write on Stock Settings, and System Manager has it implicitly.
  - Pack Station Manager is otherwise scoped to app doctypes.
  - Letting it change core stock configuration with `ignore_permissions` widens its reach in the same way as I2.
- `Stock Settings.save()` also re-runs `set_default` for 8 keys and Item naming property setters. These are harmless, but core-settings side effects all the same.
- **Recommendation:** `frappe.only_for(("System Manager", "Stock Manager"))`, keep `confirm=1` and the comment, and show the Settings button only to those roles.
  - The "Enable stock tracking" item button can stay Pack Station Manager, once I2's scoping is in place.
  - The demo conversion is unaffected: it runs as Administrator.

### Minor

**M1. `item_history` silently drops ERPNext's check if the private method disappears.**
- `getattr(doc, "_get_linked_submitted_documents", None)` falls back to the SLE check only.
- `doc.save()` still enforces `cant_change`, so this never allows wrongly. But an ERPNext rename would quietly replace our message with ERPNext's generic one.
- Prefer a direct call, so an upgrade fails loudly in tests, or add a test that asserts the method exists.

**M2. Translation.**
- `RETRY_MESSAGES` holds plain strings that are translated at runtime with `_(messages[kind])`. Frappe's extractor never sees them.
- Use `frappe._lt("...")` (lazy, importable from `frappe`) in the dict and `frappe.throw(str(msg))`, or wrap each literal in `_()` at the call site.
- Also, `_(" with serial numbers")` is a sentence fragment with a leading space. Use two full sentences instead.

**M3. Button gaps.**
- (a) Both custom buttons show for every user who can open the form. Gate them with `frappe.user.has_role(...)`, matching the server roles, and I3's if adopted.
- (b) The station-level "Enable stock tracking" button for the default item does not check `frm.is_dirty()`, unlike the row button. The station-level `stock_basis` override decides serials.
- (c) "Activate serial numbers" shows even when the switch is already on. The server just answers "already on". Optionally hide it, or say so in the label.

**M4. Report accuracy.**
- S01 `modified` is 22:43:22.388977 (three saves), not 22:43:15.
- The "254 OK" no longer holds on the current dev site (I1).

**M5. A test side effect is possible outside the transaction.**
- `test_the_stock_settings_switch_is_turned_on_once_and_recorded` runs a real `Stock Settings.save()`. Its `validate` calls `frappe.db.set_default` (clearing the defaults cache) and `set_by_naming_series` (property setters plus clear_cache).
- The DB writes roll back. But a defaults read later in the same transaction could re-cache the value 1 in Redis after rollback.
- Not observed: Redis is near empty now, and the Stock Settings switch reads from Singles. A cheap guard is `frappe.defaults.clear_cache("__default")` in a cleanup.

**M6. Wording.**
- "has submitted Product Bundle history": Product Bundle is not submittable.
- Optionally drop "submitted" for that doctype, or say "linked".

**M7. Optional: the Fill defaults replacement (see 7).**
- When `enable_stock_posting` is turned on, Settings validation could warn (not refuse) if Mode B has no default warehouse and some enabled station has none.

**M8. The serial rule follows ERPNext's per-field report (report concern 2).**
- An existing stock item with submitted Sales Orders but no stock transactions may still get serials. ERPNext allows this, and it is harmless (Sales Orders carry no serials).
- This matches the brief's "whenever ERPNext reports". Decision A's wording, "sales or stock history", could be read more strictly.
- **Ruling: accept.** No SPPI item is affected, because all are non-stock, and the `is_stock_item` change then brings in the full SO/PO/MR/WO/BOM/Product Bundle list.

## Not findings (confirmed fine)

- **Carry-in M1:** covered for job, Repost and pin, with a real second-connection test (`TestCartonSnapshot`). The leftover row heals itself, as in Task 3.
- **Carry-in M3:** `record()` wraps retryable errors. In a desk Stock Entry hook, the user sees the wrapped message, which includes the original text. Acceptable.
- **Carry-in M4:** readable Repost and pin messages, all tested.
- **The pin comment** reports the status before the pin.
- **Not converting the demo items without the switch** was correct, and so was not working around the permission denial.
