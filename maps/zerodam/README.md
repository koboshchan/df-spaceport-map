# Zero Dam (`kobosh_dfcs_zerodam`) — Delta Force -> CS2 Source 2 Map Pipeline

Complete offline extraction, material baking, multi-slot ModelDoc compilation, native `OpenWorldFoliageAsset` decoding, VMAP assembly, and VPK packaging pipeline for Delta Force's **Zero Dam** (`Dam_Iris_Long3` + `Dam_Iris_Underground` + dynamic `WithoutEvent` / `WithEvent` dam breach states).

## Pipeline Stages

1. **`tool/Program.cs` (`ZeroDamTool.csproj`)** — CUE4Parse offline extractor for Delta Force UE4 PAKs:
   - `extract-placements`: Static meshes, override materials, gameplay interactors, containers, spawns, extractions, ziplines, landscape heightfield/CDLOD metadata, and dynamic dam breach states.
   - `extract-fix2`: Physics-grounded foliage & container Blueprint internal `SkeletalMesh` rotation/location offsets (`container_bp_offsets.json`).
   - `extract-terrain-tex`: Zero Dam `LandscapeCDLOD` 2K HD terrain albedo/normal textures (`T_Terrain_Soil_15_HD`, `T_Terrain_Gravel_16_HD`, `T_Terrain_Grass_10_HD`, `T_Terrain_Rock_05_HD`).
   - `extract-native-foliage`: Custom `OpenWorldFoliageAsset` native binary tail decoder (`57 + 4*overrides` byte group footer) recovering all `335,413` foliage instances across `744` cells (`Tree`, `Bushes`, `Grass`, `DecorationFoliage`) validated to `<= 1.27 cm` / `0.052 deg` against `SerialBodyInstances`.
2. **`build_materials.py`** — DXBC-matched UE4 -> CS2 `csgo_complex.vfx` material baker (MatBlend, BasePBR, TwoLayerDiffuse, AdvancedRockPro NAR, NRMAC, SpeedTree/Foliage `BaseColorOpacity` cutout, translucent glass, emissive pink-placeholder guard).
3. **`build_models_and_terrain.py`** — glTF2 -> Source 2 `.obj`/`.vmdl` builder with UE4 `AggGeom` physics hulls, thin-slab `PhysicsMeshFile` fallback, and 25 upright-normal CDLOD terrain chunks.
4. **`build_vmap_and_gameplay.py`** — Assembles `kobosh_dfcs_zerodam.vmap` with Spaceport R30 daylight (`sky_de_nuke`, `light_environment`, `env_combined_light_probe_volume`), `260` `light_omni2` interior lights, `126` interactive `[E]` `prop_door_rotating` doors, `111,807` native foliage placements, `1024x1024` calibrated radar overview, and `609` embedded map-agnostic `info_target` gameplay markers (`df_meta_map`, `df_spawn_*`, `df_extract_*`, `df_cnt_*`, `df_loot_*`, `df_zip_*`).
5. **`pack_zerodam_vpk.py`** — Packs all Zero Dam compiled assets, shared DFCS container/item/Panorama HUD resources, and map lumps into a verified single-file `kobosh_dfcs_zerodam.vpk` via `PackReplace` + `Source2Viewer-CLI --vpk_verify`.
