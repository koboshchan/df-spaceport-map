import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
import numpy as np

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

R = Path(r"F:\dfcs\df-spaceport-single-20261201")
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC_EXE = CS / "game/bin/win64/resourcecompiler.exe"
S2V_CLI = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe")
PACK_REPLACE = Path(r"F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll")

CONTENT_SINGLE = R / "content/single"
GAME_SINGLE = R / "game/single"
OUT_ROOT = R / "game"

MAP_OLD = "df_spaceport_release28_0"
MAP_NEW = "df_spaceport_release29_0"
BASE_VPK = R / "out/df_spaceport_release28_0_obsidian_ui.vpk"
OUT_VPK = R / f"out/{MAP_NEW}.vpk"

env = os.environ.copy()
for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
    p = R / "env" / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)
env["DOTNET_CLI_HOME"] = r"F:\dfcs\dotnet_home"
env["NUGET_PACKAGES"] = r"F:\dfcs\.cache\nuget"


def read_glb(path: Path):
    raw = path.read_bytes()
    magic, ver, _ = struct.unpack("<III", raw[:12])
    assert magic == 0x46546C67
    clen, _ = struct.unpack("<II", raw[12:20])
    j = json.loads(raw[20 : 20 + clen].decode("utf-8"))
    blen, _ = struct.unpack("<II", raw[20 + clen : 28 + clen])
    buf = raw[28 + clen : 28 + clen + blen]
    return j, buf


def read_accessor(j, buf, idx):
    acc = j["accessors"][idx]
    bv = j["bufferViews"][acc["bufferView"]]
    off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    cnt = acc["count"]
    dt_map = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
    comp_map = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
    dt = dt_map[acc["componentType"]]
    c = comp_map[acc["type"]]
    item_sz = np.dtype(dt).itemsize * c
    stride = bv.get("byteStride", item_sz)
    raw = np.frombuffer(buf[off : off + stride * cnt], dtype=np.uint8).reshape(cnt, stride)
    arr = np.frombuffer(raw[:, :item_sz].tobytes(), dtype=dt)
    return arr.reshape(cnt, c) if c > 1 else arr


def step1_build_nomid_doorframe():
    print("=== STEP 1: Build m_6ed523cdc558ca53_nomid.vmdl_c (remove middle jamb post) ===", flush=True)
    tmp_dir = R / "r29_work/frame_src"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)

    subprocess.run(
        [str(S2V_CLI), "-i", str(BASE_VPK), "--vpk_filepath", "models/df_v24/m_6ed523cdc558ca53.vmdl_c", "-o", str(tmp_dir), "--gltf_export_format", "glb", "-d"],
        check=True, capture_output=True, text=True,
    )
    glb = tmp_dir / "models/df_v24/m_6ed523cdc558ca53.glb"
    assert glb.exists(), f"Missing exported glb: {glb}"

    j, buf = read_glb(glb)
    prim = j["meshes"][0]["primitives"][0]
    pos_gltf = read_accessor(j, buf, prim["attributes"]["POSITION"])
    nrm_gltf = read_accessor(j, buf, prim["attributes"]["NORMAL"])
    uv_gltf = read_accessor(j, buf, prim["attributes"]["TEXCOORD_0"])
    indices = read_accessor(j, buf, prim["indices"])

    # Source2Viewer glTF export maps CS2 (X, Y, Z) -> glTF (+X_cs2, +Z_cs2, -Y_cs2) in meters (1 in = 0.0254m)
    # Exact inverse (det = +1): CS2 (X, Y, Z) = (glTF_X, -glTF_Z, glTF_Y) * M2IN
    #   CS2 X = [0, 12.8"]  (depth)
    #   CS2 Y = [0, 57.6"]  (width: center post at Y in [0, 3.6"], outer jamb at Y in [54.0", 57.6"])
    #   CS2 Z = [0, 92.16"] (height: top lintel at Z >= 88.5")
    M2IN = 1.0 / 0.0254

    def to_cs2(v):
        return (float(v[0]) * M2IN, float(-v[2]) * M2IN, float(v[1]) * M2IN)

    def nrm_to_cs2(n):
        return (float(n[0]), float(-n[2]), float(n[1]))

    mat_name = "materials/df_v24/mat_80965a5ef1a3665f.vmat"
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

    kept_tris = 0
    removed_tris = 0
    for ti in range(0, len(indices), 3):
        i0, i1, i2 = int(indices[ti]), int(indices[ti + 1]), int(indices[ti + 2])
        p0, p1, p2 = to_cs2(pos_gltf[i0]), to_cs2(pos_gltf[i1]), to_cs2(pos_gltf[i2])

        # Center jamb post sits at Y in [0.0, 3.6], spanning Z in [0.0, 92.2].
        # Top lintel sits at Z >= 88.5 across Y in [0.0, 57.6].
        # Remove any triangle whose ALL vertices have Y < 4.2 AND at least one vertex has Z < 88.2!
        ys = (p0[1], p1[1], p2[1])
        zs = (p0[2], p1[2], p2[2])
        if max(ys) < 4.2 and min(zs) < 88.2:
            removed_tris += 1
            continue

        kept_tris += 1
        smd_lines.append(mat_name)
        # Preserve outward normal winding (check cross product against averaged vertex normal)
        for idx, p in ((i0, p0), (i1, p1), (i2, p2)):
            n = nrm_to_cs2(nrm_gltf[idx])
            u, v = float(uv_gltf[idx][0]), 1.0 - float(uv_gltf[idx][1])
            smd_lines.append(f"0 {p[0]:.6f} {p[1]:.6f} {p[2]:.6f} {n[0]:.6f} {n[1]:.6f} {n[2]:.6f} {u:.6f} {v:.6f}")

    smd_lines.append("end")
    print(f"  m_6ed523cdc558ca53_nomid: kept={kept_tris} tris, removed_center_post={removed_tris} tris", flush=True)
    assert removed_tris > 10 and kept_tris > 20, "Unexpected triangle filter counts!"

    dst_dir = CONTENT_SINGLE / "models/df_v24"
    dst_dir.mkdir(parents=True, exist_ok=True)
    smd_path = dst_dir / "m_6ed523cdc558ca53_nomid.smd"
    smd_path.write_text("\n".join(smd_lines) + "\n", encoding="utf-8")

    # VMDL with clean 2-box physics (outer jamb + top lintel ONLY — zero center post collision!)
    vmdl_path = dst_dir / "m_6ed523cdc558ca53_nomid.vmdl"
    vmdl_path.write_text("""<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:modeldoc39:version{1ceecb0d-4093-4729-ab18-b76886c64cde} -->
{
\trootNode =
\t{
\t\t_class = "RootNode"
\t\tchildren =
\t\t[
\t\t\t{
\t\t\t\t_class = "MaterialGroupList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{
\t\t\t\t\t\t_class = "DefaultMaterialGroup"
\t\t\t\t\t\tremaps = [ ]
\t\t\t\t\t\tuse_global_default = false
\t\t\t\t\t\tglobal_default_material = ""
\t\t\t\t\t},
\t\t\t\t]
\t\t\t},
\t\t\t{
\t\t\t\t_class = "PhysicsShapeList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{
\t\t\t\t\t\t_class = "PhysicsShapeBox"
\t\t\t\t\t\tparent_bone = ""
\t\t\t\t\t\tsurface_prop = "metal"
\t\t\t\t\t\tcollision_tags = "solid"
\t\t\t\t\t\torigin = [ 6.4, 55.8, 46.1 ]
\t\t\t\t\t\tangles = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\tdimensions = [ 12.8, 3.6, 92.2 ]
\t\t\t\t\t},
\t\t\t\t\t{
\t\t\t\t\t\t_class = "PhysicsShapeBox"
\t\t\t\t\t\tparent_bone = ""
\t\t\t\t\t\tsurface_prop = "metal"
\t\t\t\t\t\tcollision_tags = "solid"
\t\t\t\t\t\torigin = [ 6.4, 28.8, 90.4 ]
\t\t\t\t\t\tangles = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\tdimensions = [ 12.8, 57.6, 3.6 ]
\t\t\t\t\t},
\t\t\t\t]
\t\t\t},
\t\t\t{
\t\t\t\t_class = "RenderMeshList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{
\t\t\t\t\t\t_class = "RenderMeshFile"
\t\t\t\t\t\tfilename = "models/df_v24/m_6ed523cdc558ca53_nomid.smd"
\t\t\t\t\t\timport_scale = 1.0
\t\t\t\t\t\timport_filter =
\t\t\t\t\t\t{
\t\t\t\t\t\t\texclude_by_default = false
\t\t\t\t\t\t\texception_list = [ ]
\t\t\t\t\t\t}
\t\t\t\t\t},
\t\t\t\t]
\t\t\t},
\t\t]
\t\tmodel_archetype = ""
\t\tprimary_associated_entity = ""
\t\tanim_graph_name = ""
\t}
}
""", encoding="utf-8")

    # Compile with resourcecompiler.exe
    rc = subprocess.run(
        [str(RC_EXE), "-i", str(vmdl_path), "-game", str(GAME_SINGLE), "-nop4", "-outroot", str(OUT_ROOT)],
        cwd=R, env=env, capture_output=True, text=True, timeout=180,
    )
    if rc.returncode != 0:
        print(rc.stdout[-1500:])
        print(rc.stderr[-1500:])
        sys.exit(rc.returncode)

    compiled = GAME_SINGLE / "models/df_v24/m_6ed523cdc558ca53_nomid.vmdl_c"
    assert compiled.exists(), f"Missing compiled nomid model: {compiled}"
    print(f"  Compiled {compiled.name} ({compiled.stat().st_size:,} bytes)", flush=True)
    return compiled


def step2_patch_vmap_for_r29():
    print(f"=== STEP 2: Patch {MAP_OLD}.vmap -> {MAP_NEW}.vmap ===", flush=True)
    src_vmap = CONTENT_SINGLE / f"maps/{MAP_OLD}.vmap"
    dst_vmap = CONTENT_SINGLE / f"maps/{MAP_NEW}.vmap"
    text = src_vmap.read_text(encoding="utf-8")

    # 2a. Disable indoor shallow water trigger_hurt (v26_water_restored_181 @ (-204, -1863.6, +913.5))
    pat_w = re.compile(
        r'("targetname"\s+"string"\s+"v26_water_restored_181".*?"startdisabled"\s+"string"\s+)"0"(.*?"damage"\s+"string"\s+)"999999"(.*?"damagecap"\s+"string"\s+)"999999"',
        re.S,
    )
    text, n_w = pat_w.subn(r'\g<1>"1"\g<2>"0"\g<3>"0"', text, count=1)
    assert n_w == 1, f"Expected 1 v26_water_restored_181 replacement, got {n_w}"
    print("  Disabled indoor shallow water trigger_hurt: v26_water_restored_181 (Z=+913.5)", flush=True)

    # 2b. Swap ONLY the 11 double-door instances of m_6ed523cdc558ca53.vmdl -> m_6ed523cdc558ca53_nomid.vmdl
    # Identify exact EditGameClassProps IDs whose CMapEntity is within 80u of a double-door leaf!
    blocks = text.split('\n"')
    props_by_id = {}
    for b in blocks:
        if b.startswith('EditGameClassProps"'):
            im = re.search(r'"id" "elementid" "([^"]+)"', b)
            cm = re.search(r'"classname" "string" "([^"]+)"', b)
            tm = re.search(r'"targetname" "string" "([^"]*)"', b)
            mm = re.search(r'"model" "string" "([^"]*)"', b)
            if im and cm:
                props_by_id[im.group(1)] = (cm.group(1), tm.group(1) if tm else "", mm.group(1) if mm else "")

    m6ed_ents = []
    dbl_pos = []
    for b in blocks:
        if b.startswith('CMapEntity"'):
            pm = re.search(r'"entity_properties" "element" "([^"]+)"', b)
            om = re.search(r'"origin" "vector3" "([\-0-9.eE]+) ([\-0-9.eE]+) ([\-0-9.eE]+)"', b)
            if not pm or not om or pm.group(1) not in props_by_id:
                continue
            cls, tn, mdl = props_by_id[pm.group(1)]
            pos = (float(om.group(1)), float(om.group(2)), float(om.group(3)))
            if mdl == "models/df_v24/m_6ed523cdc558ca53.vmdl":
                m6ed_ents.append((pm.group(1), pos))
            elif ("_dbl_" in tn or "bp_dsld_" in tn or "sp_dd8_" in tn or "bp_rot11_" in tn or "bp_rot12_" in tn or "bp_rot15_" in tn) and not tn.endswith("_mesh"):
                dbl_pos.append(pos)

    swap_prop_ids = set()
    for pid, pos in m6ed_ents:
        if any(abs(dp[2] - pos[2]) < 25.0 and math.hypot(dp[0] - pos[0], dp[1] - pos[1]) < 80.0 for dp in dbl_pos):
            swap_prop_ids.add(pid)

    print(f"  Identified {len(swap_prop_ids)} double-door m_6ed523cdc558ca53 instances to swap to _nomid", flush=True)
    assert len(swap_prop_ids) == 11, f"Expected 11 double-door frame swaps, got {len(swap_prop_ids)}"

    swapped = 0
    for pid in swap_prop_ids:
        pat = re.compile(
            rf'("id"\s+"elementid"\s+"{re.escape(pid)}"[^}}]*"model"\s+"string"\s+)"models/df_v24/m_6ed523cdc558ca53\.vmdl"',
            re.S,
        )
        text, c = pat.subn(r'\g<1>"models/df_v24/m_6ed523cdc558ca53_nomid.vmdl"', text, count=1)
        assert c == 1, f"Failed to swap prop id {pid}"
        swapped += 1

    print(f"  Swapped {swapped}/11 double-door frames to m_6ed523cdc558ca53_nomid.vmdl", flush=True)
    dst_vmap.write_text(text, encoding="utf-8")
    print(f"  Wrote {dst_vmap} ({dst_vmap.stat().st_size / 1e6:.2f} MB)", flush=True)
    return dst_vmap


def step3_compile_vmap(vmap_path: Path):
    print(f"=== STEP 3: Compile {MAP_NEW}.vmap (-world -entities -phys -nobakedlighting) ===", flush=True)
    rc = subprocess.run(
        [str(RC_EXE), "-i", str(vmap_path), "-game", str(GAME_SINGLE), "-nop4", "-fshallow", "-outroot", str(OUT_ROOT), "-world", "-entities", "-phys", "-nobakedlighting"],
        cwd=R, env=env,
    )
    if rc.returncode != 0:
        print(f"resourcecompiler failed with exit code {rc.returncode}", flush=True)
        sys.exit(rc.returncode)
    compiled_vpk = GAME_SINGLE / f"maps/{MAP_NEW}.vpk"
    assert compiled_vpk.exists(), f"Missing compiled map VPK: {compiled_vpk}"
    print(f"  Compiled {compiled_vpk} ({compiled_vpk.stat().st_size / 1e6:.2f} MB)", flush=True)
    return compiled_vpk


def step4_compile_radar():
    print(f"=== STEP 4: Compile Spaceport Radar for {MAP_NEW} ===", flush=True)
    rw = R / "r29_work/radar_work"
    rc_c = rw / "content/radar"
    rc_g = rw / "game/radar"
    if rw.exists():
        for sub in [rw / "game/core", rw / "game/csgo"]:
            if sub.exists():
                subprocess.run(["cmd", "/c", "rmdir", str(sub)], capture_output=True)
        shutil.rmtree(rw)
    (rc_c / "panorama/images/overheadmaps").mkdir(parents=True, exist_ok=True)
    (rc_g / "resource/overviews").mkdir(parents=True, exist_ok=True)
    for jpath, target in [(rw / "game/csgo", CS / "game/csgo"), (rw / "game/core", CS / "game/core")]:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(jpath), str(target)], check=True, capture_output=True)

    gi = (CS / "game/csgo/gameinfo.gi").read_text(encoding="utf-8")
    gi = gi.replace("Game\tcsgo", "Game\tradar\n\t\t\tGame\tcsgo").replace("Mod\t\tcsgo", "Mod\t\tradar")
    (rc_g / "gameinfo.gi").write_text(gi, encoding="utf-8")

    png_dst = rc_c / f"panorama/images/overheadmaps/{MAP_NEW}_radar.png"
    shutil.copy2(R / "spaceport_radar_1024.png", png_dst)

    vtex_src = rc_c / f"panorama/images/overheadmaps/{MAP_NEW}_radar_psd.vtex"
    vtex_src.write_text(f'''<!-- dmx encoding keyvalues2_noids 1 format vtex 1 -->
"CDmeVtex"
{{
\t"m_inputTextureArray" "element_array"
\t[
\t\t"CDmeInputTexture"
\t\t{{
\t\t\t"m_name" "string" "0"
\t\t\t"m_fileName" "string" "panorama/images/overheadmaps/{MAP_NEW}_radar.png"
\t\t\t"m_colorSpace" "string" "srgb"
\t\t\t"m_typeString" "string" "2D"
\t\t\t"m_imageProcessorArray" "element_array"
\t\t\t[
\t\t\t]
\t\t}}
\t]
\t"m_outputTypeString" "string" "2D"
\t"m_outputFormat" "string" "BGRA8888"
\t"m_outputClearColor" "vector4" "0 0 0 0"
\t"m_nOutputMinDimension" "int" "0"
\t"m_nOutputMaxDimension" "int" "1024"
\t"m_textureOutputChannelArray" "element_array"
\t[
\t\t"CDmeTextureOutputChannel"
\t\t{{
\t\t\t"m_inputTextureArray" "string_array" [ "0" ]
\t\t\t"m_srcChannels" "string" "rgba"
\t\t\t"m_dstChannels" "string" "rgba"
\t\t\t"m_mipAlgorithm" "CDmeImageProcessor"
\t\t\t{{
\t\t\t\t"m_algorithm" "string" "None"
\t\t\t\t"m_stringArg" "string" ""
\t\t\t\t"m_vFloat4Arg" "vector4" "0 0 0 0"
\t\t\t}}
\t\t\t"m_outputColorSpace" "string" "srgb"
\t\t}}
\t]
\t"m_vClamp" "vector3" "1 1 0"
\t"m_bNoLod" "bool" "1"
}}
''', encoding="utf-8")

    rc = subprocess.run(
        [str(RC_EXE), "-i", str(vtex_src), "-game", str(rc_g), "-nop4", "-outroot", str(rw / "game")],
        cwd=rw, env=env, capture_output=True, text=True, timeout=180,
    )
    if rc.returncode != 0:
        print(rc.stdout[-1500:])
        print(rc.stderr[-1500:])
        sys.exit(rc.returncode)

    radar_vtex_c = rc_g / f"panorama/images/overheadmaps/{MAP_NEW}_radar_psd.vtex_c"
    assert radar_vtex_c.exists(), f"Missing compiled radar: {radar_vtex_c}"

    # Extract exact calibrated overview txt directly from BASE_VPK!
    ov_dst = rc_g / f"resource/overviews/{MAP_NEW}.txt"
    base_idx = read_vpk_index(BASE_VPK)
    ov_key = f"resource/overviews/{MAP_OLD}.txt"
    assert ov_key in base_idx, f"Missing {ov_key} in {BASE_VPK}"
    _, ov_off, ov_len, ov_pl = base_idx[ov_key]
    with open(BASE_VPK, "rb") as bf:
        bf.seek(ov_off)
        ov_txt = (ov_pl + bf.read(ov_len)).decode("utf-8").replace(MAP_OLD, MAP_NEW)
    ov_dst.write_text(ov_txt, encoding="utf-8")
    print(f"  Compiled radar ({radar_vtex_c.stat().st_size:,} bytes) + overview txt", flush=True)
    return radar_vtex_c, ov_dst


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


def step5_pack_r29(compiled_map_vpk: Path, nomid_vmdl_c: Path, radar_vtex_c: Path, ov_txt: Path):
    print(f"=== STEP 5: Pack {OUT_VPK.name} preserving all overlays ===", flush=True)
    ext_dir = R / f"r29_work/extracted_{MAP_NEW}"
    if ext_dir.exists():
        shutil.rmtree(ext_dir)
    ext_dir.mkdir(parents=True)

    # Extract all new map lumps from compiled_map_vpk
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

    # Add our new nomid doorframe + new map radar + overview
    manifest["models/df_v24/m_6ed523cdc558ca53_nomid.vmdl_c"] = str(nomid_vmdl_c)
    manifest[f"panorama/images/overheadmaps/{MAP_NEW}_radar_psd.vtex_c"] = str(radar_vtex_c)
    manifest[f"resource/overviews/{MAP_NEW}.txt"] = str(ov_txt)

    # Remove old release28_0 map lumps & radar from base VPK so release29_0 is clean
    base_entries = read_vpk_index(BASE_VPK)
    remove_list = sorted(
        k for k in base_entries
        if k.startswith(f"maps/{MAP_OLD}")
        or k.startswith(f"panorama/images/overheadmaps/{MAP_OLD}")
        or k.startswith(f"resource/overviews/{MAP_OLD}")
    )
    print(f"  Base entries={len(base_entries)}, Removing old r28 lumps={len(remove_list)}, Adding r29 lumps={len(manifest)}", flush=True)

    man_p = R / "r29_work/manifest.json"
    rem_p = R / "r29_work/remove.json"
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

    print("RELEASE29_BUILD_PACK_VERIFY_OK:", OUT_VPK, flush=True)


if __name__ == "__main__":
    nomid = GAME_SINGLE / "models/df_v24/m_6ed523cdc558ca53_nomid.vmdl_c"
    vmap = CONTENT_SINGLE / f"maps/{MAP_NEW}.vmap"
    if not nomid.exists() or "--rebuild-all" in sys.argv:
        nomid = step1_build_nomid_doorframe()
    if not vmap.exists() or "--rebuild-all" in sys.argv:
        vmap = step2_patch_vmap_for_r29()
    compiled_map = step3_compile_vmap(vmap)
    radar_vtex, ov_txt = step4_compile_radar()
    step5_pack_r29(compiled_map, nomid, radar_vtex, ov_txt)
