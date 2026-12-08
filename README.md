# DFCS Map Sources (`dfcs-map`)

Source 2 map sources, Panorama UI layouts, container/loot data, and automated VPK build pipelines for porting **Delta Force** extraction maps into **Counter-Strike 2** — paired with the [koboshchan/dfcs](https://github.com/koboshchan/dfcs) server plugins.

> [!NOTE]
> **Active map:** Spaceport (`kobosh_dfcs_spaceport` for production / Workshop, `kobosh_dfcs_spaceport_dev_<hash>` for dev builds). Compiled `.vpk` binaries are excluded from Git and generated locally via `scripts/spaceport/pack_r30_dev_update.py`.

## Why This Repo Exists

Porting a UE4 extraction map like Delta Force Spaceport into CS2's 2,040 MiB single-VPK Workshop ceiling requires solving problems standard Hammer workflows do not handle out of the box:

- **UE4-to-Source 2 physics & lighting preservation** — Rebuilt per-model collision hulls (`world_physics.vmdl_c`) merged with baked 4K lightmaps (`700 KB` `vmap_c`, 1,385 worldnodes) without breaking static lighting or inflating VPK size.
- **Native map-name aliasing without 211 MB duplication** — Compiles per-build `maps/<name>/world.vrman_c` and `world_physics.vrman_c` manifests so dev and production builds load cleanly under distinct map names.
- **Verified atomic VPK packing** — Every pack runs byte-for-byte SHA-256 verification (`tools/pack-replace/`), `Source2Viewer-CLI --vpk_verify`, and a zero-missing-RERL gate before deployment.
- **Authentic Spaceport gameplay assets** — 47 animated containers (300 spawns), 25 real DF ammo box models/icons, dynamic intact/broken bridge geometry, and custom Panorama HUDs (`raid_shop`, `raid_inventory`, `raid_container_search`, `raid_ammo_wheel`, `raid_lobby`).

## Repository Layout

| Directory | Contents |
| --- | --- |
| `maps/spaceport/` | Spaceport map sources (`source/`, `addon/`, `models/`, `generated/`, `build/`, `releases/`), custom Panorama XML/CSS UI (`panorama/`), and static gameplay/spawn JSON specs (`data/`). |
| `scripts/` | Active Spaceport build/pack/UI scripts (`scripts/spaceport/`), modular extraction/conversion/QA templates (`scripts/*/`), and legacy pipeline scripts (`scripts/legacy-pipeline/`). |
| `tools/` | Standalone helper utilities including the C# VPK patcher (`tools/pack-replace/`) and source-sync scripts (`tools/source-sync/`). |
| `docs/` | Release notes (`docs/release-27.0/`, `docs/release-28.0/`, `docs/release-30.0/`), pipeline provenance (`docs/pipeline/`), and staging guides. |

## Prerequisites

- **Counter-Strike 2 Workshop Tools** (`resourcecompiler.exe` from Steam CS2 install)
- **Python 3.11+** (for packaging, UI generation, and RERL verification scripts)
- **.NET 10 SDK** (to build `tools/pack-replace/PackReplace.csproj`)
- **Source2Viewer-CLI** (for `--vpk_verify` post-pack validation)

## Building & Packing Spaceport

1. **Build the VPK patcher tool:**

   ```powershell
   dotnet build tools/pack-replace/PackReplace.csproj -c Release
   ```

2. **Compile updated Panorama UI files (example: Armory & Search UI):**

   ```powershell
   & "$CS2_GAME\bin\win64\resourcecompiler.exe" `
     -game "<path-to-game-single>" `
     -i "<path-to-content>\panorama\layout\custom_game\raid_shop.xml" `
        "<path-to-content>\panorama\styles\custom_game\raid_shop.css" `
        "<path-to-content>\panorama\styles\custom_game\raid_container_search.css"
   ```

3. **Pack and verify a Spaceport VPK:**

   ```powershell
   # Development build (displays kobosh_dfcs_spaceport_dev_<hash> on CS2 loading screen)
   python scripts/spaceport/pack_r30_dev_update.py --map-name kobosh_dfcs_spaceport_dev_<hash>

   # Production / Workshop build (displays kobosh_dfcs_spaceport)
   python scripts/spaceport/pack_r30_dev_update.py --map-name kobosh_dfcs_spaceport
   ```

> [!IMPORTANT]
> **Asset Rights Notice:** Original scripts, tools, Panorama UI source, and documentation in this repository are MIT-licensed. Delta Force map geometry, textures, models, icons, and derived game assets under `maps/` remain the copyright of Team Jade / TiMi Studio Group / Tencent Games and are excluded from the MIT grant. See `LICENSE` for full terms.

## Related Documentation

- [Spaceport Release 30.0 Notes](docs/release-30.0/README.md) — Current physics, container, ammo, and Armory UI architecture
- [Pipeline Overview & Provenance](docs/pipeline/README.md) — Modular extraction, conversion, and QA templates
- [Source Staging Guide](docs/source-staging.md) — How raw Source 2 assets are staged without Git LFS
- [DFCS Server Plugins (`koboshchan/dfcs`)](https://github.com/koboshchan/dfcs) — CounterStrikeSharp gameplay, inventory, ballistics, and wallet plugins
