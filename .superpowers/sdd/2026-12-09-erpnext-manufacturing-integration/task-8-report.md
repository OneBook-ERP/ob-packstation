# Task 8 report: end-to-end scenarios and the stock posting guide

Status: DONE_WITH_CONCERNS (minor; listed below). Nothing pushed. The dev site was used only for rolled-back test runs; the 8102 server was not restarted.

## Commits

- App `a05821f` test: end-to-end stock posting scenarios and guide (parent dbe6ff3): `README.md`, `ob_packstation/tests/test_e2e_posting.py` (new), `ob_packstation/tests/test_stock_posting_wo.py` (fixture refactor only).
- Station `cf396f7` docs: stock posting guide (parent b2939ea): `docs/demo-runbook.md`.

## Checks

| Check | Result |
|---|---|
| App `run-tests --app ob_packstation` | 345 OK (was 340; +5) |
| `uvx ruff check .` | clean; `ruff format` run only on the 2 touched test files |
| Station `.venv/bin/pytest -q` | 1228 passed (unchanged) |
| Dev site after the run | 17 cartons, 0 PSP% items, 0 Stock Entries, 0 Serial Nos, posting still off |

## Test (`tests/test_e2e_posting.py`, 5 tests)

Refactor: the Mode A fixtures (setUp, warehouses, raw material in stock, BOM, Work Order, pack-item helpers) moved from `TestWorkOrderPosting` into a `WorkOrderFixtures(PostingFixtures)` mixin in `test_stock_posting_wo.py`, so the e2e file reuses them without re-running that class's tests. No behaviour change; all its tests still pass.

Cartons go in through `receive_carton` as the station user; the after-commit callback runs and the patched `frappe.enqueue` runs `post_carton` inline (the existing `PostingFixtures.receive`). Payloads use `closed_at = now` so the "today" cards count them. Number cards are evaluated as Frappe does: `frappe.desk.doctype.number_card.number_card.get_result(card.as_dict(), card.filters_json)` on the shipped card records, as a Pack Station User, compared before/after (the dev site has real cartons).

1. `test_ten_cartons_make_ten_receipts_and_ten_serials_and_a_resend_makes_nothing` (Mode B): 10 cartons -> 10 submitted Material Receipts, 10 Posted cartons, 10 Serial Nos named by the carton codes in the station warehouse; resending all 10 gives `created: false`, queues nothing, and the counts stay 10.
2. `test_cartons_complete_a_work_order_with_their_serials_and_stop_at_its_quantity` (Mode A): Work Order qty 3 (skip transfer, BOM backflush, 3 raw per FG). 3 cartons -> 3 Manufacture entries, serial = carton code in the FG warehouse, produced 3, status Completed, FG stock 3, raw 100 -> 91. The 4th carton is **Held** ("No Work Order"), no entry, no serial, produced stays 3, listed in Posting Exceptions; cards: Cartons Today +4, Held +1.
3. `test_an_open_work_order_without_room_for_the_next_carton_fails_it` (Mode A, Pack basis 48 Nos per carton): Work Order 120 -> two cartons Posted (96), the third **Failed** with the exact no-room message ("... has room for 48 (oldest W has 24 left) ..."), no entry, in Posting Exceptions.
4. `test_a_failing_carton_is_listed_in_posting_exceptions_and_leaves_it_once_reposted`: zero-rate item, no flag -> Failed "Item has no valuation rate: PSP-ZERO", attempts 1, listed in Posting Exceptions (run through `frappe.desk.query_report.run`); flag ticked on the station row; Repost as a Pack Station Manager -> Posted, one submitted entry, gone from the report; a second Repost is refused and creates nothing.
5. `test_the_number_cards_follow_each_state`: Pending / Posted / Failed / Held cartons -> Cartons Today +4, Pieces Today +192, Waiting +1, Failed +1, Held +1; a Draft (auto_submit off) -> Waiting +2; then draft submitted, pending posted, failed fixed and reposted, held cancelled (`cancel_posting`) -> only Today +5 and Pieces +240 remain.

### Deviation from the dispatch (scenario 2)
The dispatch said the carton after the Work Order's quantity "Fails with the over-production/no-room message". With the Carton basis that is not what the code does, and correctly so: once produced = qty, ERPNext marks the Work Order Completed, it is no longer open, and the next carton is **Held** (No Work Order), or received if "Receive as finished goods". The Failed/no-room path happens only while the Work Order is still open but has less room than the carton (Pack/Piece basis). So test 2 asserts Held, and test 3 covers the Failed/no-room case. The README states both.

### Test-first
These tests exercise code that already exists, so **none started red**: all 5 passed on their first run. To show they can fail, I ran a mutation check (then restored `stock_posting.py` byte for byte from a copy): disabling the zero-rate refusal turned tests 4 and 5 red; making the picker ignore room turned test 3 red (ERPNext's own over-production message instead of ours). Tests 1 and 2 were not hit by these two mutations.

### Two-worker race (item 5): not done
A real race needs two workers posting committed cartons with posting **on** in committed settings, plus committed Items, BOM, Work Order and raw stock. A second worker (another connection or thread) reads only committed data, so the settings would have to be committed as posting-on on the shared dev site, where the live 8102 server's scheduler (sweeper every 5 min) could act on them, and the cleanup would have to remove Stock Entries, Stock Ledger and GL entries, Bins, Serial Nos and bundles. I judged that unsafe and did not add it. Existing second-connection coverage stays: `TestCartonSnapshot` and `TestWorkOrderSnapshot` (stale snapshot guards on throwaway raw rows) and `test_post_carton_holds_a_row_lock_that_blocks_a_second_connection`. A real race belongs on a throwaway site.

## Docs

### App README: new "Stock posting" section
Checked against the code (stock_posting.py, api.py, doctype JSON/JS, reports, dock/desktop icon files) and the Task 1-7 reports. It covers:
- the two modes and when to use each, with the Work Order picking and room rules;
- the settings table (labels and defaults from the JSON) and the per-item and per-station overrides;
- the stock basis and the UOMs `Pack` and `Piece`;
- one Serial No per carton, which needs the Carton basis;
- valuation and the zero-rate flag;
- the roles table (credentials stay System Manager; the serial switch is System Manager or Stock Manager);
- enabling tracking: the irreversible Stock Settings switch, who may flip it, items with history refused, and the fix (a new item code);
- Job Card Work Orders failing until phase 2;
- the stock status table, with Held never swept, the sweeper and backoff, one entry per carton, and corrections by cancel or delete;
- the Packing workspace, the "Pack Station" rail entry on Apps-mode sites, and the desktop icon on icon-grid sites only;
- the cards, charts and reports, with Repost and Cancel posting;
- Post existing cartons (Not Applicable only, 500 per run);
- the upgrade order and the 417 note;
- telemetry;
- the known limitations (double-cancel residual, amendments, draft over-room, Production Plan lock order, posting date = day the job runs, pin is API-only);
- a troubleshooting table that uses the real messages.

Corrections I made while checking:
- Settings save validates stations only when posting is turned on or the default mode or basis changes, not on every save.
- The 417 behaviour is documented for `update_label` only.
- Serial protection in the double-cancel case is "should, not tested".

### Station runbook: new "ERPNext posting" section
It says the station does the same as before and posts no stock, that nothing changes on the Pi (telemetry rides the existing config pull from b2939ea on), the upgrade order, where to look in ERPNext, and that posting is off until enabled.

## Concerns
1. Scenario 2 deviation above. The brief's expectation does not hold for the Carton basis; the behaviour is per the design.
2. No real two-worker race test (above).
3. `pin_work_order` has no desk button. The Carton `work_order` field description says "pin a Work Order here before posting", but Managers have no Carton write, so they can only pin through the API. The README says it is API-only. A small UI button would close this.
4. The README says ERPNext refuses to switch the Stock Settings serial setting off once items have serials. That is taken from the Task 4 docstring and report; I did not re-verify it in ERPNext's source.
5. The commit trailer says Claude Sonnet 5.5 as instructed; the work was done by Opus 5.5.

## Final fix wave

Status: DONE_WITH_CONCERNS (minor). Commits, new and not amended, not pushed:
- App `7ab5de9` fix: manager roles for pin and tracking, repost all, review docs (parent a05821f).
- Station `328ad42` docs: head width blocker and GAP change before a Pi upgrade (parent cf396f7).

Checks:
- App suite: 355 OK (was 345; +10 tests).
- `uvx ruff check .` is clean; `ruff format` was run on the touched .py files only.
- Station: 1228 passed, unchanged.
- `node --check` passes on both JS files.
- Dev site: only rolled-back test runs. The 8102 server was not restarted.

### I1: roles for pin and Enable stock tracking
- `pin_work_order` and `enable_stock_tracking` now use `frappe.only_for(MANAGER_ROLES)` (Pack Station Manager, System Manager), the same as repost and cancel. No `only_for("Pack Station Manager")` is left.
- New tests:
  - `test_a_system_manager_without_the_pack_station_role_can_pin` (test_stock_posting_wo).
  - `test_a_system_manager_without_the_pack_station_role_enables_tracking` (test_enable_tracking).
  - Both use a non-Administrator user who has System Manager and not Pack Station Manager. **Both started red** (PermissionError).
  - The existing Pack Station User refusals for both actions still pass.
- `pack_station.js` shows the form button "Stock > Enable stock tracking" only to those two roles. For other users it hides the row button field through `grid.update_docfield_property(..., "hidden")`. This is not exercised in a browser.

### I2: Repost all
- `stock_posting.repost_all(stock_status, station=None, item=None, from_date=None, to_date=None)`:
  - It is whitelisted POST, and limited to `MANAGER_ROLES`. It is refused while posting is off.
  - `stock_status` must be Held or Failed. Any other value is refused, with the value escaped. An unknown station is refused, with its name escaped.
  - It selects cartons with that status and no `stock_entry`, under the filters, oldest first, at most `REPOST_ALL_LIMIT` = 200. It returns `{count, more}`.
- Each carton goes through `requeue(code)`:
  - It takes `lock_carton`, the same lock and stale guard as Repost, and re-checks that the carton is still Held or Failed with no entry.
  - It writes Pending with 0 attempts through `record()`, adds the comment "Reposted with Repost all by <user> (was <status>)", and queues `start_job` after commit (job_id dedupe, as for a new carton).
  - It does not post synchronously, so one click stays fast.
  - The whole call runs under `explain_retry`.
- Date filters are an addition to the ruled signature. They let the button respect every Posting Exceptions filter.
- Posting Exceptions has a "Repost all" inner button for Manager and System Manager.
  - It needs Stock Status Held or Failed; otherwise it shows a message.
  - The confirm dialog names the status, the number of matching rows shown, the station, item and date scope (all escaped), and the cap of 200.
  - It reports the count and the "run again" hint.
  - The report clears its toolbar before each `onload`, so the button is added once per load.
- No Work Order hook was added. Held is still never swept. The README calls Repost all the overnight-recovery action.
- Tests: new `tests/test_repost_all.py`, 8 tests. **All 8 started red** (import error, then NotImplementedError against a stub). They cover:
  - POST-only through `frappe.handler.is_valid_http_method`, with a GET request refused;
  - a Pack Station User refused;
  - the Held cartons requeued, commented and queued once each, and then posting against a new Work Order;
  - a second run queues nothing;
  - the batch bounded (the limit patched to 2: 2 + more, then 1);
  - status, item and station scoping;
  - a carton with a Stock Entry skipped;
  - other statuses and markup refused with escaped text;
  - posting off refused.
- One test of mine was wrong on its first green run: it expected a second zero-rate carton to stay out of scope. It was fixed by removing that carton, not by changing the code.

### I3: station head width (no code change)
- The runbook's "Install or upgrade" section now opens with a plain warning before any Helett Pi upgrade past 2e8be9e:
  - the documented 3-across row is 111 mm, and `label_head_width_mm` defaults to 104 mm;
  - so the station refuses to start ("Invalid configuration") until the printer's real printable width is confirmed and the setting is adjusted, or the row moves to 2 columns.
- The printer section's conflict note now begins "with this config as written the station will not start".
- **The user must supply the H30C Pro's real printable width before any Pi upgrade.**

### Docs (README)
- **Serial switch:** switching it on alone can be undone. It becomes irreversible once Enable stock tracking gives the first item serial numbers: ERPNext refuses to switch it off while any item has serial or batch tracking, or any submitted Serial and Batch Bundle exists. This was checked by the final review in ERPNext's source.
- **Valuation fallback (M2):** ERPNext may use the item's Valuation Rate, Standard Rate or a buying Item Price. The zero-cost refusal applies only when the resolved rate is 0.
- **Roles:**
  - The Pack Station Manager and System Manager rows list Repost all, pin and Enable stock tracking.
  - The pin paragraph names both roles.
  - Enable stock tracking says only those roles see the buttons.
- **Repost all** is documented under Posting Exceptions, the Held status, Post existing cartons and the troubleshooting rows.
- **Limitations:** two lines were added, BOM process loss with the Carton basis (M7, documented as untested) and a cancelled entry that cannot be deleted (M8).

### Minor items
Taken:
- M5: `reports.choice()` escapes the value in its error.
- M10 (part): Draft is now orange in `posting_exceptions.js`, matching the Carton form and list.
- M2, M7 and M8: docs only.
- M12: the GAP change is called out in the runbook's upgrade notes.

Skipped (not one-line or not safe):
- M1: a permlevel on Posting User. That is a schema and permission change.
- M3: side effects that survive a savepoint rollback. That is design.
- M4: a voided Failed carton stays listed.
- M6: no screen offers Cancel posting for Pending.
- M9: the dedupe log noise.
- M10 (rest): the status colours are still defined in three files, and the role and status constants are still spelled in several places. Removing `RETRY_MESSAGES["cancel"][StaleWorkOrder]` would make `explain_retry` raise a KeyError, so it stays. The patch is left in place.
- M11: the workspace timestamp.
- M13 and M14: station behaviour and tests.

### Concerns
1. The JS changes (the Repost all button and the role-gated tracking buttons) are not exercised in a browser; they need the controller's Chrome pass.
2. Prettier: `pack_station.js` and `posting_exceptions.js` were not prettier-clean before this wave either (checked with prettier 3, while the repo pins 2.7.1). They were not reformatted.
3. `repost_all` takes optional `from_date` and `to_date` in addition to the ruled signature.
4. The H30C Pro's printable width is still unknown. Pi upgrades stay blocked on it.
