# Task 2 review: Mode B posting engine (8eb7732..7a2731b)

Reviewer: read-only, spec compliance and code quality. Inputs: task-2-brief.md, task-2-report.md, the review diff, spec sections 4, 5, 6 and 14, plan Global Constraints and Review Focus, ERPNext/Frappe v16 source on the bench.

## Verdicts

- **Spec compliance: PASS WITH FIXES.** Every interface in the brief exists and behaves as specified. One spec point is not met in a case the tests do not cover: with the zero-rate flag on, an item that has a real valuation rate still posts at 0 (I1; spec 4 says "Valuation: the item's valuation rate"). The amendment gap (I2) can still produce a second receipt for a non-serial carton, which is an anti-goal.
- **Code quality: APPROVE WITH FIXES.** The code is small, readable and correct on the main path. The lock, re-check and same-transaction link are sound.

Counts: Critical 0, Important 3, Minor 8.

## Checks run

- `uv run pilot -b ssie frappe --site waorder.localhost run-tests --app ob_packstation`: **192 tests OK**, which matches the report.
- `uvx ruff check .`: all checks passed.
- `hooks.py`: `doc_events` and `scheduler_events` are each defined once (lines 277 and 285). Nothing earlier in the file shadows them.

## Verified in source (no finding)

1. **Exactly once.**
   - `post_carton` takes `SELECT ... FOR UPDATE` on the Carton row, then re-checks `stock_entry` and the status. Drafts count: any linked entry returns early.
   - The Stock Entry insert and submit and the Carton link are written in one transaction, which the job runner commits.
   - I searched ERPNext's receipt path for a commit in the middle of the transaction: `stock_entry.py`, `stock_controller.py`, `serial_batch_bundle.py`, `serial_and_batch_bundle.py`, `stock_ledger.py`, `general_ledger.py`, `bin.py` and `utils.py`. The only `db.commit()` calls are in the Repost Item Valuation code (`stock_ledger.py:478` and `:981`), which a same-day receipt does not run.
   - So a crash between the entry and the link cannot leave an orphan entry: both roll back together. Orphan recovery through the remarks is therefore not needed.
   - Concurrent callers all serialise on the row lock and the second one returns early:
     - job plus sweeper (the sweeper is also deduplicated by `job_id`),
     - job plus Repost,
     - two Reposts (the second fails the REPOSTABLE check after the lock).
   - A resend does not enqueue, because `created` is false.
2. **Failure isolation.**
   - Errors are caught per carton and rolled back to a savepoint. The Failed state, the attempt count and the error text are then written and committed.
   - Deadlocks and lock timeouts are re-raised. `execute_job` retries them up to 5 times (`background_jobs.py:276-290`). After that the carton stays Pending or Failed and the sweeper picks it up.
   - `is_deadlocked` and `is_timedout` are safe on exceptions that have no `args`. They use `e.args and ...` (`mariadb/database.py:27-33`).
   - A rollback to a savepoint does not reset `db.after_commit` (`database.py:1196-1200`). I grepped the ERPNext stock path for `after_commit` and `enqueue_after_commit` and found none, so a failed submit leaves no callback behind.
3. **No made-up cost when the flag is off.**
   - `allow_zero_valuation_rate` is set only from the Pack Station Item row (`station_row`). Nothing else ticks it.
   - The check after `insert()` uses the `basic_rate` that ERPNext itself resolved.
4. **Serials.**
   - With the Carton basis and a serial item, `serial_no = carton code` and `use_serial_batch_fields = 1`. ERPNext builds the bundle and the Serial No on submit (`make_serial_no_if_not_exists`, `serial_batch_bundle.py:1386`). No serial series is involved.
   - Quantity is 1 for every Carton-basis carton, partial ones included.
   - Pack posts `pack_count` and Piece posts `qty`, each as a transaction UOM with the item's own conversion factor.
   - A cancelled carton's Serial No is reused on repost (tested).
   - A second inward of an active serial is refused by ERPNext: `validate_serial_nos_duplicate`, `serial_and_batch_bundle.py:330`, raises SerialNoDuplicateError on submit. A serial that belongs to another item is refused at `:1399`.
5. **`run_as`.**
   - `frappe.set_user` overwrites `session.sid` and `session.data` in place (`__init__.py:382-395`).
   - `run_as` restores user, sid, data and `form_dict` in `finally`. `role_permissions` and `user_perms` are reset by the second `set_user`, so nothing of the posting user's rights is left after an exception.
   - `repost_carton`: whitelisted with POST only, `only_for` Manager or System Manager, refused while posting is off, only from Failed, Held or Cancelled with no link, and takes only the carton code. The Manager cannot choose the quantity, the item or the entry.
6. **Doc events.**
   - All three handlers act only on `Carton.stock_entry == doc.name`, an indexed lookup. Remarks are never parsed, so a manual entry that mentions a carton code changes nothing.
   - The amendment path needs `amended_from` (Frappe only allows a cancelled source) plus the exact cancel marker. The marker ends in " was cancelled", so a LIKE on one entry name cannot match a longer name.
   - Cancel clears the link, so the carton is repostable and the serial is reusable.
   - `on_trash` runs before `check_if_doc_is_linked`, so a linked draft can be deleted.
7. **Sweeper.**
   - Each run takes at most 500 Pending and 500 Failed cartons.
   - Only Failed cartons below `max_attempts` are retried, with a linear wait of 5 minutes x attempts after `modified`.
   - It does nothing while posting is off. The `*/5` cron is registered.
8. **Posting off and migrate.**
   - With posting off, `enqueue_posting` returns before any write, and new cartons stay Not Applicable.
   - The only schema change is two `search_index` flags. A migrate was run twice (per the report).

## Findings

### Important

**I1. The allow-zero flag forces a zero rate even when the item has a real valuation rate.**
- Where: `stock_posting.py`, `make_receipt`, where `"allow_zero_valuation_rate": allow_zero` is set.
- Cause: in ERPNext v16, `StockEntry.set_basic_rate` (`stock_entry.py:1828-1864`) skips `get_row_valuation_rate` for an inward, non-finished row with the flag ticked and no `basic_rate`: the condition `not d.basic_rate and not d.allow_zero_valuation_rate` is false. The row therefore always posts at 0.
- Effect: the flag means "always zero", not "zero only when there is no rate". Spec ruling B keeps the flag ON for the demo items until real costs are supplied. Once a rate is entered, cartons keep posting at 0 until someone also clears the flag. That is a silently wrong cost in stock valuation (anti-goal 3, and spec 4 "the item's valuation rate").
- Untested: there is no test with the flag ON and a non-zero rate.
- Fix: insert without the flag (or resolve the rate with `get_valuation_rate` first). Tick `allow_zero_valuation_rate` only when the resolved rate is 0 and the row flag is on. Add a test: flag ON plus rate 12.5 must post 12.5.

**I2. Amendments can still produce a second receipt for a carton (concern 2 confirmed, and wider than reported).**
- Where: `on_stock_entry_submit`.
- How it fails:
  - An amendment is only recognised at submit, and only while the carton is still Cancelled with the cancel marker in `stock_error`.
  - Any of these breaks the match:
    - a Repost that posts a new entry (the carton becomes Posted),
    - a Repost that fails (`stock_error` is overwritten),
    - the sweeper retrying it.
  - In each case the amendment of the old entry submits unlinked: a second Material Receipt for the same carton.
  - The draft-amendment case from the report gives the same result in the other order.
- Who is affected:
  - Serial items: ERPNext stops it (SerialNoDuplicateError, verified).
  - Non-serial items (all Pack and Piece items, and Carton-basis items without serials): nothing stops it, so stock is doubled.
- It needs a human to amend, so it is not Critical. It is still the plan's Review Focus 1.
- Fix:
  - Add a Stock Entry `validate` or `before_insert` hook. When `amended_from` is (or was) a carton's entry, link a Cancelled carton (as Draft, then Posted on submit), or refuse the amendment when the carton already has a newer link.
  - Make `repost_carton` and `post_carton` refuse while a non-cancelled amendment of the carton's last entry exists.
  - Keep the last cancelled entry name in a Carton field instead of a LIKE on the free-text `stock_error`. Carton is our doctype, so this is not a custom field on a core doctype.

**I3. A station's default item can never allow a zero rate (concern 1 confirmed).**
- Where: `station_row` returns None when `carton.item == station.item`, so `allow_zero = 0`. `PackStation.validate_items` (`pack_station.py:57-64`) refuses a row for the default item.
- The same holds for a per-item mode and basis: the default item always uses the site defaults.
- Effect: ruling B ("demo items keep allow_zero ON") cannot be applied to S01's default item. Its cartons will always fail on the dev site until a real rate exists.
- This needs a controller decision before Task 4. Either add `allow_zero_valuation_rate` (and mode and basis) for the default item on Pack Station, or allow a row for the default item. If the flag is added, apply I1's semantics to it.

### Minor

**M1. If redis fails at commit time, receive_carton returns 500 (concern 3 confirmed).**
- With `enqueue_after_commit=True`, `enqueue_call` runs inside `db.commit()` (`database.py:1194`).
- `CallbackManager.run` does not catch errors (`utils/__init__.py:1140`). `sync_database` sits in the `else:` branch of `application()` (`app.py:186-187`), so the exception escapes after the carton is committed.
- The station resends, gets `created: false`, and the sweeper posts the carton. No carton is lost, but the reply does change in that window.
- The same call also makes two blocking redis round-trips inside the request (`get_job` and `q.count`). An unreachable redis host (as opposed to a refused connection) could stall `receive_carton`.
- The test `test_receive_reply_is_unchanged_when_the_job_raises` only covers a synchronous raise.
- Fix (cheap):
  - Register our own after-commit callback that wraps `frappe.enqueue(...)` in try/except and logs the error.
  - Or drop the immediate enqueue when the dedupe check fails, and leave it to the sweeper.
  - Consider a short socket timeout.

**M2. Only the receipt runs as `posting_user`.**
- The job itself runs as the user who enqueued it. For `receive_carton` that is the role-less station API user. Carton saves, versions and `modified_by` are therefore attributed to the station user.
- In an `execute_job` retry, the `user` argument is dropped (`background_jobs.py:290`), so the retry runs as Administrator.
- This is not a privilege problem, but the audit trail is mixed (spec 6). Consider wrapping the whole posting body in `run_as`.

**M3. The "concurrent" test is sequential.** It calls `post_carton` three times in one transaction. The lock logic is correct on reading, but no test exercises two connections. That is acceptable for unit tests; mention it in Task 8's end-to-end run.

**M4. `start_job` counts deduplicated skips as queued.** `frappe.enqueue` returns None for both the deduplicated and the after-commit cases. `sweep_pending`'s return value therefore overstates the number queued. This is cosmetic.

**M5. Retry backoff is keyed on `modified` (concern 5).** Any edit to the carton restarts the wait. This is acceptable, but note it in the docs.

**M6. Posting date is the day the job runs, not the carton's `closed_at`.** A carton retried days later is received on the retry date. This is defensible, since backdating would trigger Repost Item Valuation, but note it.

**M7. A draft entry edited in the desk is accepted as is.**
- With `auto_submit` off, a user can change qty, item or warehouse on the linked draft. On submit the carton is marked Posted with no check that the entry still matches the carton.
- Consider a check in `on_stock_entry_submit`: item, quantity, serial and a single row. On a mismatch, refuse the submit or mark the carton Failed.

**M8. `enqueue_posting` is called outside the try.**
- Only the queue call is guarded. An error in `get_settings` or `db.get_value` would fail `receive_carton`. Examples are a code deploy before migrate, or settings that cannot be read.
- Wrapping the whole body (log and leave the carton Not Applicable or Pending) would make "never blocks receive_carton" unconditional.
- Small related point: `post_carton` reads attempts from `carton` (`get_doc`, a consistent read) rather than from the locked `state`. Use `state.stock_attempts`. In the rare stale-snapshot case the result today is a spurious Failed from a timestamp mismatch, never a duplicate.

## Report concerns

| # | Concern | Review |
|---|---|---|
| 1 | Default item cannot allow zero | Confirmed (I3). Needs a schema decision before Task 4. |
| 2 | Amended draft is untracked | Confirmed and wider: any amendment after a repost or failed retry (I2). |
| 3 | Redis down at commit | Confirmed (M1). Minor, but cheap to close. |
| 4 | Mode B ignores Carton.warehouse | Agree. Consistent with spec 14.4 and 14.5. |
| 5 | Backoff on modified | Agree (M5). |
| 6 | Deleted draft goes back to Pending | As the brief asks. |
| 7 | Mode A is Held | Placeholder until Task 3. Fine. |
| 8 | Repost roles | Verified. |
