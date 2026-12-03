# Spaceport Release 28.0 (`df_spaceport_release28_0`)

## Summary
Single-lump merged Spaceport release (`1838.29 MiB`, `18,398` VPK entries, `Source2Viewer-CLI --vpk_verify: PASS`, `0` missing custom RERL refs, SHA-256 `0341f94de4efaa1b00d476231c99cb76193c30f79c00396b05ec76ff345c4db1`).

## What Changed in 28.0
1. **All 109 Missing UE Gameplay Blueprint Doors & Gates Placed + Wired** (`patch_spaceport_v5_gameplay_doors.py`):
   - Calibrated exact UE-to-CS2 transform (`origin=(669400, -457800, -22369)`, `scale=0.36`, verified `0.000"-0.014"` against `95/95` static frames).
   - **51** double sliding doors (`SM_H_Medium_Door_02` + `SM_H_Small_Door_11a`), **26** single sliding doors, **23** swing doors (paired `RotateDoorBase_11/12`, `RotateDoorBase_13`, `RotateDoorBase_15`), **3** Employee Entrance bi-fold rolling gates, **1** Boss07/Hangar bi-fold gate, **1** sinking security fence gate, and **3** Boss elevator double sliders.
   - Combined with v4's drawbridge, North Gate bi-fold, 115 static-converted doors, and 225 single-layer Voronoi breakable glass panes (**83** total `SetUnbreakable` swing leaves, **191** `func_door` sliders/clips, **20** `[E]` buttons, **5** bi-fold `logic_branch` controllers).
2. **All 6 Water & Pool Surfaces Upgraded to `csgo_water_fancy.vfx`** (`pack_water_and_inv_fix.py`, `pack_banners_water_ui.py`):
   - Fixed courtyard infinity pools (`mat_9d9202b5f118b2f9`, `mat_7a8d4a002b9fc83f`) and ocean/basins.
   - Restored HD LED billboards (`mat_815b9d6d8da04001`, `mat_8647c91756c37600`) and full Spaceport radar.
3. **199 1:1 Rubikon Item Physics Models & Sanitized `!inv` Panorama UI**:
   - Sanitized `raid_inventory.xml` / `raid_inventory.css` to strict CS2 Panorama dialect (`<Panel class="Screen">` with `z-index: 99999`, zero unsupported CSS properties).
   - `ItemSpawner 0.9.12-inv-prespawn-no-overflow`: precaches `raid_inventory.vxml_c` in `OnServerPrecacheResources` and pre-spawns `invHud` on `OnMapStart` to prevent first-open network string-table `Overflow error.`.
