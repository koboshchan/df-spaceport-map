# DF Spaceport Release 27.0 (`df_spaceport_release27_0`, 2026-12-01)

Complete Spaceport map compaction, breakable glass, decoded SM5 layered materials, re-exported Red (Tier 6) 3D loot shaders, bind-free Dual Primary, and 6-operator abilities for CS2 `1.42.0.1` / CounterStrikeSharp `v1.0.381`.

## Summary of Changes

### 1. Physics Compaction & 466 Breakable Windows (`build_compact_spaceport.py`)
- **`df_spaceport_release27_0_part0` `world_physics.vmdl_c`**: `334.28 MB -> 114.19 MB` (**−65.8%**)
- **`df_spaceport_release27_0_part1` `world_physics.vmdl_c`**: `417.74 MB -> 154.75 MB` (**−63.0%**)
- **Total `world_physics.vmdl_c`**: `752.02 MB -> 268.94 MB` (**−64.2%**, 483 MB removed)
- `11,318` prop instances swapped to convex hulls (`models/df_compact/*`), `4,355` decorative props set non-solid, and `466` Spaceport flat window placements converted to Voronoi breakable glass (`prop_physics`, `models/df_glass/*`).

### 2. All 517 Spaceport Layered Materials (`M_MatBlend_*`) (`bake_spaceport_517.py`)
- Resolved `517/517` `M_MatBlend_*` materials directly from Delta Force pak parent chains via `MatResolver` (`220` `Props_Master`, `203` `Ground_Master`, `89` `Structures_Master`, `4` `ThreeGround_Master`, `1` `Structures_SK_Master`).
- Applied verified SM5 DXBC heightblend + BaseColorScaler + Layer01/02 Tint + UseOverlay + MRA + RNM normal math.
- Fixed UV3 macro `BlendMask` blotching on tiled UV0 `Structures_Master` / `Ground_Master` materials by evaluating seamless tiled UV0 heightblends weighted by each material's spatial mean mask.
- Compiled `517` `materials/df_v24/mat_*.vmat_c` + `1,551` `.vtex_c` (`2,068` compiled, `0 failed`, `331.9 MB` at `512` Albedo/Normal + `256` Rough/Metal/AO).

### 3. Re-exported Red (Tier 6) 3D Loot Models & Shaders (`reexport_red_items.py`)
- Replaced broken constant-roughness / zero-metal / zero-emissive / opaque `df_items_v1` materials across **198 Red models + 214 shaders** (`0 failed`, `175.5 MB` at `512/256`):
  - `189` full-PBR `csgo_complex.vfx` (`166` with real `NRMMap.A`/`MRAMap.R` metalness, `135` with real `EmissiveMap` self-illum, `3` alpha-masked).
  - `12` refractive `csgo_glass.vfx` (watch domes, UAV lenses, reactor tubes, optics).
  - `11` native CS2 GPU-iridescent `csgo_weapon.vfx` (`F_IRIDESCENCE 1`): all **10 `炫彩` items** tuned to pearl-white pastel iridescence (`g_flPearlescentScale 1.25`) + **海洋之泪** rebuilt from `T_Com_Space01` nebula and `T_Com_Glitter02_Normal_TGA` alpha micro-glitter (`materials/seatear_normalshader_v3/pearl.vmat_c` & `m_458460c2ceffe072d207c8df.vmat_c`).
  - Exported **至纯源石** (`i_originiums_1252.vmdl`) and linked **纯净人工晶簇** (`15090910087`) to `hoa_glass_control.vmdl` (shared `M_Diamond` mesh with **非洲之心**); excluded non-usable `门禁卡包` (`11120000002–4`).
- Unlocked **14** previously quarantined items in `item-vmdl-manifest.json` (`648` ready items total).

### 4. Atomic Packaging (`pack_reds_and_layered.py` + `PackReplace`)
- Pruned `386` orphaned legacy Red item textures (`388.5 MB`) and packed `3,265` updated entries (`1,197` Red + `2,068` Layered517) into `df_spaceport_release27_0.vpk` while preserving all `build12` Panorama UI + ExtractHud + compacted/glass models.
- Verified VPK hashes (`df_spaceport_release27_0.vpk`: `1,983,950,606` bytes / `1,892.0 MB`, `14,351` entries, `sha256=48ea2e68d80209b3f66e540a2127a02d4594dc1518a159b57e80b3c270eb61ae`).

### 5. CS2 `1.42.0.1` Plugins (`source-tools/releases/27.0/plugins/`)
- **`ItemSpawner v0.9.2-dualprimary-nobind-blockbag`**: Update-proof, zero-binary-hook, bind-free Dual Primary (auto-stows 2nd rifle with clip+reserve ammo; swap via double-tap `F`, `X`/`Z`/`C` radio keys, `!inv` Block Backpack GUI click, or `css_swap`).
- **`DeltaOps v1.4.0-spaceport-14201`**: 6 Delta Force operators (`红狼 D-Wolf`, `蜂医 Stinger`, `露娜 Luna`, `威龙 Vyron`, `骇爪 Hackclaw`, `牧羊人 Shepherd`) updated for CS2 `1.42.0.1` (`point_hurt` damage with zero hardcoded offsets, bind-free `T` / Middle-Mouse triggers + `!v`/`!x`, FFA `mp_teammates_are_enemies` & Raid `200 HP` safe).

## Release 27.0 Hotfixes (2026-12-01)
- **Fixed `scenesystem.dll+0x77936` client crash**: Converted all `115` `csgo_static_overlay.vfx` materials (`8,051` prop instances across `part0` + `part1`) to `csgo_complex.vfx` (`F_ALPHA_TEST 1`, `F_DO_NOT_CAST_SHADOWS 1`), eliminating overlay constant-buffer overflow (`0` `csgo_static_overlay.vfx` remaining, `df_spaceport_release27_0.vpk` `sha256=975b29b0640b8839604eddb6135d4d6482ef59897cac1cc4fccdc6a92c495969`).
- **`DeltaOps v2.0.0-spaceport-en`**: Rewritten in English for 4 operators (D-Wolf, Stinger, Luna, Vyron; Hackclaw & Shepherd removed), single active ability on Middle Mouse (`player_ping`), zero chat messages, no startup selection popup, using official Delta Force `SlotCharing.uasset` (`GamePlayMode_SOL`) cooldowns & gadget refresh timers.
