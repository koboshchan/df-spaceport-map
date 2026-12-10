import argparse
import base64
import hashlib
import json
import math
import os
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

ROOT = Path(r"F:\dfcs\df-zerodam-20261208")
ASSETS = ROOT / "assets"
EXTRACTED = ROOT / "extracted"
CONTENT = ROOT / "content" / "zerodam"
GAME = ROOT / "game" / "zerodam"
MOD_DIR = CONTENT / "models" / "df_zd"
TER_DIR = CONTENT / "models" / "df_zd_terrain"
MAT_C = CONTENT / "materials" / "df_zd"
MAT_G = GAME / "materials" / "df_zd"
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC_EXE = CS / "game" / "bin" / "win64" / "resourcecompiler.exe"

# Exact verified Zero Dam UE4 (cm) -> CS2 (units) transform
SCALE = 0.36
OX, OY, OZ = -129600.0, -275760.0, 6120.0

NON_SOLID_KEYWORDS = (
    "decal", "rebar", "decor_grass", "litter", "papers", "bullet",
    "trafficcone", "macadam", "weathercloth", "watermesh", "generateriver",
    "water_surface", "puddle", "cobweb", "graffiti", "poster", "sticker",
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


WORLD_CLIP_LIMIT = 15950.0
CLIP_MESH_NAMES = {
    "sm_m_building_industrial_dammain_02",
    "sm_m_building_industrial_dammain_03",
    "sm_m_building_industrial_dammain_04",
    "sm_m_building_industrial_dammain_04_railings",
    "sm_m_building_industrial_dammain_02_decal",
    "sm_m_building_industrial_dammain_03_decal_01",
    "sm_m_building_industrial_dammain_04_decal",
    "sm_building_industrial_dammain_03_ground_05",
    "sm_m_building_industrial_dammain_07_decal",
    "sm_m_building_transport_entrance_01c",
    "sm_m_building_transport_entrance_01c_decal",
    "sm_m_building_transport_entrance_01e",
    "sm_m_building_transport_entrance_01h",
    "sm_m_building_transport_entrance_01j",
    "sm_m_building_transport_tunnel_02",
    "sm_m_building_transport_tunnel_02b",
}


def _cs2_qangle_mat(pitch_deg: float, yaw_deg: float, roll_deg: float) -> np.ndarray:
    sp, cp = math.sin(math.radians(pitch_deg)), math.cos(math.radians(pitch_deg))
    sy, cy = math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg))
    sr, cr = math.sin(math.radians(roll_deg)), math.cos(math.radians(roll_deg))
    rz = np.array([[cy, -sy, 0.0], [sy, cy, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    ry = np.array([[cp, 0.0, sp], [0.0, 1.0, 0.0], [-sp, 0.0, cp]], dtype=np.float64)
    rx = np.array([[1.0, 0.0, 0.0], [0.0, cr, -sr], [0.0, sr, cr]], dtype=np.float64)
    return rz @ ry @ rx


def _clip_poly_plane(poly, axis: int, bound: float, keep_ge: bool):
    if not poly:
        return []
    out = []
    n = len(poly)
    for i in range(n):
        v0 = poly[i]
        v1 = poly[(i + 1) % n]
        p0, uv0, n0 = v0
        p1, uv1, n1 = v1
        in0 = (p0[axis] >= bound) if keep_ge else (p0[axis] <= bound)
        in1 = (p1[axis] >= bound) if keep_ge else (p1[axis] <= bound)
        if in0 and in1:
            out.append(v1)
        elif in0 and not in1:
            denom = p1[axis] - p0[axis]
            t = 0.0 if abs(denom) < 1e-12 else (bound - p0[axis]) / denom
            t = max(0.0, min(1.0, t))
            pi = p0 + t * (p1 - p0)
            pi[axis] = bound
            uvi = None if uv0 is None else (uv0 + t * (uv1 - uv0))
            ni = None if n0 is None else (n0 + t * (n1 - n0))
            out.append((pi, uvi, ni))
        elif (not in0) and in1:
            denom = p1[axis] - p0[axis]
            t = 0.0 if abs(denom) < 1e-12 else (bound - p0[axis]) / denom
            t = max(0.0, min(1.0, t))
            pi = p0 + t * (p1 - p0)
            pi[axis] = bound
            uvi = None if uv0 is None else (uv0 + t * (uv1 - uv0))
            ni = None if n0 is None else (n0 + t * (n1 - n0))
            out.append((pi, uvi, ni))
            out.append(v1)
    return out


def clip_tri_world_xy(p0, uv0, n0, p1, uv1, n1, p2, uv2, n2, lim: float = WORLD_CLIP_LIMIT):
    """Exact Sutherland-Hodgman clip of a world-space triangle against X,Y in [-lim, +lim]."""
    if (
        max(abs(p0[0]), abs(p1[0]), abs(p2[0]), abs(p0[1]), abs(p1[1]), abs(p2[1])) <= lim
    ):
        return [(p0, uv0, n0, p1, uv1, n1, p2, uv2, n2)]
    if (
        (p0[0] < -lim and p1[0] < -lim and p2[0] < -lim)
        or (p0[0] > lim and p1[0] > lim and p2[0] > lim)
        or (p0[1] < -lim and p1[1] < -lim and p2[1] < -lim)
        or (p0[1] > lim and p1[1] > lim and p2[1] > lim)
    ):
        return []
    poly = [(p0, uv0, n0), (p1, uv1, n1), (p2, uv2, n2)]
    poly = _clip_poly_plane(poly, 0, -lim, True)
    poly = _clip_poly_plane(poly, 0, lim, False)
    poly = _clip_poly_plane(poly, 1, -lim, True)
    poly = _clip_poly_plane(poly, 1, lim, False)
    if len(poly) < 3:
        return []
    tris = []
    a = poly[0]
    for i in range(1, len(poly) - 1):
        b = poly[i]
        c = poly[i + 1]
        if np.linalg.norm(np.cross(b[0] - a[0], c[0] - a[0])) < 1e-8:
            continue
        tris.append((a[0], a[1], a[2], b[0], b[1], b[2], c[0], c[1], c[2]))
    return tris


def build_one_model(args):
    h16, mat_hash_by_path, compiled_vmat_hashes, clip_xform = args
    src_dir = ASSETS / "meshes" / h16
    meta_p = src_dir / "meta.json"
    glb_p = src_dir / f"{h16}.glb"
    if not meta_p.exists() or not glb_p.exists():
        return None

    meta = json.loads(meta_p.read_text(encoding="utf-8"))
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
        vmat_rel = f"materials/df_zd/mat_{mh}.vmat" if (mh and mh in compiled_vmat_hashes) else "materials/df_zd/mat_fallback.vmat"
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
        vmat_rel = name_to_vmat.get(gname) or slot_to_vmat.get(gi) or "materials/df_zd/mat_fallback.vmat"
        omat = f"slot_{gi}"
        gmat_to_objmat[gi] = omat
        if omat not in used_objmats:
            used_objmats.add(omat)
            remaps.append((omat, vmat_rel))
    if not remaps:
        remaps.append(("slot_0", slot_to_vmat.get(0, "materials/df_zd/mat_fallback.vmat")))

    # Write visual OBJ in ModelDoc OBJ coordinates: GLB (gx,gy,gz) -> (-36*gz, 36*gy, 36*gx) (det=+1!)
    # If clip_xform is set, transform to CS2 world space, triangle-clip at X,Y in [-15950, +15950], and transform back.
    v_lines = []
    vt_lines = []
    vn_lines = []
    f_lines = []
    v_off = 0
    vt_off = 0
    vn_off = 0
    total_tris = 0

    if clip_xform is not None:
        clip_pos, clip_R, clip_scl = clip_xform
        clip_v_idx = 0
        clip_vt_idx = 0
        clip_vn_idx = 0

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

            has_uv = "TEXCOORD_0" in attrs
            uv = read_accessor(j, buf, attrs["TEXCOORD_0"]).astype(np.float64) if has_uv else None
            has_n = "NORMAL" in attrs
            nrm = read_accessor(j, buf, attrs["NORMAL"]).astype(np.float64) if has_n else None

            mi = prim.get("material", 0)
            omat = gmat_to_objmat.get(mi, "slot_0")
            # CRITICAL: Source 2 ModelDoc OBJ importer silently drops slot_1+ unless each usemtl has its own 'g' group!
            f_lines.append(f"g grp_{omat}\nusemtl {omat}\n")

            if "indices" in prim:
                idx = read_accessor(j, buf, prim["indices"]).astype(np.int64).reshape(-1, 3)
            else:
                idx = np.arange(len(pos), dtype=np.int64).reshape(-1, 3)

            if clip_xform is not None:
                # CS2 local (cx, cy, cz) = (oz, ox, oy)
                cs2_loc = np.stack([oz, ox, oy], axis=-1)
                w_pos = (cs2_loc * clip_scl) @ clip_R.T + clip_pos
                w_uv = np.stack([uv[:, 0], 1.0 - uv[:, 1]], axis=-1) if has_uv else None
                if has_n:
                    n_loc = np.stack([nrm[:, 0], -nrm[:, 2], nrm[:, 1]], axis=-1)
                    w_nrm = n_loc @ clip_R.T
                else:
                    w_nrm = None

                for a, b, c in idx:
                    a, b, c = int(a), int(b), int(c)
                    clipped = clip_tri_world_xy(
                        w_pos[a], (w_uv[a] if w_uv is not None else None), (w_nrm[a] if w_nrm is not None else None),
                        w_pos[b], (w_uv[b] if w_uv is not None else None), (w_nrm[b] if w_nrm is not None else None),
                        w_pos[c], (w_uv[c] if w_uv is not None else None), (w_nrm[c] if w_nrm is not None else None),
                    )
                    for wp0, wuv0, wn0, wp1, wuv1, wn1, wp2, wuv2, wn2 in clipped:
                        tri_v_i = []
                        tri_vt_i = []
                        tri_vn_i = []
                        for wp, wuv, wn in ((wp0, wuv0, wn0), (wp1, wuv1, wn1), (wp2, wuv2, wn2)):
                            lp = ((wp - clip_pos) @ clip_R) / clip_scl
                            # CS2 local (cx, cy, cz) -> ModelDoc OBJ (cy, cz, cx)
                            v_lines.append(f"v {lp[1]:.5f} {lp[2]:.5f} {lp[0]:.5f}\n")
                            clip_v_idx += 1
                            tri_v_i.append(clip_v_idx)
                            if wuv is not None:
                                vt_lines.append(f"vt {wuv[0]:.5f} {wuv[1]:.5f}\n")
                                clip_vt_idx += 1
                                tri_vt_i.append(clip_vt_idx)
                            if wn is not None:
                                ln = wn @ clip_R
                                nlen = float(np.linalg.norm(ln))
                                if nlen > 1e-8:
                                    ln = ln / nlen
                                vn_lines.append(f"vn {ln[1]:.5f} {ln[2]:.5f} {ln[0]:.5f}\n")
                                clip_vn_idx += 1
                                tri_vn_i.append(clip_vn_idx)
                        if has_uv and has_n:
                            f_lines.append(f"f {tri_v_i[0]}/{tri_vt_i[0]}/{tri_vn_i[0]} {tri_v_i[1]}/{tri_vt_i[1]}/{tri_vn_i[1]} {tri_v_i[2]}/{tri_vt_i[2]}/{tri_vn_i[2]}\n")
                        elif has_uv:
                            f_lines.append(f"f {tri_v_i[0]}/{tri_vt_i[0]} {tri_v_i[1]}/{tri_vt_i[1]} {tri_v_i[2]}/{tri_vt_i[2]}\n")
                        elif has_n:
                            f_lines.append(f"f {tri_v_i[0]}//{tri_vn_i[0]} {tri_v_i[1]}//{tri_vn_i[1]} {tri_v_i[2]}//{tri_vn_i[2]}\n")
                        else:
                            f_lines.append(f"f {tri_v_i[0]} {tri_v_i[1]} {tri_v_i[2]}\n")
                        total_tris += 1
                continue

            for x, y, z in zip(ox, oy, oz):
                v_lines.append(f"v {x:.5f} {y:.5f} {z:.5f}\n")

            if has_uv:
                for u, v in uv:
                    vt_lines.append(f"vt {u:.5f} {1.0 - v:.5f}\n")

            if has_n:
                for nx, ny, nz in zip(-nrm[:, 2], nrm[:, 1], nrm[:, 0]):
                    vn_lines.append(f"vn {nx:.5f} {ny:.5f} {nz:.5f}\n")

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
    mname_low = (meta.get("name") or "").lower()
    is_non_solid = any(k in mname_low for k in NON_SOLID_KEYWORDS)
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
                    f'\t\t\t\t\t\tfilename = "models/df_zd/{h16}/hull_{hi}.obj"\n'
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
                p_obj_pts = ue_to_obj_pts(np.asarray(pv, dtype=np.float64))
                p_faces = np.asarray(pf, dtype=np.int32)
                if clip_xform is not None:
                    clip_pos, clip_R, clip_scl = clip_xform
                    cs2_loc = np.stack([p_obj_pts[:, 2], p_obj_pts[:, 0], p_obj_pts[:, 1]], axis=-1)
                    w_pos = (cs2_loc * clip_scl) @ clip_R.T + clip_pos
                    cv_lines = []
                    cf_lines = []
                    cvi = 0
                    for a, b, c in p_faces:
                        # Preserve flip_winding=True by clipping (a, c, b)
                        for wp0, _, _, wp1, _, _, wp2, _, _ in clip_tri_world_xy(
                            w_pos[int(a)], None, None, w_pos[int(c)], None, None, w_pos[int(b)], None, None
                        ):
                            for wp in (wp0, wp1, wp2):
                                lp = ((wp - clip_pos) @ clip_R) / clip_scl
                                cv_lines.append(f"v {lp[1]:.5f} {lp[2]:.5f} {lp[0]:.5f}\n")
                            cf_lines.append(f"f {cvi + 1} {cvi + 2} {cvi + 3}\n")
                            cvi += 3
                    if cvi > 0:
                        p_obj.write_text("".join(cv_lines) + "".join(cf_lines), encoding="ascii")
                        phys_children.append(
                            f'\t\t\t\t\t{{\n'
                            f'\t\t\t\t\t\t_class = "PhysicsMeshFile"\n'
                            f'\t\t\t\t\t\tname = "phys_{h16}"\n'
                            f'\t\t\t\t\t\tparent_bone = ""\n'
                            f'\t\t\t\t\t\tsurface_prop = "default"\n'
                            f'\t\t\t\t\t\tcollision_tags = "solid"\n'
                            f'\t\t\t\t\t\trecenter_on_parent_bone = false\n'
                            f'\t\t\t\t\t\timport_scale = 1.0\n'
                            f'\t\t\t\t\t\tfilename = "models/df_zd/{h16}/phys_{h16}.obj"\n'
                            f'\t\t\t\t\t}},\n'
                        )
                else:
                    write_simple_obj(p_obj, p_obj_pts, p_faces, flip_winding=True)
                    phys_children.append(
                        f'\t\t\t\t\t{{\n'
                        f'\t\t\t\t\t\t_class = "PhysicsMeshFile"\n'
                        f'\t\t\t\t\t\tname = "phys_{h16}"\n'
                        f'\t\t\t\t\t\tparent_bone = ""\n'
                        f'\t\t\t\t\t\tsurface_prop = "default"\n'
                        f'\t\t\t\t\t\tcollision_tags = "solid"\n'
                        f'\t\t\t\t\t\trecenter_on_parent_bone = false\n'
                        f'\t\t\t\t\t\timport_scale = 1.0\n'
                        f'\t\t\t\t\t\tfilename = "models/df_zd/{h16}/phys_{h16}.obj"\n'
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
                f'\t\t\t\t\t\tfilename = "models/df_zd/{h16}/m_{h16}.obj"\n'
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
        f'\t\t\t\t\t\tfilename = "models/df_zd/{h16}/m_{h16}.obj"\n'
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
    vmdl_changed = (not vmdl_p.exists()) or (vmdl_p.read_text(encoding="utf-8") != vmdl_txt)
    if vmdl_changed:
        vmdl_p.write_text(vmdl_txt, encoding="utf-8")
    return (str(vmdl_p), obj_changed or vmdl_changed, remaps, phys_block)


def build_override_vmdls(base_info_by_hash: dict, mi: dict, mat_hash_by_path: dict, compiled_vmat_hashes: set):
    """Build lightweight .vmdl variants for multi-slot OverrideMaterials (reusing identical .obj + physics hulls!)."""
    ov_map = {}
    ov_targets = []
    seen_ov = {}

    for ln in open(EXTRACTED / "placements.jsonl", encoding="utf-8"):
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
        ov_map[key_str] = f"models/df_zd/{vmdl_name}.vmdl"

        if vmdl_name in seen_ov:
            continue
        seen_ov[vmdl_name] = True

        base_remaps, phys_block = base_info_by_hash[h16]
        new_remaps = []
        for idx, (omat, old_vmat) in enumerate(base_remaps):
            oh = ov_hashes[idx] if idx < len(ov_hashes) else ""
            if oh and oh in compiled_vmat_hashes:
                new_remaps.append((omat, f"materials/df_zd/mat_{oh}.vmat"))
            else:
                new_remaps.append((omat, old_vmat))
        # Skip if identical to base model remaps
        if new_remaps == base_remaps:
            ov_map[key_str] = f"models/df_zd/m_{h16}.vmdl"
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
            f'\t\t\t\t\t\tfilename = "models/df_zd/{h16}/m_{h16}.obj"\n'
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
        changed = (not vp.exists()) or (vp.read_text(encoding="utf-8") != vmdl_txt)
        if changed:
            vp.write_text(vmdl_txt, encoding="utf-8")
        if changed or not (GAME / "models" / "df_zd" / f"{vmdl_name}.vmdl_c").exists():
            ov_targets.append(str(vp))

    (EXTRACTED / "override_vmdl_map.json").write_text(json.dumps(ov_map, indent=2), encoding="utf-8")
    print(f"Prepared {len(ov_map)} override mappings ({len(ov_targets)} new/changed override .vmdls to compile)", flush=True)
    return ov_targets


def _bake_hd_zerodam_terrain_textures(kept_tiles, uv_x0, uv_x_span, uv_y0, uv_y_span):
    """Bake rich 2048x2048 HD albedo + normal map from extracted UE4 HD Zero Dam terrain tiles (never MS23_Dam_4K_Mip1.png or normal_flat.png)."""
    tex_src_dir = EXTRACTED / "terrain_tex"
    out_c = MAT_C / "t" / "terrain_zero_dam_c.png"
    out_n = MAT_C / "t" / "terrain_zero_dam_n.png"
    out_c.parent.mkdir(parents=True, exist_ok=True)
    N = 2048

    H_grid = np.full((N, N), -17000.0, dtype=np.float32)
    for t in kept_tiles:
        bx, by, _ = t["boundsOrigin"]
        R, C = t["rows"], t["cols"]
        hs = float(t["geomScale"][0])
        H = np.asarray(t["heights"], dtype=np.float32).reshape(R, C) * hs
        x0 = max(0, int(round((bx - 6300.0 - uv_x0) / uv_x_span * N)))
        x1 = min(N, int(round((bx + 6300.0 - uv_x0) / uv_x_span * N)))
        y0 = max(0, int(round((by - 6300.0 - uv_y0) / uv_y_span * N)))
        y1 = min(N, int(round((by + 6300.0 - uv_y0) / uv_y_span * N)))
        if x1 <= x0 or y1 <= y0:
            continue
        H_yx = H[::-1, :].T
        H_im = Image.fromarray(H_yx, mode="F").resize((x1 - x0, y1 - y0), Image.Resampling.BILINEAR)
        H_grid[y0:y1, x0:x1] = np.asarray(H_im, dtype=np.float32)

    Z_cs2 = H_grid * SCALE + OZ
    gy, gx = np.gradient(Z_cs2, (uv_y_span * SCALE) / N, (uv_x_span * SCALE) / N)
    slope = np.sqrt(gx * gx + gy * gy)

    radar_src = EXTRACTED / "radar_raw" / "Dam" / "MS23_Dam_4K_Mip1.png"
    if radar_src.exists():
        with Image.open(radar_src) as rim:
            luma = np.asarray(rim.convert("L").resize((N, N), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    else:
        luma = np.full((N, N), 0.19, dtype=np.float32)

    def load_tiled(fname: str, tile_size: int = 64, fallback_rgb=(128, 128, 128)):
        tp = tex_src_dir / fname
        if tp.exists():
            with Image.open(tp) as im:
                arr = np.asarray(im.convert("RGB").resize((tile_size, tile_size), Image.Resampling.LANCZOS), dtype=np.float32)
        else:
            arr = np.full((tile_size, tile_size, 3), fallback_rgb, dtype=np.float32)
        rep = N // tile_size
        return np.tile(arr, (rep, rep, 1))

    grass_c = load_tiled("T_Terrain_Grass_11_HD_C_17.png", 64, (98, 86, 57))
    grass_n = load_tiled("T_Terrain_Grass_11_HD_N_49.png", 64, (128, 128, 255))
    dry_grass_c = load_tiled("T_Terrain_Grass_10_HD_C_16.png", 64, (106, 90, 64))
    dry_grass_n = load_tiled("T_Terrain_Grass_10_HD_N_48.png", 64, (128, 128, 255))
    soil_c = load_tiled("T_Terrain_Soil_15_HD_C_13.png", 64, (151, 113, 85))
    soil_n = load_tiled("T_Terrain_Soil_15_HD_N_45.png", 64, (128, 128, 255))
    gravel_c = load_tiled("T_Terrain_Gravel_14B_HD_C_20.png", 64, (142, 114, 96))
    gravel_n = load_tiled("T_Terrain_Gravel_14B_HD_N_52.png", 64, (128, 128, 255))
    sand_gravel_c = load_tiled("T_Terrain_Gravel_16_HD_C_12.png", 64, (185, 147, 105))
    sand_gravel_n = load_tiled("T_Terrain_Gravel_16_HD_N_44.png", 64, (128, 128, 255))
    rock_c = load_tiled("T_Terrain_Rock_05_HD_C_9.png", 64, (125, 97, 76))
    rock_n = load_tiled("T_Terrain_Rock_05_HD_N_41.png", 64, (128, 128, 255))

    def smoothstep(e0, e1, x):
        t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
        return t * t * (3.0 - 2.0 * t)

    w_rock = smoothstep(0.32, 0.68, slope)
    w_riverbed = (1.0 - w_rock) * (1.0 - smoothstep(-280.0, -80.0, Z_cs2))
    w_land = np.clip(1.0 - w_rock - w_riverbed, 0.0, 1.0)

    w_gravel_frac = smoothstep(0.20, 0.30, luma)
    w_soil_frac = (1.0 - w_gravel_frac) * smoothstep(0.11, 0.21, luma)
    w_grass_frac = np.clip(1.0 - w_gravel_frac - w_soil_frac, 0.0, 1.0)

    elev_dry = smoothstep(200.0, 1400.0, Z_cs2)
    grass_blend_c = grass_c * (1.0 - elev_dry[..., None]) + dry_grass_c * elev_dry[..., None]
    grass_blend_n = grass_n * (1.0 - elev_dry[..., None]) + dry_grass_n * elev_dry[..., None]

    land_c = grass_blend_c * w_grass_frac[..., None] + soil_c * w_soil_frac[..., None] + gravel_c * w_gravel_frac[..., None]
    land_n = grass_blend_n * w_grass_frac[..., None] + soil_n * w_soil_frac[..., None] + gravel_n * w_gravel_frac[..., None]

    albedo = sand_gravel_c * w_riverbed[..., None] + rock_c * w_rock[..., None] + land_c * w_land[..., None]
    macro = 0.88 + 0.26 * np.clip((luma - 0.06) / 0.24, 0.0, 1.0)
    albedo = np.clip(albedo * macro[..., None], 0, 255)

    normal = sand_gravel_n * w_riverbed[..., None] + rock_n * w_rock[..., None] + land_n * w_land[..., None]
    Image.fromarray(albedo.astype(np.uint8), mode="RGB").save(out_c)
    Image.fromarray(np.clip(normal, 0, 255).astype(np.uint8), mode="RGB").save(out_n)
    print(f"Baked HD Zero Dam terrain textures ({N}x{N}): mean_rgb={albedo.mean(axis=(0,1)).round(1).tolist()}", flush=True)


def build_terrain_models():
    """Build chunked Zero Dam PhysX 3.4 heightfield terrain VMDLs (strictly clamped to +-15950, with HD baked textures!)."""
    TER_DIR.mkdir(parents=True, exist_ok=True)
    MAX_COORD = 15950.0

    # Verified exact MapInfoConfig_Dam.uasset bounds for MS23_Dam_4K_Mip1.png:
    # WorldCenter=(358155.7, -750191.75), WorldExtent=(81086.305, 80988.5)
    uv_x0, uv_x_span = 358155.7 - 81086.305, 2.0 * 81086.305
    uv_y0, uv_y_span = -750191.75 - 80988.5, 2.0 * 80988.5

    tile_files = sorted((EXTRACTED / "terrain_tiles").glob("*.json"))
    # Keep ONLY tiles overlapping CS2 safe bounds [-15950, +15950]
    kept_tiles = []
    for tf in tile_files:
        t = json.loads(tf.read_text(encoding="utf-8"))
        bx, by, _ = t["boundsOrigin"]
        cs_x_lo = SCALE * (bx - 6300.0) + OX
        cs_x_hi = SCALE * (bx + 6300.0) + OX
        cs_y_lo = -SCALE * (by + 6300.0) + OY
        cs_y_hi = -SCALE * (by - 6300.0) + OY
        if cs_x_hi < -MAX_COORD or cs_x_lo > MAX_COORD or cs_y_hi < -MAX_COORD or cs_y_lo > MAX_COORD:
            continue
        kept_tiles.append(t)

    _bake_hd_zerodam_terrain_textures(kept_tiles, uv_x0, uv_x_span, uv_y0, uv_y_span)

    ter_vmat = MAT_C / "terrain_zero_dam.vmat"
    ter_vmat.write_text(
        'Layer0\n{\n'
        '\tshader "csgo_complex.vfx"\n'
        '\tF_METALNESS_TEXTURE 1\n'
        '\tF_SELF_ILLUM 0\n'
        '\tF_ALPHA_TEST 0\n'
        '\tF_TRANSLUCENT 0\n'
        '\tTextureColor "materials/df_zd/t/terrain_zero_dam_c.png"\n'
        '\tTextureNormal "materials/df_zd/t/terrain_zero_dam_n.png"\n'
        '\tTextureRoughness "materials/df_zd/shared/white.png"\n'
        '\tTextureMetalness "materials/df_zd/shared/black.png"\n'
        '\tTextureAmbientOcclusion "materials/df_zd/shared/white.png"\n'
        '}\n',
        encoding="utf-8",
    )

    # Group into 4x4 macro chunks (~500m each) so Source 2 vis/physics/lightmaps handle them smoothly
    chunks = {}
    for t in kept_tiles:
        bx, by, _ = t["boundsOrigin"]
        cx = int((bx - 285000) // 37800)
        cy = int((by - (-835000)) // 37800)
        chunks.setdefault((cx, cy), []).append(t)

    terrain_vmdls = []
    terrain_manifest = []
    step = 2  # 64x64 grid per 126m tile (~2m vertex spacing -> crisp terrain + fast physics!)

    for (cx, cy), tlist in sorted(chunks.items()):
        sx = f"m{abs(cx)}" if cx < 0 else str(cx)
        sy = f"m{abs(cy)}" if cy < 0 else str(cy)
        cname = f"terrain_c{sx}_{sy}"
        obj_p = TER_DIR / f"{cname}.obj"
        vmdl_p = TER_DIR / f"{cname}.vmdl"

        # Prune out-of-bounds terrain triangles and vertices cleanly (never emit clamped +-15950 boundary verts!),
        # and recompute chunk_cs2 from kept vertices' centroid.
        kept_verts = []       # list of (wx, wy, wz, u, v)
        kept_vert_map = {}    # (tile_idx, i, j) -> 1-based vertex index
        kept_tris = []        # list of (v0, v1, v2) 1-based indices

        for ti, t in enumerate(tlist):
            bx, by, _ = t["boundsOrigin"]
            R, C = t["rows"], t["cols"]
            hs = float(t["geomScale"][0])
            H = np.asarray(t["heights"], dtype=np.float64).reshape(R, C) * hs
            M = np.frombuffer(base64.b64decode(t["mat0"]), dtype=np.uint8).reshape(R, C) if isinstance(t["mat0"], str) else np.asarray(t["mat0"], dtype=np.uint8).reshape(R, C)

            rs = list(range(0, R, step))
            if rs[-1] != R - 1:
                rs.append(R - 1)
            cs = list(range(0, C, step))
            if cs[-1] != C - 1:
                cs.append(C - 1)
            nr, nc = len(rs), len(cs)

            grid_w = np.zeros((nr, nc, 3), dtype=np.float64)
            grid_uv = np.zeros((nr, nc, 2), dtype=np.float64)
            in_bounds = np.zeros((nr, nc), dtype=bool)
            for i, ri in enumerate(rs):
                ue_x = (bx + 6300.0) - ri * 100.0
                cs_x = SCALE * ue_x + OX
                for j, ci in enumerate(cs):
                    ue_y = (by - 6300.0) + ci * 100.0
                    cs_y = -SCALE * ue_y + OY
                    ue_z = H[ri, ci]
                    cs_z = SCALE * ue_z + OZ
                    grid_w[i, j] = (cs_x, cs_y, cs_z)
                    grid_uv[i, j, 0] = max(0.0, min(1.0, (ue_x - uv_x0) / uv_x_span))
                    grid_uv[i, j, 1] = max(0.0, min(1.0, 1.0 - (ue_y - uv_y0) / uv_y_span))
                    in_bounds[i, j] = (abs(cs_x) <= MAX_COORD and abs(cs_y) <= MAX_COORD and abs(cs_z) <= MAX_COORD)

            def get_v_idx(ii: int, jj: int) -> int:
                k = (ti, ii, jj)
                idx_v = kept_vert_map.get(k)
                if idx_v is None:
                    wx, wy, wz = grid_w[ii, jj]
                    u_v, v_v = grid_uv[ii, jj]
                    kept_verts.append((wx, wy, wz, u_v, v_v))
                    idx_v = len(kept_verts)
                    kept_vert_map[k] = idx_v
                return idx_v

            for i in range(nr - 1):
                for j in range(nc - 1):
                    # Skip landscape visibility hole cells (tunnel / underground vault entrances!)
                    r0 = rs[i]
                    c0 = cs[j]
                    if (int(M[r0, c0]) & 127) == 127 or (int(M[r0, min(c0 + 1, C - 1)]) & 127) == 127:
                        continue
                    # Upward (+Z in CS2 = +Y in OBJ) winding: v00->v11->v01 and v00->v10->v11
                    if in_bounds[i, j] and in_bounds[i + 1, j + 1] and in_bounds[i, j + 1]:
                        kept_tris.append((get_v_idx(i, j), get_v_idx(i + 1, j + 1), get_v_idx(i, j + 1)))
                    if in_bounds[i, j] and in_bounds[i + 1, j] and in_bounds[i + 1, j + 1]:
                        kept_tris.append((get_v_idx(i, j), get_v_idx(i + 1, j), get_v_idx(i + 1, j + 1)))

        tri_cnt = len(kept_tris)
        if tri_cnt == 0:
            continue

        arr_w = np.asarray([(v[0], v[1], v[2]) for v in kept_verts], dtype=np.float64)
        chunk_cs2 = [
            round(float(arr_w[:, 0].mean()), 3),
            round(float(arr_w[:, 1].mean()), 3),
            round(float(arr_w[:, 2].mean()), 3),
        ]
        v_lines = [
            f"v {wy - chunk_cs2[1]:.4f} {wz - chunk_cs2[2]:.4f} {wx - chunk_cs2[0]:.4f}\n"
            for wx, wy, wz, _, _ in kept_verts
        ]
        vt_lines = [f"vt {u_v:.5f} {v_v:.5f}\n" for _, _, _, u_v, v_v in kept_verts]
        f_lines = ["usemtl terrain_mat\n"] + [
            f"f {a}/{a} {b}/{b} {c}/{c}\n" for a, b, c in kept_tris
        ]
        obj_p.write_text("".join(v_lines) + "".join(vt_lines) + "".join(f_lines), encoding="ascii")
        vmdl_p.write_text(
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
            '\t\t\t\t\t\tremaps = [ { from = "terrain_mat.vmat" to = "materials/df_zd/terrain_zero_dam.vmat" }, ]\n'
            '\t\t\t\t\t\tuse_global_default = false\n'
            '\t\t\t\t\t\tglobal_default_material = ""\n'
            '\t\t\t\t\t},\n'
            '\t\t\t\t]\n'
            '\t\t\t},\n'
            '\t\t\t{\n'
            '\t\t\t\t_class = "PhysicsShapeList"\n'
            '\t\t\t\tchildren =\n'
            '\t\t\t\t[\n'
            '\t\t\t\t\t{\n'
            '\t\t\t\t\t\t_class = "PhysicsMeshFile"\n'
            f'\t\t\t\t\t\tname = "{cname}_phys"\n'
            '\t\t\t\t\t\tparent_bone = ""\n'
            '\t\t\t\t\t\tsurface_prop = "dirt"\n'
            '\t\t\t\t\t\tcollision_tags = "solid"\n'
            '\t\t\t\t\t\trecenter_on_parent_bone = false\n'
            '\t\t\t\t\t\timport_scale = 1.0\n'
            f'\t\t\t\t\t\tfilename = "models/df_zd_terrain/{cname}.obj"\n'
            '\t\t\t\t\t},\n'
            '\t\t\t\t]\n'
            '\t\t\t},\n'
            '\t\t\t{\n'
            '\t\t\t\t_class = "RenderMeshList"\n'
            '\t\t\t\tchildren =\n'
            '\t\t\t\t[\n'
            '\t\t\t\t\t{\n'
            '\t\t\t\t\t\t_class = "RenderMeshFile"\n'
            f'\t\t\t\t\t\tfilename = "models/df_zd_terrain/{cname}.obj"\n'
            '\t\t\t\t\t\timport_scale = 1.0\n'
            '\t\t\t\t\t},\n'
            '\t\t\t\t]\n'
            '\t\t\t},\n'
            '\t\t]\n'
            '\t\tmodel_archetype = ""\n'
            '\t\tprimary_associated_entity = ""\n'
            '\t\tanim_graph_name = ""\n'
            '\t}\n'
            '}\n',
            encoding="utf-8",
        )
        terrain_vmdls.append(str(vmdl_p))
        terrain_manifest.append({"name": cname, "model": f"models/df_zd_terrain/{cname}.vmdl", "origin": chunk_cs2, "tris": tri_cnt, "tiles": len(tlist)})

    keep_names = {x["name"] for x in terrain_manifest}
    for d in (TER_DIR, GAME / "models" / "df_zd_terrain"):
        if d.is_dir():
            for p in d.iterdir():
                if p.is_file() and p.name.startswith("terrain_"):
                    stem = p.name.split(".")[0]
                    if stem not in keep_names:
                        p.unlink(missing_ok=True)

    (EXTRACTED / "terrain_chunks_manifest.json").write_text(json.dumps(terrain_manifest, indent=2), encoding="utf-8")
    print(f"Built {len(terrain_vmdls)} Zero Dam terrain chunks ({sum(x['tiles'] for x in terrain_manifest)} tiles, {sum(x['tris'] for x in terrain_manifest):,} tris)", flush=True)
    return [str(ter_vmat)] + terrain_vmdls


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-compile", action="store_true", help="Generate .obj/.vmdl/.vmat sources without running resourcecompiler.exe")
    args = ap.parse_args()

    t0 = time.time()
    MOD_DIR.mkdir(parents=True, exist_ok=True)

    mm = json.loads((ASSETS / "materials_meta.json").read_text(encoding="utf-8"))
    mat_hash_by_path = {mp: info["hash"] for mp, info in mm.items()}
    compiled_vmat_hashes = {p.name[4:-7] for p in MAT_G.glob("mat_*.vmat_c")}
    print(f"Loaded {len(compiled_vmat_hashes)} compiled Zero Dam materials.", flush=True)

    # 1. Build terrain chunks + terrain material
    terrain_targets = build_terrain_models()

    # 2. Build all 3,086 static mesh VMDLs in parallel (with world-space +-15950 clipping for DamMain_02/03/04_Railings & edge singletons)
    mi = json.loads((ASSETS / "mesh_index.json").read_text(encoding="utf-8"))
    clip_xform_by_hash = {}
    for ln in open(EXTRACTED / "placements.jsonl", encoding="utf-8"):
        d = json.loads(ln)
        info = mi.get(d["mesh"])
        if not info:
            continue
        if info["name"].lower() in CLIP_MESH_NAMES:
            h16 = info["hash"]
            if h16 not in clip_xform_by_hash:
                pos = np.array([SCALE * float(d["pos"][0]) + OX, -SCALE * float(d["pos"][1]) + OY, SCALE * float(d["pos"][2]) + OZ], dtype=np.float64)
                R = _cs2_qangle_mat((-float(d["rot"][0])) % 360.0, (-float(d["rot"][1])) % 360.0, float(d["rot"][2]) % 360.0)
                scl = np.array([float(s) for s in d["scale"]], dtype=np.float64)
                clip_xform_by_hash[h16] = (pos, R, scl)
    print(f"Prepared world-space +-15950 clip transforms for {len(clip_xform_by_hash)} DamMain/edge meshes.", flush=True)

    hashes = sorted({v["hash"] for v in mi.values()})
    print(f"Generating {len(hashes)} Zero Dam .vmdl + UE4 physics files...", flush=True)

    vmdl_targets = []
    changed_vmdls = set()
    base_info_by_hash = {}
    workers = max(4, min(12, os.cpu_count() or 8))
    done = 0
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(build_one_model, (h, mat_hash_by_path, compiled_vmat_hashes, clip_xform_by_hash.get(h))): h for h in hashes}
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

    # 3. Compile terrain material + terrain VMDLs + all changed/missing prop & override VMDLs via resourcecompiler.exe!
    env = os.environ.copy()
    for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
        p = ROOT / "env" / k
        p.mkdir(parents=True, exist_ok=True)
        env[k] = str(p)

    todo_vmdls = [
        vp for vp in sorted(vmdl_targets)
        if vp in changed_vmdls or not (GAME / "models" / "df_zd" / (Path(vp).name + "_c")).exists()
    ] + sorted(ov_targets)

    if args.no_compile:
        print(
            f"--no-compile set: skipping resourcecompiler.exe! "
            f"(terrain_targets={len(terrain_targets)}, changed_vmdls={len(changed_vmdls)}, todo_vmdls={len(todo_vmdls)})",
            flush=True,
        )
        return

    # Force-recompile terrain material & terrain VMDLs with verified MapInfoConfig_Dam UVs!
    print(f"Force-compiling terrain material + {len(terrain_targets)-1} terrain VMDLs...", flush=True)
    r_ter = subprocess.run([str(RC_EXE), "-game", str(GAME), "-nop4", "-f"] + terrain_targets, env=env, capture_output=True, text=True, timeout=600)
    if r_ter.returncode != 0:
        print("TERRAIN COMPILE WARN:", r_ter.stdout[-800:], r_ter.stderr[-800:], flush=True)

    # Compile changed or missing prop VMDLs + all override VMDLs with -f!
    print(f"Compiling {len(todo_vmdls)} Zero Dam prop + override .vmdl models...", flush=True)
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

    comp_props = len(list((GAME / "models" / "df_zd").glob("*.vmdl_c")))
    comp_ter = len(list((GAME / "models" / "df_zd_terrain").glob("*.vmdl_c")))
    tot_mb = (
        sum(p.stat().st_size for p in (GAME / "models" / "df_zd").rglob("*") if p.is_file())
        + sum(p.stat().st_size for p in (GAME / "models" / "df_zd_terrain").rglob("*") if p.is_file())
    ) / 1048576.0
    print(f"DONE build_models_and_terrain in {time.time()-t0:.1f}s! props={comp_props}/{len(hashes)}, terrain={comp_ter}, size={tot_mb:.1f} MiB, failed={len(failed)}", flush=True)
    if failed:
        (ROOT / "failed_vmdls.txt").write_text("\n".join(failed), encoding="utf-8")


if __name__ == "__main__":
    main()
