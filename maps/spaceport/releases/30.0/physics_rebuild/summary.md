# Delta Force Spaceport — Live UE4 Physics Collision Audit

**Source:** Direct `CUE4Parse` inspection (`EGame.GAME_DeltaForce`, 367 mounted `.pak` archives, 1,686,295 files) of every mapped `UStaticMesh` and `UBodySetup` referenced by Spaceport (`df_spaceport_release30_0.vmap`).
**Coverage:** 100.0% of `models/df_v24/m_*` (`4,706/4,706`), 100.0% of `models/df_v268/ag_m_*` (`373/373`), and 100.0% of `models/df_compact/*` (`83/83`) mapped to **4,703 unique UE4 `UStaticMesh` packages** (`4,703/4,703` audited cleanly, `0` errors).

---

## 1. Executive Answer: Are We Using Delta Force's Low-Poly Physics Meshes?

**Partially — we already use UE4 `AggGeom` on 329 props (`models/df_v268`), which saved 27.8M weighted tris, but we are NOT yet using THREE huge UE4 collision sources on `models/df_v24`:**

1. **30 MORE solid `models/df_v24` props (`2,039` solid instances)** have unused UE4 `AggGeom` (`BoxElems` / `ConvexElems`) — currently compiling full `LOD0` (`PhysicsMeshFromRender`). Switching just these 30 cuts **`7,098,614 -> 442,208` weighted tris (`-93.8%`)**.
2. **878 solid `models/df_v24` props (`6,704` solid instances)** have a **low-poly cooked PhysX triangle mesh (`CookedFormatData["PhysXPC"]` -> `NXS\x01MESH`)** smaller than `LOD0` (`<95%`), including **548 models (`5,710` instances) where `LODForCollision == 0`**! Delta Force's Tencent-UE4 cooker bakes custom decimated/low-poly complex collision tri-meshes directly into `PhysXPC` (capped ≤10k tris, often 5×–80× smaller than `LOD0`, e.g. `GroundVehicle_01`: `10,060 -> 576 tris`, `S6_Rock_04`: `13,441 -> 162 tris`, `Blackhawk1993_Body_AI_3P`: `38,020 -> 192 tris`).
3. **369 solid `models/df_v24` props (`1,057` solid instances)** have `LODForCollision > 0` (`LOD1`–`LOD5`), while CS2 currently compiles `LOD0`.
4. **1,677 solid `models/df_v24` props (`1,680` instances)** have **ZERO `AggGeom`, ZERO cooked PhysX data, and `bEnableCollision=false` on 100% of `LOD0`** (mostly 1-instance `GenDecalDir` mesh decals marked `solid != 0` in the `.vmap`).

**Bottom-Line Instance-Weighted Savings (`df_spaceport_release30_0.vmap`, solid mapped props = `3,074` unique / `27,988` instances):**

| Bucket | Solid Unique | Solid Instances | Raw LOD0 Tris (Weighted) | Current CS2 Phys Tris | Using UE4 Real Physics (AggGeom + Cooked PhysX) | Delta vs Current CS2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `models/df_v24` (currently `PhysicsMeshFromRender`) | 2,687 | 9,257 | 24,229,634 | 24,227,764 | **7,260,575** | **-16,967,189 (-70.0%)** |
| `models/df_v268` (already `PhysicsHullFile` from `AggGeom`) | 329 | 15,044 | 28,197,983 | 363,694 | 363,694 | 0 (already using `AggGeom`, -98.7% vs LOD0) |
| `models/df_compact` (currently `PhysicsHullFromRender` 24v) | 58 | 3,687 | 10,326,138 | 162,228 | 162,228 *(keep compact)* | 0 *(3 have AggGeom, 53 have cooked NXS)* |
| **Combined Total** | **3,074** | **27,988** | **62,753,755** | **24,753,686** | **7,786,497** | **-16,967,189 (-68.5% additional / -87.6% vs LOD0)** |

---

## 2. Complete UE4 Collision Breakdown (All 4,703 Spaceport `UStaticMesh` Assets)

- **Simple Collision (`UBodySetup.AggGeom`):** `535 / 4,703` (`11.4%`)
  - `BoxElems > 0`: `271`
  - `ConvexElems > 0`: `308` *(all 308 store `VertexData` only; `IndexData` is empty, hulls reconstructed via 3D ConvexHull)*
  - `SphereElems > 0`: `1` *(0 in solid Spaceport instances)*
  - `SphylElems > 0`: `0`, `TaperedCapsuleElems > 0`: `0`
- **Complex Collision / LODs:**
  - `ComplexCollisionMesh`: **`0`** (Delta Force does not use external `ComplexCollisionMesh` references)
  - `bCustomizedCollision = true`: **`0`**
  - `NavCollision`: **`0`**
  - `LODForCollision > 0`: **`692 / 4,703`** (`LOD1`: 105, `LOD2`: 311, `LOD3`: 255+, `LOD4`: 4, `LOD5`: 1)
  - `LOD0` with `bEnableCollision = false` sections: **`1,784 / 4,703`**
- **`CollisionTraceFlag` (all 4,703 unique / 3,074 solid unique / 27,988 solid instances):**
  - `UNSET_DEFAULT` (`CTF_UseDefault`): `2,421` all | `1,696` solid uniq (`2,842` inst)
  - `CTF_UseComplexAsSimple`: `1,530` all | `1,027` solid uniq (`8,874` inst)
  - `CTF_UseSimpleAndComplex`: `440` all | `313` solid uniq (`14,311` inst)
  - `CTF_UseSimpleAsComplex`: `312` all | `38` solid uniq (`1,961` inst)
- **Cooked PhysX Data (`UBodySetup.CookedFormatData["PhysXPC"]`):**
  - Present on **`2,942 / 4,703`** meshes (`1,969` contain `NXS\x01MESH` tri-mesh; `297` contain `NXS\x01CVXM` convex mesh)
  - Comparing `NXS\x01MESH` tri count vs Render LODs across all `1,969` meshes:
    - **`1,259`** custom/decimated mesh smaller than `LOD0` (not matching any exact render LOD!)
    - **`244`** match another lower render LOD (`LOD1`–`LOD5`)
    - **`212`** match `LODForCollision`
    - **`236`** match `LOD0`
    - **`18`** other/larger
- **Tencent-UE4 / Delta Force Quirks Observed:**
  - Custom `UStaticMesh` properties `ComplexCollisionMaterials_PC` (`1,698` meshes) & `ComplexCollisionMaterials` (`1,544` meshes) map complex collision faces to `PhysicalMaterial` assets (`Rock`, `Metal`, `Soil`, `Plastic`, etc.).
  - `FDeltaForceStaticMeshRenderData` includes `RayTracingLODs` (`448` meshes) and `FallbackLODs` (`448` meshes) plus custom Nanite tail data (handled by the updated 2026-12-04 `CUE4Parse.dll` build).
  - PhysX `NXS\x01MESH` (`ver=14`) blobs use standard 4-byte flags (`+16`, bit 3 = 16-bit indices), `nbVerts` (`+20`), `nbTris` (`+24`), followed directly by `float32[nbVerts*3]` vertices in exact UE4 cm space and triangle indices — 100% directly extractable!

---

## 3. Rendered 3D Comparisons (Visual LOD0 vs UE4 Physics Mesh)

All renders are saved under `F:\dfcs\df-physics-audit-20261206\renders\`:
- **Contact Sheet 1 (5 UNUSED `df_v24` props):** `F:\dfcs\df-physics-audit-20261206\renders\contact_sheet_1_unused_v24.png`
- **Contact Sheet 2 (Cover, Crates, Shelves, Rocks, Furniture):** `F:\dfcs\df-physics-audit-20261206\renders\contact_sheet_2_cover_crates_rocks.png`
- **Individual High-Res 3-Panel PNGs:**
  1. `01_driverless_van_open.png` — `SM_H_FutureTech_Vehicle_DriverlessVans_01_Open` (UNUSED `df_v24`, 13 inst): `27,160 -> 116 tris` (2 Box + 7 Convex, `-99.6%`)
  2. `02_concept_car_damage.png` — `SM_FutureTech_Vehicle_ConceptCar_01_Damage` (UNUSED `df_v24`, 11 inst): `43,281 -> 148 tris` (6 Convex, `-99.7%`)
  3. `03_ground_vehicle_cooked.png` — `SM_H_FutureTech_Vehicle_GroundVehicle_01` (UNUSED `df_v24`, 51 inst): `10,060 -> 576 tris` (Cooked PhysX `NXS_MESH`, `-94.3%`)
  4. `04_rocket_transporter.png` — `SM_H_Industrial_ISS_RocketTransporter_02` (UNUSED `df_v24`, 4 inst): `32,696 -> 262 tris` (2 Box + 13 Convex, `-99.2%`)
  5. `05_escalator.png` — `SM_H_Transport_Utility_Escalator_01` (UNUSED `df_v24`, 5 inst): `7,658 -> 208 tris` (9 Convex, `-97.3%`)
  6. `06_soundproof_wall.png` — `SM_H_Fence_SoundproofWall_03` (UNUSED `df_v24`, 10 inst): `18,018 -> 558 tris` (`LODForCollision=3`, `-96.9%`)
  7. `07_military_crate.png` — `SM_Generic_Militarybox_02` (USED `df_v268`, 6 inst): `28,426 -> 96 tris` (8 Convex, `-99.7%`)
  8. `08_metal_shelf.png` — `SM_H_FutureTech_Tools_MetalShelf_04` (USED `df_v268`, 16 inst): `1,664 -> 120 tris` (10 Box, `-92.8%`)
  9. `09_rock_cooked.png` — `SM_H_Building_Militarily_NavalBattle_S6_Rock_04` (UNUSED `df_v24`, 22 inst): `13,441 -> 162 tris` (Cooked PhysX `NXS_MESH`, `-98.8%`)
  10. `10_office_sofa.png` — `SM_M_Government_Office_Sofa_01` (USED `df_v268`, 14 inst): `4,247 -> 56 tris` (2 Box + 2 Convex, `-98.7%`)
