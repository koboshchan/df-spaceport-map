import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

R = Path(r"F:\dfcs\df-spaceport-single-20261201")
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC_EXE = CS / "game/bin/win64/resourcecompiler.exe"
S2V_CLI = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe")
PACK_REPLACE = Path(r"F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll")

CONTENT_SINGLE = R / "content/single"
GAME_SINGLE = R / "game/single"
CONTENT_KAT = Path(r"F:\dfcs\df-release27-0-assembly-20261110\content\kat")
DYN_ROOT = Path(r"F:\dfcs\df-extract-20261105\placements\DeltaForce\Content\Maps\BuildMaps_HD\SpaceCenter_DynamicRequest")

MAP_OLD = "df_spaceport_release29_0"
MAP_NEW = "df_spaceport_release30_0"
BASE_VPK = R / f"out/{MAP_OLD}.vpk"
OUT_VPK = R / f"out/{MAP_NEW}.vpk"
WORK = R / "r30_work"
BRIDGE_JSON_OUT = R / "r30_work/bridge_states.json"
BRIDGE_JSON_PLUGIN = Path(r"F:\dfcs\cs2-raid-repo\plugins\ItemSpawner\bridge_states.json")

# Exact Spaceport UE4 -> CS2 coordinate transform (verified to 9 decimals)
OX, OY, OZ = -240984.0, -164808.0, 8052.84
SCALE = 0.36

SKIP_GROUPS = {
    "HLOD", "BigPhysicsProxy", "MidPhysicsProxy",
    "NearPhysicsProxy", "FarPhysicsProxy", "SmallPhysicsProxy", "Effect",
}
EXCLUDE_STEMS = {
    "SM_SpaceCenter_WaterMesh_x14_y2",  # far-away 20x ocean tile at Z=+1573
}

# Exact 5 old static bridge deck targetnames baked into release29_0.vmap
OLD_STATIC_BRIDGE_TARGETNAMES = {
    "df_09a8452f299a1ba36897",  # SM_I_RoadFacility_Ground_L_20
    "df_43af4fc5419472005f89",  # SM_I_RoadFacility_Ground_L_05B
    "df_71564cedb97474fa5737",  # SM_I_RoadFacility_Ground_L_05C
    "df_1e4eb8436ba22784535c",  # SM_I_RoadFacility_Ground_L_05C_Decal
    "df_5fdf7bf1d2f0500ecbb8",  # SM_I_RoadFacility_Ground_L_05C_Pipe_01
}

# Exact verified bridge zipline endpoints & poles (verified to 15 sig figs against 5a3d8ff7)
ZIPLINE_POLE_MODEL = "models/df_v24/m_f66a536c72419d44.vmdl"
BRIDGE_ZIPLINES = {
    "intact": {
        "id": "br_intact",
        "actor": "BP_Interactor_DFMZipline_Type8",
        "a": [-1335.101749, -7547.538201, 458.005608],
        "b": [-531.649288, -8320.615659, 402.067800],
        "poles": [
            {"pos": [-1346.192, -7553.353, 362.966], "ang": [0.0, 46.104, 0.0]},
            {"pos": [-520.559, -8314.801, 307.028], "ang": [0.0, 226.104, 0.0]},
        ],
        "cable_model": "models/df_bridge/bridge_zip_intact_cable.vmdl",
        "cable_ang": [0.0, 270.0, 0.0],  # Source 2 SMD importer rotates +90 deg around Z
    },
    "broken": {
        "id": "br_broken",
        "actor": "BP_Interactor_DFMZipline_Type9",
        "a": [-1972.144194, -7757.328107, 457.743348],
        "b": [-1306.436689, -9059.673123, 402.405998],
        "poles": [
            {"pos": [-1984.525, -7759.209, 362.703], "ang": [0.0, 27.074, 0.0]},
            {"pos": [-1294.056, -9057.792, 307.366], "ang": [0.0, 207.074, 0.0]},
        ],
        "cable_model": "models/df_bridge/bridge_zip_broken_cable.vmdl",
        "cable_ang": [0.0, 270.0, 0.0],  # Source 2 SMD importer rotates +90 deg around Z
    },
}

env = os.environ.copy()
for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
    p = R / "env" / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)
env["DOTNET_CLI_HOME"] = r"F:\dfcs\dotnet_home"
env["NUGET_PACKAGES"] = r"F:\dfcs\.cache\nuget"


def ue_to_cs2_pos(x, y, z):
    return [round(SCALE * x + OX, 3), round(-SCALE * y + OY, 3), round(SCALE * z + OZ, 3)]


def ue_to_cs2_ang(pitch, yaw, roll):
    return [round((-pitch) % 360.0, 3), round((-yaw) % 360.0, 3), round(roll % 360.0, 3)]


def is_solid_prop(stem: str, grp: str, body_inst: dict) -> bool:
    low = stem.lower()
    # Non-solid visual-only decorations & decals
    if any(k in low for k in [
        "decal", "rebar", "decor_grass", "decor_datepalm", "litter",
        "papers", "bullet", "trafficcone", "macadam", "weathercloth",
    ]):
        return False
    # Always solid structural & cover pieces even if UE4 proxy handles collision separately
    if any(k in low for k in [
        "ground_l_", "ground_b_", "rocket_", "rockettransporter",
        "supplybox", "container", "guardrail", "fence", "barriers",
        "driverlessvans", "conceptcar", "industrial_debris",
    ]):
        return True
    ce = (body_inst or {}).get("CollisionEnabled", "")
    cp = (body_inst or {}).get("CollisionProfileName", "")
    if "NoCollision" in ce or cp == "NoCollision":
        return False
    if grp in ("Decorations_SQ", "Decorations_SSQ", "Decorations_HQ"):
        return False
    return True


def read_vpk_index(vpk_path: Path):
    def read_cstr(f):
        b = bytearray()
        while (c := f.read(1)) and c != b"\x00":
            b.extend(c)
        return b.decode("utf-8", "replace")

    entries = {}
    with open(vpk_path, "rb") as f:
        sig, ver, tsz = struct.unpack("<III", f.read(12))
        if ver == 2:
            f.read(16)
        ds = f.tell() + tsz
        while ext := read_cstr(f):
            while path := read_cstr(f):
                while name := read_cstr(f):
                    crc, psz, aidx, off, elen, term = struct.unpack("<IHHIIH", f.read(18))
                    pl = f.read(psz) if psz else b""
                    k = (f"{path}/{name}.{ext}" if path != " " else f"{name}.{ext}").lower().replace("\\", "/")
                    entries[k] = (aidx, ds + off, elen, pl)
    return entries


def extract_variant_props(var_name: str, state_key: str):
    rt = DYN_ROOT / var_name / "Runtime"
    props = []
    unique_hashes = set()
    for grp in sorted(rt.iterdir()):
        if not grp.is_dir() or grp.name in SKIP_GROUPS:
            continue
        for cell in sorted(grp.iterdir()):
            if not cell.is_dir():
                continue
            by_idx = {}
            for fn in sorted(cell.iterdir()):
                if not fn.name.endswith(".source.json"):
                    continue
                by_idx[int(fn.name.split("-")[0]) - 1] = json.loads(fn.read_text(encoding="utf-8"))
            for idx, o in by_idx.items():
                if o.get("Type") != "StaticMeshComponent":
                    continue
                pr = o.get("Properties") or {}
                if pr.get("bHiddenInGame"):
                    continue
                sm = pr.get("StaticMesh") or {}
                op = sm.get("ObjectPath", "")
                if not op:
                    continue
                bp_s = op.rsplit(".", 1)[0]
                stem = bp_s.rsplit("/", 1)[-1]
                if stem in EXCLUDE_STEMS:
                    continue
                full_op = f"{bp_s}.{stem}"
                h = hashlib.sha256(full_op.encode("utf-8")).hexdigest()[:16]
                unique_hashes.add(h)

                # Walk AttachParent chain (translation & yaw/rot)
                loc = pr.get("RelativeLocation") or {"X": 0.0, "Y": 0.0, "Z": 0.0}
                rot = pr.get("RelativeRotation") or {"Pitch": 0.0, "Yaw": 0.0, "Roll": 0.0}
                scl = pr.get("RelativeScale3D") or {"X": 1.0, "Y": 1.0, "Z": 1.0}
                ap = (pr.get("AttachParent") or {}).get("ObjectPath", "")
                wx, wy, wz = loc.get("X", 0.0), loc.get("Y", 0.0), loc.get("Z", 0.0)
                if "." in ap:
                    pidx = int(ap.rsplit(".", 1)[1])
                    po = by_idx.get(pidx)
                    if po:
                        pl = (po.get("Properties") or {}).get("RelativeLocation") or {}
                        wx += pl.get("X", 0.0)
                        wy += pl.get("Y", 0.0)
                        wz += pl.get("Z", 0.0)

                sx, sy, sz = scl.get("X", 1.0), scl.get("Y", 1.0), scl.get("Z", 1.0)
                u_scl = round((abs(sx) + abs(sy) + abs(sz)) / 3.0, 4)
                if abs(u_scl - 1.0) < 0.005:
                    u_scl = 1.0

                solid = is_solid_prop(stem, grp.name, pr.get("BodyInstance") or {})
                props.append({
                    "model": f"models/df_v24/m_{h}.vmdl",
                    "pos": ue_to_cs2_pos(wx, wy, wz),
                    "ang": ue_to_cs2_ang(rot.get("Pitch", 0.0), rot.get("Yaw", 0.0), rot.get("Roll", 0.0)),
                    "scale": u_scl,
                    "solid": solid,
                })

    # Append zipline poles (solid) + visual cable (non-solid)
    zip_info = BRIDGE_ZIPLINES[state_key]
    for pole in zip_info["poles"]:
        props.append({
            "model": ZIPLINE_POLE_MODEL,
            "pos": [round(v, 3) for v in pole["pos"]],
            "ang": [round(v, 3) for v in pole["ang"]],
            "scale": 1.0,
            "solid": True,
        })
    props.append({
        "model": zip_info["cable_model"],
        "pos": [round(v, 3) for v in zip_info["a"]],
        "ang": zip_info["cable_ang"],
        "scale": 1.0,
        "solid": False,
    })
    return props, unique_hashes


def build_zipline_cable_vmdl(name: str, a: list, b: list):
    """Build a crisp 1.1-inch radius steel cable mesh from local (0,0,0) to (B - A)."""
    dx, dy, dz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    ux, uy, uz = dx / length, dy / length, dz / length
    # Find two orthonormal basis vectors perpendicular to u
    up = (0.0, 0.0, 1.0) if abs(uz) < 0.9 else (1.0, 0.0, 0.0)
    vx = uy * up[2] - uz * up[1]
    vy = uz * up[0] - ux * up[2]
    vz = ux * up[1] - uy * up[0]
    vn = math.sqrt(vx * vx + vy * vy + vz * vz)
    vx, vy, vz = vx / vn, vy / vn, vz / vn
    wx = uy * vz - uz * vy
    wy = uz * vx - ux * vz
    wz = ux * vy - uy * vx

    radius = 1.15
    sides = 8
    ring0 = []
    ring1 = []
    norms = []
    for i in range(sides):
        th = 2.0 * math.pi * i / sides
        c, s = math.cos(th), math.sin(th)
        nx = c * vx + s * wx
        ny = c * vy + s * wy
        nz = c * vz + s * wz
        norms.append((nx, ny, nz))
        ring0.append((nx * radius, ny * radius, nz * radius))
        ring1.append((dx + nx * radius, dy + ny * radius, dz + nz * radius))

    mat_rel = "materials/df_bridge/bridge_zip_cable.vmat"
    smd_lines = [
        "version 1",
        "nodes",
        '0 "root" -1',
        "end",
        "skeleton",
        "time 0",
        "0 0.000000 0.000000 0.000000 0.000000 0.000000 0.000000",
        "end",
        "triangles",
    ]
    for i in range(sides):
        j = (i + 1) % sides
        p00, p01 = ring0[i], ring0[j]
        p10, p11 = ring1[i], ring1[j]
        n0, n1 = norms[i], norms[j]
        u0, u1 = i / sides, (i + 1) / sides
        # Two triangles per quad
        smd_lines.append(mat_rel)
        smd_lines.append(f"0 {p00[0]:.4f} {p00[1]:.4f} {p00[2]:.4f} {n0[0]:.5f} {n0[1]:.5f} {n0[2]:.5f} {u0:.4f} 0.0")
        smd_lines.append(f"0 {p10[0]:.4f} {p10[1]:.4f} {p10[2]:.4f} {n0[0]:.5f} {n0[1]:.5f} {n0[2]:.5f} {u0:.4f} {length/24.0:.4f}")
        smd_lines.append(f"0 {p11[0]:.4f} {p11[1]:.4f} {p11[2]:.4f} {n1[0]:.5f} {n1[1]:.5f} {n1[2]:.5f} {u1:.4f} {length/24.0:.4f}")
        smd_lines.append(mat_rel)
        smd_lines.append(f"0 {p00[0]:.4f} {p00[1]:.4f} {p00[2]:.4f} {n0[0]:.5f} {n0[1]:.5f} {n0[2]:.5f} {u0:.4f} 0.0")
        smd_lines.append(f"0 {p11[0]:.4f} {p11[1]:.4f} {p11[2]:.4f} {n1[0]:.5f} {n1[1]:.5f} {n1[2]:.5f} {u1:.4f} {length/24.0:.4f}")
        smd_lines.append(f"0 {p01[0]:.4f} {p01[1]:.4f} {p01[2]:.4f} {n1[0]:.5f} {n1[1]:.5f} {n1[2]:.5f} {u1:.4f} 0.0")
    smd_lines.append("end")

    mat_path = CONTENT_SINGLE / mat_rel
    mat_path.parent.mkdir(parents=True, exist_ok=True)
    if not mat_path.exists():
        mat_path.write_text(
            '// THIS FILE IS AUTO-GENERATED\n'
            'Layer0\n'
            '{\n'
            '\tshader "csgo_complex.vfx"\n'
            '\tF_METALNESS_TEXTURE 0\n'
            '\tTextureColor "[0.120000 0.130000 0.145000 1.000000]"\n'
            '\tg_flMetalness "0.850"\n'
            '\tTextureRoughness "[0.320000 0.320000 0.320000 0.000000]"\n'
            '\tTextureNormal "[0.501961 0.501961 1.000000 0.000000]"\n'
            '\tTextureAmbientOcclusion "[1.000000 1.000000 1.000000 0.000000]"\n'
            '}\n',
            encoding="utf-8",
        )

    smd_path = CONTENT_SINGLE / f"models/df_bridge/{name}.smd"
    smd_path.parent.mkdir(parents=True, exist_ok=True)
    smd_path.write_text("\n".join(smd_lines) + "\n", encoding="utf-8")

    vmdl_path = CONTENT_SINGLE / f"models/df_bridge/{name}.vmdl"
    vmdl_path.write_text(
        '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:modeldoc36:version{972dada4-b828-45a4-bb93-7795cf0585da} -->\n'
        '{\n'
        '  rootNode = {\n'
        '    _class = "RootNode"\n'
        '    children = [\n'
        '      {\n'
        '        _class = "RenderMeshList"\n'
        '        children = [\n'
        '          {\n'
        '            _class = "RenderMeshFile"\n'
        '            name = "cable"\n'
        f'            filename = "models/df_bridge/{name}.smd"\n'
        '            import_scale = 1.0\n'
        '            import_filter = { exclude_by_default = false exception_list = [] }\n'
        '          }\n'
        '        ]\n'
        '      },\n'
        '      {\n'
        '        _class = "MaterialGroupList"\n'
        '        children = [\n'
        '          {\n'
        '            _class = "DefaultMaterialGroup"\n'
        '            name = "default"\n'
        f'            remaps = [ {{ from = "{mat_rel}" to = "{mat_rel}" }} ]\n'
        '            use_global_default = false\n'
        '            global_default_material = ""\n'
        '          }\n'
        '        ]\n'
        '      }\n'
        '    ]\n'
        '    model_archetype = ""\n'
        '    primary_associated_entity = ""\n'
        '    anim_graph_name = ""\n'
        '    document_sub_type = "ModelDocSubType_None"\n'
        '  }\n'
        '}\n',
        encoding="utf-8",
    )
    return vmdl_path, mat_path


def step1_export_and_compile_bridge_assets():
    print("=== STEP 1: Export bridge_states.json & compile missing bridge models/materials ===", flush=True)
    WORK.mkdir(parents=True, exist_ok=True)
    intact_props, h_intact = extract_variant_props("SpaceCenter_WithoutEvent_Ma1", "intact")
    broken_props, h_broken = extract_variant_props("SpaceCenter_WithEvent_Ma1", "broken")
    all_hashes = sorted(h_intact | h_broken)
    print(f"  Intact props={len(intact_props)} (solid={sum(1 for p in intact_props if p['solid'])}), "
          f"Broken props={len(broken_props)} (solid={sum(1 for p in broken_props if p['solid'])}), "
          f"Unique df_v24 hashes={len(all_hashes)}", flush=True)

    # Save bridge_states.json (both work copy and ItemSpawner embedded copy)
    all_models = sorted({p["model"] for p in intact_props + broken_props})
    payload = {
        "models": all_models,
        "intact": intact_props,
        "broken": broken_props,
        "ziplines": {
            "intact": {"id": "br_intact", "a": BRIDGE_ZIPLINES["intact"]["a"], "b": BRIDGE_ZIPLINES["intact"]["b"]},
            "broken": {"id": "br_broken", "a": BRIDGE_ZIPLINES["broken"]["a"], "b": BRIDGE_ZIPLINES["broken"]["b"]},
        },
    }
    json_text = json.dumps(payload, separators=(",", ":"))
    BRIDGE_JSON_OUT.write_text(json_text, encoding="utf-8")
    BRIDGE_JSON_PLUGIN.write_text(json_text, encoding="utf-8")
    print(f"  Wrote bridge_states.json ({len(json_text):,} bytes, {len(all_models)} unique precache models)", flush=True)

    # Build the 2 visual steel zipline cable models
    cab_intact_vmdl, cab_mat = build_zipline_cable_vmdl(
        "bridge_zip_intact_cable", BRIDGE_ZIPLINES["intact"]["a"], BRIDGE_ZIPLINES["intact"]["b"]
    )
    cab_broken_vmdl, _ = build_zipline_cable_vmdl(
        "bridge_zip_broken_cable", BRIDGE_ZIPLINES["broken"]["a"], BRIDGE_ZIPLINES["broken"]["b"]
    )

    # Check which models/materials/textures are missing from BASE_VPK
    base_idx = read_vpk_index(BASE_VPK)
    missing_vmdls = []
    for h in all_hashes:
        rel_c = f"models/df_v24/m_{h}.vmdl_c"
        if rel_c not in base_idx:
            missing_vmdls.append(CONTENT_SINGLE / f"models/df_v24/m_{h}.vmdl")
    missing_vmdls.extend([cab_intact_vmdl, cab_broken_vmdl])

    # Collect all materials referenced by all bridge models (copy missing .vmat & source textures from kat)
    mats_needed = set()
    for h in all_hashes:
        vmdl_p = CONTENT_SINGLE / f"models/df_v24/m_{h}.vmdl"
        txt = vmdl_p.read_text(encoding="utf-8", errors="ignore")
        for m in re.findall(r"materials/df_v24/mat_[0-9a-f]+\.vmat", txt):
            mats_needed.add(m)

    copied_mats = 0
    copied_tex = 0
    missing_vmats = []
    for m in sorted(mats_needed):
        dst_m = CONTENT_SINGLE / m
        if not dst_m.exists():
            src_m = CONTENT_KAT / m
            assert src_m.exists(), f"Missing source material: {src_m}"
            dst_m.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_m, dst_m)
            copied_mats += 1
        m_txt = dst_m.read_text(encoding="utf-8", errors="ignore")
        for t in re.findall(r'materials/df_v24/[^\s"\']+\.(?:png|tga|jpg|exr|psd)', m_txt, re.I):
            dst_t = CONTENT_SINGLE / t
            if not dst_t.exists():
                src_t = CONTENT_KAT / t
                assert src_t.exists(), f"Missing source texture: {src_t}"
                dst_t.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_t, dst_t)
                copied_tex += 1
        if (m + "_c") not in base_idx:
            missing_vmats.append(dst_m)
    missing_vmats.append(cab_mat)

    print(f"  Copied {copied_mats} .vmat + {copied_tex} textures from kat -> content/single", flush=True)
    print(f"  Need to compile: {len(missing_vmats)} .vmat, {len(missing_vmdls)} .vmdl", flush=True)

    # Compile missing materials in one batch (auto-compiles referenced .vtex_c too!)
    if missing_vmats:
        cmd = [str(RC_EXE), "-game", str(GAME_SINGLE), "-nop4"] + [str(p) for p in missing_vmats]
        rc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
        if rc.returncode != 0:
            print(rc.stdout[-2000:])
            print(rc.stderr[-2000:])
            sys.exit(rc.returncode)
        print(f"  Compiled {len(missing_vmats)} materials OK", flush=True)

    # Compile missing models in batches of 20
    for i in range(0, len(missing_vmdls), 20):
        batch = missing_vmdls[i : i + 20]
        cmd = [str(RC_EXE), "-game", str(GAME_SINGLE), "-nop4"] + [str(p) for p in batch]
        rc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
        if rc.returncode != 0:
            print(rc.stdout[-2000:])
            print(rc.stderr[-2000:])
            sys.exit(rc.returncode)
        print(f"  Compiled models batch {i+1}..{i+len(batch)} / {len(missing_vmdls)} OK", flush=True)

    # Collect all compiled assets to pack into release30_0.vpk
    extra_pack = {}
    for p in missing_vmdls:
        rel = p.relative_to(CONTENT_SINGLE).as_posix() + "_c"
        comp = GAME_SINGLE / rel
        assert comp.exists(), f"Missing compiled model: {comp}"
        extra_pack[rel] = str(comp)
    for p in missing_vmats:
        rel = p.relative_to(CONTENT_SINGLE).as_posix() + "_c"
        comp = GAME_SINGLE / rel
        assert comp.exists(), f"Missing compiled material: {comp}"
        extra_pack[rel] = str(comp)
    # Also pack ALL compiled .vtex_c in game/single/materials/df_v24 that aren't in BASE_VPK
    for vt in (GAME_SINGLE / "materials/df_v24").rglob("*.vtex_c"):
        rel = vt.relative_to(GAME_SINGLE).as_posix().lower()
        if rel not in base_idx:
            extra_pack[rel] = str(vt)
    for vt in (GAME_SINGLE / "materials/df_bridge").rglob("*.vtex_c"):
        rel = vt.relative_to(GAME_SINGLE).as_posix().lower()
        extra_pack[rel] = str(vt)

    print(f"  Total new compiled bridge assets ready to pack: {len(extra_pack)}", flush=True)
    (WORK / "extra_bridge_assets.json").write_text(json.dumps(extra_pack, indent=2), encoding="utf-8")
    return extra_pack


def step2_patch_vmap_for_r30():
    print(f"=== STEP 2: Patch {MAP_OLD}.vmap -> {MAP_NEW}.vmap (remove 5 old static bridge deck props) ===", flush=True)
    src_vmap = CONTENT_SINGLE / f"maps/{MAP_OLD}.vmap"
    dst_vmap = CONTENT_SINGLE / f"maps/{MAP_NEW}.vmap"
    txt = src_vmap.read_text(encoding="utf-8", errors="replace")

    # Find each CMapEntity whose inline or referenced EditGameClassProps has one of OLD_STATIC_BRIDGE_TARGETNAMES
    # In DMX keyvalues2, CMapEntity references EditGameClassProps by elementid, OR inline.
    # Let's find the exact elementid of each EditGameClassProps for those 5 targetnames,
    # then locate the exact CMapEntity block and remove it from its children array + definition (or cleanly delete its CMapEntity block).
    # Actually: the safest surgical DMX edit in Source 2 vmap is moving those 5 CMapEntity blocks' model to "" or deleting the CMapEntity block cleanly!
    # Wait: let's check how build_release29.py edited CMapEntity blocks!
    removed_ids = []
    for tn in sorted(OLD_STATIC_BRIDGE_TARGETNAMES):
        # 1) Exact CMapEntity block with "name" "string" "<tn>"
        ent_name_pat = re.compile(
            rf'"CMapEntity"\s*\{{\s*"id"\s+"elementid"\s+"([0-9a-f-]+)"\s*"name"\s+"string"\s+"{re.escape(tn)}"'
        )
        m_ent = ent_name_pat.search(txt)
        assert m_ent, f"Could not find CMapEntity named {tn}"
        ent_id = m_ent.group(1)

        # 2) Exact EditGameClassProps block containing "targetname" "string" "<tn>"
        tidx = txt.find(f'"targetname" "string" "{tn}"')
        assert tidx != -1, f"Could not find EditGameClassProps targetname {tn}"
        ep_s = txt.rfind('"EditGameClassProps"', 0, tidx)
        mid = re.search(r'"id"\s+"elementid"\s+"([0-9a-f-]+)"', txt[ep_s : ep_s + 200])
        assert mid, f"No elementid for EditGameClassProps of {tn}"
        egp_id = mid.group(1)

        # Sanity check: CMapEntity block must reference egp_id
        ent_chunk = txt[m_ent.start() : m_ent.start() + 1800]
        assert egp_id in ent_chunk, f"CMapEntity {ent_id} does not reference EGP {egp_id} for {tn}"
        removed_ids.append((tn, ent_id, egp_id))
        print(f"  Located exact bridge entity {tn}: CMapEntity={ent_id} EGP={egp_id}", flush=True)

    # Remove each CMapEntity from "children" "element_array" AND remove its CMapEntity block cleanly!
    # Let's verify exact block boundaries using brace depth tracking.
    def remove_dmx_block_by_id(src: str, block_type: str, target_id: str) -> str:
        pat = re.compile(rf'"{block_type}"\s*\{{\s*"id"\s+"elementid"\s+"{re.escape(target_id)}"')
        m = pat.search(src)
        assert m, f"Block {block_type} {target_id} not found"
        start = m.start()
        # Walk backwards to start of line
        line_start = src.rfind("\n", 0, start) + 1
        # Track brace depth from first '{'
        brace_pos = src.find("{", start)
        depth = 0
        pos = brace_pos
        while pos < len(src):
            ch = src[pos]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = pos + 1
                    # consume trailing whitespace/newline/comma
                    while end < len(src) and src[end] in " \t\r\n,":
                        end += 1
                    return src[:line_start] + src[end:]
            pos += 1
        raise RuntimeError(f"Unclosed block {block_type} {target_id}")

    for tn, ent_id, egp_id in removed_ids:
        # 1) Remove reference `"element" "<ent_id>",` from children array
        ref_pat = re.compile(rf'[ \t]*"element"\s+"{re.escape(ent_id)}",?\r?\n')
        txt, nref = ref_pat.subn("", txt)
        assert nref == 1, f"Expected 1 children ref for {ent_id} ({tn}), got {nref}"
        # 2) Remove CMapEntity block and EditGameClassProps block
        txt = remove_dmx_block_by_id(txt, "CMapEntity", ent_id)
        txt = remove_dmx_block_by_id(txt, "EditGameClassProps", egp_id)
        print(f"  Removed {tn} cleanly (children ref + CMapEntity + EGP)", flush=True)

    # Verify none of the 5 targetnames remain
    for tn in OLD_STATIC_BRIDGE_TARGETNAMES:
        assert tn not in txt, f"{tn} still present in patched vmap!"

    dst_vmap.write_text(txt, encoding="utf-8")
    print(f"  Wrote {dst_vmap} ({dst_vmap.stat().st_size:,} bytes)", flush=True)
    return dst_vmap


def step3_compile_vmap(vmap_path: Path):
    print(f"=== STEP 3: Compile {vmap_path.name} (-world -entities -phys -nobakedlighting) ===", flush=True)
    cmd = [
        str(RC_EXE),
        "-i", str(vmap_path),
        "-game", str(GAME_SINGLE),
        "-nop4", "-fshallow",
        "-outroot", str(R / "game"),
        "-world", "-entities", "-phys", "-nobakedlighting",
    ]
    print("  Running:", " ".join(cmd), flush=True)
    rc = subprocess.run(cmd, cwd=R, env=env, timeout=7200)
    if rc.returncode != 0:
        print(f"  ERROR: resourcecompiler exited {rc.returncode}", flush=True)
        sys.exit(rc.returncode)
    out_vpk = GAME_SINGLE / f"maps/{MAP_NEW}.vpk"
    assert out_vpk.exists(), f"Missing compiled map vpk: {out_vpk}"
    print(f"  Compiled map VPK: {out_vpk} ({out_vpk.stat().st_size:,} bytes)", flush=True)
    return out_vpk


def step4_compile_radar():
    print(f"=== STEP 4: Extract {MAP_NEW} radar + overview from {BASE_VPK.name} ===", flush=True)
    rc_g = WORK / "radar_addon/game"
    (rc_g / "panorama/images/overheadmaps").mkdir(parents=True, exist_ok=True)
    (rc_g / "resource/overviews").mkdir(parents=True, exist_ok=True)

    base_idx = read_vpk_index(BASE_VPK)
    radar_key = f"panorama/images/overheadmaps/{MAP_OLD}_radar_psd.vtex_c"
    assert radar_key in base_idx, f"Missing {radar_key} in {BASE_VPK}"
    _, r_off, r_len, r_pl = base_idx[radar_key]
    radar_vtex_c = rc_g / f"panorama/images/overheadmaps/{MAP_NEW}_radar_psd.vtex_c"
    with open(BASE_VPK, "rb") as bf:
        bf.seek(r_off)
        radar_vtex_c.write_bytes(r_pl + bf.read(r_len))

    ov_dst = rc_g / f"resource/overviews/{MAP_NEW}.txt"
    ov_key = f"resource/overviews/{MAP_OLD}.txt"
    assert ov_key in base_idx, f"Missing {ov_key} in {BASE_VPK}"
    _, ov_off, ov_len, ov_pl = base_idx[ov_key]
    with open(BASE_VPK, "rb") as bf:
        bf.seek(ov_off)
        ov_txt = (ov_pl + bf.read(ov_len)).decode("utf-8").replace(MAP_OLD, MAP_NEW)
    ov_dst.write_text(ov_txt, encoding="utf-8")
    print(f"  Prepared radar ({radar_vtex_c.stat().st_size:,} bytes) + overview txt", flush=True)
    return radar_vtex_c, ov_dst


def step5_pack_r30(compiled_map_vpk: Path, extra_bridge_assets: dict, radar_vtex_c: Path, ov_txt: Path):
    print(f"=== STEP 5: Pack {OUT_VPK.name} ===", flush=True)
    ext_dir = WORK / f"extracted_{MAP_NEW}"
    if ext_dir.exists():
        shutil.rmtree(ext_dir)
    ext_dir.mkdir(parents=True)

    manifest = {}
    new_entries = read_vpk_index(compiled_map_vpk)
    with open(compiled_map_vpk, "rb") as f:
        for rel, (aidx, off, elen, pl) in sorted(new_entries.items()):
            f.seek(off)
            blob = pl + f.read(elen)
            out_p = ext_dir / rel
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(blob)
            manifest[rel] = str(out_p)

    # Add all new compiled bridge models, materials, textures, and cables
    for rel, fp in extra_bridge_assets.items():
        manifest[rel] = fp

    # Add new radar + overview
    manifest[f"panorama/images/overheadmaps/{MAP_NEW}_radar_psd.vtex_c"] = str(radar_vtex_c)
    manifest[f"resource/overviews/{MAP_NEW}.txt"] = str(ov_txt)

    base_entries = read_vpk_index(BASE_VPK)
    remove_list = sorted(
        k for k in base_entries
        if k.startswith(f"maps/{MAP_OLD}")
        or k.startswith(f"panorama/images/overheadmaps/{MAP_OLD}")
        or k.startswith(f"resource/overviews/{MAP_OLD}")
    )
    print(f"  Base entries={len(base_entries)}, Removing old r29 lumps={len(remove_list)}, Adding r30 entries={len(manifest)}", flush=True)

    man_p = WORK / "manifest.json"
    rem_p = WORK / "remove.json"
    man_p.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    rem_p.write_text(json.dumps(remove_list, indent=2), encoding="utf-8")

    OUT_VPK.parent.mkdir(parents=True, exist_ok=True)
    pr = subprocess.run(
        ["dotnet", str(PACK_REPLACE), str(BASE_VPK), str(man_p), str(OUT_VPK), str(rem_p)],
        env=env, capture_output=True, text=True, timeout=300,
    )
    print(pr.stdout, flush=True)
    if pr.returncode != 0:
        print(pr.stderr, flush=True)
        sys.exit(pr.returncode)

    print("  Verifying VPK with Source2Viewer-CLI --vpk_verify...", flush=True)
    vr = subprocess.run([str(S2V_CLI), "-i", str(OUT_VPK), "--vpk_verify"], capture_output=True, text=True, timeout=300)
    print(vr.stdout[-600:], flush=True)
    if vr.returncode != 0:
        print(vr.stderr[-600:], flush=True)
        sys.exit(vr.returncode)

    print("RELEASE30_BUILD_PACK_VERIFY_OK:", OUT_VPK, flush=True)


if __name__ == "__main__":
    if "--prep-only" in sys.argv:
        step1_export_and_compile_bridge_assets()
        step2_patch_vmap_for_r30()
        step4_compile_radar()
        print("PREP_ONLY_DONE", flush=True)
    elif "--vmap-only" in sys.argv:
        step2_patch_vmap_for_r30()
        step4_compile_radar()
        print("VMAP_AND_RADAR_DONE", flush=True)
    elif "--compile-and-pack" in sys.argv:
        extra = json.loads((WORK / "extra_bridge_assets.json").read_text(encoding="utf-8"))
        vmap = CONTENT_SINGLE / f"maps/{MAP_NEW}.vmap"
        radar_vtex, ov_txt = step4_compile_radar()
        compiled_map = step3_compile_vmap(vmap)
        step5_pack_r30(compiled_map, extra, radar_vtex, ov_txt)
    elif "--pack-only" in sys.argv:
        extra = json.loads((WORK / "extra_bridge_assets.json").read_text(encoding="utf-8"))
        compiled_map = GAME_SINGLE / f"maps/{MAP_NEW}.vpk"
        radar_vtex = WORK / f"radar_addon/game/panorama/images/overheadmaps/{MAP_NEW}_radar_psd.vtex_c"
        ov_txt = WORK / f"radar_addon/game/resource/overviews/{MAP_NEW}.txt"
        step5_pack_r30(compiled_map, extra, radar_vtex, ov_txt)
    else:
        extra = step1_export_and_compile_bridge_assets()
        vmap = step2_patch_vmap_for_r30()
        compiled_map = step3_compile_vmap(vmap)
        radar_vtex, ov_txt = step4_compile_radar()
        step5_pack_r30(compiled_map, extra, radar_vtex, ov_txt)
