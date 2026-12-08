import json
import math
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
import numpy as np
from PIL import Image

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT = Path(r"F:\dfcs\df-containers-20261204")
RAW_ITEMS = ROOT / "extracted/items"
ALL_ITEMS_JSON = ROOT / "all_tier_items.json"
CONTENT_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single")
GAME_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
RC_EXE = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourcecompiler.exe")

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


def build_shared():
    tdir = CONTENT_ROOT / "materials/df_items_all/shared"
    tdir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (4, 4), (135, 135, 135)).save(tdir / "rough_med.png")
    Image.new("RGB", (4, 4), (45, 45, 45)).save(tdir / "metal_low.png")
    Image.new("RGB", (4, 4), (255, 255, 255)).save(tdir / "white.png")
    Image.new("RGB", (4, 4), (128, 128, 255)).save(tdir / "normal_flat.png")


def build_one_item(jdir: Path):
    done_p = jdir / "done.json"
    if not done_p.exists():
        return None
    info = json.loads(done_p.read_text(encoding="utf-8"))
    key = info["key"]
    glb_str = info.get("glb")
    if not glb_str or not Path(glb_str).exists():
        return None
    glb_p = Path(glb_str)

    j, buf = read_glb(glb_p)
    mats = info.get("materials") or [{"slot": 0, "name": "mat_0", "textures": {}}]
    shared_rel = "materials/df_items_all/shared"
    mat_dir = CONTENT_ROOT / f"materials/df_items_all/{key}"
    tex_dir = mat_dir / "t"
    tex_dir.mkdir(parents=True, exist_ok=True)
    mat_rel_base = f"materials/df_items_all/{key}"

    vmat_paths = []
    slot_vmats = []
    for m in mats:
        slot = m["slot"]
        vn = f"s{slot}_{sanitize(m.get('name', ''), slot)}.vmat"
        slot_vmats.append(vn)
        texs = m.get("textures") or {}
        c_src = texs.get("BaseColorMap") or texs.get("BaseColor") or texs.get("Diffuse") or next((v for k, v in texs.items() if "basecolor" in k.lower() or "albedo" in k.lower() or "color" in k.lower() or k.lower().endswith("_c")), None)
        n_src = texs.get("NRMMap") or texs.get("NormalMap") or texs.get("Normal") or next((v for k, v in texs.items() if "nrm" in k.lower() or "norm" in k.lower()), None)

        c_rel = f"{shared_rel}/rough_med.png"
        if c_src and (jdir / "textures" / c_src).exists():
            dst = tex_dir / f"s{slot}_c.png"
            if not dst.exists():
                im = Image.open(jdir / "textures" / c_src).convert("RGB")
                # Keep item textures crisp & compact (max 512px) for fast compile & lean VPK
                if max(im.size) > 512:
                    im.thumbnail((512, 512), Image.LANCZOS)
                im.save(dst)
            c_rel = f"{mat_rel_base}/t/s{slot}_c.png"

        n_rel = f"{shared_rel}/normal_flat.png"
        if n_src and (jdir / "textures" / n_src).exists():
            dst = tex_dir / f"s{slot}_n.png"
            if not dst.exists():
                im = Image.open(jdir / "textures" / n_src).convert("RGB")
                if max(im.size) > 512:
                    im.thumbnail((512, 512), Image.LANCZOS)
                im.save(dst)
            n_rel = f"{mat_rel_base}/t/s{slot}_n.png"

        vp = mat_dir / vn
        vp.write_text(
            "Layer0\n{\n"
            '\tshader "csgo_complex.vfx"\n'
            "\tF_METALNESS_TEXTURE 1\n"
            f'\tTextureColor "{c_rel}"\n'
            f'\tTextureNormal "{n_rel}"\n'
            f'\tTextureRoughness "{shared_rel}/rough_med.png"\n'
            f'\tTextureMetalness "{shared_rel}/metal_low.png"\n'
            f'\tTextureAmbientOcclusion "{shared_rel}/white.png"\n'
            "}\n",
            encoding="utf-8",
        )
        vmat_paths.append(vp)

    # Convert mesh to SMD in CS2 units, auto-scaled so tiny/huge props stay sensible (4..28 inches max dim)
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

    if not all_pts:
        return None
    pts_cat = np.concatenate(all_pts, axis=0)
    bmin = pts_cat.min(axis=0)
    bmax = pts_cat.max(axis=0)
    ext = bmax - bmin
    max_ext = float(ext.max())
    if max_ext < 1e-4:
        return None
    # Clamp outlier scale gently (authentic scale for normal 3..30" items)
    extra_s = 1.0
    if max_ext < 3.5:
        extra_s = 5.0 / max_ext
    elif max_ext > 34.0:
        extra_s = 28.0 / max_ext

    # Center XY and rest bottom at Z = 0 for crisp table/floor spawning
    ctr_xy = np.array([(bmin[0] + bmax[0]) * 0.5, (bmin[1] + bmax[1]) * 0.5, bmin[2]])

    mdl_dir = CONTENT_ROOT / "models/df_items_all"
    mdl_dir.mkdir(parents=True, exist_ok=True)
    smd_p = mdl_dir / f"{key}.smd"

    lines = ["version 1", "nodes", '0 "root" -1', "end", "skeleton", "time 0", "0 0.0 0.0 0.0 0.0 0.0 0.0", "end", "triangles"]
    for mat_idx, pos_c, nrm_c, uv_g, idxs in prims_data:
        vn = slot_vmats[mat_idx] if mat_idx < len(slot_vmats) else slot_vmats[0]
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

    # Tight convex PhysicsShapeBox for smooth Rubikon prop_physics_multiplayer dropping/kicking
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
\t\t\t\t\t\tfilename = "models/df_items_all/{key}.smd"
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

    # Copy 2D icon PNG to Panorama images if present
    icon_out = None
    if info.get("icon") and Path(info["icon"]).exists():
        icon_dir = CONTENT_ROOT / "panorama/images/custom_game/df_items_all"
        icon_dir.mkdir(parents=True, exist_ok=True)
        dst_ic = icon_dir / f"ic_{key}.png"
        if not dst_ic.exists():
            im = Image.open(info["icon"]).convert("RGBA")
            if max(im.size) > 256:
                im.thumbnail((256, 256), Image.LANCZOS)
            im.save(dst_ic)
        icon_out = dst_ic

    return key, vmat_paths, vmdl_p, icon_out


def main():
    build_shared()
    vmats = []
    vmdls = []
    icons = []
    ok_keys = []
    for jdir in sorted(RAW_ITEMS.iterdir()):
        if not jdir.is_dir():
            continue
        res = build_one_item(jdir)
        if res is None:
            continue
        key, vm, mdl, ic = res
        ok_keys.append(key)
        vmats.extend(vm)
        vmdls.append(mdl)
        if ic:
            icons.append(ic)
    print(f"Prepared {len(ok_keys)} items: {len(vmats)} vmats, {len(vmdls)} vmdls, {len(icons)} 2D icons", flush=True)

    # Compile only missing materials
    vmats_todo = [p for p in vmats if not (GAME_ROOT / (p.relative_to(CONTENT_ROOT).as_posix() + "_c")).exists()]
    print(f"  Materials to compile: {len(vmats_todo)} / {len(vmats)}", flush=True)
    for i in range(0, len(vmats_todo), 80):
        batch = vmats_todo[i:i+80]
        rc = subprocess.run([str(RC_EXE), "-game", str(GAME_ROOT), "-nop4"] + [str(p) for p in batch], env=env, capture_output=True, text=True, timeout=600)
        if rc.returncode != 0:
            print("VMAT BATCH ERR:", rc.stdout[-1000:], rc.stderr[-1000:])
            sys.exit(rc.returncode)
        print(f"  Compiled vmats {i+1}..{i+len(batch)} / {len(vmats_todo)}", flush=True)

    # Compile only missing vmdls, with automatic fallback bisect on any single crashy mesh!
    def compile_vmdl_batch(batch):
        rc = subprocess.run([str(RC_EXE), "-game", str(GAME_ROOT), "-nop4"] + [str(p) for p in batch], env=env, capture_output=True, text=True, timeout=600)
        if rc.returncode == 0:
            return
        if len(batch) == 1:
            print(f"  SKIP crashy vmdl: {batch[0].name}", flush=True)
            return
        mid = len(batch) // 2
        compile_vmdl_batch(batch[:mid])
        compile_vmdl_batch(batch[mid:])

    vmdls_todo = [p for p in vmdls if not (GAME_ROOT / (p.relative_to(CONTENT_ROOT).as_posix() + "_c")).exists()]
    print(f"  VMDLs to compile: {len(vmdls_todo)} / {len(vmdls)}", flush=True)
    for i in range(0, len(vmdls_todo), 32):
        batch = vmdls_todo[i:i+32]
        compile_vmdl_batch(batch)
        print(f"  Processed vmdls {i+1}..{i+len(batch)} / {len(vmdls_todo)}", flush=True)

    # Compile Panorama 2D icons (.png -> .vtex_c)
    icons_todo = [p for p in icons if not (GAME_ROOT / (p.relative_to(CONTENT_ROOT).with_suffix(".vtex_c").as_posix())).exists()]
    print(f"  2D Icons to compile: {len(icons_todo)} / {len(icons)}", flush=True)
    for i in range(0, len(icons_todo), 80):
        batch = icons_todo[i:i+80]
        rc = subprocess.run([str(RC_EXE), "-game", str(GAME_ROOT), "-nop4"] + [str(p) for p in batch], env=env, capture_output=True, text=True, timeout=600)
        if rc.returncode != 0:
            print("ICON BATCH ERR:", rc.stdout[-1000:], rc.stderr[-1000:])
        else:
            print(f"  Compiled icons {i+1}..{i+len(batch)} / {len(icons_todo)}", flush=True)

    compiled_ok = [k for k in ok_keys if (GAME_ROOT / f"models/df_items_all/{k}.vmdl_c").exists()]
    print(f"DONE! Verified {len(compiled_ok)} / {len(ok_keys)} compiled White-Red item .vmdl_c models!", flush=True)
    (ROOT / "compiled_item_keys.json").write_text(json.dumps(compiled_ok, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
