# Context: why this app exists and how it fits

Read this first. It is written for a new engineer and for a non-technical stakeholder. Sections 1 to 3 need no technical background.

Status of this text: written 2026-12-11 from the code on `main`. Items marked **Unknown** or **Unconfirmed** are not settled.

## 1. Why this project exists

SPPI makes aluminium containers. Foil goes into one press. The press output is weighed and packed into cartons at weighing stations. Management wants to know, per shift:

- how much foil went in (kg),
- how much finished product came out (kg and pieces),
- how much was scrap, and whether the input to output ratio is within the standard of 1.15 kg in per 1 kg out,
- who worked, and how much each operator packed.

Before this project none of that was captured at the moment it happened. The project puts a Raspberry Pi weigh-and-pack station at the press, and this app turns what the stations record into proper ERPNext records and management views.

### What the customer runs on

Onebook ERP (a cloud ERPNext) is the production system. **Unconfirmed, and the biggest risk:** whether the customer's Onebook Cloud plan allows installing a custom app and creating API users. Everything in this repository is an ERPNext custom app. If the host does not allow it, posting could still use the standard API, but the reports, workspace, Shift Run and settings would need another route. See [open-points.md](open-points.md), section A1.

The development setup is Frappe 16.50, ERPNext 16.52.1 and India Compliance, on a local bench named `ssie`, site `waorder.localhost`.

## 2. The customer process

| Fact | Consequence for the design |
|---|---|
| Continuous process: one press feeds three weighing stations. | The unit of production is the press line (an ERPNext Workstation), not the station. Stations on one press share a Workstation. |
| Output is counted by weight. About 102 containers weigh 1 kg. | Pieces are derived from weight and labelled as such. |
| The foil kg that went into the line is only known at the end of the shift. The supervisor enters it. | Input cannot be planned. The app records first and creates ERPNext documents afterwards. |
| The standard is 1.15 kg input per 1 kg output, by weight. | A site default ratio of 1.15, with per-item overrides. Scrap is input minus output. |
| The closing unit is the shift. | One Shift Run per line, shift and date. |
| One Job Card per shift, with several operators, each with their own login. | The Job Card carries one time log per operator stretch. Operators log in on the station with a PIN or badge. |
| No planned Work Order quantity exists. | Work Orders are created after the fact, with the actual quantity. |

## 3. Goals, non-goals, anti-goals

### Goals

- Capture every carton at the moment it is closed: weight, pieces, operator, time. The carton record is proof and cannot be edited or deleted.
- Per shift and line: input kg, output kg, scrap, ratio, variance against the standard.
- Native ERPNext records (Work Order, Job Card, Stock Entry, Serial No) so ERPNext's own manufacturing and stock reports are true.
- Management views: Floor Plan, productivity, day-end stock, downtime, material balance.
- Run for about 35 stations (Phase 4 hardens this).

### Non-goals

- Job Cards or OEE for the press itself.
- Roll-level tracking (start and end weight of each foil roll). The input is one number per shift (split per item if several items ran).
- Live finished-goods stock during a shift. In Shift Close mode cartons show as Awaiting Shift Close until the close.
- Forecasting and planning.
- Exact operator hours from login and logout events. Hours are derived from carton times.

### Anti-goals

- Making operators enter a target or planned quantity.
- A scrap figure that blames the packing operator. Scrap belongs to the line and the shift.
- Silent estimates. Any derived figure (pieces from weight, scrap as input minus output, active time) is labelled as derived.
- Changing ERPNext's core DocTypes (see decision 8).

## 4. Key decisions and the reasons

| # | Decision | Reason |
|---|---|---|
| 1 | **Retrospective close.** During the shift, cartons only tally in a Shift Run. At close the engine creates the ERPNext documents with true numbers. | ERPNext assumes a planned quantity first (Work Order, then material, then Job Card). The floor works the other way round. An open-ended Work Order with a made-up quantity was rejected: material would be issued up front and consumption would follow the BOM, not the actual foil. |
| 2 | **Ratio by weight** (1.15 kg in per 1 kg out), with a per-item override table. | It is the market standard the customer quotes. The standard ratio of a run is the item standards weighted by output kg. |
| 3 | **The shift is the closing unit; the supervisor enters input kg.** | The input is only known at shift end. One number per shift, split over items by output weight (the supervisor may adjust the split). |
| 4 | **Serial-tracked cartons.** The carton code on the label becomes the Serial No of the finished good. | Scanning the label finds the Serial No, the Stock Entry and the Work Order. Serial numbers need the Carton stock basis. Items with Pack or Piece basis post by quantity without serials. |
| 5 | **Entries post on the day the job runs**, not the shift's date. | The engine does not set a posting date, so ERPNext's default (the day the job runs) applies. A night shift closed after midnight, or a Repost days later, posts on that day. Accepted for now; revisit if a customer needs month-end accuracy ([open-points.md](open-points.md), A8). The Job Card time logs keep the shift's real times. |
| 6 | **Shift Close mode inheritance.** On a station whose Production Mode is Shift Close, listed items left on "Use Site Default" and items the station does not list are Shift Close too. An item row set explicitly to another mode keeps it. | Shift Close is the production line's mode, not a per-item choice. Only the mode is inherited, never the stock basis. |
| 7 | **Idempotent, resumable engines.** Each step creates one document and records its name in the same transaction before the next step. | A retry or Repost must never create a second Work Order or Stock Entry. See [architecture.md](architecture.md). |
| 8 | **No custom changes to ERPNext core DocTypes.** The app adds its own DocTypes, links to ERPNext ones, and listens to a few document events (Stock Entry, Work Order, Job Card). | The app stores its own data in its own DocTypes and only links to ERPNext ones (the Carton, Shift Run and Pack Station records link to Item, Work Order, Stock Entry and so on). One exception since the roll work: the roll's weights are Custom Fields on Batch (`roll_fields.py`), because the roll is ERPNext's own Batch and a second record would have to be kept in step with it. No Property Setter is shipped. This keeps ERPNext upgrades simple. Whether Onebook Cloud accepts the custom app at all is Unconfirmed. |
| 9 | **A posting error never refuses a carton.** The carton is always stored; its Stock Status shows what happened. | A carton is proof of packing. Stock problems are fixed afterwards by a manager (Repost). |
| 10 | **Active time is a convention, not a clock.** Gaps between cartons longer than the break gap (default 30 min) are breaks. | There are no login or logout events. The figures are indicative, not for pay. |
| 11 | **Weigh the closed box; net stays net.** The station weighs the closed box (expected gross = packs + the item's packing weight, within the item's box tolerance) and prints the label with that gross. `total_weight_grams` stays the net, and the gross is a separate field. | Every reader of `total_weight_grams` (Shift Run `net_kg`, Material Balance, Productivity, Floor Plan) keeps reading aluminium only, with no change, and the label and Carton Label show what was weighed. Box weigh is on per item (box tolerance above 0), because a site default would switch it on for items whose packing weight nobody measured. Packing weight and tolerance are site-wide per item, not per station. |

## 5. Glossary

| Term | Meaning |
|---|---|
| Station | A Raspberry Pi with a scale and label printer. Record: Pack Station. |
| Pack | A group of containers weighed once. A carton holds several packs. |
| Carton | One closed box of packs, with a carton code printed on its label. Record: Carton. |
| Carton code | Unique code on the label. Also the Serial No of the finished good. |
| Operator | A person who packs. Role Operator or Supervisor. Record: Pack Operator. |
| Line | The production line (press). An ERPNext Workstation, set on the Pack Station. |
| Shift | A named time window in Pack Station Settings (for example Morning, Evening, Night). May cross midnight. |
| Shift Run | The tally of one line for one shift on one date. |
| Shift Close | The posting mode and the action that turns a Shift Run into ERPNext documents. |
| Input kg | Foil put into the line during the shift, entered by the supervisor at close. |
| Output kg | Total weight of the closed cartons of the run (net: the packs, never the packing material). |
| Scrap | Input kg minus output kg. Derived. Includes containers not yet packed and rejects. |
| Ratio (io_ratio) | Input kg divided by output kg. Standard is 1.15. |
| Variance | Input above (or below) what the standard allows for the output. |
| Stock Status | Where a carton is in posting. See [architecture.md](architecture.md). |
| Held | A carton that needs a person to act (no open Work Order, or no shift/line for it). |
| Repost | Manager action that tries a Failed, Held or Cancelled posting again. |
| Material Balance | Report of input, output, scrap and ratio per shift run and item. |
| Floor Plan | Desk page with one tile per placed station. |
| Posting mode | How a carton becomes stock: Receive Finished Goods, Complete Work Order, or Shift Close. |
| Box weigh | The station weighs the closed box against expected gross weight (packs plus packing weight) within the item's box tolerance before the label prints. On for an item when its Box Tolerance in the Pack Item Standard row is above 0. |
| Packing weight, Box Tolerance | Per item on the Pack Item Standard row: weight of the empty carton and cover (g); how far the closed box may differ from the expected gross weight (g, 0 means box weigh off). |
| Net, gross | Net is the sum of the pack weights (`total_weight_grams`). Gross is the weighed box (`gross_weight_grams`), printed on the label. Equal for a carton that was not box weighed. |
| Box override | A supervisor accepted a box outside its window, with a reason, at the station. Shown on the Carton and in the Carton Register. |
| Pack hold, Box hold | Seconds a pack, or the closed box, must stay steady in range at the station. Per item, with site defaults (10 and 3 seconds) in Pack Station Settings. |
| Stock basis | What one carton posts: Carton (1 unit), Pack (pack count) or Piece (piece count). |
| Onebook | The customer's cloud ERPNext product (production host). |

## 6. How this repo relates to packstation-pi

| Repository | What it holds |
|---|---|
| `OneBook-ERP/ob-packstation` (this repo) | The ERPNext custom app: DocTypes, station API, posting engines, reports, workspace. |
| `OneBook-ERP/packstation-pi` | The station software on the Raspberry Pi: scale, printer, operator login, offline queue. |

They meet at one place: the station API in [`ob_packstation/api.py`](../ob_packstation/api.py). The station calls it over HTTPS with a Frappe API key and secret of a dedicated, role-less station API user linked on its Pack Station record. The station stores cartons locally and resends until the server confirms, so every endpoint a station calls is safe to repeat.

Rule: upgrade this app (`bench migrate`) before the stations. A newer station can call a method an older app lacks. Frappe answers an unknown method with HTTP 417 "Failed to get method", not 404. For label outcomes (`update_label`) the station then marks them rejected and does not resend them. Whether to change that is an open decision ([open-points.md](open-points.md), A3).

## 7. Station API contract

Base path: `/api/method/ob_packstation.api.<method>`. Authentication: the station's own API user (Frappe token authentication). Every station method resolves the calling station from the session user: an enabled Pack Station whose `api_user` is that user. If none matches, the call fails with `PermissionError`.

### Error behaviour (applies to all endpoints)

| Situation | Exception | HTTP status (Frappe default) |
|---|---|---|
| User is not linked to an enabled Pack Station, or the carton belongs to another station, or `station_code` does not match | `frappe.PermissionError` | 403 |
| Payload malformed, number invalid, label outcome incomplete, carton does not exist, code already used by another station | `frappe.ValidationError` | 417 |
| Operator not found (admin methods) | `frappe.DoesNotExistError` | 404 |
| Method not whitelisted or missing (old app) | Frappe "Failed to get method" | 417 |

The status codes are Frappe's defaults for these exception types. The code raises the exceptions; it does not set codes itself. **Not verified against a live request in this documentation pass.**

### Station endpoints

| Method | HTTP verbs | Purpose |
|---|---|---|
| `get_station_config` | any | Station settings and items, including the box and hold settings; also the heartbeat and telemetry channel. |
| `receive_carton` | any | Store one closed carton, once. |
| `update_reprint` | any | Raise the reprint count of the station's own carton. |
| `update_label` | POST | Record the label outcome (Printed or Skipped) once. |
| `get_station_operators` | POST | Operators allowed at this station, with the hashes needed to check a PIN or badge offline. |

#### `get_station_config`

Arguments, all optional: `sync_pending`, `scale_state`, `printer_state`, `software_version`. They carry no type hints on purpose, so a bad value is dropped and never fails the pull.

| Field | Accepted | Notes |
|---|---|---|
| `sync_pending` | whole number 0 to 1,000,000,000 (a text digit string is accepted) | Cartons waiting to sync. |
| `scale_state`, `printer_state` | `connected`, `searching`, `not_found`, `error`, `simulated` | Anything else is dropped. |
| `software_version` | printable text, at most 64 characters, none of `< > & " '` | Otherwise dropped. |

Returns:

| Key | Meaning |
|---|---|
| `station_code` | The station's code. |
| `item`, `item_name`, `target_weight_grams`, `tolerance_grams`, `packs_per_carton`, `items_per_pack` | Settings of the default item (the older single-item shape). |
| `packing_weight_grams`, `box_tolerance_grams`, `pack_hold_seconds`, `box_hold_seconds` | The default item's resolved box settings: packing weight (0 when unset), box tolerance (0 means box weigh off), holds (the item's value, else the site default, else 10 and 3 seconds). Also in every entry of `items`. |
| `default_item` | Item code of the default item. |
| `items` | List of the same settings per item the operator may pick: the default first, then the enabled rows whose Item is not disabled, in table order. |

Side effects: stores `last_seen` and changed telemetry on the Pack Station (without bumping `modified`), writes Station Status Log rows (Online, and Scale or Printer changes). A logging error never fails the pull.

#### `receive_carton(carton)`

`carton` is a JSON object (or JSON text).

| Field | Required | Rule |
|---|---|---|
| `carton_code` | yes | Unique across the site. |
| `station_code` | yes | Must equal the calling station's code (else 403). |
| `item` | yes | Must exist as an Item (else 417). May differ from the station's listed items: it is stored and flagged for review, never rejected. |
| `packs` | yes | List of objects with numeric `sequence` and `weight_grams`; optional `weighed_at`. Sequences must run 1 to N without gaps. |
| `items_per_pack` | yes (key must be present) | Whole number above 0. |
| `qty` | yes (key must be present) | Must equal number of packs times `items_per_pack`. |
| `pack_count`, `total_weight_grams` | numeric if present | The Carton check requires `pack_count` to equal the number of packs and `total_weight_grams` to equal the sum of pack weights, so send both. |
| `packs_per_carton` | optional | Whole number above 0. A snapshot of the station setting when the carton opened. |
| `box_weighed`, `box_override` | optional | true or false (anything else is refused). Missing means false (an older station). |
| `packing_weight_grams`, `box_tolerance_grams`, `expected_gross_grams`, `gross_weight_grams` | optional | Numbers. With `box_weighed` true the gross must be above 0 (else refused). A weighed carton without an expected gross is stored with none. A carton not box weighed has its gross set to `total_weight_grams`. |
| `override_reason`, `override_supervisor` | optional text | With `box_override` true a reason is required (else refused). An unknown supervisor is left out of the link and noted for review. |
| `target_weight_grams`, `tolerance_grams`, `is_partial`, `closed_at`, `reprint_count` | optional | `closed_at` and `weighed_at` accept timezone-aware or naive timestamps; aware ones are converted to the system timezone. |
| `operator_id`, `closed_by_id` | optional text | Who packed and who closed. An id the ERP does not know is left out of the link and noted for review, never refused. |
| `label_status`, `label_printed_at`, `label_skipped_by`, `label_skip_reason` | optional | If `label_status` is sent it must be Printed or Skipped, `label_printed_at` is required, and a Skipped label needs a reason. |

Behaviour:

- Idempotent. A carton code that already exists for the same station returns `created: false` and changes nothing, except that a label outcome sent with it is recorded if the carton's label is still Pending.
- A code already used by another station is refused (417, "Carton code ... is already in use").
- A new carton is stored with status Closed, then either assigned to its Shift Run (Shift Close stations) or marked Pending and queued for posting (posting on). It is stored even when posting later fails.
- Review notes are added for an item not listed for the station, a pack count that does not match the station's packs per carton, an items-per-pack mismatch, an expected gross that is not net plus packing, and a weighed box outside its window without an override. None of them refuses the carton.
- Version skew: a carton without box keys (an older station) is stored as not box weighed. An older app, not knowing the keys, ignores them (it reads named fields only; not re-run against an old app here), so the station's box data would be lost on that carton: upgrade the app first.

Returns: `{ "carton_code", "created", "label_status", "box_weighed" }` (`box_weighed` is the stored value; the station logs once when an older app's reply lacks it).

#### `update_reprint(carton_code, reprint_count)`

Raises the reprint count of the station's own carton to `reprint_count` (whole number, 0 or more). Lower or equal values change nothing. Unknown carton: 417. Another station's carton: 403. Returns `{ "carton_code", "reprint_count" }`.

#### `update_label(carton_code, label_status, label_printed_at, skipped_by=None, reason=None)`

POST only. Records the label outcome of the station's own carton, once: Pending moves to Printed or Skipped. The same outcome again changes nothing. A different later outcome is refused with 417 and noted on the carton for review. A skipped label needs a reason; HTML in the reason is stripped. Returns `{ "carton_code", "label_status" }`.

#### `get_station_operators()`

POST only (so no proxy keeps a copy of the hashes). Returns enabled operators allowed at the calling station (All Stations ticked, or the station listed) that have a PIN or a badge:

| Key | Meaning |
|---|---|
| `operators` | List of `operator_id`, `full_name`, `role`, `pin_salt`, `pin_iterations`, `pin_hash`, `badge_hash`. |
| `badge_salt` | One per site. |
| `badge_iterations` | PBKDF2 iteration count (200,000). |

The station checks PINs and badges offline against these hashes. Only salted PBKDF2-SHA256 hashes are stored on the server.

### Other whitelisted methods (not for stations)

| Method | Who | Purpose |
|---|---|---|
| `ob_packstation.api.lookup_carton(code)` | Anyone (guest allowed) | Read-only carton summary without pack weights: code, item name, pack count, qty, total weight (net), closed time, partial flag, status, `gross_weight_grams` (what the label said) and `box_weighed`. Returns `{}` for an unknown code. |
| `ob_packstation.api.set_pin`, `set_badge` | System Manager, POST | Set or clear an operator's credentials. |
| `ob_packstation.stock_posting.repost_carton`, `cancel_posting`, `pin_work_order`, `repost_all`, `post_existing_cartons`, `enable_stock_tracking` | Pack Station Manager or System Manager, POST | Posting actions. |
| `ob_packstation.stock_posting.activate_serial_batch_setting` | System Manager or Stock Manager, POST | Switch on the Stock Settings serial option. |
| `ob_packstation.shift_run.close_shift_run`, `repost_shift_run`, `get_close_preview`, `release_shift_held_cartons` | Pack Station Manager or System Manager, POST | Shift close actions. |

The station API user has no roles at all. It reads and writes only through these methods, which use their own permission bypass after checking the calling station.
