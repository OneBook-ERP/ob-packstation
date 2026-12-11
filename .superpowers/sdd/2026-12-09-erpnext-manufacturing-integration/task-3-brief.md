### Task 3: Mode A (Work Order completion)

**Files:** Modify `stock_posting.py`; Test: `ob_packstation/tests/test_stock_posting_wo.py`

**Interfaces:** Consumes Task 2. Produces `pick_work_order(carton) -> str | None` (the Carton's pinned `work_order` if open, else oldest submitted Work Order for the item with status Not Started or In Process and quantity remaining, same company), and Mode A branch inside `post_carton` using `erpnext.manufacturing.doctype.work_order.work_order.make_stock_entry(work_order, "Manufacture", qty)`.

- [ ] **Step 1: Tests (red first):** with an open Work Order and a BOM, a carton creates a submitted Manufacture entry that advances `produced_qty`, consumes raw materials per BOM, and gets the Serial No = carton code; a pinned Work Order wins over an older one; no open Work Order -> `Held` ("No Work Order") by default and posted as Mode B when `if_no_work_order` is Receive; Manufacturing Settings serial switch on -> carton Failed with the exact refusal text and no entry; over-production beyond the Work Order -> Failed with ERPNext's error text, repostable after the Work Order is raised; Work Order FG warehouse wins over station/default warehouse; the posting job writes back `work_order`, `warehouse`, `company`.
- [ ] **Step 2: Implement** per interfaces; build test fixtures (Item, BOM, Work Order) in the test module with cleanup.
- [ ] **Step 3: Verify** suite and ruff. **Step 4: Commit** `feat: complete work orders from cartons (mode A)`.

