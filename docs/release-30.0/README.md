# Spaceport Release 30.0 (`kobosh_dfcs_spaceport`)

## Overview
Spaceport release 30.0 (and active dev builds `kobosh_dfcs_spaceport_dev_<hash>`) combines full UE4-rebuilt physics, baked 4K lighting, 1,412 DXBC-decoded Spaceport materials, 47 animated Delta Force containers (300 Spaceport spawns), 25 authentic Delta Force ammo box models/icons, and updated Panorama HUDs in a single-lump CS2 VPK under the 2,040 MiB Workshop limit.

## Key Components
- **Map Packaging (`scripts/spaceport/pack_r30_dev_update.py`)**:
  - Supports `--map-name kobosh_dfcs_spaceport` (production / Workshop) and `--map-name kobosh_dfcs_spaceport_dev_<hash>` (dev server).
  - Preserves the full 700 KB baked `vmap_c` (all 6 lightmaps and 1,385 worldnodes) while aliasing `maps/<name>/world.vrman_c`, `world.vwrld_c`, `world_physics.vrman_c`, `world_physics.vmdl_c`, and `world_visibility.vvis_c` so CS2 loads the map natively with full physics and zero 211 MB duplication.
  - Runs `PackReplace.dll` byte-for-byte SHA-256 verification, `Source2Viewer-CLI --vpk_verify`, and a zero-missing-RERL gate on every build.
- **Containers & Authentic Loot Pools (`maps/spaceport/data/containers_spec.json`)**:
  - 47 animated container types mapped to 300 Spaceport spawn coordinates (`spaceport_containers.json`).
  - Strict per-container loot pools aligned to Delta Force's official `TagFilterMain` / `TagFilterSub` item taxonomy (Space City keycards `8/803` only; event/seasonal/other-map items excluded).
- **Panorama UI (`maps/spaceport/panorama/`)**:
  - `raid_shop.xml/.css` — 4-tab Armory (`RIFLES & SNIPERS`, `SMGs & HEAVY`, `PISTOLS`, `AMMO & MEDS`) with multi-level ammo buying, `Enhanced Injector`, `ARMOUR` (Lv4/Lv5/Lv6), and full-height scrollable `SUPPLY CART`.
  - `raid_inventory.xml/.css` — Tactical grid inventory with 60/20 ammo stacking, 20-tick split-stack slider, and stowed-gun `UNLOAD AMMO`.
  - `raid_container_search.xml/.css` — Click-to-move container search & dead-operator corpse looting with cursor cell hover markers and gold selection highlights.
  - `raid_ammo_wheel.xml/.css` — Hold-`[R]` 3-tier radial ammo selector displaying exact round counts.
