# Task 2 re-review: fix round 1 (7a2731b..c3711fb)

Reviewer: read-only, scoped to the fix diff. Suite: 204 tests OK (51.8s). `uvx ruff check .`: all checks passed.

Verdict: **APPROVED.** Critical 0, Important 0, Minor 3. All of I1, I2, I3, M1, M8 and M3 are resolved for their scenarios.

## Per finding

- **I1 (flag forced zero cost): resolved.**
  - The row is inserted with `allow_zero_valuation_rate = 0`, so ERPNext resolves the item's rate.
  - The flag is ticked and the entry re-saved only when the resolved `basic_rate` is 0 and the row flag is on. Flag off with a zero rate still fails with "Item has no valuation rate".
  - Tests: `test_flag_on_with_a_real_rate_posts_at_that_rate` expects (0, 12.5); the old behaviour gave (1, 0), which the implementer confirmed by reverting. `test_the_default_item_may_allow_a_zero_rate` expects (1, 0). The existing zero-rate-with-flag-off test still covers the failure.
  - The re-save of the draft re-runs `set_basic_rate` with the flag ticked and keeps 0. The post-submit state is verified by the tests above.
- **I3 (default item overrides): resolved.**
  - Three fields on Pack Station (`production_mode`, `stock_basis`, `allow_zero_valuation_rate`). `station_row` returns `default_item_row(station)` for the default item, so mode, basis and flag all apply.
  - Validation follows Task 1's rule. The station is checked only when enabled and new or re-enabled, or when item or one of the three fields changed (`before.get(f) or ""` comparison). The settings check reads the overrides with `get_all`.
  - Tests: invalid override refused on change; a legacy invalid override does not block an unrelated save or a disable; settings check refuses it when posting is turned on; the default item posts as Pack and goes Held in Complete Work Order mode.
  - Migrate-safe: Select defaults are "Use Site Default" and existing NULLs fall through `effective_mode/basis` to the site default. Migrate was run twice by the implementer. Only note: code deployed before migrate would fail the `get_value` on the new columns, but that fails the carton as Failed with the error text (never a crash), and the sweeper does nothing while posting is off.
- **I2 (second receipt on amendment): resolved for one cancellation (see residual).**
  - `cancelled_stock_entry` is a Carton Link field, read-only, hidden, no_copy, indexed, and in `STOCK_FIELDS` (desk saves cannot touch it).
  - `validate` refuses an amendment when the carton already has a different entry. `after_insert` and `on_submit` link the amendment otherwise.
  - Unrelated entries cannot be blocked: every hook returns at once without `amended_from`, and otherwise matches only on `Carton.cancelled_stock_entry == amended_from` (indexed). An ordinary cancelled entry's amendment finds no carton and passes. `test_stock_entry_events_are_registered` calls all five handlers on an unlinked entry.
  - Tests: a draft amendment links a non-serial carton, blocks Repost, and turns Posted on submit with one live entry. An amendment after a Repost (Posted) is refused. An amendment while a reposted Draft exists is refused. The second was checked red by disabling `validate`.
  - Not clearing `cancelled_stock_entry` on repost: agreed. Clearing would reopen the exact case the ruling wants refused.
- **M1: resolved for the queue and after-commit paths.**
  - Queueing is our own `after_commit(partial(start_job, code))`. `start_job` swallows and logs every error, so a redis failure at commit cannot reach `receive_carton`'s reply. The carton stays Pending for the sweeper. Callbacks are dropped on a full rollback (`database.py:1203`).
  - Tests cover a raise at commit and a raise inside `enqueue_posting`, and the helper asserts nothing is queued before commit.
- **M8: resolved.** `attempts` comes from the locked `state`.
- **M3: resolved and honest.**
  - `test_post_carton_holds_a_row_lock_that_blocks_a_second_connection` opens a real second MariaDB connection and expects error 1205 on `SELECT ... FOR UPDATE` while `post_carton` holds the lock. Removing `for_update` from `post_carton` would make it fail (nothing would block the second connection).
  - Caveat: it uses a committed dev-site carton and skips if none exists, and it proves the lock, not a full two-worker race. The sequential test is renamed accordingly. Cover a real race in Task 8.

## Double-cancel residual: acceptable for a first release

Only the last cancelled entry is tracked. The gap needs: cancel E1, repost to E2, cancel E2, repost to E3, then a person amends E1. That yields a second receipt only for non-serial cartons (serial cartons are stopped by ERPNext's duplicate-serial check). It needs two cancellations and a deliberate amendment of an older entry, and stock is visibly doubled rather than silently wrong. Accept, with a known-limitations note in the docs. If closed later, the cheapest route is a Carton child table of cancelled entries (or a Version lookup).

## Minor

1. **Early failure in `enqueue_posting` leaves the carton Not Applicable, not Pending.** If `get_settings` or the first `db.get_value` raises, nothing marks the carton. No sweep picks up Not Applicable, and Repost accepts only Failed, Held or Cancelled, so the carton would be stuck. The scenario is near-impossible (cached settings), and the docstring says so, but the new test only asserts the carton exists. Optional: a one-off sweep or Repost rule for Not Applicable cartons of a Closed state while posting is on.
2. **A cancelled carton entry can probably no longer be deleted.** The new Link field makes the non-cancelled Carton a back-link to the cancelled Stock Entry, and Frappe's delete check counts links from docs that are not cancelled (`delete_doc.py`). Read from source, not run. Before this, a cancelled entry was unlinked and deletable. Likely acceptable (it keeps the audit trail), but note it, or add `ignore_links_on_delete` handling if deletion must stay possible.
3. **Concern 2 from the report (validate reads without the lock)** is a very narrow race (an amendment inserted at the same instant as a Repost). It would leave an unlinked entry, which is visible. Accept.

## Parked items

M2, M4, M5, M6 and M7 remain parked as instructed. They are not re-reviewed.
