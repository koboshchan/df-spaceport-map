import base64
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.spatial import ConvexHull, QhullError

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT = Path(r"F:\dfcs\df-tideprison-20261208")
ASSETS = ROOT / "assets"
EXTRACTED = ROOT / "extracted"
CONTENT = ROOT / "content" / "tideprison"
GAME = ROOT / "game" / "tideprison"
MOD_DIR = CONTENT / "models" / "df_tp"
TER_DIR = CONTENT / "models" / "df_tp_terrain"
MAT_C = CONTENT / "materials" / "df_tp"
MAT_G = GAME / "materials" / "df_tp"
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC_EXE = CS / "game" / "bin" / "win64" / "resourcecompiler.exe"

# Exact verified Tide Prison UE4 (cm) -> CS2 (units) transform
SCALE = 0.36
OX, OY, OZ = -18144.0, -18144.0, 3240.0

NON_SOLID_KEYWORDS = (
    "decal", "rebar", "decor_grass", "litter", "papers", "bullet",
    "trafficcone", "macadam", "weathercloth", "watermesh", "generateriver",
    "water_surface", "waterplan", "puddle", "cobweb", "graffiti", "poster", "sticker",
)


def read_glb(path: Path):
    with open(path, "rb") as f:
        magic, ver, _ = struct.unpack("<III", f.read(12))
        if magic != 0x46546C67:
            return None, None
        clen, _ = struct.unpack("<II", f.read(8))
        j = json.loads(f.read(clen).decode("utf-8"))
        blen, _ = struct.unpack("<II", f.read(8))
        buf = f.read(blen)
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
    if stride == item_sz or cnt == 0:
        arr = np.frombuffer(buf[off : off + item_sz * cnt], dtype=dt)
    else:
        # glTF 2.0: interleaved bufferView only requires (cnt - 1) * stride + item_sz bytes!
        needed = (cnt - 1) * stride + item_sz
        view = np.frombuffer(buf, dtype=np.uint8, count=needed, offset=off)
        idx_mat = np.arange(cnt)[:, None] * stride + np.arange(item_sz)[None, :]
        arr = np.frombuffer(view[idx_mat].tobytes(), dtype=dt)
    return arr.reshape(cnt, c) if c > 1 else arr


def ue_to_obj_pts(pts: np.ndarray) -> np.ndarray:
    pts = np.asarray(pts, dtype=np.float64)
    out = np.empty_like(pts)
    out[:, 0] = -SCALE * pts[:, 1]
    out[:, 1] = SCALE * pts[:, 2]
    out[:, 2] = SCALE * pts[:, 0]
    return out


def ue_rot_matrix(pitch_deg, yaw_deg, roll_deg):
    sp, cp = math.sin(math.radians(pitch_deg)), math.cos(math.radians(pitch_deg))
    sy, cy = math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg))
    sr, cr = math.sin(math.radians(roll_deg)), math.cos(math.radians(roll_deg))
    return np.array([
        [cp * cy, cp * sy, sp],
        [sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp],
        [-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp],
    ], dtype=np.float64)


def quat_rotate(q, pts):
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w)
    if n < 1e-8:
        return pts
    x, y, z, w = x / n, y / n, z / n, w / n
    qv = np.array([x, y, z], dtype=np.float64)
    t = 2.0 * np.cross(qv, pts)
    return pts + w * t + np.cross(qv, t)


def make_box_ue(b):
    hx = max(abs(float(b["x"])) * 0.5, 0.5)
    hy = max(abs(float(b["y"])) * 0.5, 0.5)
    hz = max(abs(float(b["z"])) * 0.5, 0.5)
    corners = np.array([
        [-hx, -hy, -hz], [hx, -hy, -hz], [hx, hy, -hz], [-hx, hy, -hz],
        [-hx, -hy, hz], [hx, -hy, hz], [hx, hy, hz], [-hx, hy, hz],
    ], dtype=np.float64)
    R = ue_rot_matrix(*b["rotation"])
    V = corners @ R + np.array(b["center"], dtype=np.float64)
    F = np.array([
        [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
        [1, 2, 6], [1, 6, 5], [3, 0, 4], [3, 4, 7],
    ], dtype=np.int32)
    return V, F


def make_convex_ue(c):
    verts = np.asarray(c.get("verts") or [], dtype=np.float64)
    if len(verts) < 4:
        return None
    tr = c.get("transform") or {}
    scl = np.asarray(tr.get("scale", [1, 1, 1]), dtype=np.float64)
    rot = tr.get("rotation", [0, 0, 0, 1])
    trans = np.asarray(tr.get("translation", [0, 0, 0]), dtype=np.float64)
    V = quat_rotate(rot, verts * scl) + trans
    try:
        hull = ConvexHull(V)
    except QhullError:
        return None
    # Orient faces outward
    center = V[hull.vertices].mean(axis=0)
    faces = []
    for sim in hull.simplices:
        p0, p1, p2 = V[sim[0]], V[sim[1]], V[sim[2]]
        n = np.cross(p1 - p0, p2 - p0)
        if np.dot(n, p0 - center) < 0:
            faces.append([sim[0], sim[2], sim[1]])
        else:
            faces.append([sim[0], sim[1], sim[2]])
    return V, np.asarray(faces, dtype=np.int32)


def make_sphere_ue(s):
    r = max(float(s["radius"]), 1.0)
    c = np.asarray(s["center"], dtype=np.float64)
    # 12-vertex icosahedron hull
    phi = (1.0 + math.sqrt(5.0)) / 2.0
    ico = np.array([
        [-1, phi, 0], [1, phi, 0], [-1, -phi, 0], [1, -phi, 0],
        [0, -1, phi], [0, 1, phi], [0, -1, -phi], [0, 1, -phi],
        [phi, 0, -1], [phi, 0, 1], [-phi, 0, -1], [-phi, 0, 1],
    ], dtype=np.float64)
    ico /= np.linalg.norm(ico, axis=1, keepdims=True)
    V = ico * r + c
    hull = ConvexHull(V)
    faces = []
    for sim in hull.simplices:
        p0, p1, p2 = V[sim[0]], V[sim[1]], V[sim[2]]
        if np.dot(np.cross(p1 - p0, p2 - p0), p0 - c) < 0:
            faces.append([sim[0], sim[2], sim[1]])
        else:
            faces.append([sim[0], sim[1], sim[2]])
    return V, np.asarray(faces, dtype=np.int32)


def make_sphyl_ue(s):
    r = max(float(s["radius"]), 1.0)
    hl = max(float(s["length"]) * 0.5, 0.5)
    pts = []
    for zsign, zoff in [(-1, -hl), (1, hl)]:
        pts.append([0.0, 0.0, zoff + zsign * r])
        for k in range(8):
            ang = 2.0 * math.pi * k / 8.0
            pts.append([r * math.cos(ang), r * math.sin(ang), zoff])
    V_loc = np.asarray(pts, dtype=np.float64)
    R = ue_rot_matrix(*s["rotation"])
    V = V_loc @ R + np.asarray(s["center"], dtype=np.float64)
    try:
        hull = ConvexHull(V)
    except QhullError:
        return None
    c = V.mean(axis=0)
    faces = []
    for sim in hull.simplices:
        p0, p1, p2 = V[sim[0]], V[sim[1]], V[sim[2]]
        if np.dot(np.cross(p1 - p0, p2 - p0), p0 - c) < 0:
            faces.append([sim[0], sim[2], sim[1]])
        else:
            faces.append([sim[0], sim[1], sim[2]])
    return V, np.asarray(faces, dtype=np.int32)


def write_simple_obj(path: Path, V: np.ndarray, F: np.ndarray, flip_winding: bool = True):
    lines = []
    for x, y, z in V:
        lines.append(f"v {x:.5f} {y:.5f} {z:.5f}\n")
    if flip_winding:
        for a, b, c in F:
            lines.append(f"f {int(a)+1} {int(c)+1} {int(b)+1}\n")
    else:
        for a, b, c in F:
            lines.append(f"f {int(a)+1} {int(b)+1} {int(c)+1}\n")
    path.write_text("".join(lines), encoding="ascii")


def build_one_model(args):
    h16, mat_hash_by_path, compiled_vmat_hashes = args
    src_dir = ASSETS / "meshes" / h16
    meta_p = src_dir / "meta.json"
    glb_p = src_dir / f"{h16}.glb"
    if not meta_p.exists() or not glb_p.exists():
        return None

    meta = json.loads(meta_p.read_text(encoding="utf-8-sig"))
    j, buf = read_glb(glb_p)
    if j is None or not j.get("meshes"):
        return None

    out_dir = MOD_DIR / h16
    out_dir.mkdir(parents=True, exist_ok=True)
    vis_obj = out_dir / f"m_{h16}.obj"
    vmdl_p = MOD_DIR / f"m_{h16}.vmdl"

    # Build slot name -> vmat path mapping
    mats_meta = meta.get("materials") or []
    slot_to_vmat = {}
    gltf_mats = j.get("materials") or []
    name_to_vmat = {}
    for sm in mats_meta:
        mp = sm.get("material") or ""
        mh = mat_hash_by_path.get(mp)
        vmat_rel = f"materials/df_tp/mat_{mh}.vmat" if (mh and mh in compiled_vmat_hashes) else "materials/df_tp/mat_fallback.vmat"
        sn = (sm.get("name") or f"slot_{sm['slot']}").strip()
        slot_to_vmat[sm["slot"]] = vmat_rel
        name_to_vmat[sn.lower()] = vmat_rel
        if mp:
            aname = mp.split(".")[-1].strip().lower()
            name_to_vmat.setdefault(aname, vmat_rel)

    # Resolve each glTF material index -> unique OBJ material name "slot_i" and vmat
    remaps = []
    gmat_to_objmat = {}
    used_objmats = set()
    for gi, gm in enumerate(gltf_mats):
        gname = (gm.get("name") or "").strip().lower()
        vmat_rel = name_to_vmat.get(gname) or slot_to_vmat.get(gi) or "materials/df_tp/mat_fallback.vmat"
        omat = f"slot_{gi}"
        gmat_to_objmat[gi] = omat
        if omat not in used_objmats:
            used_objmats.add(omat)
            remaps.append((omat, vmat_rel))
    if not remaps:
        remaps.append(("slot_0", slot_to_vmat.get(0, "materials/df_tp/mat_fallback.vmat")))

    mname_low = (meta.get("name") or "").lower()
    is_water_plane = ("waterplan" in mname_low) or (mname_low == "plane")
    if is_water_plane:
        remaps = [(omat, "materials/df_tp/mat_tide_ocean.vmat") for omat, _ in remaps]

    # Write visual OBJ in ModelDoc OBJ coordinates: GLB (gx,gy,gz) -> (-36*gz, 36*gy, 36*gx) (det=+1!)
    v_lines = []
    vt_lines = []
    vn_lines = []
    f_lines = []
    v_off = 0
    vt_off = 0
    vn_off = 0
    total_tris = 0

    for mesh in j["meshes"]:
        for prim in mesh.get("primitives", []):
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                continue
            pos = read_accessor(j, buf, attrs["POSITION"]).astype(np.float64)
            # GLB (gx=ue_x/100, gy=ue_z/100, gz=ue_y/100) -> ModelDoc OBJ (-36*gz, 36*gy, 36*gx)
            ox = -36.0 * pos[:, 2]
            oy = 36.0 * pos[:, 1]
            oz = 36.0 * pos[:, 0]
            for x, y, z in zip(ox, oy, oz):
                v_lines.append(f"v {x:.5f} {y:.5f} {z:.5f}\n")

            has_uv = "TEXCOORD_0" in attrs
            if has_uv:
                uv = read_accessor(j, buf, attrs["TEXCOORD_0"]).astype(np.float64)
                for u, v in uv:
                    vt_lines.append(f"vt {u:.5f} {1.0 - v:.5f}\n")

            has_n = "NORMAL" in attrs
            if has_n:
                nrm = read_accessor(j, buf, attrs["NORMAL"]).astype(np.float64)
                for nx, ny, nz in zip(-nrm[:, 2], nrm[:, 1], nrm[:, 0]):
                    vn_lines.append(f"vn {nx:.5f} {ny:.5f} {nz:.5f}\n")

            mi = prim.get("material", 0)
            omat = gmat_to_objmat.get(mi, "slot_0")
            # CRITICAL: Source 2 ModelDoc OBJ importer silently drops slot_1+ unless each usemtl has its own 'g' group!
            f_lines.append(f"g grp_{omat}\nusemtl {omat}\n")

            if "indices" in prim:
                idx = read_accessor(j, buf, prim["indices"]).astype(np.int64).reshape(-1, 3)
            else:
                idx = np.arange(len(pos), dtype=np.int64).reshape(-1, 3)

            for a, b, c in idx:
                va, vb, vc = int(a) + 1 + v_off, int(b) + 1 + v_off, int(c) + 1 + v_off
                if has_uv and has_n:
                    ta, tb, tc = int(a) + 1 + vt_off, int(b) + 1 + vt_off, int(c) + 1 + vt_off
                    na, nb, nc = int(a) + 1 + vn_off, int(b) + 1 + vn_off, int(c) + 1 + vn_off
                    f_lines.append(f"f {va}/{ta}/{na} {vb}/{tb}/{nb} {vc}/{tc}/{nc}\n")
                elif has_uv:
                    ta, tb, tc = int(a) + 1 + vt_off, int(b) + 1 + vt_off, int(c) + 1 + vt_off
                    f_lines.append(f"f {va}/{ta} {vb}/{tb} {vc}/{tc}\n")
                elif has_n:
                    na, nb, nc = int(a) + 1 + vn_off, int(b) + 1 + vn_off, int(c) + 1 + vn_off
                    f_lines.append(f"f {va}//{na} {vb}//{nb} {vc}//{nc}\n")
                else:
                    f_lines.append(f"f {va} {vb} {vc}\n")
                total_tris += 1

            v_off += len(pos)
            if has_uv:
                vt_off += len(pos)
            if has_n:
                vn_off += len(pos)

    if total_tris == 0:
        return None
    obj_txt = "".join(v_lines) + "".join(vt_lines) + "".join(vn_lines) + "".join(f_lines)
    obj_changed = (not vis_obj.exists()) or (vis_obj.read_text(encoding="ascii", errors="ignore") != obj_txt)
    if obj_changed:
        vis_obj.write_text(obj_txt, encoding="ascii")

    # Build UE4 Physics Shape(s)
    is_non_solid = is_water_plane or any(k in mname_low for k in NON_SOLID_KEYWORDS)
    phys = meta.get("physics") or {}
    trace_flag = phys.get("traceFlag", "UNSET_DEFAULT")
    phys_children = []

    if not is_non_solid:
        physx_src = src_dir / f"{h16}.physx.obj"
        simple_hulls = []
        if "UseComplexAsSimple" not in trace_flag:
            has_thin_slab = False
            for b in phys.get("boxes") or []:
                dims_b = sorted([abs(float(b["x"])), abs(float(b["y"])), abs(float(b["z"]))])
                if dims_b[0] < 18.0 and dims_b[2] / max(dims_b[0], 0.1) > 80.0:
                    has_thin_slab = True
                else:
                    simple_hulls.append(make_box_ue(b))
            for s in phys.get("spheres") or []:
                simple_hulls.append(make_sphere_ue(s))
            for s in phys.get("sphyls") or []:
                r = make_sphyl_ue(s)
                if r is not None:
                    simple_hulls.append(r)
            for c in phys.get("convexes") or []:
                r = make_convex_ue(c)
                if r is not None:
                    verts_c = r[0]
                    ext = np.sort(verts_c.max(axis=0) - verts_c.min(axis=0))
                    if ext[0] < 15.0 and ext[2] / max(ext[0], 0.1) > 80.0:
                        has_thin_slab = True
                    else:
                        simple_hulls.append(r)
            if has_thin_slab:
                # Thin ground slabs/plates fail PhysicsHullFile as "Flat Hull" -> use exact PhysicsMeshFile instead!
                simple_hulls = []

        if simple_hulls and len(simple_hulls) <= 48:
            for hi, (V_ue, F_ue) in enumerate(simple_hulls):
                h_obj = out_dir / f"hull_{hi}.obj"
                write_simple_obj(h_obj, ue_to_obj_pts(V_ue), F_ue, flip_winding=True)
                phys_children.append(
                    f'\t\t\t\t\t{{\n'
                    f'\t\t\t\t\t\t_class = "PhysicsHullFile"\n'
                    f'\t\t\t\t\t\tname = "hull_{hi}"\n'
                    f'\t\t\t\t\t\tparent_bone = ""\n'
                    f'\t\t\t\t\t\tsurface_prop = "default"\n'
                    f'\t\t\t\t\t\tcollision_tags = "solid"\n'
                    f'\t\t\t\t\t\trecenter_on_parent_bone = false\n'
                    f'\t\t\t\t\t\timport_scale = 1.0\n'
                    f'\t\t\t\t\t\tfilename = "models/df_tp/{h16}/hull_{hi}.obj"\n'
                    f'\t\t\t\t\t}},\n'
                )
        elif physx_src.exists():
            # Convert PhysXPC UE4 cm OBJ -> ModelDoc OBJ (flip_winding=True)
            pv, pf = [], []
            for ln in physx_src.read_text(encoding="ascii").splitlines():
                if ln.startswith("v "):
                    p = ln.split()
                    pv.append([float(p[1]), float(p[2]), float(p[3])])
                elif ln.startswith("f "):
                    p = ln.split()
                    pf.append([int(p[1]) - 1, int(p[2]) - 1, int(p[3]) - 1])
            if pv and pf:
                p_obj = out_dir / f"phys_{h16}.obj"
                write_simple_obj(p_obj, ue_to_obj_pts(np.asarray(pv, dtype=np.float64)), np.asarray(pf, dtype=np.int32), flip_winding=True)
                phys_children.append(
                    f'\t\t\t\t\t{{\n'
                    f'\t\t\t\t\t\t_class = "PhysicsMeshFile"\n'
                    f'\t\t\t\t\t\tname = "phys_{h16}"\n'
                    f'\t\t\t\t\t\tparent_bone = ""\n'
                    f'\t\t\t\t\t\tsurface_prop = "default"\n'
                    f'\t\t\t\t\t\tcollision_tags = "solid"\n'
                    f'\t\t\t\t\t\trecenter_on_parent_bone = false\n'
                    f'\t\t\t\t\t\timport_scale = 1.0\n'
                    f'\t\t\t\t\t\tfilename = "models/df_tp/{h16}/phys_{h16}.obj"\n'
                    f'\t\t\t\t\t}},\n'
                )
        elif total_tris <= 25000:
            # Fallback (including thin ground slabs that would fail Flat Hull): exact visual mesh collision!
            phys_children.append(
                f'\t\t\t\t\t{{\n'
                f'\t\t\t\t\t\t_class = "PhysicsMeshFile"\n'
                f'\t\t\t\t\t\tname = "vis_phys"\n'
                f'\t\t\t\t\t\tparent_bone = ""\n'
                f'\t\t\t\t\t\tsurface_prop = "default"\n'
                f'\t\t\t\t\t\tcollision_tags = "solid"\n'
                f'\t\t\t\t\t\trecenter_on_parent_bone = false\n'
                f'\t\t\t\t\t\timport_scale = 1.0\n'
                f'\t\t\t\t\t\tfilename = "models/df_tp/{h16}/m_{h16}.obj"\n'
                f'\t\t\t\t\t}},\n'
            )

    remap_str = "".join(f'\t\t\t\t\t\t\t{{ from = "{a}.vmat" to = "{b}" }},\n' for a, b in remaps)
    phys_block = ""
    if phys_children:
        phys_block = (
            '\t\t\t{\n'
            '\t\t\t\t_class = "PhysicsShapeList"\n'
            '\t\t\t\tchildren =\n'
            '\t\t\t\t[\n'
            + "".join(phys_children)
            + '\t\t\t\t]\n'
            '\t\t\t},\n'
        )

    vmdl_txt = (
        '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:modeldoc32:version{c5dcef98-b629-46ab-88e3-a17c005c935e} -->\n'
        '{\n'
        '\trootNode =\n'
        '\t{\n'
        '\t\t_class = "RootNode"\n'
        '\t\tchildren =\n'
        '\t\t[\n'
        '\t\t\t{\n'
        '\t\t\t\t_class = "MaterialGroupList"\n'
        '\t\t\t\tchildren =\n'
        '\t\t\t\t[\n'
        '\t\t\t\t\t{\n'
        '\t\t\t\t\t\t_class = "DefaultMaterialGroup"\n'
        '\t\t\t\t\t\tremaps =\n'
        '\t\t\t\t\t\t[\n'
        f'{remap_str}'
        '\t\t\t\t\t\t]\n'
        '\t\t\t\t\t\tuse_global_default = false\n'
        '\t\t\t\t\t\tglobal_default_material = ""\n'
        '\t\t\t\t\t},\n'
        '\t\t\t\t]\n'
        '\t\t\t},\n'
        f'{phys_block}'
        '\t\t\t{\n'
        '\t\t\t\t_class = "RenderMeshList"\n'
        '\t\t\t\tchildren =\n'
        '\t\t\t\t[\n'
        '\t\t\t\t\t{\n'
        '\t\t\t\t\t\t_class = "RenderMeshFile"\n'
        f'\t\t\t\t\t\tfilename = "models/df_tp/{h16}/m_{h16}.obj"\n'
        '\t\t\t\t\t\timport_scale = 1.0\n'
        '\t\t\t\t\t},\n'
        '\t\t\t\t]\n'
        '\t\t\t},\n'
        '\t\t]\n'
        '\t\tmodel_archetype = ""\n'
        '\t\tprimary_associated_entity = ""\n'
        '\t\tanim_graph_name = ""\n'
        '\t}\n'
        '}\n'
    )
    vmdl_changed = (not vmdl_p.exists()) or (vmdl_p.read_text(encoding="utf-8-sig") != vmdl_txt)
    if vmdl_changed:
        vmdl_p.write_text(vmdl_txt, encoding="utf-8")
    return (str(vmdl_p), obj_changed or vmdl_changed, remaps, phys_block)


def build_override_vmdls(base_info_by_hash: dict, mi: dict, mat_hash_by_path: dict, compiled_vmat_hashes: set):
    """Build lightweight .vmdl variants for multi-slot OverrideMaterials (reusing identical .obj + physics hulls!)."""
    ov_map = {}
    ov_targets = []
    seen_ov = {}

    for ln in open(EXTRACTED / "placements.jsonl", encoding="utf-8-sig"):
        d = json.loads(ln)
        om = d.get("overrideMats")
        if not om or not any(om):
            continue
        info = mi.get(d["mesh"])
        if not info:
            continue
        h16 = info["hash"]
        if h16 not in base_info_by_hash:
            continue
        ov_hashes = tuple((mat_hash_by_path.get(m, "") if m else "") for m in om)
        if not any(h in compiled_vmat_hashes for h in ov_hashes):
            continue
        key_str = f"{h16}|" + ",".join(ov_hashes)
        if key_str in ov_map:
            continue
        ov8 = hashlib.sha256(key_str.encode("utf-8")).hexdigest()[:8]
        vmdl_name = f"m_{h16}_ov_{ov8}"
        ov_map[key_str] = f"models/df_tp/{vmdl_name}.vmdl"

        if vmdl_name in seen_ov:
            continue
        seen_ov[vmdl_name] = True

        base_remaps, phys_block = base_info_by_hash[h16]
        new_remaps = []
        for idx, (omat, old_vmat) in enumerate(base_remaps):
            oh = ov_hashes[idx] if idx < len(ov_hashes) else ""
            if oh and oh in compiled_vmat_hashes:
                new_remaps.append((omat, f"materials/df_tp/mat_{oh}.vmat"))
            else:
                new_remaps.append((omat, old_vmat))
        # Skip if identical to base model remaps
        if new_remaps == base_remaps:
            ov_map[key_str] = f"models/df_tp/m_{h16}.vmdl"
            continue

        remap_str = "".join(f'\t\t\t\t\t\t\t{{ from = "{a}.vmat" to = "{b}" }},\n' for a, b in new_remaps)
        vmdl_txt = (
            '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:modeldoc32:version{c5dcef98-b629-46ab-88e3-a17c005c935e} -->\n'
            '{\n'
            '\trootNode =\n'
            '\t{\n'
            '\t\t_class = "RootNode"\n'
            '\t\tchildren =\n'
            '\t\t[\n'
            '\t\t\t{\n'
            '\t\t\t\t_class = "MaterialGroupList"\n'
            '\t\t\t\tchildren =\n'
            '\t\t\t\t[\n'
            '\t\t\t\t\t{\n'
            '\t\t\t\t\t\t_class = "DefaultMaterialGroup"\n'
            '\t\t\t\t\t\tremaps =\n'
            '\t\t\t\t\t\t[\n'
            f'{remap_str}'
            '\t\t\t\t\t\t]\n'
            '\t\t\t\t\t\tuse_global_default = false\n'
            '\t\t\t\t\t\tglobal_default_material = ""\n'
            '\t\t\t\t\t},\n'
            '\t\t\t\t]\n'
            '\t\t\t},\n'
            f'{phys_block}'
            '\t\t\t{\n'
            '\t\t\t\t_class = "RenderMeshList"\n'
            '\t\t\t\tchildren =\n'
            '\t\t\t\t[\n'
            '\t\t\t\t\t{\n'
            '\t\t\t\t\t\t_class = "RenderMeshFile"\n'
            f'\t\t\t\t\t\tfilename = "models/df_tp/{h16}/m_{h16}.obj"\n'
            '\t\t\t\t\t\timport_scale = 1.0\n'
            '\t\t\t\t\t},\n'
            '\t\t\t\t]\n'
            '\t\t\t},\n'
            '\t\t]\n'
            '\t\tmodel_archetype = ""\n'
            '\t\tprimary_associated_entity = ""\n'
            '\t\tanim_graph_name = ""\n'
            '\t}\n'
            '}\n'
        )
        vp = MOD_DIR / f"{vmdl_name}.vmdl"
        changed = (not vp.exists()) or (vp.read_text(encoding="utf-8-sig") != vmdl_txt)
        if changed:
            vp.write_text(vmdl_txt, encoding="utf-8")
        if changed or not (GAME / "models" / "df_tp" / f"{vmdl_name}.vmdl_c").exists():
            ov_targets.append(str(vp))

    (EXTRACTED / "override_vmdl_map.json").write_text(json.dumps(ov_map, indent=2), encoding="utf-8")
    print(f"Prepared {len(ov_map)} override mappings ({len(ov_targets)} new/changed override .vmdls to compile)", flush=True)
    return ov_targets


def _bake_hd_tide_terrain_textures(kept_tiles):
    """Bake rich 2048x2048 HD albedo + normal map from real extracted UE4 HD Tide Prison terrain textures!
    Replaces monochrome gray Tide_She2_8K.png so land dirt/grass/cliff rock looks vibrant and seabed refracts bright turquoise."""
    tex_src_dir = EXTRACTED / "terrain_tex"
    out_c = MAT_C / "t" / "terrain_tide_prison_c.png"
    out_n = MAT_C / "t" / "terrain_tide_prison_n.png"
    N = 2048

    H_grid = np.full((N, N), -9500.0, dtype=np.float32)
    for t in kept_tiles:
        bx, by, _ = t["boundsOrigin"]
        R, C = t["rows"], t["cols"]
        hs = float(t["geomScale"][0])
        H = (np.asarray(t["heights"], dtype=np.float32).reshape(R, C) * hs)
        x0 = max(0, int(round((bx - 6300.0) / 100800.0 * N)))
        x1 = min(N, int(round((bx + 6300.0) / 100800.0 * N)))
        y0 = max(0, int(round((by - 6300.0 + 100800.0) / 100800.0 * N)))
        y1 = min(N, int(round((by + 6300.0 + 100800.0) / 100800.0 * N)))
        if x1 <= x0 or y1 <= y0:
            continue
        H_yx = H[::-1, :].T
        H_im = Image.fromarray(H_yx, mode="F").resize((x1 - x0, y1 - y0), Image.Resampling.BILINEAR)
        H_grid[y0:y1, x0:x1] = np.asarray(H_im, dtype=np.float32)

    Z_cs2 = H_grid * SCALE + OZ
    gy, gx = np.gradient(Z_cs2, 36288.0 / N)
    slope = np.sqrt(gx * gx + gy * gy)

    radar_src = EXTRACTED / "radar_raw" / "Tide" / "Tide_She2_8K.png"
    if radar_src.exists():
        with Image.open(radar_src) as rim:
            luma = np.asarray(rim.convert("L").resize((N, N), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    else:
        luma = np.full((N, N), 0.35, dtype=np.float32)

    def load_tiled(fname: str, tile_size: int = 256, fallback_rgb=(128, 128, 128)):
        tp = tex_src_dir / fname
        if tp.exists():
            with Image.open(tp) as im:
                arr = np.asarray(im.convert("RGB").resize((tile_size, tile_size), Image.Resampling.LANCZOS), dtype=np.float32)
        else:
            arr = np.full((tile_size, tile_size, 3), fallback_rgb, dtype=np.float32)
        rep = N // tile_size
        return np.tile(arr, (rep, rep, 1))

    sand_c = load_tiled("T_Terrain_Sand_10_HD_C.png", 256, (158, 146, 122))
    sand_n = load_tiled("T_Terrain_Sand_10_HD_N.png", 256, (128, 128, 255))
    grass_c = load_tiled("T_Terrain_Grass_10_HD_C.png", 256, (76, 98, 56))
    grass_n = load_tiled("T_Terrain_Grass_10_HD_N.png", 256, (128, 128, 255))
    soil_c = load_tiled("T_Terrain_Soil_03_HD_C.png", 256, (112, 92, 72))
    soil_n = load_tiled("T_Terrain_Soil_03_HD_N.png", 256, (128, 128, 255))
    gravel_c = load_tiled("T_Tide_Terrain_Gravel_14B_HD_C.png", 256, (124, 118, 108))
    gravel_n = load_tiled("T_Terrain_Gravel_14B_HD_N.png", 256, (128, 128, 255))
    rock_c = load_tiled("T_Terrain_Rock_05_Tide_HD_C.png", 256, (116, 112, 104))
    rock_n = load_tiled("T_Terrain_Rock_05_HD_N.png", 256, (128, 128, 255))

    seabed_c = np.clip(sand_c * 0.72 + gravel_c * 0.28 + 26.0, 0, 255)
    seabed_n = sand_n

    def smoothstep(e0, e1, x):
        t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
        return t * t * (3.0 - 2.0 * t)

    w_seabed = 1.0 - smoothstep(370.0, 440.0, Z_cs2)
    w_shore = (1.0 - w_seabed) * (1.0 - smoothstep(440.0, 560.0, Z_cs2))
    w_rock = (1.0 - w_seabed) * smoothstep(0.34, 0.72, slope)
    w_land = np.clip(1.0 - w_seabed - w_shore - w_rock, 0.0, 1.0)

    w_gravel_frac = smoothstep(0.32, 0.56, luma)
    w_grass_frac = (1.0 - w_gravel_frac) * smoothstep(0.10, 0.30, luma)
    w_soil_frac = np.clip(1.0 - w_gravel_frac - w_grass_frac, 0.0, 1.0)

    land_c = grass_c * w_grass_frac[..., None] + soil_c * w_soil_frac[..., None] + gravel_c * w_gravel_frac[..., None]
    land_n = grass_n * w_grass_frac[..., None] + soil_n * w_soil_frac[..., None] + gravel_n * w_gravel_frac[..., None]

    albedo = (
        seabed_c * w_seabed[..., None]
        + sand_c * w_shore[..., None]
        + rock_c * w_rock[..., None]
        + land_c * w_land[..., None]
    )
    macro = 0.90 + 0.22 * np.clip((luma - 0.12) / 0.65, 0.0, 1.0)
    albedo = np.clip(albedo * (w_seabed[..., None] + (1.0 - w_seabed[..., None]) * macro[..., None]), 0, 255)

    normal = (
        seabed_n * w_seabed[..., None]
        + sand_n * w_shore[..., None]
        + rock_n * w_rock[..., None]
        + land_n * w_land[..., None]
    )
    Image.fromarray(albedo.astype(np.uint8), mode="RGB").save(out_c)
    Image.fromarray(np.clip(normal, 0, 255).astype(np.uint8), mode="RGB").save(out_n)
    print(f"Baked HD Tide Prison terrain textures ({N}x{N}): mean_rgb={albedo.mean(axis=(0,1)).round(1).tolist()}", flush=True)


def _write_tide_ocean_vmat():
    """Create bright, crisp, non-oily coastal turquoise csgo_water_fancy material for Tide Prison ocean & harbors."""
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
    ocean_vmat = MAT_C / "mat_tide_ocean.vmat"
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
        '\t"TextureDebris"\t"materials/df_tp/water_shared/water_debris_ancient_color_psd_32a805d0.png"\n'
        '\t"TextureDebrisNormal"\t"materials/df_tp/water_shared/water_debris_ancient_normal_psd_e1389471.png"\n'
        '\t"TextureFoam"\t"materials/df_tp/water_shared/water_foam_normal_psd_9e59106f.png"\n'
        '\t"TextureLowEndCubeMap"\t"materials/df_tp/water_shared/sky_dust_cube_pfm_22d042c9.exr"\n'
        '\t"TextureWavesNormalHeight"\t"materials/default/default.tga"\n'
        '\t"Attributes"\n\t{\n\t\t"mapbuilder.nonsolid"\t"1"\n\t\t"mapbuilder.water"\t"1"\n\t}\n'
        '\t"SystemAttributes"\n\t{\n\t\t"PhysicsSurfaceProperties"\t"water"\n\t}\n'
        '}\n',
        encoding="utf-8",
    )
    return ocean_vmat


def build_terrain_models():
    """Build chunked Tide Prison PhysX 3.4 heightfield terrain VMDLs + seamless ocean water mesh + exact 2D swim rects!"""
    TER_DIR.mkdir(parents=True, exist_ok=True)
    (MAT_C / "t").mkdir(parents=True, exist_ok=True)

    ocean_vmat = _write_tide_ocean_vmat()

    tile_files = sorted((EXTRACTED / "terrain_tiles").glob("*.json"))
    kept_tiles = [json.loads(tf.read_text(encoding="utf-8-sig")) for tf in tile_files]

    _bake_hd_tide_terrain_textures(kept_tiles)

    ter_vmat = MAT_C / "terrain_tide_prison.vmat"
    ter_vmat.write_text(
        'Layer0\n{\n'
        '\tshader "csgo_complex.vfx"\n'
        '\tF_METALNESS_TEXTURE 1\n'
        '\tF_SELF_ILLUM 0\n'
        '\tF_ALPHA_TEST 0\n'
        '\tF_TRANSLUCENT 0\n'
        '\tTextureColor "materials/df_tp/t/terrain_tide_prison_c.png"\n'
        '\tTextureNormal "materials/df_tp/t/terrain_tide_prison_n.png"\n'
        '\tTextureRoughness "materials/df_tp/shared/white.png"\n'
        '\tTextureMetalness "materials/df_tp/shared/black.png"\n'
        '\tTextureAmbientOcclusion "materials/df_tp/shared/white.png"\n'
        '}\n',
        encoding="utf-8",
    )

    uv_x0, uv_x_span = 0.0, 100800.0
    uv_y0, uv_y_span = -100800.0, 100800.0

    chunks = {}
    for t in kept_tiles:
        bx, by, _ = t["boundsOrigin"]
        cx = int(max(0, min(3, bx // 25200.0)))
        cy = int(max(0, min(3, (by + 100800.0) // 25200.0)))
        chunks.setdefault((cx, cy), []).append(t)

    terrain_vmdls = []
    terrain_manifest = []
    step = 2
    TER_X_MIN, TER_X_MAX = -8600.0, 12000.0
    TER_Y_MIN, TER_Y_MAX = -11200.0, 9800.0

    for (cx, cy), tlist in sorted(chunks.items()):
        cname = f"terrain_c{cx}_{cy}"
        obj_p = TER_DIR / f"{cname}.obj"
        vmdl_p = TER_DIR / f"{cname}.vmdl"

        # Pass 1: identify triangles strictly inside playable terrain envelope & only referenced vertices
        vert_coords = {}  # (t_idx, i, j) -> (cs_x, cs_y, cs_z, u, v)
        kept_tris = []    # list of ((t_idx, i0, j0), (t_idx, i1, j1), (t_idx, i2, j2))

        for t_idx, t in enumerate(tlist):
            bx, by, _ = t["boundsOrigin"]
            R, C = t["rows"], t["cols"]
            hs = float(t["geomScale"][0])
            H = np.asarray(t["heights"], dtype=np.float64).reshape(R, C) * hs
            M = np.frombuffer(base64.b64decode(t["mat0"]), dtype=np.uint8).reshape(R, C) if isinstance(t["mat0"], str) else np.asarray(t["mat0"], dtype=np.uint8).reshape(R, C)

            rs = list(range(0, R, step))
            if rs[-1] != R - 1: rs.append(R - 1)
            cs = list(range(0, C, step))
            if cs[-1] != C - 1: cs.append(C - 1)
            nr, nc = len(rs), len(cs)

            cs_xs = np.empty(nr, dtype=np.float64)
            us = np.empty(nr, dtype=np.float64)
            for i, ri in enumerate(rs):
                ue_x = (bx + 6300.0) - ri * 100.0
                cs_xs[i] = SCALE * ue_x + OX
                us[i] = max(0.0, min(1.0, (ue_x - uv_x0) / uv_x_span))

            cs_ys = np.empty(nc, dtype=np.float64)
            vs = np.empty(nc, dtype=np.float64)
            for j, ci in enumerate(cs):
                ue_y = (by - 6300.0) + ci * 100.0
                cs_ys[j] = -SCALE * ue_y + OY
                vs[j] = max(0.0, min(1.0, 1.0 - (ue_y - uv_y0) / uv_y_span))

            in_x = (cs_xs >= TER_X_MIN) & (cs_xs <= TER_X_MAX)
            in_y = (cs_ys >= TER_Y_MIN) & (cs_ys <= TER_Y_MAX)
            in_bounds = in_x[:, None] & in_y[None, :]

            def ensure_v(i, j):
                k = (t_idx, i, j)
                if k not in vert_coords:
                    ri, ci = rs[i], cs[j]
                    cs_z = SCALE * H[ri, ci] + OZ
                    vert_coords[k] = (float(cs_xs[i]), float(cs_ys[j]), float(cs_z), float(us[i]), float(vs[j]))
                return k

            for i in range(nr - 1):
                for j in range(nc - 1):
                    if not (in_bounds[i, j] and in_bounds[i + 1, j] and in_bounds[i, j + 1] and in_bounds[i + 1, j + 1]):
                        continue
                    r0, c0 = rs[i], cs[j]
                    if (int(M[r0, c0]) & 127) == 127 or (int(M[r0, min(c0 + 1, C - 1)]) & 127) == 127:
                        continue
                    k00 = ensure_v(i, j)
                    k10 = ensure_v(i + 1, j)
                    k01 = ensure_v(i, j + 1)
                    k11 = ensure_v(i + 1, j + 1)
                    kept_tris.append((k00, k11, k01))
                    kept_tris.append((k00, k10, k11))

        tri_cnt = len(kept_tris)
        if tri_cnt == 0 or not vert_coords:
            continue

        # Recompute chunk_cs2 from centroid of kept terrain vertices (never mean(boundsOrigin)!)
        ordered_keys = sorted(vert_coords.keys())
        arr_xyz = np.array([[vert_coords[k][0], vert_coords[k][1], vert_coords[k][2]] for k in ordered_keys], dtype=np.float64)
        chunk_cs2 = [
            round(float(arr_xyz[:, 0].mean()), 3),
            round(float(arr_xyz[:, 1].mean()), 3),
            round(float(arr_xyz[:, 2].mean()), 3),
        ]

        v_lines, vt_lines, f_lines = [], [], ["usemtl terrain_mat\n"]
        key_to_obj_idx = {}
        for idx1, k in enumerate(ordered_keys, start=1):
            cs_x, cs_y, cs_z, u, v = vert_coords[k]
            dx = cs_x - chunk_cs2[0]
            dy_cs = cs_y - chunk_cs2[1]
            dz_cs = cs_z - chunk_cs2[2]
            v_lines.append(f"v {dy_cs:.4f} {dz_cs:.4f} {dx:.4f}\n")
            vt_lines.append(f"vt {u:.5f} {v:.5f}\n")
            key_to_obj_idx[k] = idx1

        for ka, kb, kc in kept_tris:
            ia, ib, ic = key_to_obj_idx[ka], key_to_obj_idx[kb], key_to_obj_idx[kc]
            f_lines.append(f"f {ia}/{ia} {ib}/{ib} {ic}/{ic}\n")
        obj_p.write_text("".join(v_lines) + "".join(vt_lines) + "".join(f_lines), encoding="ascii")
        vmdl_p.write_text(
            '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:modeldoc32:version{c5dcef98-b629-46ab-88e3-a17c005c935e} -->\n'
            '{\n\trootNode =\n\t{\n\t\t_class = "RootNode"\n\t\tchildren =\n\t\t[\n'
            '\t\t\t{\n\t\t\t\t_class = "MaterialGroupList"\n\t\t\t\tchildren =\n\t\t\t\t[\n'
            '\t\t\t\t\t{\n\t\t\t\t\t\t_class = "DefaultMaterialGroup"\n'
            '\t\t\t\t\t\tremaps = [ { from = "terrain_mat.vmat" to = "materials/df_tp/terrain_tide_prison.vmat" }, ]\n'
            '\t\t\t\t\t\tuse_global_default = false\n\t\t\t\t\t\tglobal_default_material = ""\n'
            '\t\t\t\t\t},\n'
            '\t\t\t\t]\n\t\t\t},\n'
            '\t\t\t{\n\t\t\t\t_class = "PhysicsShapeList"\n\t\t\t\tchildren =\n\t\t\t\t[\n'
            '\t\t\t\t\t{\n\t\t\t\t\t\t_class = "PhysicsMeshFile"\n'
            f'\t\t\t\t\t\tname = "{cname}_phys"\n\t\t\t\t\t\tparent_bone = ""\n'
            '\t\t\t\t\t\tsurface_prop = "dirt"\n\t\t\t\t\t\tcollision_tags = "solid"\n'
            '\t\t\t\t\t\trecenter_on_parent_bone = false\n\t\t\t\t\t\timport_scale = 1.0\n'
            f'\t\t\t\t\t\tfilename = "models/df_tp_terrain/{cname}.obj"\n\t\t\t\t\t}},\n'
            '\t\t\t\t]\n\t\t\t},\n'
            '\t\t\t{\n\t\t\t\t_class = "RenderMeshList"\n\t\t\t\tchildren =\n\t\t\t\t[\n'
            '\t\t\t\t\t{\n\t\t\t\t\t\t_class = "RenderMeshFile"\n'
            f'\t\t\t\t\t\tfilename = "models/df_tp_terrain/{cname}.obj"\n\t\t\t\t\t\timport_scale = 1.0\n\t\t\t\t\t}},\n'
            '\t\t\t\t]\n\t\t\t},\n'
            '\t\t]\n\t\tmodel_archetype = ""\n\t\tprimary_associated_entity = ""\n\t\tanim_graph_name = ""\n\t}\n}\n',
            encoding="utf-8",
        )
        terrain_vmdls.append(str(vmdl_p))
        terrain_manifest.append({"name": cname, "model": f"models/df_tp_terrain/{cname}.vmdl", "origin": chunk_cs2, "tris": tri_cnt, "tiles": len(tlist)})

    keep_names = {x["name"] for x in terrain_manifest}
    for d in (TER_DIR, GAME / "models" / "df_tp_terrain"):
        if d.is_dir():
            for p in d.iterdir():
                if p.is_file() and p.name.startswith("terrain_"):
                    stem = p.name.split(".")[0]
                    if stem not in keep_names:
                        p.unlink(missing_ok=True)

    ocean_cells = set()
    STEP_UE = 1000.0
    OCEAN_Z_UE = -7850.0
    OCEAN_Z_CS2 = round(SCALE * OCEAN_Z_UE + OZ, 3)
    OCEAN_X_MIN, OCEAN_X_MAX = -8400.0, 12450.0
    OCEAN_Y_MIN, OCEAN_Y_MAX = -11000.0, 9600.0
    HALF_CELL_CS2 = 0.5 * STEP_UE * SCALE  # 180.0
    for ln in open(EXTRACTED / "placements.jsonl", encoding="utf-8-sig"):
        d = json.loads(ln)
        if d["layer"] != "WaterMesh" or abs(d["pos"][2] - OCEAN_Z_UE) > 10.0:
            continue
        cx_cs2 = SCALE * d["pos"][0] + OX
        cy_cs2 = -SCALE * d["pos"][1] + OY
        if (cx_cs2 + HALF_CELL_CS2 < OCEAN_X_MIN) or (cx_cs2 - HALF_CELL_CS2 > OCEAN_X_MAX) or (cy_cs2 + HALF_CELL_CS2 < OCEAN_Y_MIN) or (cy_cs2 - HALF_CELL_CS2 > OCEAN_Y_MAX):
            continue
        gx = int(round(d["pos"][0] / STEP_UE))
        gy = int(round(d["pos"][1] / STEP_UE))
        ocean_cells.add((gx, gy))

    remaining = set(ocean_cells)
    merged_rects = []
    for gx, gy in sorted(ocean_cells):
        if (gx, gy) not in remaining:
            continue
        x1 = gx
        while (x1 + 1, gy) in remaining:
            x1 += 1
        y1 = gy
        while all((x, y1 + 1) in remaining for x in range(gx, x1 + 1)):
            y1 += 1
        for x in range(gx, x1 + 1):
            for y in range(gy, y1 + 1):
                remaining.remove((x, y))
        merged_rects.append((gx, gy, x1, y1))

    ov_lines, ovt_lines, of_lines = [], [], ["usemtl ocean_mat\n"]
    swim_rects = []
    vi = 1
    for gx0, gy0, gx1, gy1 in merged_rects:
        ue_x0 = (gx0 - 0.5) * STEP_UE
        ue_x1 = (gx1 + 0.5) * STEP_UE
        ue_y0 = (gy0 - 0.5) * STEP_UE
        ue_y1 = (gy1 + 0.5) * STEP_UE
        x0 = max(OCEAN_X_MIN, min(OCEAN_X_MAX, SCALE * ue_x0 + OX))
        x1 = max(OCEAN_X_MIN, min(OCEAN_X_MAX, SCALE * ue_x1 + OX))
        y0 = max(OCEAN_Y_MIN, min(OCEAN_Y_MAX, -SCALE * ue_y1 + OY))
        y1 = max(OCEAN_Y_MIN, min(OCEAN_Y_MAX, -SCALE * ue_y0 + OY))
        if x1 <= x0 + 1.0 or y1 <= y0 + 1.0:
            continue
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        for px, py in pts:
            ov_lines.append(f"v {py:.4f} 0.0000 {px:.4f}\n")
            ovt_lines.append(f"vt {px / 512.0:.4f} {py / 512.0:.4f}\n")
        of_lines.append(f"f {vi}/{vi} {vi+1}/{vi+1} {vi+2}/{vi+2}\n")
        of_lines.append(f"f {vi}/{vi} {vi+2}/{vi+2} {vi+3}/{vi+3}\n")
        vi += 4
        swim_rects.append({
            "cx": round((x0 + x1) * 0.5, 2),
            "cy": round((y0 + y1) * 0.5, 2),
            "surface_z": OCEAN_Z_CS2,
            "hx": round((x1 - x0) * 0.5, 2),
            "hy": round((y1 - y0) * 0.5, 2),
            "depth": 2600.0,
            "tag": "ocean",
        })

    INTERIOR_WATER_BASINS = [
        (-4906.0, -2314.0, -8366.0, -5774.0, -144.0, 900.0, "harbor_02j"),
        (-2314.0,  1574.0, -8510.0, -5774.0, -144.0, 900.0, "harbor_02i"),
        ( 1574.0,  4886.0, -8510.0, -5774.0, -144.0, 900.0, "harbor_02h"),
        (-2314.0,  1574.0, -5774.0, -3038.0, -144.0, 900.0, "harbor_02g"),
        (-5482.0, -2314.0, -5774.0, -2894.0, -144.0, 900.0, "harbor_02f"),
        (-5194.0, -2602.0, -2894.0,   -14.0, -144.0, 900.0, "harbor_02e"),
        (-4906.0, -2602.0,   -14.0,  3280.0, -144.0, 900.0, "harbor_02d"),
        (-4906.0, -1162.0,  3280.0,  6034.0, -144.0, 900.0, "harbor_02c"),
        (-1162.0,  1718.0,  4882.0,  6610.0, -144.0, 900.0, "harbor_02b"),
        (   62.0,  1358.0,  2740.0,  4882.0, -144.0, 900.0, "harbor_02a"),
        ( 1574.0,  4886.0, -5774.0, -3038.0, -144.0, 900.0, "harbor_02"),
        ( 4467.0,  5581.0,  5408.0,  6514.0,  113.7, 700.0, "canal_03a"),
        ( 4993.0,  6676.0,  4662.0,  6191.0,  429.2, 700.0, "canal_03b"),
        ( 2575.0,  5654.0,  2924.0,  6003.0, -221.9, 700.0, "canal_05"),
        (-2728.0,  -818.0,  1906.0,  3816.0, -388.8, 700.0, "dungeon_plane"),
        (-1934.0,  2278.0, -1709.0,   343.0, -1921.7, 700.0, "deep_06a"),
        (-1934.0,  2278.0,   612.0,  2664.0, -1921.7, 700.0, "deep_06b"),
    ]
    for x0, x1, y0, y1, sz, dep, tag in INTERIOR_WATER_BASINS:
        swim_rects.append({
            "cx": round((x0 + x1) * 0.5, 2),
            "cy": round((y0 + y1) * 0.5, 2),
            "surface_z": sz,
            "hx": round((x1 - x0) * 0.5, 2),
            "hy": round((y1 - y0) * 0.5, 2),
            "depth": dep,
            "tag": tag,
        })

    ocean_obj = TER_DIR / "tide_ocean_surface.obj"
    ocean_vmdl = TER_DIR / "tide_ocean_surface.vmdl"
    ocean_obj.write_text("".join(ov_lines) + "".join(ovt_lines) + "".join(of_lines), encoding="ascii")
    ocean_vmdl.write_text(
        '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:modeldoc32:version{c5dcef98-b629-46ab-88e3-a17c005c935e} -->\n'
        '{\n\trootNode =\n\t{\n\t\t_class = "RootNode"\n\t\tchildren =\n\t\t[\n'
        '\t\t\t{\n\t\t\t\t_class = "MaterialGroupList"\n\t\t\t\tchildren =\n\t\t\t\t[\n'
        '\t\t\t\t\t{\n\t\t\t\t\t\t_class = "DefaultMaterialGroup"\n'
        '\t\t\t\t\t\tremaps = [ { from = "ocean_mat.vmat" to = "materials/df_tp/mat_tide_ocean.vmat" }, ]\n'
        '\t\t\t\t\t\tuse_global_default = false\n\t\t\t\t\t\tglobal_default_material = ""\n'
        '\t\t\t\t\t},\n'
        '\t\t\t\t]\n\t\t\t},\n'
        '\t\t\t{\n\t\t\t\t_class = "RenderMeshList"\n\t\t\t\tchildren =\n\t\t\t\t[\n'
        '\t\t\t\t\t{\n\t\t\t\t\t\t_class = "RenderMeshFile"\n'
        '\t\t\t\t\t\tfilename = "models/df_tp_terrain/tide_ocean_surface.obj"\n\t\t\t\t\t\timport_scale = 1.0\n\t\t\t\t\t},\n'
        '\t\t\t\t]\n\t\t\t},\n'
        '\t\t]\n\t\tmodel_archetype = ""\n\t\tprimary_associated_entity = ""\n\t\tanim_graph_name = ""\n\t}\n}\n',
        encoding="utf-8",
    )
    terrain_vmdls.append(str(ocean_vmdl))
    terrain_manifest.append({"name": "tide_ocean_surface", "model": "models/df_tp_terrain/tide_ocean_surface.vmdl", "origin": [0.0, 0.0, OCEAN_Z_CS2], "tris": len(merged_rects) * 2, "tiles": len(ocean_cells), "solid": False})
    (EXTRACTED / "water_swim_rects.json").write_text(json.dumps(swim_rects, indent=2), encoding="utf-8")
    (ROOT / "gameplay").mkdir(parents=True, exist_ok=True)
    (ROOT / "gameplay" / "water_swim_rects.json").write_text(json.dumps(swim_rects, indent=2), encoding="utf-8")
    (EXTRACTED / "terrain_chunks_manifest.json").write_text(json.dumps(terrain_manifest, indent=2), encoding="utf-8")
    print(f"Built {len(terrain_vmdls)-1} Tide Prison terrain chunks + 1 seamless ocean surface ({len(ocean_cells)} cells -> {len(merged_rects)} ocean rects + {len(INTERIOR_WATER_BASINS)} interior water rects)", flush=True)
    return [str(ocean_vmat), str(ter_vmat)] + terrain_vmdls

def main():
    t0 = time.time()
    MOD_DIR.mkdir(parents=True, exist_ok=True)

    mm = json.loads((ASSETS / "materials_meta.json").read_text(encoding="utf-8-sig"))
    mat_hash_by_path = {mp: info["hash"] for mp, info in mm.items()}
    compiled_vmat_hashes = {p.name[4:-7] for p in MAT_G.glob("mat_*.vmat_c")}
    print(f"Loaded {len(compiled_vmat_hashes)} compiled Tide Prison materials.", flush=True)

    # 1. Build terrain chunks + terrain material
    terrain_targets = build_terrain_models()

    # 2. Build all 3,086 static mesh VMDLs in parallel
    mi = json.loads((ASSETS / "mesh_index.json").read_text(encoding="utf-8-sig"))
    hashes = sorted({v["hash"] for v in mi.values()})
    print(f"Generating {len(hashes)} Tide Prison .vmdl + UE4 physics files...", flush=True)

    vmdl_targets = []
    changed_vmdls = set()
    base_info_by_hash = {}
    workers = max(4, min(12, os.cpu_count() or 8))
    done = 0
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(build_one_model, (h, mat_hash_by_path, compiled_vmat_hashes)): h for h in hashes}
        for f in as_completed(futs):
            h = futs[f]
            res = f.result()
            if res:
                vp, changed, remaps, phys_block = res
                vmdl_targets.append(vp)
                base_info_by_hash[h] = (remaps, phys_block)
                if changed:
                    changed_vmdls.add(vp)
            done += 1
            if done % 500 == 0 or done == len(hashes):
                print(f"  Generated {done}/{len(hashes)} models ({time.time()-t0:.1f}s) changed={len(changed_vmdls)}", flush=True)

    # 2b. Build all lightweight OverrideMaterials .vmdl variants
    ov_targets = build_override_vmdls(base_info_by_hash, mi, mat_hash_by_path, compiled_vmat_hashes)

    no_compile = ("--no-compile" in sys.argv) or ("--skip-rc" in sys.argv)
    if no_compile:
        print(
            f"DONE build_models_and_terrain (--no-compile) in {time.time()-t0:.1f}s! "
            f"Generated {len(terrain_targets)-2} terrain/ocean .vmdls, {len(vmdl_targets)} prop .vmdls, {len(ov_targets)} override .vmdls (skipped resourcecompiler.exe).",
            flush=True,
        )
        return

    # 3. Compile terrain material + terrain VMDLs + all changed/missing prop & override VMDLs via resourcecompiler.exe!
    env = os.environ.copy()
    for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
        p = ROOT / "env" / k
        p.mkdir(parents=True, exist_ok=True)
        env[k] = str(p)

    # Force-recompile terrain material & terrain VMDLs with verified MapInfoConfig_Dam UVs!
    print(f"Force-compiling terrain material + {len(terrain_targets)-1} terrain VMDLs...", flush=True)
    r_ter = subprocess.run([str(RC_EXE), "-game", str(GAME), "-nop4", "-f"] + terrain_targets, env=env, capture_output=True, text=True, timeout=600)
    if r_ter.returncode != 0:
        print("TERRAIN COMPILE WARN:", r_ter.stdout[-800:], r_ter.stderr[-800:], flush=True)

    # Compile changed or missing prop VMDLs + all override VMDLs with -f!
    todo_vmdls = [
        vp for vp in sorted(vmdl_targets)
        if vp in changed_vmdls or not (GAME / "models" / "df_tp" / (Path(vp).name + "_c")).exists()
    ] + sorted(ov_targets)
    print(f"Compiling {len(todo_vmdls)} Tide Prison prop + override .vmdl models...", flush=True)
    failed = []

    def compile_batch(batch):
        r = subprocess.run([str(RC_EXE), "-game", str(GAME), "-nop4", "-fshallow"] + batch, env=env, capture_output=True, text=True, timeout=600)
        if r.returncode == 0:
            return
        if len(batch) == 1:
            failed.append(batch[0])
            return
        mid = len(batch) // 2
        compile_batch(batch[:mid])
        compile_batch(batch[mid:])

    bs = 80
    for i in range(0, len(todo_vmdls), bs):
        batch = todo_vmdls[i : i + bs]
        compile_batch(batch)
        if (i // bs) % 5 == 0 or i + bs >= len(todo_vmdls):
            print(f"  Compiled models {min(i + bs, len(todo_vmdls))}/{len(todo_vmdls)} ({time.time()-t0:.1f}s) failed={len(failed)}", flush=True)

    comp_props = len(list((GAME / "models" / "df_tp").glob("*.vmdl_c")))
    comp_ter = len(list((GAME / "models" / "df_tp_terrain").glob("*.vmdl_c")))
    tot_mb = (
        sum(p.stat().st_size for p in (GAME / "models" / "df_tp").rglob("*") if p.is_file())
        + sum(p.stat().st_size for p in (GAME / "models" / "df_tp_terrain").rglob("*") if p.is_file())
    ) / 1048576.0
    print(f"DONE build_models_and_terrain in {time.time()-t0:.1f}s! props={comp_props}/{len(hashes)}, terrain={comp_ter}, size={tot_mb:.1f} MiB, failed={len(failed)}", flush=True)
    if failed:
        (ROOT / "failed_vmdls.txt").write_text("\n".join(failed), encoding="utf-8")


if __name__ == "__main__":
    main()
