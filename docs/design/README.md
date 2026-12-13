# Design documents

The specifications and implementation plans each phase was built from. They are historical records of the decisions and the reasons at the time. Where they differ from the code or from [../architecture.md](../architecture.md), the code wins.

They are copies of the files in the project's planning folder, unchanged. The phase 1 specification (`2026-12-08`, the station and the API) is included because the other specifications extend it; its implementation plan is not copied.

| File | Kind | What it covers |
|---|---|---|
| [2026-12-08-weigh-and-pack-station-design.md](2026-12-08-weigh-and-pack-station-design.md) | Specification | Phase 1: the Raspberry Pi weigh-and-pack station and the first version of the ERPNext API and Carton records. |
| [2026-12-09-erpnext-manufacturing-integration-design.md](2026-12-09-erpnext-manufacturing-integration-design.md) | Specification | Phase 2, first part: turning cartons into ERPNext stock. The two per-carton modes (Receive Finished Goods, Complete Work Order), stock basis, serial numbers, statuses, retries. |
| [2026-12-09-erpnext-manufacturing-integration.md](2026-12-09-erpnext-manufacturing-integration.md) | Implementation plan | The task list that built the above. |
| [2026-12-10-shift-run-material-balance-design.md](2026-12-10-shift-run-material-balance-design.md) | Specification | Phase 2, second part: the continuous process, the Shift Run, the retrospective close, input kg, ratio by weight, Material Balance. Contains the options considered and the spike results. |
| [2026-12-10-shift-run-material-balance.md](2026-12-10-shift-run-material-balance.md) | Implementation plan | The task list that built the Shift Run and the close engine. |
| [2026-12-11-management-views-design.md](2026-12-11-management-views-design.md) | Specification | Phase 3: Station Status Log, Productivity by Station and Operator, Day-End Stock, Station Downtime, Floor Plan, the active-time rule. |
| [2026-12-11-management-views.md](2026-12-11-management-views.md) | Implementation plan | The task list that built the management views. |
| [2026-12-11-roll-based-production-design.md](2026-12-11-roll-based-production-design.md) | Specification | Roll-based production: the roll is the run, shift only reports. Approved 2026-12-13, not built. |
| [2026-12-13-roll-foundation.md](2026-12-13-roll-foundation.md) | Implementation plan | Phase 1 of the above: loading slip import, roll inward with weights, Purchase Receipt, variance list. |

See also [../open-points.md](../open-points.md) for what is still open.
