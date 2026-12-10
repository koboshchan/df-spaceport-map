"""Zero Dam visible river water (csgo_water_fancy, non-solid) + swim rects. Generated helper imported by build_models_and_terrain.py."""
import json, shutil
from pathlib import Path
import numpy as np

CONTENT = Path(r"F:\dfcs\df-zerodam-20261208\content\zerodam")
MAT_C = CONTENT / "materials" / "df_zd"

def _write_river_vmat():
    """Create bright, crisp, non-oily coastal turquoise csgo_water_fancy material for Zero Dam river."""
    src_shared = Path(r"F:\dfcs\df-spaceport-single-20261201\banner_water_work\content\bwfix\materials\df_v24\water_shared")
    dst_shared = MAT_C / "water_shared"
    dst_shared.mkdir(parents=True, exist_ok=True)
    if src_shared.is_dir():
        for fp in src_shared.iterdir():
            if fp.is_file():
                shutil.copy2(fp, dst_shared / fp.name)
    src_def_tga = src_shared.parent.parent / "default" / "default.tga"
    if src_def_tga.is_file():
        dst_def_tga = CONTENT / "materials" / "default" / "default.tga"
        dst_def_tga.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_def_tga, dst_def_tga)
    ocean_vmat = MAT_C / "mat_zd_river.vmat"
    ocean_vmat.write_text(
        '"Layer0"\n'
        '{\n'
        '\t"shader"\t"csgo_water_fancy.vfx"\n'
        '\t"DynamicShaderCompile"\t"1"\n'
        '\t"F_CAUSTICS"\t"1"\n'
        '\t"F_INTERACTION_EFFECTS"\t"1"\n'
        '\t"F_REFLECTION_TYPE"\t"2"\n'
        '\t"F_REFRACTION"\t"1"\n'
        '\t"g_bFogEnabled"\t"1"\n'
        '\t"g_bUseTriplanarCaustics"\t"0"\n'
        '\t"g_flCausticDepthFallOffDistance"\t"160"\n'
        '\t"g_flCausticSharpness"\t"1"\n'
        '\t"g_flCausticsStrength"\t"4.5"\n'
        '\t"g_flDebrisMax"\t"0"\n'
        '\t"g_flDebrisMin"\t"0"\n'
        '\t"g_flDebrisOilyness"\t"0"\n'
        '\t"g_flDebrisReflectance"\t"0"\n'
        '\t"g_flDebrisScale"\t"220"\n'
        '\t"g_flDebrisWobble"\t"0"\n'
        '\t"g_flEdgeHardness"\t"280"\n'
        '\t"g_flEdgeShapeEffect"\t"3"\n'
        '\t"g_flEnvironmentMapBrightness"\t"1.25"\n'
        '\t"g_flFoamMax"\t"0.35"\n'
        '\t"g_flFoamMin"\t"0"\n'
        '\t"g_flFoamScale"\t"140"\n'
        '\t"g_flFoamWobble"\t"1"\n'
        '\t"g_flFresnelExponent"\t"5"\n'
        '\t"g_flGlossiness"\t"1"\n'
        '\t"g_flLowEndCubeMapIntensity"\t"1.2"\n'
        '\t"g_flSkyBoxFadeRange"\t"0"\n'
        '\t"g_flSkyBoxScale"\t"16"\n'
        '\t"g_flSpecularBloomBoostStrength"\t"50"\n'
        '\t"g_flSpecularNormalMultiple"\t"1.6"\n'
        '\t"g_flSpecularPower"\t"240"\n'
        '\t"g_flSSRBoost"\t"0"\n'
        '\t"g_flSSRBoostThreshold"\t"1"\n'
        '\t"g_flSSRBrightness"\t"1.1"\n'
        '\t"g_flTexCoordRotation"\t"0"\n'
        '\t"g_flWaterDecayStrength"\t"2.2"\n'
        '\t"g_flWaterEffectDisturbanceStrength"\t"1"\n'
        '\t"g_flWaterEffectFoamStrength"\t"1"\n'
        '\t"g_flWaterEffectSiltStrength"\t"0.5"\n'
        '\t"g_flWaterMaxDepth"\t"280"\n'
        '\t"g_flWaterPlaneOffset"\t"0"\n'
        '\t"g_flWaterRoughnessMax"\t"0.85"\n'
        '\t"g_flWavesHeightOffset"\t"0"\n'
        '\t"g_flWavesNormalStrength"\t"0.85"\n'
        '\t"g_nScaleTexCoordUByModelScaleAxis"\t"0"\n'
        '\t"g_nScaleTexCoordVByModelScaleAxis"\t"0"\n'
        '\t"g_nSSRMaxForwardSteps"\t"35"\n'
        '\t"g_nTextureAddressModeU"\t"0"\n'
        '\t"g_nTextureAddressModeV"\t"0"\n'
        '\t"g_nWaveIterations"\t"3"\n'
        '\t"g_flCausticDistortion"\t"0.35"\n'
        '\t"g_flCausticShadowCutOff"\t"0.2"\n'
        '\t"g_flCausticUVScaleMultiple"\t"1.2"\n'
        '\t"g_flHighFreqWeight"\t"0.16"\n'
        '\t"g_flLowFreqWeight"\t"0.22"\n'
        '\t"g_flMedFreqWeight"\t"0.22"\n'
        '\t"g_flReflectance"\t"0.32"\n'
        '\t"g_flReflectionDistanceEffect"\t"0.25"\n'
        '\t"g_flRefractionLimit"\t"0.10"\n'
        '\t"g_flSpecularBloomBoostThreshold"\t"0.75"\n'
        '\t"g_flSSRMaxThickness"\t"2.5"\n'
        '\t"g_flSSRSampleJitter"\t"0.005"\n'
        '\t"g_flSSRStepSize"\t"0.1"\n'
        '\t"g_flUnderwaterDarkening"\t"0.28"\n'
        '\t"g_flWaterEffectCausticStrength"\t"0.7"\n'
        '\t"g_flWaterEffectsRippleStrength"\t"0.35"\n'
        '\t"g_flWaterFogShadowStrength"\t"0.4"\n'
        '\t"g_flWaterFogStrength"\t"0.28"\n'
        '\t"g_flWaterInitialDirection"\t"2.483"\n'
        '\t"g_flWaterRoughnessMin"\t"0.07"\n'
        '\t"g_flWavesNormalJitter"\t"0.10"\n'
        '\t"g_flWavesPhaseOffset"\t"0.398"\n'
        '\t"g_flWavesSharpness"\t"0.28"\n'
        '\t"g_flWavesSpeed"\t"0.42"\n'
        '\t"g_vCausticsTint"\t"[0.520000 0.720000 0.760000 1.000000]"\n'
        '\t"g_vColorTint"\t"[1.000000 1.000000 1.000000 0.000000]"\n'
        '\t"g_vDebrisTint"\t"[1.000000 1.000000 1.000000 0.000000]"\n'
        '\t"g_vFoamColor"\t"[0.900000 0.940000 0.960000 1.000000]"\n'
        '\t"g_vMapUVMax"\t"[16000.000000 16000.000000 0.000000 0.000000]"\n'
        '\t"g_vMapUVMin"\t"[-16000.000000 -16000.000000 0.000000 0.000000]"\n'
        '\t"g_vTexCoordCenter"\t"[0.500000 0.500000 0.000000 0.000000]"\n'
        '\t"g_vTexCoordOffset"\t"[0.000000 0.000000 0.000000 0.000000]"\n'
        '\t"g_vTexCoordScale"\t"[1.000000 1.000000 0.000000 0.000000]"\n'
        '\t"g_vTexCoordScrollSpeed"\t"[0.000000 0.000000 0.000000 0.000000]"\n'
        '\t"g_vWaterDecayColor"\t"[0.140000 0.340000 0.440000 1.000000]"\n'
        '\t"g_vWaterFogColor"\t"[0.090000 0.240000 0.340000 1.000000]"\n'
        '\t"g_vWaveScale"\t"[16.000000 16.000000 0.000000 0.000000]"\n'
        '\t"TextureColor"\t"[1.000000 1.000000 1.000000 0.000000]"\n'
        '\t"TextureDebris"\t"materials/df_zd/water_shared/water_debris_ancient_color_psd_32a805d0.png"\n'
        '\t"TextureDebrisNormal"\t"materials/df_zd/water_shared/water_debris_ancient_normal_psd_e1389471.png"\n'
        '\t"TextureFoam"\t"materials/df_zd/water_shared/water_foam_normal_psd_9e59106f.png"\n'
        '\t"TextureLowEndCubeMap"\t"materials/df_zd/water_shared/sky_dust_cube_pfm_22d042c9.exr"\n'
        '\t"TextureWavesNormalHeight"\t"materials/default/default.tga"\n'
        '\t"Attributes"\n\t{\n\t\t"mapbuilder.nonsolid"\t"1"\n\t\t"mapbuilder.water"\t"1"\n\t}\n'
        '\t"SystemAttributes"\n\t{\n\t\t"PhysicsSurfaceProperties"\t"water"\n\t}\n'
        '}\n',
        encoding="utf-8",
    )
    return ocean_vmat

SCALE = 0.36
OX, OY, OZ = -129600.0, -275760.0, 6120.0
WATER_CLIP = 15950.0
WATER_Z_BIAS = 0.0          # tune after first in-game look (CS2 units)
CELL = 36.0                 # 100 UE cm == 36 CS2 units (terrain heightfield spacing)

def build_river_water(EXTRACTED: Path, out_dir: Path):
    """Returns (quads, swim_rects). quads: list of (x0,x1,y0,y1,z) in CS2; swim_rects: tideprison-style dicts."""
    # 1. water tile boxes (UE -> CS2)
    ws = json.loads((EXTRACTED / "water_exports.json").read_text(encoding="utf-8"))
    streamer = next(e for e in ws if e["name"] == "WaterDataAssetsStreamer_0")
    boxes = {}
    for a in streamer["data"]["Properties"]["Assets"]:
        o, e = a["Bounds"]["Origin"], a["Bounds"]["BoxExtent"]
        if e["X"] == 0 and e["Y"] == 0:
            continue
        ya = -SCALE * (o["Y"] - e["Y"]) + OY
        yb = -SCALE * (o["Y"] + e["Y"]) + OY
        boxes[(a["ID"]["X"], a["ID"]["Y"])] = dict(
            x0=SCALE * (o["X"] - e["X"]) + OX, x1=SCALE * (o["X"] + e["X"]) + OX,
            y0=min(ya, yb), y1=max(ya, yb),
            z0=SCALE * (o["Z"] - e["Z"]) + OZ, z1=SCALE * (o["Z"] + e["Z"]) + OZ)
    # 2. terrain height grid in CS2 (same transform as build_terrain_models)
    N = int(2 * 16000 / CELL) + 1
    G = np.full((N, N), 1e9)
    for tf in sorted((EXTRACTED / "terrain_tiles").glob("*.json")):
        t = json.loads(tf.read_text(encoding="utf-8"))
        bx, by, _ = t["boundsOrigin"]
        R, C = t["rows"], t["cols"]
        H = np.asarray(t["heights"], dtype=np.float64).reshape(R, C) * float(t["geomScale"][0])
        for r in range(R):
            ix = int(round((SCALE * ((bx + 6300.0) - r * 100.0) + OX + 16000.0) / CELL))
            if not 0 <= ix < N:
                continue
            for c in range(C):
                iy = int(round((-SCALE * ((by - 6300.0) + c * 100.0) + OY + 16000.0) / CELL))
                if 0 <= iy < N:
                    G[ix, iy] = SCALE * H[r, c] + OZ
    idx = lambda v: int(round((v + 16000.0) / CELL))
    pos = lambda i: i * CELL - 16000.0
    quads, swim = [], []
    STEP = 4   # 144 u strips
    for (gx, gy), b in sorted(boxes.items()):
        z_n = b["z1"]
        south = boxes.get((gx, gy + 1))
        z_s = min(south["z1"], z_n) if south else z_n - 40.0   # surface falls toward +gy (south)
        j0, j1 = max(idx(b["y0"]), idx(-WATER_CLIP + 50)), min(idx(b["y1"]), idx(WATER_CLIP - 50))
        i0, i1 = max(idx(b["x0"]), idx(-WATER_CLIP + 50)), min(idx(b["x1"]), idx(WATER_CLIP - 50))
        n = max(1, idx(b["y1"]) - idx(b["y0"]))
        for j in range(j0, j1, STEP):
            L = z_n + (z_s - z_n) * min(1.0, (idx(b["y1"]) - j) / n) + WATER_Z_BIAS
            seg = G[i0:i1 + 1, j:j + STEP].min(axis=1)
            if seg.size == 0:
                continue
            c = int(seg.argmin())
            if seg[c] >= L:
                continue
            a = e = c
            while a - 1 >= 0 and seg[a - 1] < L: a -= 1
            while e + 1 < len(seg) and seg[e + 1] < L: e += 1
            x0, x1 = pos(i0 + a) - CELL / 2, pos(i0 + e) + CELL / 2
            y0, y1 = pos(j) - CELL / 2, pos(min(j + STEP, j1)) - CELL / 2
            if x1 - x0 < 36.0 or y1 - y0 < 36.0:
                continue
            quads.append((x0, x1, y0, y1, L))
            depth = max(64.0, L - float(seg[a:e + 1].min()) + 32.0)
            swim.append({"cx": round((x0 + x1) / 2, 2), "cy": round((y0 + y1) / 2, 2), "surface_z": round(L, 2),
                         "hx": round((x1 - x0) / 2, 2), "hy": round((y1 - y0) / 2, 2), "depth": round(depth, 1), "tag": f"river_{gx}_{gy}"})
    return quads, swim



def build(EXTRACTED: Path, TER_DIR: Path, ROOT: Path):
    """Writes vmat, obj, vmdl, swim rects. Returns (vmat_path, vmdl_path, manifest_entry)."""
    vmat = _write_river_vmat()
    quads, swim = build_river_water(EXTRACTED, TER_DIR)
    lines, vts, faces, vi = [], [], ["usemtl ocean_mat.vmat\n"], 1
    for x0, x1, y0, y1, z in quads:
        for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
            lines.append(f"v {py:.3f} {z:.3f} {px:.3f}\n")      # ModelDoc OBJ = (cs2_y, cs2_z, cs2_x)
            vts.append(f"vt {px / 512.0:.4f} {py / 512.0:.4f}\n")
        faces += [f"f {vi}/{vi} {vi+1}/{vi+1} {vi+2}/{vi+2}\n", f"f {vi}/{vi} {vi+2}/{vi+2} {vi+3}/{vi+3}\n"]
        vi += 4
    TER_DIR.mkdir(parents=True, exist_ok=True)
    obj = TER_DIR / "terrain_river_water.obj"
    obj.write_text("".join(lines) + "".join(vts) + "".join(faces), encoding="ascii")
    vmdl = TER_DIR / "terrain_river_water.vmdl"
    vmdl.write_text(
        '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:modeldoc32:version{c5dcef98-b629-46ab-88e3-a17c005c935e} -->\n'
        '{\n\trootNode =\n\t{\n\t\t_class = "RootNode"\n\t\tchildren =\n\t\t[\n'
        '\t\t\t{\n\t\t\t\t_class = "MaterialGroupList"\n\t\t\t\tchildren =\n\t\t\t\t[\n'
        '\t\t\t\t\t{\n\t\t\t\t\t\t_class = "DefaultMaterialGroup"\n'
        '\t\t\t\t\t\tremaps = [ { from = "ocean_mat.vmat" to = "materials/df_zd/mat_zd_river.vmat" }, ]\n'
        '\t\t\t\t\t\tuse_global_default = false\n\t\t\t\t\t\tglobal_default_material = ""\n'
        '\t\t\t\t\t},\n'
        '\t\t\t\t]\n\t\t\t},\n'
        '\t\t\t{\n\t\t\t\t_class = "RenderMeshList"\n\t\t\t\tchildren =\n\t\t\t\t[\n'
        '\t\t\t\t\t{\n\t\t\t\t\t\t_class = "RenderMeshFile"\n'
        '\t\t\t\t\t\tfilename = "models/df_zd_terrain/terrain_river_water.obj"\n\t\t\t\t\t\timport_scale = 1.0\n\t\t\t\t\t},\n'
        '\t\t\t\t]\n\t\t\t},\n'
        '\t\t]\n\t\tmodel_archetype = ""\n\t\tprimary_associated_entity = ""\n\t\tanim_graph_name = ""\n\t}\n}\n',
        encoding="utf-8",
    )
    (EXTRACTED / "water_swim_rects.json").write_text(json.dumps(swim, indent=2), encoding="utf-8")
    (ROOT / "gameplay").mkdir(parents=True, exist_ok=True)
    (ROOT / "gameplay" / "water_swim_rects.json").write_text(json.dumps(swim, indent=2), encoding="utf-8")
    entry = {"name": "terrain_river_water", "model": "models/df_zd_terrain/terrain_river_water.vmdl",
             "origin": [0.0, 0.0, 0.0], "tris": len(quads) * 2, "tiles": len(quads), "water": True}
    print(f"River water: {len(quads)} quads, {len(swim)} swim rects", flush=True)
    return str(vmat), str(vmdl), entry
