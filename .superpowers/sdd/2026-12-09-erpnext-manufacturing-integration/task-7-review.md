# Task 7 review: workspace, sidebar, dock, desktop icon, desk UI (3763844..735f912)

Reviewer: read-only. Nothing was changed on the dev site. Only the app test suite was run.

## Verification run
- App suite: `uv run pilot -b ssie frappe --site waorder.localhost run-tests --app ob_packstation` gave **334 tests, OK** (91 s).
- `uvx ruff check .`: **All checks passed**. `ruff format --check` on the 3 touched Python files: already formatted.
- Every JSON file in the commit parses. The workspace `content` string also parses as JSON.
- After the suite, the site still has the state from before it ran:
  - 1 Workspace, 1 Sidebar, 1 Dock and 1 Print Format for the app.
  - 0 Desktop Icons named Pack Station or Packing (the site is in Apps mode).
  - 0 leftover `ws-*` or `pec-*` users and 0 `PEC*` stations.
  - 17 cartons, all still Not Applicable.
- `git status` is clean, so the force re-import tests did not rewrite any shipped file.
- `mounted_apps()` on the site returns `{"ob_packstation": "erpnext"}`.

## Verdicts
- **Spec compliance: PASS, with justified departures.** Everything the brief lists is delivered. There are three forced departures and one routing choice; I checked each against the Frappe 16.50 source (below) and they hold. One item needs the controller to acknowledge it, not change code: on this dev site the desktop entry is the ERPNext rail entry, not a Desktop Icon. Spec §13 says "The Pack Station desktop icon opens the workspace" (see M1).
- **Code quality: APPROVE.** 0 Critical, 0 Important, 8 Minor.

## The three departures, checked against Frappe source

1. **Workspace named "Packing": CONFIRMED.**
   - `router.js:259 segment_kind` checks `frappe.workspaces[segment]` before `this.routes[segment]`. A workspace slug therefore wins over a doctype slug. The comment there says this collision happens "on 31 segments with erpnext installed" and that "the workspace has always won".
   - A Workspace called "Pack Station" would take `/desk/pack-station` and `/desk/pack-station/<code>` away from the Pack Station doctype.
   - `desk/utils.py:9 validate_route_conflict` raises "Name already taken" for that name outside migrate. It is skipped under `in_migrate`, so migrate alone would have created the clash silently.
   - The Sidebar (shell) keeps the name "Pack Station". `validate_title_has_its_own_url` checks shells only, and the router does not write a shell that is also a doctype slug into URLs (`router.js:901`). So that is safe.
   - The guard test covers DocType slugs only, not Pages. That is fine because there is no `packing` page.

2. **Module Sidebar plus Dock instead of `<app>/workspace_sidebar/`: CONFIRMED.**
   - In `model/sync.py`, the app-root walk uses `APP_ROOTED_DOCTYPES = [("desk","dock"),("desk","sidebar")]` (line 61). The comment at line 139 says workspace_sidebar fixtures "stop arriving with this release".
   - A module-rooted `sidebar/` is imported by the per-module walk (`IMPORTABLE_DOCTYPES` includes `("desk","sidebar")`).
   - On a fresh install, `install_app` runs `sync_for` before `add_to_installed_apps`. Dock's `validate_standard` would refuse an app that is not installed yet, but `import_doc` sets `ignore_validate=True`, so the shipped Dock and Sidebar import cleanly.
   - `mounted_apps()` honours `mount_on: erpnext` because `required_apps = ["erpnext"]` and ERPNext ships `dock/erpnext`.
   - The dock entry is `link_type: Workspace`. That type is gated by `permitted_workspaces()` (`dock.py:1041`), which applies the workspace roles. The Sidebar type would be gated only by module visibility, so this was the right choice.

3. **Desktop icon file imported only on icon-grid sites: CONFIRMED.**
   - `import_desktop_icon_fixtures` returns early unless `is_desktop_icons_page()`. It is called at the end of `sync_for` and from `seed_desktop_icons` when the setting switches.
   - The shipped icon (`link_type` Workspace Sidebar, `link_to` "Pack Station") resolves correctly on a grid site:
     - `get_linked_workspace_modules` finds no Workspace "Pack Station", so `icon_module` is None.
     - `is_icon_permitted` and the client `get_route` then fall back to `sidebar_for_module(label)`. That is the Sidebar "Pack Station", whose first link is Workspace "Packing".
     - The icon's 3 roles are enforced by `is_icon_permitted`.
   - **Result for a user:**
     - On this dev site (Apps mode): `/desk/packing`, plus a "Pack Station" entry on the ERPNext rail, which is reached through the ERPNext tile on the Apps screen. `check_app_permission` allows every desk user.
     - On a fresh install the result is the same, because new sites default to Apps.
     - On a grid site: the shipped icon works, with the duplicate described in M2.

## Checked and found sound
- **Role gating.**
  - The workspace roles are Pack Station Manager, Pack Station User and System Manager. `Workspace.is_permitted` checks the module and then the roles. Tested, including a Stock User being refused.
  - Shortcuts and sidebar items for Pack Station, Pack Operator and Pack Station Settings disappear for a Pack Station User, because those doctypes grant read only to Manager and System Manager (checked in the doctype JSON).
  - Repost and "Post existing cartons" are gated twice: on the client with `has_role`, and on the server with `only_for`.
- **post_existing_cartons.**
  - `@frappe.whitelist(methods=["POST"])`, plus `frappe.only_for(("Pack Station Manager","System Manager"))`. `only_for` has no test bypass in this build (`__init__.py:551`).
  - It refuses before touching anything when posting is off.
  - The filters are `status=Closed`, `stock_status=Not Applicable` and `stock_entry is not set`. They go through `frappe.get_all` with list filters, so the values are bound parameters.
  - An unknown station is refused, and its name is escaped in the message.
  - Dates go through `reports.day_range` / `parse_date`: invalid dates, a reversed range and ranges over 366 days are refused.
  - Fetching `LIMIT 501` gives an exact `more` flag.
  - It goes through `enqueue_posting`. That function re-checks Not Applicable, marks the carton Pending and adds an after-commit `start_job`. `start_job` uses a deterministic `job_id` with `deduplicate=True`, so two concurrent calls cannot queue twice. The posting job itself locks the carton and re-checks `stock_entry` in any case.
  - Pending, Failed, Held, Posted and Voided cartons are left alone. Pending and retryable Failed ones belong to the sweeper; Repost covers the rest.
  - `queued` counts only the cartons that actually became Pending. `enqueue_posting` swallows its own errors, so this count is the honest one.
- **Spec §4 versus the dispatch wording.** Queuing Not Applicable cartons only (implementer concern 2) is what spec §4 and the brief say. That is correct.
- **JS.**
  - Every server value that reaches HTML goes through `esc` / `frappe.utils.escape_html`. This covers the headline, links, the stock_error, the alert texts, the label pill and the activate-serial alert, which was previously unescaped and is now fixed.
  - All literals use `__()`.
  - Custom buttons are added in `refresh`, and Frappe clears them on each refresh, so they do not stack. The list menu item is added once in `onload`. The dialog is built fresh on each click.
  - Links are shown only when `frappe.model.can_read` allows.
  - `node --check` passes, according to the report. I read all 3 files.
- **Print format "Carton Label".**
  - Frappe's Jinja does not autoescape, and every text value uses `| e`. Numbers go through `| int` / `format`.
  - It shows the operator id (the Pack Operator name is `field:operator_id`) and never reaches pin or badge fields. No PIN, badge, hash or salt fields are referenced.
  - It is tested with markup in the item name.
- **Idempotency.**
  - Two migrates and the double force re-import test leave one record each, with 3 Has Role rows and 7 number card rows.
  - All references exist: tested for cards, charts, shortcuts, links and sidebar targets. Card Break `link_count` values match.
  - Content block ids are unique, and every block names a shipped card, chart, shortcut or card break.
- **m1 carry-in.**
  - A reason that is blank or whitespace is still refused.
  - A reason that strips to empty, like `<>`, is stored as `(no text)`, and a resend is the same outcome rather than a conflict.
  - `receive_carton` accepts such a carton.
  - All three cases are tested, and the 2 new behaviours were red first.
- **Test isolation.**
  - Every class rolls back and resets the user.
  - `start_job` is patched, so redis is never touched.
  - The post-existing tests are scoped to their own stations, because the site holds 17 real Not Applicable cartons.
  - Nothing in the import path commits (`import_doc`, Workspace, Sidebar, Dock and Desktop Icon controllers checked). The post-run DB state above confirms this.

## Findings

### Critical
None.

### Important
None.

### Minor
- **M1. Spec §13 wording versus reality on this site.** "The Pack Station desktop icon opens the workspace" cannot be true on an Apps-mode site, because Frappe imports no icon rows there. The visible entry is the ERPNext rail item. The controller should record this as the accepted reading of §8/§13, or switch the dev site to Desktop Icons if the user wants to see the grid icon. Do not change code for this.
- **M2. Duplicate icon on icon-grid sites.** `seed_desktop_icons` runs `create_desktop_icons_from_workspace` before the fixtures. For a public workspace that generates an icon labelled "Packing", which resolves through module Pack Station and has no role rows. The shipped "Pack Station" icon is then imported as well, so a grid site shows both, and the generated one is gated only by module and sidebar visibility. This only affects the retiring grid surface. Options:
  - accept it;
  - or document that an admin should hide the "Packing" icon on grid sites.

  Relabelling the shipped icon to "Packing" would avoid the duplicate but goes against the spec's "Pack Station" label.
- **M3. Brief versus implementation, list menu.** The brief says "Post existing cartons" on the Carton list menu calls the method. Instead, the menu item routes to Pack Station Settings and opens the dialog there, using a `frappe.flags` handoff. This is reasonable, since the action sits next to the switch it depends on and the server refuses when posting is off. Note it as a deliberate deviation.
- **M4. The Repost button shows while posting is off.** The server refuses with a clear message, so this is harmless. Hiding it when `__onload.posting.enabled` is 0 would match the Settings form's own behaviour.
- **M5. One extra query per carton in `post_existing_cartons`.** The `get_value` after each `enqueue_posting` adds up to 500 extra reads, on top of `enqueue_posting`'s own read and write, and 500 after-commit callbacks. It is bounded and fine at this scale. A single `frappe.get_all(..., filters={"name": ["in", batch], "stock_status": "Pending"})` count would do the same job.
- **M6. Duplicated role constants.** `stock_posting.MANAGER_ROLES` is new (line 1259), but `repost_carton` (line 847) and `cancel_posting` (line 878) still spell the tuple inline. Using the constant everywhere would keep them in step.
- **M7. Test gaps.**
  - The Pack Station User shortcut test asserts only that "Pack Station Settings" is hidden, not "Pack Station" and "Pack Operator", although the comment says all three are hidden.
  - No test puts an already Pending carton in range to show it is neither re-marked nor re-queued. The filter makes this true, but the review focus asked about it.
  - Two one-line additions would close both gaps.
- **M8. One brittle assertion.** `test_importing_again_creates_no_duplicates` counts every Print Format whose `doc_type` is Carton. If a user adds a custom Carton format on the dev site, the test breaks. Count `{"name": "Carton Label"}` instead.

## Notes (no action)
- The day range is capped at 366 days, so "From 2 years ago" is refused. Leaving both dates empty still covers everything, so the cap does not block a full backfill. The dialog text says so.
- The Settings status line reflects unsaved form values. The button is hidden while the form is dirty, so this cannot mislead the action.
- A UI walk in a browser was not part of this review (the controller is doing it).
