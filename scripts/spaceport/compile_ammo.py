import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
import numpy as np
from PIL import Image
from df_pbr_materials import (
    build_shared_neutral_textures as _build_shared_pbr,
    build_vmat_and_textures,
    resolve_gltf_mat_to_vmat,
)

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT = Path(r"F:\dfcs\df-containers-20261204")
RAW_AMMO = ROOT / "extracted_ammo"
JOBS_JSON = ROOT / "ammo_export_jobs.json"
CONTENT_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single")
GAME_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
OUT_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\game")
RC_EXE = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourcecompiler.exe")

INV_CSS = CONTENT_ROOT / "panorama/styles/custom_game/raid_inventory.css"
SEARCH_CSS = CONTENT_ROOT / "panorama/styles/custom_game/raid_container_search.css"

SCALE = 36.0  # 1.0 glTF meter = 36.0 CS2 units
M_BASIS = np.array([
    [0.0, 0.0, 1.0],
    [1.0, 0.0, 0.0],
    [0.0, 1.0, 0.0],
], dtype=np.float64)

env = os.environ.copy()
for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
    p = ROOT / "env" / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)


def read_glb(path: Path):
    with open(path, "rb") as f:
        magic, ver, total_len = struct.unpack("<III", f.read(12))
        assert magic == 0x46546C67
        clen, ctype = struct.unpack("<II", f.read(8))
        j = json.loads(f.read(clen).decode("utf-8"))
        blen, btype = struct.unpack("<II", f.read(8))
        buf = f.read(blen)
    return j, buf


def read_accessor(j, buf, idx):
    acc = j["accessors"][idx]
    bv = j["bufferViews"][acc["bufferView"]]
    off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    cnt = acc["count"]
    dt_map = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
    comp_map = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
    dt = dt_map[acc["componentType"]]
    c = comp_map[acc["type"]]
    item_sz = np.dtype(dt).itemsize * c
    stride = bv.get("byteStride", item_sz)
    raw = np.frombuffer(buf[off : off + stride * cnt], dtype=np.uint8).reshape(cnt, stride)
    arr = np.frombuffer(raw[:, :item_sz].tobytes(), dtype=dt)
    return arr.reshape(cnt, c) if c > 1 else arr


def sanitize(name: str, idx: int) -> str:
    clean = "".join(c if (c.isalnum() or c == "_") else "_" for c in (name or f"mat_{idx}"))
    return clean.strip("_") or f"mat_{idx}"


def update_css_with_ammo_icons(css_path: Path, keys: list[str], include_insp: bool):
    lines = css_path.read_text(encoding="utf-8").splitlines()
    # Remove any previous df_ammo rules cleanly so script is idempotent
    filtered = [ln for ln in lines if "df_ammo/ic_ammo_" not in ln]
    for key in sorted(keys):
        if include_insp:
            rule = f'.Blk.IC_{key} .BlkArt,.Insp.IC_{key} .InspArt{{background-image:url("s2r://panorama/images/custom_game/df_ammo/ic_{key}.vtex");}}'
        else:
            rule = f'.Blk.IC_{key} .BlkArt{{background-image:url("s2r://panorama/images/custom_game/df_ammo/ic_{key}.vtex");}}'
        filtered.append(rule)
    css_path.write_text("\n".join(filtered) + "\n", encoding="utf-8")


def main():
    jobs = json.loads(JOBS_JSON.read_text(encoding="utf-8"))
    shared_rel = "materials/df_ammo/shared"
    _build_shared_pbr(CONTENT_ROOT / shared_rel)

    # 1. Build one shared 512px PBR material set per caliber in materials/df_ammo/<cal>/
    cal_vmats: dict[str, tuple[str, list[str], list[dict]]] = {}
    all_vmat_paths: list[Path] = []
    for job in jobs:
        cal = job["cal"]
        if cal in cal_vmats:
            continue
        key = job["key"]
        jdir = RAW_AMMO / key
        info = json.loads((jdir / "done.json").read_text(encoding="utf-8"))
        mats = info.get("materials") or [{"slot": 0, "name": "mat_0", "textures": {}}]
        mat_rel_base = f"materials/df_ammo/{cal}"
        mat_dir = CONTENT_ROOT / mat_rel_base
        tex_dir = mat_dir / "t"
        if tex_dir.exists():
            shutil.rmtree(tex_dir)
        tex_dir.mkdir(parents=True, exist_ok=True)
        game_tex_dir = GAME_ROOT / f"{mat_rel_base}/t"
        if game_tex_dir.exists():
            shutil.rmtree(game_tex_dir)

        slot_vmats = []
        for m in mats:
            slot = m["slot"]
            vn = f"s{slot}_{sanitize(m.get('name', ''), slot)}.vmat"
            slot_vmats.append(vn)
            vmat_txt, st = build_vmat_and_textures(
                asset_id=f"ammo_{cal}",
                slot=slot,
                mat_entry=m,
                raw_tex_dir=jdir / "textures",
                tex_dir=tex_dir,
                mat_rel_base=mat_rel_base,
                shared_rel=shared_rel,
                max_dim=512,
                is_dumpster=False,
            )
            vp = mat_dir / vn
            vp.write_text(vmat_txt, encoding="utf-8")
            all_vmat_paths.append(vp)
        cal_vmats[cal] = (mat_rel_base, slot_vmats, mats)

    # 2. Build all 25 .smd + .vmdl in models/df_ammo/ and copy all 25 icons to panorama/images/custom_game/df_ammo/
    mdl_dir = CONTENT_ROOT / "models/df_ammo"
    mdl_dir.mkdir(parents=True, exist_ok=True)
    icon_dir = CONTENT_ROOT / "panorama/images/custom_game/df_ammo"
    icon_dir.mkdir(parents=True, exist_ok=True)

    all_vmdl_paths: list[Path] = []
    all_icon_paths: list[Path] = []
    manifest = []

    for job in jobs:
        key = job["key"]
        cal = job["cal"]
        jdir = RAW_AMMO / key
        info = json.loads((jdir / "done.json").read_text(encoding="utf-8"))
        glb_p = Path(info["glb"])
        j, buf = read_glb(glb_p)
        mat_rel_base, slot_vmats, mats = cal_vmats[cal]
        gltf_mat_map = resolve_gltf_mat_to_vmat(j, mats, slot_vmats)

        all_pts = []
        prims_data = []
        for mesh in j.get("meshes", []):
            for prim in mesh.get("primitives", []):
                attrs = prim["attributes"]
                if "POSITION" not in attrs or "indices" not in prim:
                    continue
                pos_g = read_accessor(j, buf, attrs["POSITION"]).astype(np.float64)
                nrm_g = read_accessor(j, buf, attrs["NORMAL"]).astype(np.float64) if "NORMAL" in attrs else np.tile([0.0, 1.0, 0.0], (len(pos_g), 1))
                uv_g = read_accessor(j, buf, attrs["TEXCOORD_0"]).astype(np.float64) if "TEXCOORD_0" in attrs else np.zeros((len(pos_g), 2))
                idxs = read_accessor(j, buf, prim["indices"]).reshape(-1)
                pos_c = (pos_g @ M_BASIS.T) * SCALE
                nrm_c = nrm_g @ M_BASIS.T
                nl = np.linalg.norm(nrm_c, axis=1, keepdims=True)
                nrm_c = np.where(nl > 1e-8, nrm_c / np.maximum(nl, 1e-8), [0.0, 0.0, 1.0])
                all_pts.append(pos_c)
                prims_data.append((prim.get("material", 0), pos_c, nrm_c, uv_g, idxs))

        pts_cat = np.concatenate(all_pts, axis=0)
        bmin = pts_cat.min(axis=0)
        bmax = pts_cat.max(axis=0)
        ext = bmax - bmin
        max_ext = float(ext.max())

        # Gentle floor-visibility clamp: tiny flat boxes (3.6..4.4") -> 5.0", huge .338 ammo can (17.5") -> 13.5"
        extra_s = 1.0
        if max_ext < 4.5:
            extra_s = 5.0 / max_ext
        elif max_ext > 14.0:
            extra_s = 13.5 / max_ext

        ctr_xy = np.array([(bmin[0] + bmax[0]) * 0.5, (bmin[1] + bmax[1]) * 0.5, bmin[2]])
        smd_p = mdl_dir / f"{key}.smd"

        lines = ["version 1", "nodes", '0 "root" -1', "end", "skeleton", "time 0", "0 0.0 0.0 0.0 0.0 0.0 0.0", "end", "triangles"]
        for mat_idx, pos_c, nrm_c, uv_g, idxs in prims_data:
            vn = gltf_mat_map.get(mat_idx, slot_vmats[mat_idx] if mat_idx < len(slot_vmats) else slot_vmats[0])
            p_adj = (pos_c - ctr_xy) * extra_s
            for ti in range(0, len(idxs), 3):
                lines.append(vn)
                for vi in (idxs[ti], idxs[ti + 1], idxs[ti + 2]):
                    px, py, pz = p_adj[vi]
                    nx, ny, nz = nrm_c[vi]
                    u, v = uv_g[vi][0], 1.0 - uv_g[vi][1]
                    lines.append(f"0 {px:.4f} {py:.4f} {pz:.4f} {nx:.4f} {ny:.4f} {nz:.4f} {u:.4f} {v:.4f}")
        lines.append("end")
        smd_p.write_text("\n".join(lines) + "\n", encoding="utf-8")

        dim = np.maximum(ext * extra_s, [2.0, 2.0, 1.5])
        remaps_str = ",\n".join(f'\t\t\t\t\t\t\t{{ from = "{vn}" to = "{mat_rel_base}/{vn}" }}' for vn in slot_vmats)
        vmdl_p = mdl_dir / f"{key}.vmdl"
        vmdl_p.write_text(f'''<!-- kv3 encoding:text:version{{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d}} format:modeldoc36:version{{972dada4-b828-45a4-bb93-7795cf0585da}} -->
{{
\trootNode =
\t{{
\t\t_class = "RootNode"
\t\tchildren =
\t\t[
\t\t\t{{
\t\t\t\t_class = "MaterialGroupList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "DefaultMaterialGroup"
\t\t\t\t\t\tremaps = [
{remaps_str}
\t\t\t\t\t\t]
\t\t\t\t\t\tuse_global_default = false
\t\t\t\t\t\tglobal_default_material = ""
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "RenderMeshList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "RenderMeshFile"
\t\t\t\t\t\tname = "{key}"
\t\t\t\t\t\tfilename = "models/df_ammo/{key}.smd"
\t\t\t\t\t\timport_scale = 1.0
\t\t\t\t\t\timport_filter = {{ exclude_by_default = false exception_list = [ ] }}
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "PhysicsShapeList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "PhysicsShapeBox"
\t\t\t\t\t\tparent_bone = "root"
\t\t\t\t\t\tsurface_prop = "default"
\t\t\t\t\t\tcollision_prop = "default"
\t\t\t\t\t\torigin = [ 0.0, 0.0, {dim[2]*0.5:.3f} ]
\t\t\t\t\t\tangles = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\tdimensions = [ {dim[0]:.3f}, {dim[1]:.3f}, {dim[2]:.3f} ]
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t\tleave_body_collision_unmodified = false
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "GameDataList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "GenericGameData"
\t\t\t\t\t\tgame_class = "prop_data"
\t\t\t\t\t\tgame_keys = {{ allowstatic = false bakelighting = true health = 0.0 min_impact_damage_speed = -1.0 impact_damage = -1.0 parent_bodygroup_name = "" parent_bodygroup_value = 0 }}
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t]
\t\tmodel_archetype = "physics_prop_model"
\t\tprimary_associated_entity = "prop_physics"
\t\tanim_graph_name = ""
\t\tdocument_sub_type = "ModelDocSubType_None"
\t}}
}}
''', encoding="utf-8")
        all_vmdl_paths.append(vmdl_p)

        # Copy 2D icon PNG (256x256 RGBA) + write CDmeVtex wrapper for Panorama
        dst_ic = icon_dir / f"ic_{key}.png"
        im = Image.open(info["icon"]).convert("RGBA")
        if max(im.size) > 256:
            im.thumbnail((256, 256), Image.LANCZOS)
        im.save(dst_ic, optimize=True)
        dst_vtex = icon_dir / f"ic_{key}.vtex"
        dst_vtex.write_text(f'''<!-- dmx encoding keyvalues2_noids 1 format vtex 1 -->
"CDmeVtex"
{{
\t"m_inputTextureArray" "element_array"
\t[
\t\t"CDmeInputTexture"
\t\t{{
\t\t\t"m_name" "string" "0"
\t\t\t"m_fileName" "string" "panorama/images/custom_game/df_ammo/ic_{key}.png"
\t\t\t"m_colorSpace" "string" "srgb"
\t\t\t"m_typeString" "string" "2D"
\t\t}}
\t]
\t"m_outputTypeString" "string" "2D"
\t"m_outputFormat" "string" "BGRA8888"
\t"m_textureOutputChannelArray" "element_array"
\t[
\t\t"CDmeTextureOutputChannel"
\t\t{{
\t\t\t"m_inputTextureArray" "string_array" [ "0" ]
\t\t\t"m_srcChannels" "string" "rgba"
\t\t\t"m_dstChannels" "string" "rgba"
\t\t\t"m_mipAlgorithm" "CDmeImageProcessor" {{ "m_algorithm" "string" "None" }}
\t\t\t"m_outputColorSpace" "string" "srgb"
\t\t}}
\t]
\t"m_bClampS" "bool" "1"
\t"m_bClampT" "bool" "1"
\t"m_bNoLod" "bool" "1"
}}
''', encoding="utf-8")
        all_icon_paths.append(dst_vtex)

        manifest.append({
            "key": key,
            "cal": cal,
            "tier": job["tier"],
            "quality": job["quality"],
            "dfId": job["dfId"],
            "dfName": job["dfName"],
            "cssClass": f"IC_{key}",
            "vmdl": f"models/df_ammo/{key}.vmdl",
            "vmat": f"{mat_rel_base}/{slot_vmats[0]}",
            "iconVtex": f"panorama/images/custom_game/df_ammo/ic_{key}.vtex",
            "cs2Dim": [round(float(x), 2) for x in (ext * extra_s)],
            "ueMesh": job["mesh"],
            "ueIcon": job["icon"],
        })

    print(f"Prepared {len(all_vmat_paths)} vmats, {len(all_vmdl_paths)} vmdls, {len(all_icon_paths)} icons", flush=True)

    # 3. Compile all materials (-f)
    rc = subprocess.run([str(RC_EXE), "-game", str(GAME_ROOT), "-nop4", "-f"] + [str(p) for p in all_vmat_paths], env=env, capture_output=True, text=True, timeout=600)
    if rc.returncode != 0:
        print("VMAT ERR:", rc.stdout[-1500:], rc.stderr[-1500:])
        sys.exit(rc.returncode)
    print(f"Compiled {len(all_vmat_paths)} ammo .vmat_c + PBR .vtex_c OK!", flush=True)

    # 4. Compile all 25 models (-f)
    rc = subprocess.run([str(RC_EXE), "-game", str(GAME_ROOT), "-nop4", "-f"] + [str(p) for p in all_vmdl_paths], env=env, capture_output=True, text=True, timeout=600)
    if rc.returncode != 0:
        print("VMDL ERR:", rc.stdout[-1500:], rc.stderr[-1500:])
        sys.exit(rc.returncode)
    print(f"Compiled {len(all_vmdl_paths)} ammo .vmdl_c OK!", flush=True)

    # 5. Compile all 25 Panorama icons (-f)
    rc = subprocess.run([str(RC_EXE), "-game", str(GAME_ROOT), "-nop4", "-f"] + [str(p) for p in all_icon_paths], env=env, capture_output=True, text=True, timeout=600)
    if rc.returncode != 0:
        print("ICON ERR:", rc.stdout[-1500:], rc.stderr[-1500:])
        sys.exit(rc.returncode)
    print(f"Compiled {len(all_icon_paths)} ammo Panorama .vtex_c OK!", flush=True)

    # 6. Update raid_inventory.css & raid_container_search.css and compile both .vcss_c!
    keys = [j["key"] for j in jobs]
    update_css_with_ammo_icons(INV_CSS, keys, include_insp=True)
    update_css_with_ammo_icons(SEARCH_CSS, keys, include_insp=False)
    for css_p in [INV_CSS, SEARCH_CSS]:
        rc = subprocess.run([str(RC_EXE), "-game", str(GAME_ROOT), "-nop4", "-f", "-outroot", str(OUT_ROOT), "-i", str(css_p)], env=env, capture_output=True, text=True, timeout=300)
        if rc.returncode != 0:
            print(f"CSS ERR ({css_p.name}):", rc.stdout[-1200:], rc.stderr[-1200:])
            sys.exit(rc.returncode)
        vcss_c = GAME_ROOT / f"panorama/styles/custom_game/{css_p.stem}.vcss_c"
        print(f"Compiled {css_p.name} -> {vcss_c.name} ({vcss_c.stat().st_size:,} B)", flush=True)

    # 7. Verify all outputs on disk
    ok_vmdl = sum(1 for k in keys if (GAME_ROOT / f"models/df_ammo/{k}.vmdl_c").exists())
    ok_icon = sum(1 for k in keys if (GAME_ROOT / f"panorama/images/custom_game/df_ammo/ic_{k}.vtex_c").exists())
    ok_vmat = sum(1 for p in all_vmat_paths if (GAME_ROOT / (p.relative_to(CONTENT_ROOT).as_posix() + "_c")).exists())
    print(f"VERIFIED: {ok_vmdl}/{len(keys)} .vmdl_c | {ok_vmat}/{len(all_vmat_paths)} .vmat_c | {ok_icon}/{len(keys)} .vtex_c", flush=True)
    assert ok_vmdl == len(keys) and ok_icon == len(keys) and ok_vmat == len(all_vmat_paths)

    (ROOT / "compiled_ammo_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("Wrote compiled_ammo_manifest.json!", flush=True)


if __name__ == "__main__":
    main()
