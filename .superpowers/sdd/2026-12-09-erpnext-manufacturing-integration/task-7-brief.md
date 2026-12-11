### Task 7: Workspace, sidebar, desktop icon, desk UI

**Files:** Create `ob_packstation/pack_station/workspace/pack_station/pack_station.json`, `ob_packstation/workspace_sidebar/pack_station.json`, `ob_packstation/desktop_icon/pack_station.json` (follow the layout in `erpnext/workspace_sidebar` and `erpnext/desktop_icon`), `carton_list.js`, `carton.js`, `pack_station_settings.js`, a Carton label print format; Test: `ob_packstation/tests/test_workspace.py`

**Interfaces:** Workspace "Pack Station" with the 7 cards, 3 charts, shortcuts (Pack Station Settings, Pack Stations, Cartons, Pack Operators, Work Order, BOM, Stock Entry, Serial No, Item) and report links; sidebar items; desktop icon "Pack Station" (Link to the workspace sidebar, icon `package`, roles Pack Station Manager and User); Carton list indicators (stock status, label status); Carton form shows the Stock Entry link, a Repost button calling `repost_carton` for Failed/Held/Cancelled (Manager only), and "Post existing cartons" on the list menu calling a whitelisted `post_existing_cartons(from_date=None, to_date=None, station=None) -> dict` (queues Not Applicable cartons; Manager; refuses when posting is disabled).

- [ ] **Step 1: Tests (red first):** after migrate the Workspace, Workspace Sidebar and Desktop Icon exist with the expected shortcuts and roles; every shortcut link target exists; `post_existing_cartons` queues only Not Applicable cartons in the range and respects permissions and the posting switch; the print format renders the carton code.
- [ ] **Step 2: Implement** the files and JS; migrate; clear cache. **Step 3: Verify** suite, ruff. **Step 4: Commit** `feat: pack station workspace, desktop icon and desk actions`.

