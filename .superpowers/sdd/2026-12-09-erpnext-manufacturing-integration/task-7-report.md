# Task 7 report: workspace, sidebar, dock, desktop icon, desk UI

Status: DONE_WITH_CONCERNS. The concerns are deliberate departures from the brief, forced by this Frappe build. They are listed below.
Commit: 735f912 `feat: pack station workspace, desktop icon and desk actions` (BASE 3763844). Not pushed.
Tests: 334, all green (306 + 26 in the new `tests/test_workspace.py` + 2 net in `test_api.py`). `uvx ruff check .` is clean. Only the touched Python files were formatted. `node --check` passes on all 3 JS files.
Dev site: migrated twice, no restart. After the second migrate: 1 Workspace, 1 Sidebar, 1 Dock, 1 Print Format and 3 Has Role rows, with no duplicates. The site still has its 17 cartons, all Not Applicable, and no test users were left behind.

## What this Frappe build (16.50, a fork with Sidebar and Dock) actually does
I checked these against the source, not memory:
- **`<app>/workspace_sidebar/*.json` is no longer imported.** See `model/sync.py:143` and `desk/doctype/sidebar/convert_fixtures.py`. `Workspace Sidebar` is an "inert archive" that refuses new rows (`workspace_sidebar.py`). A patch (`notify_apps_to_convert_sidebar_fixtures`) nags any app that still ships the folder. ERPNext's `workspace_sidebar/` folder is left over from before. The live mechanism is a module-rooted **`Sidebar`** document at `<module>/sidebar/<name>/<name>.json`, for example `erpnext/manufacturing/sidebar/manufacturing/`. So I shipped `pack_station/sidebar/pack_station/pack_station.json` and **no `workspace_sidebar/` file**. A test asserts that the folder is absent.
- **Desktop Icon is "retiring"** (`desk/RETIRING.md`). `import_desktop_icon_fixtures` imports `<app>/desktop_icon/*.json` **only when Desktop Settings `desktop_page` is the icon grid**. This dev site is on **Apps**, so migrate does not create the icon here. I still ship `desktop_icon/pack_station.json`, shaped like ERPNext's `desktop_icon/manufacturing.json`: label "Pack Station", icon `package`, Link to Workspace Sidebar "Pack Station", the 3 roles, no parent folder. A test imports it directly and checks it.
- **On an Apps-mode site, the rail is a `Dock`.** ERPNext ships `dock/erpnext/erpnext.json`. A companion app mounts onto the host's rail with `mount_on` (see `dock.py` `mounted_apps`, and the comment in our own hooks.py template). I shipped `dock/ob_packstation/ob_packstation.json` with `mount_on: erpnext` and one entry: "Pack Station", `link_type` Workspace, pointing to "Packing". On the dev site, `mounted_apps()` returns `{'ob_packstation': 'erpnext'}` and the ERPNext rail now carries the entry. I used a Workspace entry rather than a Sidebar entry because Workspace entries are gated by `permitted_workspaces()`, which applies the workspace roles. A Sidebar entry is gated only by module visibility. I did not add `add_to_apps_screen`. A tile there would need a logo asset, and this app has no assets symlink without `bench build`. Mounting also deliberately keeps companion apps off the Apps screen.

## Concern 1: the workspace is named "Packing", not "Pack Station"
- A Workspace called "Pack Station" gets the slug `pack-station`, which is exactly the Pack Station doctype's URL.
- In `router.js` `segment_kind`, a workspace wins over a doctype. So `/desk/pack-station` and every `/desk/pack-station/<station>` form would open the workspace instead, and Pack Station records would become unreachable.
- Frappe itself refuses the name outside migrate (`desk/utils.py validate_route_conflict`: "Name already taken").
- So the Workspace is **"Packing"** (`/desk/packing`). The sidebar (shell), dock entry title and desktop icon are still **"Pack Station"**.
- The sidebar keeps the module's own name, which is the default. Its slug also matches the doctype, but the router handles that case: the shell is never written into URLs, the same as Frappe's own "Workflow". This was already true of the computed sidebar before this task.
- A test guards that the workspace slug is not a doctype slug. If you want a different name ("Pack Station Desk"…), it is one constant in the test plus the JSON.

## Concern 2: "Post existing cartons" queues **Not Applicable** cartons
- The dispatch text said "queues Pending/Held/Failed cartons via the existing enqueue path".
- The brief, the plan interface and spec §4 all say Not Applicable: "Cartons synced before posting is enabled stay Not Applicable. A manager action … queues them". `enqueue_posting` (the existing path) only acts on Not Applicable.
- The other statuses already have their own paths: the sweeper picks up Pending and Failed, and Repost handles Held, Failed and Cancelled.
- I followed the brief and spec. If a bulk re-queue of Held cartons (after creating a Work Order) is wanted, that is a small extra.

## What was built
- **Workspace `pack_station/workspace/packing/packing.json`.**
  - public, standard, module Pack Station, icon `package`, roles Pack Station Manager, Pack Station User and System Manager.
  - Content, in order: a row of the 7 number cards (col 3 each), a spacer, Cartons per Day (col 12), Cartons per Station and Pieces per Item (col 6 each), a "Shortcuts" header, the 9 shortcuts, a "Reports and Masters" header, then 3 link cards:
    - Reports: Carton Register, Posting Exceptions, Label Exceptions, Station Health.
    - Pack Station: Carton, Pack Station, Pack Operator, Pack Station Settings.
    - ERPNext: Work Order, BOM, Stock Entry, Serial No, Item.
  - Shortcuts: Cartons, Pack Stations, Pack Operators, Pack Station Settings, Work Order, BOM, Stock Entry, Serial No, Item.
  - Frappe hides shortcuts the user cannot read. A Pack Station User therefore does not see Settings, Stations or Operators (they have no permission on those, as Task 1 set). A Manager sees all of them. Both cases are tested.
- **Sidebar `pack_station/sidebar/pack_station/pack_station.json`**, app ob_packstation, standard. Items in order:
  - Home (Workspace Packing).
  - Cartons, Pack Stations, Pack Operators, Settings.
  - A "Reports" section with the 4 reports.
  - An "ERPNext" section (collapsed) with Work Order, BOM, Stock Entry, Serial No and Item.
- **Carton Label print format** (`pack_station/print_format/carton_label`). Standard Jinja, doc_type Carton. It shows the carton code in large type, item code and name, pieces (and "partial"), packs × items per pack, weight in kg, station, packed time and operator. Every text value goes through `| e`, because Frappe's Jinja does not autoescape. Tested with a markup item name.
- **`carton_list.js`.**
  - The indicator is the stock status, with colours: Posted green, Pending blue, Draft and Held orange, Failed red, Not Applicable and Cancelled grey. A Voided carton shows a grey "Voided".
  - The indicators filter on click.
  - `label_status` is now `in_list_view`, shown as an escaped coloured pill (carton.json `modified` bumped).
  - Managers get a menu item "Post existing cartons", which opens Pack Station Settings and starts the dialog there.
- **`carton.js`.**
  - The page indicator is the stock status colour (or Voided).
  - There is one headline, because the form shows only one. It has:
    - posting on or off, with the mode and basis that apply to this carton (the station's overrides for its item);
    - Stock Entry, Work Order, Serial No and cancelled Stock Entry links, each only if the user can read that doctype;
    - the stock error, for Failed, Held or Cancelled cartons.
  - Repost (confirm, POST `repost_carton`) appears for Failed, Held or Cancelled cartons without an entry, and only for Manager or System Manager.
  - All server text is escaped. Data comes from `Carton.onload`: `posting` (from `posting_summary`) and `serial_no` (a Serial No named by the carton code, if it exists).
- **`pack_station_settings.js`.**
  - A status line: "Stock posting is on: mode, basis, entries submitted / left as drafts", or "off".
  - "Post existing cartons" for Manager or System Manager, shown only when posting is on and the form is saved. It opens a dialog (from date, to date, station), asks for confirmation, then shows the queued count and a "run again" hint when more cartons remain.
  - The existing "Activate serial numbers" button is kept. Its alert text is now escaped.
- **`stock_posting.post_existing_cartons(from_date=None, to_date=None, station=None) -> {"queued", "more"}`.**
  - POST only, `only_for` Pack Station Manager or System Manager.
  - Refuses when posting is off.
  - Queues Closed, Not Applicable cartons with no entry, oldest closed_at first, through `enqueue_posting`, which marks them Pending and starts the job after commit. At most `POST_EXISTING_LIMIT` = 500 per call; `more` is true when more remain.
  - The date range uses `reports.day_range` (site-timezone whole days; From alone runs to today; at most 366 days; a reversed range is refused).
  - An unknown station is refused, with its name escaped.
  - `queued` counts the cartons that actually became Pending.
- **`stock_posting.posting_summary(carton=None)`** returns enabled, mode, basis and auto_submit, using the carton's station overrides.
- **Carry-in m1.**
  - `api.read_label`: a blank or whitespace-only reason is still refused. A reason that strips to nothing (markup only) is now stored as `"(no text)"` (`NO_TEXT_REASON`), so `receive_carton` accepts the carton.
  - Resending the same markup gives the same placeholder, so it is the same label, not a conflict.
  - The old test "only markup is refused" was replaced with three: placeholder plus same-outcome resend (`update_label`), a carton with `"<>"` accepted (`receive_carton`), and blank, spaces and None still refused.

## Test-first
- Carry-in: the 2 new placeholder tests were red (ValidationError) before the fix. `test_a_blank_skip_reason_is_still_refused` was **green from the start**, because it guards existing behaviour.
- test_workspace.py:
  - The first run failed at import (no `post_existing_cartons`).
  - With stubs in place, 22 tests were red and 4 were not:
    - `test_no_legacy_workspace_sidebar_fixture_is_shipped` and `test_the_workspace_name_does_not_take_a_doctype_url` are guards and passed from the start.
    - `test_is_a_post_only_whitelisted_method` passed against the decorated stub.
    - `test_the_label_print_format_renders_the_carton_code` passed against Frappe's fallback standard format. I then tightened it to require the "Carton Label" record and its markup.
  - The escape test for the print format was added with the format, so it never ran red.
- After implementation, 3 tests failed on the first run because the dev site holds 17 real Not Applicable cartons. I scoped those tests to the test station. One also failed because the job starts only after commit. It now asserts the after-commit callback and runs it. After those fixes everything was green.

## Other notes
- The Desktop Icon is not visible on this dev site (Apps mode, see above). The rail entry is the visible "icon" here. To see the grid icon, switch Desktop Settings to Desktop Icons, which imports the shipped file.
- A Pack Station User sees the workspace, all cards, all charts and all reports, but only the Cartons shortcut and the ERPNext links they can read. A test covers this. Charts and cards also need `Desk User` read on Dashboard Chart and Number Card, which every System User has.
- I did not do a UI walk in a browser. Rendering is left for the controller's review: workspace at `/desk/packing`, Pack Station on the ERPNext rail, Carton list and form, Settings form, and print preview "Carton Label".

## Fix round 1

Commit: dbe6ff3 `fix: settings read from the database, test cache isolation, desk labels` (a new commit on top of 735f912; not pushed).
Tests: 340, all green (334 + 6). `uvx ruff check .` is clean, and only the touched files were formatted.
Dev site: migrated once, then ran `frappe.clear_cache` through execute. Afterwards:
- the stored setting has posting OFF, and no cached copy of the settings exists;
- 7 cards, 1 workspace and 17 cartons, unchanged;
- exactly one Number Card ("Cartons Waiting to Post") has the label "Cartons Waiting to Post (incl. drafts)", and the workspace row shows that label.

- **F1: a stale settings cache made the banner wrong.** Two parts:
  - **The source.**
    - `stock_posting.get_settings()` now reads with `frappe.get_doc` (one small Singles query) instead of `frappe.get_cached_doc`.
    - The posting job, the sweeper, `post_existing_cartons` and the Carton/Settings banners (`posting_summary`) all go through it.
    - They can no longer act on a copy that another process or a rolled-back test left in the shared Redis.
    - Test `test_posting_settings_are_read_from_the_database_not_a_stale_cache` plants a stale cached copy that says posting is on and asserts that `get_settings` and `posting_summary` report the stored value. It was **red first**.
  - **Test isolation.**
    - `tests/site_settings.py` now has `isolate_cached_documents(case)`. It clears the cached Pack Station Settings, Pack Station and Pack Station Item documents (Redis and `value_cache`) in setUp. It also registers a cleanup that **rolls back first, then clears**.
    - `use_default_settings` uses it, and every test class that changes settings or stations calls `use_default_settings`.
    - `test_cache_isolation.py` runs a nested test case that changes the settings and a station and reads both through `get_cached_doc` inside its transaction. It then asserts that the cache afterwards matches the database.
    - Those two tests did **not start red**. With the old helper they already passed, because Frappe's own `clear_document_cache` (run by `save` and `db.set_value`) also queues a clear on `after_rollback`.
  - **What this means for the original symptom.** I could not reproduce a cache that outlives a test. The wrong banner the controller saw is most likely an uncommitted value cached in the shared Redis *while* a parallel suite was running. Reading the settings from the database removes that for the settings. Any test against the live dev site can still briefly expose uncommitted cached documents of other doctypes while it runs.
  - **Settings on_update / on_trash.** Not added. Frappe already clears the document cache on every save (`document.py` `clear_cache` after `on_update`) and on delete (`delete_doc.py`).
- **F2: number card labels.**
  - The workspace shows the row's own `label`. My rows carried the card names, which is why the workspace showed "Cartons Waiting to Post".
  - Each `number_cards` row now uses its card's label. That also changes the others: "Held (no Work Order)", "Stations seen in the last 5 minutes" and so on.
  - The card names and content blocks are unchanged, so nothing is renamed and the migrate stays idempotent.
  - The workspace `modified` timestamp was bumped.
  - Test `test_number_cards_show_the_card_labels` checks every row label and that exactly one card carries the new label. It was **red first** (7 subtests).
- **F3: duplicate column on the Carton list.**
  - `carton_code` is no longer `in_list_view`. It is the record name, so the list's ID shows it.
  - carton.json `modified` was bumped.
  - Test `test_the_carton_list_does_not_repeat_the_carton_code` was **red first**.
  - A user's own saved list settings could still show the old column until they reset them.
- **M7.**
  - The Pack Station User shortcut test now asserts that Pack Station Settings, Pack Station and Pack Operator are all hidden. Not red: this extends a passing assertion.
  - New test `test_a_pending_carton_is_not_queued_again`: Pending stays Pending, queued is 0 and nothing is queued after commit. Not red: it guards existing behaviour.
- **M8.** The no-duplicates test counts only `{"name": "Carton Label"}`.
- **M6.** `MANAGER_ROLES` now sits beside `REPOSTABLE`. `repost_carton`, `cancel_posting` and `post_existing_cartons` all use it.
- **Parked:**
  - M1: on Apps-mode sites, spec §13's "desktop icon opens the workspace" is met by the "Pack Station" entry on the ERPNext rail. The shipped Desktop Icon appears only on icon-grid sites.
  - M2: an icon-grid site shows two icons ("Packing", generated, plus "Pack Station", shipped). Accepted.
  - M3: the list menu routes to Settings. Noted as a deliberate deviation.
  - M4: the Repost button shows while posting is off. The server refuses.
  - M5: one extra read per carton. Bounded.
