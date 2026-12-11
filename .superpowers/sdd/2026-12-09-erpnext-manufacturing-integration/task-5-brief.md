### Task 5: Station telemetry (both repos)

**Files:** App `api.py` (`get_station_config`, extra optional args), station `src/packstation/sync.py` and `service.py`; tests in both repos (`ob_packstation/tests/test_api.py`, station `tests/test_sync.py`).

**Interfaces:** `get_station_config(sync_pending=None, scale_state=None, printer_state=None, software_version=None)` stores them on the calling Pack Station without bumping `modified` (validated types/lengths, ignored when absent); the station's config pull sends them from its own state (`sync_pending` int, scale and printer state words as the Devices screen uses, package version string).

- [ ] **Step 1: Tests (red first):** values stored; absent args leave old values; hostile long strings truncated; an old station (no args) works; the station sends the values and an old app that ignores unknown args still works (the app is whitelisted by keyword args: confirm Frappe ignores unknown query args or catches the TypeError path and retries without telemetry once, then remembers).
- [ ] **Step 2: Implement both sides. Step 3: Verify** both suites (station .venv/bin/pytest -q, 1200+ tests; app suite) and ruff. **Step 4: Commit** one per repo `feat: station telemetry on config pull`; the station commit is not deployed to the Pi by this task.

