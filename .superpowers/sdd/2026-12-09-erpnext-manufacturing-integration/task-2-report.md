# Task 2 report: Mode B posting engine

Status: DONE_WITH_CONCERNS. Nothing was pushed.

## Commit

- ob_packstation `7a2731b` feat: post cartons as stock receipts (mode B). Parent is 8eb7732.

## Checks

| Check | Result |
|---|---|
| `run-tests --app ob_packstation` | 192 OK (was 169; 23 new tests in `tests/test_stock_posting.py`) |
| `uvx ruff check .` | clean. `ruff format` was run only on the 4 touched .py files. |
| migrate on waorder.localhost | clean, run twice. The second run added indexes `stock_status_index` and `stock_entry_index` on tabCarton. |
| Dev site after the tests | 0 Stock Entries, 0 Serial Nos, 0 bundles, 17 cartons. No PSP-* items or warehouses. Pack Station Settings never saved (posting off). Stock Settings unchanged: the serial switch is still 0 and the record was last modified 2026-12-02. The demo items were not touched. |

Test-first: all 23 tests were red before the code existed. A stub module (functions raising NotImplementedError) made them fail for the right reasons: status Not Applicable, no entry, missing `hooks.doc_events`. No test was green from the start. After the implementation, all 23 passed on the first run.

## What was built

### `stock_posting.py`

- `enqueue_posting(code)`
  - Does nothing while posting is off, or when the carton is not Not Applicable.
  - Otherwise sets `stock_status = Pending` (`db.set_value`, no validate, no modified bump) and calls `frappe.enqueue(post_carton, code=..., enqueue_after_commit=True, job_id=ob_packstation_post_carton::<code>, deduplicate=True)`.
  - A queue error is logged and swallowed. The carton stays Pending and the sweeper picks it up.
- `post_carton(code) -> str`
  - Locks the Carton row (`get_value ... for_update`) and re-checks it. It returns the current status unchanged when posting is off, when `stock_entry` is set (drafts count), when the status is not Pending or Failed, or when a Failed carton has used all `max_attempts`.
  - A carton voided while Pending becomes Not Applicable with "Carton was voided before it was posted", and no entry is made.
  - Otherwise, inside a savepoint and as `posting_user`, it builds the Material Receipt and links it in the same transaction:
    - remarks: "Pack Station carton X from station Y"
    - row: `t_warehouse`, qty, uom, conversion_factor, transfer_qty, `allow_zero_valuation_rate` from the Pack Station Item row
    - serial item with Carton basis: `serial_no = carton code` and `use_serial_batch_fields = 1`
  - It inserts the entry, checks the valuation rate, and submits when `auto_submit` is on.
  - It writes `stock_status` (Posted or Draft), `stock_entry`, `stock_mode_used`, `stock_posted_at`, `stock_attempts`, `warehouse` and `company` through the posting path (`flags.stock_posting`, version tracked).
  - On any error it rolls back to the savepoint, so no entry and no serial remain. The carton becomes Failed, `stock_attempts` goes up by 1, and the error text goes into `stock_error` (HTML removed, whitespace collapsed, at most 1000 characters). Deadlocks and lock timeouts are re-raised so the job runner retries the whole transaction.
- Settings and quantities
  - Target warehouse: the station's `target_warehouse`, else `default_target_warehouse`. With neither, the carton is Failed: "No target warehouse: set one on Pack Station X or in Pack Station Settings".
  - At run time `validate_item_posting` is checked again (serial with Pack or Piece, missing conversion, fractional quantity), and an item that is not a stock item is refused.
  - Zero rate: after `insert()`, ERPNext's own `set_basic_rate` has filled `basic_rate`. If it is 0 and the row flag is off, the posting fails with "Item has no valuation rate: <item>". I checked this myself because ERPNext only raises for perpetual-inventory companies, and it does not raise on insert.
  - Mode A (Complete Work Order) is not built yet: such a carton becomes Held ("Complete Work Order posting is not available yet"). Task 3 replaces this.
- `stock_quantity(carton, basis)`: Carton 1, Pack `pack_count`, Piece `qty`. The transaction UOM is the stock UOM for Carton, and literally "Pack" or "Piece" otherwise, with the factor from `posting_conversion`.
- `sweep_pending(now=None) -> int`
  - Runs only while posting is on.
  - Queues every Pending carton without an entry, and every Failed carton with attempts below max whose `modified` is at least 5 minutes x attempts old (linear backoff). At most 500 of each per run.
  - Returns the number queued.
- `repost_carton(code)`
  - Whitelisted, POST only, `frappe.only_for(Pack Station Manager, System Manager)`.
  - Refused while posting is off, and unless the carton is Failed, Held or Cancelled with no entry linked.
  - Resets the carton to Pending with 0 attempts, adds a comment "Reposted by <user> (was <status>)", and posts synchronously. It returns the resulting status.
- Doc events
  - `on_stock_entry_submit`: the linked Draft carton becomes Posted. An amended entry whose `amended_from` was cancelled from a carton links that carton again (Posted).
  - `on_stock_entry_cancel`: the carton becomes Cancelled, its link is cleared (so a repost makes a new entry), and `stock_error` keeps "Stock Entry X was cancelled by U on T". The version log has the old link.
  - `on_stock_entry_trash`: a deleted draft sends the carton back to Pending (Failed while posting is off), with the link cleared and a note.
  - These handlers write through `record()`. If the Carton's own save fails (for example a stale link), `record()` falls back to `db.set_value`, so a carton never keeps claiming a state its entry no longer has.
- `run_as(user)`: switches to `posting_user` and restores the caller's session afterwards (sid, data, form_dict). Plain `frappe.set_user` overwrites `session.sid` with the user name, and `auth.py` sends `frappe.session.sid` back as the cookie, which would log out a manager who presses Repost in the browser.

### Other files

- `hooks.py`: `doc_events["Stock Entry"]` registers on_submit, on_cancel and on_trash; `scheduler_events["cron"]["*/5 * * * *"]` runs `sweep_pending`.
- `api.py`: when `receive_carton` creates a carton it calls `stock_posting.enqueue_posting(code)`. The reply is unchanged.
- `carton.json`: `search_index` on `stock_status` and `stock_entry`, because every Stock Entry submit, cancel and delete in the ERP now looks up its carton, and the sweeper filters by status. `modified` was bumped.

## ERPNext v16 facts checked in source

- Serials: `StockEntry.on_submit` calls `make_bundle_using_old_serial_batch_fields` (`controllers/stock_controller.py:447`).
  - For a row with `serial_no` and `use_serial_batch_fields`, it builds `SerialBatchCreation` with `serial_nos = get_serial_nos(row.serial_no)` (`update_bundle_details`).
  - Inward, `set_auto_serial_batch_entries_for_inward` calls `make_serial_no_if_not_exists` when `use_serial_batch_fields` is set (`serial_batch_bundle.py:1371`). A cancelled carton's Serial No is reused on repost (tested).
  - The bundle needs Stock Settings `enable_serial_and_batch_no_for_item` (`serial_and_batch_bundle.py:150`). It is 0 on the dev site, so tests set it inside the transaction. Task 4's confirm-gated switch is needed before the demo items post.
- Valuation: `set_basic_rate` sets the rate to 0 for rows with `allow_zero_valuation_rate`. Otherwise it falls back to `get_valuation_rate`, which does not raise on a new document. `stock_ledger.get_valuation_rate` raises only when perpetual inventory is on (it is on for SPPI).
- Enqueue: with `enqueue_after_commit=True`, `frappe.enqueue` adds the rq enqueue to `db.after_commit`. A rollback resets that list, so in tests nothing reaches the queue.
  - In tests, `frappe.in_test` does not run the job directly. The tests patch `frappe.enqueue` with a side effect that runs the job inline.
  - The `deduplicate` / `job_id` check runs at call time.
  - `execute_job` sets the enqueuing user, commits on success, and retries deadlocks and lock timeouts.
- Doc events use the same `doc_events` dict format as ERPNext's hooks. `delete_doc` runs `on_trash` before `check_if_doc_is_linked` (`model/delete_doc.py:176-184`), so clearing the Carton link in `on_trash` lets a draft be deleted.

## Concerns

1. **A station's default item cannot allow a zero rate.** `allow_zero_valuation_rate` lives only on Pack Station Item rows, and a station's default item cannot also be a row (`validate_items` refuses it). A carton of the default item therefore always needs a real valuation rate. The dev station S01's default item is a demo item, so Task 4's "demo allow-zero ON" cannot be applied to it as the schema stands. Options: add the flag (and maybe mode and basis) for the default item on Pack Station, or allow a row for the default item.
2. **An amended draft is not tracked until it is submitted.** If someone amends a cancelled carton entry and leaves the amendment as a draft, the carton stays Cancelled and a Repost could create a second entry. For a serial item ERPNext would refuse the second receipt of the same Serial No; for a non-serial item it would not. On submit, the amendment does link the carton again (tested). Adding an `after_insert` hook for amendments would close this.
3. **Redis down at commit.** The after-commit enqueue (Frappe's own `enqueue_after_commit` path) raises inside `db.commit()`, after the carton is stored, so that request would return an error. When the station resends, the carton already exists (`created: false`), and the sweeper posts the Pending carton. The `deduplicate` check before commit already needs redis, so this window is small. If you want zero risk, wrap the enqueue in our own try/except after-commit callback instead of using `enqueue_after_commit=True`.
4. **Mode B ignores `Carton.warehouse`.** It is treated as output (written back on success). A manager pin applies to Mode A's Work Order only (spec 14.4/14.5). Otherwise a repost after a warehouse change would reuse a stale warehouse that the manager cannot edit.
5. **Retry backoff is keyed on the carton's `modified`.** A desk or station change to the carton (a label outcome, for example) restarts the wait.
6. **Deleting a draft sends the carton back to Pending**, so the sweeper makes a new draft within about 5 minutes (as the brief asked). A manager who wants no entry must void the carton before it posts; once it is Posted or Draft, voiding is locked.
7. **Mode A cartons are set Held as a placeholder** until Task 3.
8. **Pack Station User repost**: refused by `only_for` (tested). Administrator passes because it has every role.
9. The commit trailer says Claude Sonnet 5.5 as instructed. The work was done by Opus 5.5.

## Fix round 1

Status: DONE_WITH_CONCERNS. New commit `c3711fb`, on top of 7a2731b; nothing amended or pushed. The app suite now runs 204 tests, all OK (was 192, +12). `ruff check` is clean, and `ruff format` was run only on the touched files. I ran migrate on waorder.localhost twice, clean both times, which added the 3 Pack Station fields and `Carton.cancelled_stock_entry`. The dev site after the tests still has 0 Stock Entries, 0 Serial Nos and 17 cartons, settings were never saved, S01 reads "Use Site Default", and no carton has `cancelled_stock_entry` set.

### Changes

- **I1: the zero-rate flag no longer forces a zero cost.** The receipt row is inserted with `allow_zero_valuation_rate = 0`, so ERPNext looks up the item's rate as usual. Only when the resolved `basic_rate` is 0:
  - with the flag on, the row is ticked and the entry is saved before it is submitted;
  - with the flag off, the posting fails with "Item has no valuation rate: X".
- **I3: the station's default item gets its own overrides.**
  - Pack Station has three new fields in its Stock section: `production_mode` and `stock_basis` (both default to Use Site Default) and `allow_zero_valuation_rate` (Check, default 0).
  - `station_row()` reads these overrides for a carton of the default item, through `default_item_row(station)`. That function is also used by `PackStation.validate_stock_posting` and by `validate_station_items` (the settings check).
  - When validation runs follows Task 1's fix round 1: a station is checked only when it is new or re-enabled, or when its item or one of the three overrides changed. Disabled stations are skipped, and the settings check still runs only when the site defaults change or posting is turned on.
- **I2: amendments are tied to the carton by a field, not by text.**
  - Carton has a new field `cancelled_stock_entry` (Link, read_only, hidden, no_copy, indexed). It joins `STOCK_FIELDS`, so a desk save cannot change it and only the posting path writes it.
  - The cancel handler sets it. The `stock_error` note stays but is no longer used to find the carton.
  - New Stock Entry hooks:
    - `validate` refuses an amendment of a carton's cancelled entry when the carton already has another entry (Draft or Posted). The message names the old entry, the carton and its current entry.
    - `after_insert` links an amendment to the carton as Draft, or as Posted if it was inserted submitted.
    - `on_submit` turns the carton Posted, and also links an amendment that was created before this code existed.
  - Tested with non-serial (Pack basis) cartons:
    - a draft amendment links the carton, blocks a Repost and turns Posted on submit;
    - an amendment after a Repost has posted is refused;
    - an amendment while the reposted entry is still a Draft is refused.
- **M1: queueing can never fail `receive_carton`.**
  - `enqueue_posting` wraps its whole body in try/except and logs any error.
  - Queueing now uses our own after-commit callback, `after_commit(partial(start_job, code))`, instead of `frappe.enqueue(enqueue_after_commit=True)`. `start_job` catches every error, so a redis failure can no longer surface inside `db.commit()`.
  - In each failure case the reply stays `created: true`. Tested twice: once with the queue raising at commit, and once with the settings raising inside `enqueue_posting`.
  - The test helper now runs the after-commit callbacks itself, and asserts that nothing was queued before they ran.
- **M8:** `stock_attempts` is now read from the locked row.
- **M3: the concurrency test is now honest.**
  - The old sequential test is renamed to `test_posting_repeatedly_in_one_transaction_creates_one_entry`.
  - The new test `test_post_carton_holds_a_row_lock_that_blocks_a_second_connection` opens a second real MariaDB connection. While `post_carton` holds the lock on a committed dev carton, that connection's `SELECT ... FOR UPDATE` times out with error 1205. The test writes nothing: posting is off, so `post_carton` returns right after taking the lock.
  - I did not build a full race with two connections that both post: that would need committed test data on the shared dev site.

### Red and green

- **Red for the right reason**
  - The I3 tests, before the fields existed: unknown column, or `None` options from the field meta.
  - The hook registration test: `KeyError: 'validate'`.
  - `test_an_amendment_after_a_repost_is_refused_for_a_non_serial_carton`: "ValidationError not raised".
  - Both M1 tests:
    - the "settings broken" one raised its error straight out of `receive_carton`;
    - the commit-time one failed the helper's check that nothing is queued before commit (`frappe.enqueue` ran inside the request).
- **Checked red afterwards by reverting the fix**
  - The I1 test, with the old flag behaviour: it posted (1, 0.0) instead of (0, 12.5).
  - `test_an_amendment_while_a_reposted_draft_exists_is_refused`, with the validate hook disabled: "ValidationError not raised". I wrote this test after the implementation. It replaces a "second amendment of the same entry" test, because Frappe names every amendment `<entry>-1`, so a second one hits a duplicate name before our hook runs.
- **Never red against the original behaviour**
  - The lock test: the row lock was already there. Its first runs failed only on the test's own connection setup and its assertion on the error code.
  - The draft-amendment test and the hidden-field test: these failed only because the field and hooks did not exist yet.
  - Every existing test that uses the new helper failed briefly, only because the helper itself was new.

### Deviation from a ruling

- **`cancelled_stock_entry` is not cleared when a repost succeeds.** The ruling says to clear it, but then after a successful Repost the carton could no longer be found from the old entry. An amendment of that entry would pass unchecked and receive a non-serial carton twice, which is the case the ruling asks us to refuse. So the field keeps the last cancelled entry and is only overwritten by the next cancellation. `test_an_amendment_after_a_repost_is_refused_for_a_non_serial_carton` depends on this.

### Concerns

1. **Only the last cancelled entry is tracked.** If a carton is cancelled twice (E1, then a repost E2, then E2 cancelled), an amendment of E1 is no longer tied to the carton. For a non-serial carton it could post a second receipt. Closing this needs a list of cancelled entries (a child table) or a lookup through the Version history. It takes two cancellations and then amending the older entry.
2. **`after_insert` takes the Carton lock, but `validate` reads without it.** So an amendment racing a Repost on the same carton is protected only by the order of the locks. The Repost locks the carton first; the amendment's `after_insert` sees the new link and does nothing, but the amendment itself is then already inserted, unlinked. This is very unlikely (two people at the same moment), and it would show up as an entry with no carton.
3. **Parked as instructed:** M2, M4, M5, M6 and M7.
4. **The commit trailer says Claude Sonnet 5.5** as instructed; the work was done by Opus 5.5.
