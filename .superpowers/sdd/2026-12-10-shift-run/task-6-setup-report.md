# Task 6 setup report (demo data on waorder.localhost)

Status: DONE. Throwaway scripts deleted, nothing committed.

Done: Pack Station Settings (3 shifts, posting on, foil/wip/fg/scrap warehouses, ratio 1.15); S01 production_mode Shift Close; Press Line 1 capacity 3; submitted default BOMs for Round 500ML T/T and Rect 750ML W/T (1 Box, Weigh and Pack on Press Line 1, 11.5 kg Aluminium Foil Roll; no HSN change needed); Material Receipt MAT-STE-00001 (2000 kg at 200 into Stores - SPPI); Pack Operators OP1..OP4 linked to HR-EMP-00001..4; 12 cartons S01-DEMO-0001..0012 via api.receive_carton as the S01 api_user.

Shift Run SR-2026-00001: Open, Press Line 1, Night, shift date 2026-12-10 (site time was 00:30 on 12-11; cartons closed 22:45 to 00:24). 12 cartons, 12000 pieces, output 120.12 kg (Round 60.06, Rect 60.06; each carton 10010 g), input 0. Operators OP1..OP4, 3 cartons each. All cartons Awaiting Shift Close.

Surprises:
1. Pack Station validation refuses the header item in the items table ("already listed"), so Round 500ML T/T was NOT added to the list. S01's header still holds Round with target 200 g, items_per_pack 1 (kept as instructed); demo Round cartons were sent with items_per_pack 100 / 1000 g. No review note was raised.
2. A per-item row's production_mode overrides the station's: the Rect row (Use Site Default = Receive Finished Goods) made its first 6 cartons Pending (queued for normal posting). I set the Rect row production_mode to Shift Close and re-ran shift_run.receive_into_run on those 6 (no Stock Entry had been made; attempts 0). Worth knowing for the demo: every item row on a Shift Close station needs Shift Close itself (or a header-only setup).
3. 'Night' shift date is the shift start date (2026-12-10), though now is 12-11.
