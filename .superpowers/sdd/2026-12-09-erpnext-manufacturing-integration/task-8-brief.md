### Task 8: End-to-end scenario and docs

**Files:** App `README.md`, `ob_packstation/tests/test_e2e_posting.py`; station `docs/demo-runbook.md` (a short ERPNext-posting section).

- [ ] **Step 1: Test:** 10 cartons through `receive_carton` in Mode B -> 10 submitted Material Receipts, 10 Serial Nos, none on resend; a Mode A run against a Work Order with a BOM; a failing carton listed in Posting Exceptions and repostable once fixed; the number cards reflect all of it.
- [ ] **Step 2: Docs:** README section (modes, settings, roles, enabling tracking, items with history are refused, upgrade order: app before stations, how to repost, what Held means).
- [ ] **Step 3: Verify** both suites and ruff; a final `bench migrate` on a clean copy is not needed. **Step 4: Commit** one per repo `docs: stock posting guide`.

### Final review by the controller (not an implementer task)

After Task 8: whole-branch review on the most capable model, then the controller reviews the implementation personally in the Chrome browser extension against the dev site (workspace, desktop icon, settings form, Carton list and form, each report, cards and charts, posting a carton in both modes), and records screenshots in the app repo's `docs/`.
