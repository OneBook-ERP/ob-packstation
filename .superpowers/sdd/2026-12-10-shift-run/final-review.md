# Final whole-branch review: Shift Run and Material Balance (55fad53..2b87497)

Reviewer: final code reviewer (read-only). Scope: the whole branch, with Tasks 4 and 5 (never reviewed) and the Task 2 fix round (never re-reviewed) read in full.

## Verdict: SHIP AFTER FIXES

The close engine is careful and its money/stock paths hold up (details under "Checked and fine"). One Critical finding blocks shipping: the known mode-resolution bug. Because every Pack Station Item row defaults to "Use Site Default", a Shift Close station posts every listed item one carton at a time. There are also three Important findings: one config-time gap, one gap in the docs, and one test that depends on site data. Each has a small fix.

Tests run by the reviewer:
- `test_shift_run`: 41 tests, **1 FAILED** on waorder.localhost (`test_a_station_without_a_line_is_accepted_and_held`, see I-3).
- Full suite, run once: 533 tests, **2 failures**. Both are tests that depend on site data (I-3).

---

## Critical

### C-1. A Shift Close station's listed items (and unlisted items) fall back to the site mode; their cartons are posted one by one, outside the run
`ob_packstation/stock_posting.py:796-810` (`station_row`) and `:27-33` (`effective_mode`). Callers: `shift_run.py:400` (`receive_into_run`), `:431` (`release_shift_held_cartons`), `:500-501` (`station_shift_hint`), `stock_posting.py:401` (`make_entry`), `:56-67` (`validate_station_items`), `:1388` (`posting_summary`), and `pack_station_item.py:12`.

**Resolution order today.** The default item uses the station's own fields (`default_item_row`), then the site default. A listed item uses its Pack Station Item row, then the site default: the station's Production Mode is skipped. An item the station does not list (`api.receive_carton` accepts any existing Item) gets `None`, so the site default. The station field's description (`pack_station.json`, "For the default item; listed items have their own") and README:54 describe this order. So the station field never meant "the whole station". Shift Close, however, is a line-level concept: the spec (design section "A carton arrives from a station in Shift Close mode") and the README ("For stations whose posting mode is Shift Close") both treat it as station-wide.

**Failure scenario (reproduced on the dev site in Task 6).**
1. The site default is Receive Finished Goods and station S01 is set to Shift Close.
2. The Rect row keeps its default "Use Site Default".
3. Rect cartons are marked Pending and queued for `post_carton`.

With a worker running, each one becomes a Material Receipt of finished goods with no foil consumed. The run's output is understated and its scrap/ratio overstated, and nothing warns anyone. The dev site escaped only because no worker was running.

The tests miss this because `test_shift_close` and `test_shift_run` set the site default to Shift Close (`test_shift_close.py:38`, `test_shift_run.py:29`). The one "station overrides site" test (`test_shift_run.py:99-100`) uses only the header item.

**Minimal fix.** Inherit Shift Close from the station for a row left on "Use Site Default" and for an unlisted item. The inheritance applies only when the station itself is Shift Close, so Mode A/B resolution is unchanged on every existing site: a station whose mode is Receive or Complete Work Order resolves exactly as before. Put it in `station_row`, the one place every runtime caller goes through:

```python
def station_row(carton, station):
    if not station:
        return None
    if carton.item == station.item:
        return default_item_row(station)
    rows = frappe.get_all(...)            # unchanged
    row = rows[0] if rows else None
    return inherit_shift_close(station, row, carton.item)

def inherit_shift_close(station, row, item):
    """Shift Close is the station's (its line's) mode: a listed item left on Use Site Default, or
    an item the station does not list, follows it. Other station modes stay default-item only."""
    if station.get("production_mode") != SHIFT_CLOSE:
        return row
    if row and row.get("production_mode") not in (None, "", SITE_DEFAULT):
        return row                        # an explicit row mode still wins
    return frappe._dict({**(row or {"item": item}), "production_mode": SHIFT_CLOSE})
```

Apply the same helper in three more places:
- `validate_station_items`, for the rows it builds itself (`stock_posting.py:56-63`).
- `station_shift_hint` (`shift_run.py:500`).
- `PackStation.validate_stock_posting`, to re-validate rows when the station's mode changes. `PackStationItem.validate` alone does not know its parent.

Also:
- Change the station field description to "For the default item; listed items have their own (Shift Close applies to listed items left on Use Site Default)". Update README:54 the same way.
- Optionally have the Pack Station form hint name any enabled row whose explicit mode is not Shift Close on a Shift Close station.

Tests to add:
- (a) Site Receive, station Shift Close, listed row on Use Site Default: the carton is Awaiting in the run, nothing is queued, and `post_carton` does not post it.
- (b) The same with an item the station does not list.
- (c) Site Receive, station Complete Work Order, row on Use Site Default: still Receive (regression guard for Mode A/B).
- (d) A row explicitly set to Receive on a Shift Close station is still posted per carton.

Data repair: the dev site's 6 cartons were already fixed by hand. Production sites have no such cartons yet.

**Same inheritance gap elsewhere.** `effective_basis` has the same "station field = default item only" rule. That is intended and long-standing, and it must not change: changing it would alter Mode A/B quantities on existing sites. The shift close reads the basis through `station_row` (`shift_close.py:547`), which keeps the per-carton semantics. No other mode lookup bypasses `station_row`/`effective_mode`.

---

## Important

### I-1. Shift Close with the Carton basis and a non-serial item passes every config check and is refused only when the shift closes
- **Where.** `stock_posting.py:82-107` (`item_posting_problem` has no Shift Close rule) and `shift_close.py:487-493` (the close's check).
- **Scenario.**
  1. A site moves a Mode B station that posts a non-serial item by Carton to Shift Close.
  2. The station and settings saves pass.
  3. A whole shift of cartons collects in the run.
  4. The close is refused with "enable stock tracking with serial numbers".
  5. ERPNext will not turn on Has Serial No for an item that already has stock ledger entries, which this item has from Mode B. The run cannot close: its cartons cannot be voided once closed, and while Open the only way out is to void them or change the station's basis to Pack/Piece, which changes the run's quantities retroactively.
- **Fix.** In `item_posting_problem`, when `mode == SHIFT_CLOSE and basis == CARTON` and the item has no serial numbers, return the close's message. Station, row and settings saves then refuse it up front. Also list the serial requirement in the README setup paragraph. Add a test.

### I-2. The docs omit three of the four operating facts the supervisor needs
README "Shift close" section (README.md:140-156):
- **Item rows on a Shift Close station.** Nothing says that a listed item must also be Shift Close, or inherits it once C-1 is fixed. README:54 says "Use Site Default follows Pack Station Settings", which on a site with a Receive default sends those items to per-carton posting. After C-1, state the rule in one sentence.
- **Background workers.**
  - The shift close is a background job on the `long` queue. With no worker (`bench worker`, or `pilot start` for the bench), the run stays Closed and the form says "updates itself", then stops polling after 5 minutes with no error.
  - The only worker mention is README:116 and the per-carton troubleshooting row "Carton stays Pending".
  - Add a sentence to Setup, plus a troubleshooting row: "Shift Run stays Closed: no worker on the long queue; start one, then press Repost". Repost re-queues a Closed run.
- **Posting date.**
  - README:184 covers per-carton entries only. For shift close, the Work Order, transfer and Manufacture entry are dated the day the job runs. A Night run closed after midnight, or a Repost days later, posts on that day, while the Job Card logs keep the shift times. This is the Task 3 ruling and must be written down.
  - The Workstation capacity rule is documented correctly (README:144).

### I-3. A test fails on a site that has shift data; the "533 tests pass" claim does not hold on waorder.localhost
- **Where.** `tests/test_shift_run.py:307` asserts `frappe.get_all("Shift Run") == []`.
- **What happens.** The Task 6 demo run SR-2026-00001 now exists on the dev site, so `test_a_station_without_a_line_is_accepted_and_held` fails. Reviewer run: 41 tests, 1 failure.
- **Why it matters.** Any site with a real run fails it. That includes a customer site if tests are ever run there, and it is the same site the ledger reports as green.
- **Second failure.** The full suite has a second failure caused by site data: a `test_shift_desk` settings-hint test expects `settings_shift_hint` to be None. The dev station S01 is enabled in Shift Close mode, so `frappe.db.exists("Pack Station", {"enabled": 1, "production_mode": "Shift Close"})` (`shift_run.py:513`) is true and the hint appears.
- **Fix.**
  - Scope the Shift Run assertion to the test's line, `frappe.get_all("Shift Run", filters={"line": self.line})`, or compare counts before and after.
  - In the hint test, disable or reset other Shift Close stations inside the test transaction, or patch the station lookup.

**Test run (full suite, once):** 533 tests, **FAILED (failures=2)**, 350 s. Both failures come from the Task 6 demo data on waorder.localhost, not from wrong code.

---

## Minor

- **M-1 Multi-item numbers on the cards and chart (Task 4 "known limitation").**
  - The ledger's limitation is overstated. Scrap Percent Today is Σscrap_kg / Σinput_kg over runs. A run's scrap_kg is input − output, and the item allocations add up to the input exactly, so that sum equals the per-item total. The card is exact for multi-item runs; no fix is needed.
  - The chart averages run-level (blended) io_ratio per shift name, unweighted by kg. That is not wrong, just a plain average: one tiny run counts as much as a full shift. Cheap fix if wanted: rename it "Average input to output ratio by shift (per run)". A weighted ratio needs a custom source; not worth it now.
  - The report's per-item ratio equals the run ratio unless the supervisor overrides the split, which is consistent.
  - The report's standard column uses today's standard (`get_io_ratio` at report time), not the one stored at close. Changing an item standard later re-flags history (`material_balance.py:101`). Either document it or store the standard on the item row at close.
- **M-2** `shift_close.py:162-168`: `close()` reads the settings (a consistent read that starts the snapshot) before `lock_run`. A carton receipt committing on the same run in between makes the close raise StaleShiftRun ("busy, try again"). This is rare after the shift and harmless: the user presses again.
- **M-3** `shift_close.py:915-925`: if the "Weigh and Pack" Operation has "Create Job Card based on Batch Size" with a batch size below the WO qty, ERPNext makes several Job Cards. The run then fails at the Job Card step with "has N Job Cards" after the Work Order exists, and the Work Order cannot be cancelled (`refuse_cancel`). Refuse it up front in `bom_problems`.
- **M-4** `stock_posting.py:1282` (Post existing cartons) and the sweeper: an old Not Applicable, Pending or Failed carton of a station that has since switched to Shift Close is assigned by its old closed_at. That creates Open runs for past shifts, which need closing with an input nobody measured. Document it, or skip cartons closed before the station's switch.
- **M-5** Lock order: Carton void locks carton → run (`carton.py` `validate_shift_run_open`, `for_update`), while receipts lock run → cartons (`refresh_totals`). A void during a receipt can deadlock; the loser retries. This is the known Task 2 minor; now that receipts are the hot path it is worth a note in the README limitations.
- **M-6** `shift_close.py:177`: `close()` throws the joined problems through msgprint as HTML. They hold item codes, names and the allocation keys the caller sent. Frappe names cannot contain `<>`, so the only attacker is the caller attacking themselves. The preview path escapes them (`shift_run.js:169`).
- **M-7** `shift_run.js:227`: the allocation field's `label: item.item` is rendered with innerHTML by Frappe controls. It is safe because item names cannot contain `<>`. Escape it anyway for consistency.
- **M-8** `refresh_totals` costs O(cartons in the run) per receipt: two indexed aggregates with FOR UPDATE, the operator rows deleted and re-inserted, and one Pack Operator lookup per operator.
  - At a few thousand cartons per shift that is a few ms per receipt, serialised per line on the run row: acceptable.
  - The FOR UPDATE takes row locks on every carton of the run until the receipt commits. That briefly blocks label updates and voids on those cartons.
  - A late carton waits on the posting run's lock during a long Manufacture step (many serials), may hit the lock wait timeout and gets a 5xx. The station retries, and the carton is inserted again whole.

## Answers to the review questions

1. **Mode resolution.** For the station's default item: station field, then site. For a listed item: row, then site; the station's mode is skipped. For an unlisted item: site. That is the bug, C-1. The fix is inheritance in `station_row` that triggers only when the station is Shift Close, so Mode A/B are unchanged.
2. **Close engine idempotency and cancel (after the fix round).** Sound.
   - Each step creates its document and records it on the row in one transaction, then commits; a retryable error rolls back the whole step. `lock_run`'s snapshot comparison catches a document another job recorded.
   - Desk saves of non-Open runs are refused. The key fields are fixed. A void is refused under a lock. A per-item allocation below output is refused. `fail()` only fails Closed/Posting runs.
   - Cancel handling:
     - Cancelling the Manufacture entry puts exactly that entry's cartons back to Awaiting, clears the row and fails the run; Repost rebuilds it.
     - The transfer cannot be cancelled while its Manufacture entry exists.
     - The Work Order and Job Card cannot be cancelled.
     - Amending a run's cancelled entry is refused.
   - The per-carton cancel hook is bypassed for run entries. No double-post path found.
3. **Tasks 4 and 5.**
   - Report, cards and chart: see M-1 and the role gating below.
   - Every cell and desk string is escaped: report cells via `escape_text`; in `shift_run.js`, totals, links, error banner, problems, alerts and confirm; `carton.js` banners; the station and settings hints.
   - Every whitelisted mutation is POST-only with `only_for(MANAGER_ROLES)`: close, repost, preview, release. The report's helpers are GET and read-only with `only_for(REPORT_ROLES)`.
   - `get_close_preview` writes nothing: `close_plan(lock=False)`, no queue (tested).
   - The Open-run edit guard allows only `input_kg` and `input_kg_allocated`, compares under the run lock, and works with Frappe's modified check.
   - `release_shift_held_cartons` re-locks each carton, re-checks its state and mode, and keeps refusals Held with the reason.
4. **Migration.**
   - The new fields are nullable, or have defaults that `apply_defaults` covers for old Singles.
   - The Select options are appended, so existing values stay valid.
   - Existing cartons have no `shift_run`, and the new `on_update` / `validate_shift_run_open` paths only act when one is set.
   - Existing station modes are untouched; the C-1 fix keeps that.
   - No patch is needed. See M-4 for "Post existing" after a switch.
5. **Performance.** Acceptable for the stated volumes (M-8).
6. **Pi station API.** The contract is unchanged:
   - `receive_carton` returns the same keys (`carton_code`, `created`, `label_status`).
   - A re-sent code is idempotent: no second assignment (tested).
   - The station config payload carries no mode.
   - The only behavioural difference is that a deadlock or lock timeout in assignment now returns a 5xx (the whole receipt is rolled back), which the station already retries.
7. **Tests.** They are strong on the engine: crash points, stale snapshots, commit order, cancel paths, capacity, allocations. But all Shift Close fixtures use a Shift Close site default, which is why C-1 got through. I-3 is environment-dependent.
8. **Docs.** Capacity: yes. Item rows, workers, posting date: no (I-2).

## Checked and fine

- `get_or_create_run`: a plain lookup and then a lock by name, or an insert with a savepoint and a locking re-read on a duplicate. Two first cartons serialise on the naming series and the unique key, with no gap-lock deadlock.
- The late fallback re-reads candidates with locking reads filtered on Open.
- `receive_into_run` keeps the carton (Held) on any non-retryable error.
- `make_entry` intercepts Shift Close before basis validation, so no per-carton entry is ever made for a resolved Shift Close carton.
- `make_manufacture` marks exactly the locked Awaiting cartons Posted, in the same transaction as the submit.
- The work order quantity equals the sum of the Job Card logs.
- The `capacity_problems` and `operator_logs` stretches do not overlap per employee.
- Hooks: the before_cancel hooks on Stock Entry, Work Order and Job Card only act on documents named on a Shift Run Item row.
