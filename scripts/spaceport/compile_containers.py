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
from df_pbr_materials import (
    build_shared_neutral_textures as _build_shared_pbr,
    build_vmat_and_textures,
    resolve_gltf_mat_to_vmat,
)

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT = Path(r"F:\dfcs\df-containers-20261204")
SPEC_PATH = ROOT / "containers_spec.json"
RAW_DIR = ROOT / "extracted/containers"
CONTENT_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single")
GAME_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
RC_EXE = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourcecompiler.exe")

SCALE = 36.0  # 1.0 glTF meter = 100 UE cm * 0.36 = 36.0 CS2 units
# Pure rotation (det = +1): glTF (X=right, Y=up, Z=front) -> CS2 (X=front, Y=right, Z=up)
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
    if acc["type"] == "MAT4":
        # glTF stores matrices column-major -> transpose each 4x4 to row-major!
        return arr.reshape(cnt, 4, 4).transpose(0, 2, 1).astype(np.float64)
    return arr.reshape(cnt, c) if c > 1 else arr


def quat_to_mat3(q):
    x, y, z, w = q
    n = math.sqrt(x*x + y*y + z*z + w*w)
    if n < 1e-12:
        return np.eye(3, dtype=np.float64)
    x, y, z, w = x/n, y/n, z/n, w/n
    return np.array([
        [1 - 2*(y*y + z*z), 2*(x*y - z*w),     2*(x*z + y*w)],
        [2*(x*y + z*w),     1 - 2*(x*x + z*z), 2*(y*z - x*w)],
        [2*(x*z - y*w),     2*(y*z + x*w),     1 - 2*(x*x + y*y)],
    ], dtype=np.float64)


def trs_to_mat4(t, q, s):
    M = np.eye(4, dtype=np.float64)
    R = quat_to_mat3(q)
    M[:3, :3] = R * np.asarray(s, dtype=np.float64)[None, :]
    M[:3, 3] = np.asarray(t, dtype=np.float64)
    return M


def ue_pose_to_gltf_mat4(p):
    q = p["q"]
    t = p["t"]
    s = p["s"]
    q_g = [q[0], q[2], q[1], -q[3]]
    t_g = [t[0] * 0.01, t[2] * 0.01, t[1] * 0.01]
    s_g = [s[0], s[2], s[1]]
    return trs_to_mat4(t_g, q_g, s_g)


def mat3_to_euler_xyz(R):
    # SMD extrinsic XYZ = intrinsic ZYX: R = Rz(rz) @ Ry(ry) @ Rx(rx)
    # Orthonormalize R (strip scale if any)
    U, _, Vt = np.linalg.svd(R)
    Ro = U @ Vt
    if np.linalg.det(Ro) < 0:
        U[:, -1] *= -1
        Ro = U @ Vt
    sy = max(-1.0, min(1.0, -Ro[2, 0]))
    ry = math.asin(sy)
    if abs(abs(sy) - 1.0) < 1e-6:
        rx = math.atan2(-Ro[1, 2], Ro[1, 1])
        rz = 0.0
    else:
        rx = math.atan2(Ro[2, 1], Ro[2, 2])
        rz = math.atan2(Ro[1, 0], Ro[0, 0])
    return (rx, ry, rz)


def gltf_world_to_cs2_mat4(W_gltf):
    W_cs2 = np.eye(4, dtype=np.float64)
    R = M_BASIS @ W_gltf[:3, :3] @ M_BASIS.T
    # Deterministically cancel uniform negative bone scale (-1,-1,-1) so both bind & anim stay proper rotations (det=+1)
    if np.linalg.det(R) < 0:
        R = -R
    W_cs2[:3, :3] = R
    W_cs2[:3, 3] = (M_BASIS @ W_gltf[:3, 3]) * SCALE
    return W_cs2


def build_shared_neutral_textures():
    _build_shared_pbr(CONTENT_ROOT / "materials/df_containers/shared")


def sanitize_mat_name(name: str, idx: int) -> str:
    clean = "".join(c if (c.isalnum() or c == "_") else "_" for c in (name or f"mat_{idx}"))
    return clean.strip("_") or f"mat_{idx}"


def build_container(spec: dict):
    cid = spec["id"]
    raw_dir = RAW_DIR / cid
    glb_path = raw_dir / f"{cid}.glb"
    anim_path = raw_dir / "animations.json"
    mat_path = raw_dir / "materials.json"
    assert glb_path.exists(), f"Missing {glb_path}"

    j, buf = read_glb(glb_path)
    anims = json.loads(anim_path.read_text(encoding="utf-8"))
    mats = json.loads(mat_path.read_text(encoding="utf-8"))

    if cid == "trash_can":
        # Fix trash_can animation export bug: cap_Bone001 is a sibling of body_Bone001 under root,
        # not a child, so its +25.119072 cm offset in clips floated +9u above the body rim,
        # and body_Bone001 in 'open' missed its -25.119072 cm Z translation.
        for cname, cdata in anims.items():
            for b in cdata.get("bones", []):
                if b["name"] == "cap_Bone001":
                    for fr in b.get("frames", []):
                        if fr["t"][2] > 30.0:
                            fr["t"][2] -= 25.119072
                elif b["name"] == "body_Bone001" and cname == "open":
                    for fr in b.get("frames", []):
                        if abs(fr["t"][2]) < 1.0:
                            fr["t"][2] = -25.119072

    # 1. Build materials & unpacked PBR textures (clean stale textures first)
    mat_dir = CONTENT_ROOT / f"materials/df_containers/{cid}"
    tex_dir = mat_dir / "t"
    if tex_dir.exists():
        shutil.rmtree(tex_dir)
    tex_dir.mkdir(parents=True, exist_ok=True)
    game_tex_dir = GAME_ROOT / f"materials/df_containers/{cid}/t"
    if game_tex_dir.exists():
        shutil.rmtree(game_tex_dir)
    shared_rel = "materials/df_containers/shared"
    mat_rel_base = f"materials/df_containers/{cid}"

    vmat_paths = []
    slot_vmat_names = []
    mat_stats = []
    for m in mats:
        slot = m["slot"]
        mname = sanitize_mat_name(m["name"], slot)
        vmat_file = f"s{slot}_{mname}.vmat"
        slot_vmat_names.append(vmat_file)

        vmat_txt, st = build_vmat_and_textures(
            asset_id=cid,
            slot=slot,
            mat_entry=m,
            raw_tex_dir=raw_dir / "textures",
            tex_dir=tex_dir,
            mat_rel_base=mat_rel_base,
            shared_rel=shared_rel,
            max_dim=512,
            is_dumpster=(cid == "dumpster"),
        )
        vmat_p = mat_dir / vmat_file
        vmat_p.write_text(vmat_txt, encoding="utf-8")
        vmat_paths.append(vmat_p)
        mat_stats.append(st)

    gltf_mat_map = resolve_gltf_mat_to_vmat(j, mats, slot_vmat_names)

    # 2. Extract glTF skeleton (skin joints + inverseBindMatrices) and map to UE bones in animations.json!
    skin = j["skins"][0]
    joint_node_ids = skin["joints"]
    ibms = read_accessor(j, buf, skin["inverseBindMatrices"])  # shape (N_j, 4, 4)

    # Build node parent map in glTF
    node_parent = {}
    for ni, nd in enumerate(j["nodes"]):
        for ch in nd.get("children", []):
            node_parent[ch] = ni

    joint_idx_by_node = {nid: ji for ji, nid in enumerate(joint_node_ids)}
    joint_names = [j["nodes"][nid].get("name", f"bone_{ji}") for ji, nid in enumerate(joint_node_ids)]
    joint_parents = []
    for ji, nid in enumerate(joint_node_ids):
        p = node_parent.get(nid, -1)
        while p != -1 and p not in joint_idx_by_node:
            p = node_parent.get(p, -1)
        joint_parents.append(joint_idx_by_node[p] if p in joint_idx_by_node else -1)

    # Compute exact bind world matrices in CS2 from IBMs: W_bind_gltf(j) = inv(IBM(j))
    W_bind_cs2 = [gltf_world_to_cs2_mat4(np.linalg.inv(ibms[ji])) for ji in range(len(joint_node_ids))]

    def world_to_local_smd(W_list):
        out = []
        for ji in range(len(W_list)):
            par = joint_parents[ji]
            if par < 0:
                L = W_list[ji]
            else:
                L = np.linalg.inv(W_list[par]) @ W_list[ji]
            t = L[:3, 3]
            rx, ry, rz = mat3_to_euler_xyz(L[:3, :3])
            out.append((t[0], t[1], t[2], rx, ry, rz))
        return out

    bind_local = world_to_local_smd(W_bind_cs2)

    # Write reference skinned SMD
    mdl_dir = CONTENT_ROOT / f"models/df_containers/{cid}"
    mdl_dir.mkdir(parents=True, exist_ok=True)
    ref_smd = mdl_dir / f"{cid}_ref.smd"

    nodes_block = ["version 1", "nodes"]
    for ji, (bname, bpar) in enumerate(zip(joint_names, joint_parents)):
        nodes_block.append(f'{ji} "{bname}" {bpar}')
    nodes_block.append("end")

    skel_bind = ["skeleton", "time 0"]
    for ji, (tx, ty, tz, rx, ry, rz) in enumerate(bind_local):
        skel_bind.append(f"{ji} {tx:.6f} {ty:.6f} {tz:.6f} {rx:.6f} {ry:.6f} {rz:.6f}")
    skel_bind.append("end")

    # Build node-local transform lookup for each glTF node (non-bone ancestor nodes keep glTF rest!)
    def node_rest_mat4(ni):
        nd = j["nodes"][ni]
        if "matrix" in nd:
            return np.array(nd["matrix"], dtype=np.float64).reshape(4, 4).T
        t = nd.get("translation", [0.0, 0.0, 0.0])
        q = nd.get("rotation", [0.0, 0.0, 0.0, 1.0])
        s = nd.get("scale", [1.0, 1.0, 1.0])
        return trs_to_mat4(t, q, s)

    # Compute idle_closed frame-0 joint skinning matrices in CS2 space so PhysicsShapeBox and
    # compiled_containers_bounds.json match the closed container rather than an open glTF bind pose!
    closed_cdata = anims.get("idle_closed")
    if closed_cdata:
        cb_map = {b["name"]: b for b in closed_cdata["bones"]}
        cache_cw = {}
        def get_closed_w(ni):
            if ni in cache_cw:
                return cache_cw[ni]
            nd = j["nodes"][ni]
            nm = nd.get("name", "")
            if nm in cb_map and cb_map[nm]["frames"]:
                L = ue_pose_to_gltf_mat4(cb_map[nm]["frames"][0])
            else:
                L = node_rest_mat4(ni)
            par = node_parent.get(ni, -1)
            W = (get_closed_w(par) @ L) if par >= 0 else L
            cache_cw[ni] = W
            return W
        closed_skin_cs2 = [
            gltf_world_to_cs2_mat4(get_closed_w(nid) @ ibms[ji])
            for ji, nid in enumerate(joint_node_ids)
        ]
    else:
        closed_skin_cs2 = None

    # Collect triangles & bounds in CS2 space
    all_pts = []
    closed_pts = []
    tri_lines = ["triangles"]
    for mesh in j["meshes"]:
        for prim in mesh["primitives"]:
            mat_idx = prim.get("material", 0)
            vmat_name = gltf_mat_map.get(mat_idx, slot_vmat_names[mat_idx] if mat_idx < len(slot_vmat_names) else slot_vmat_names[0])
            attrs = prim["attributes"]
            pos_g = read_accessor(j, buf, attrs["POSITION"]).astype(np.float64)
            nrm_g = read_accessor(j, buf, attrs["NORMAL"]).astype(np.float64) if "NORMAL" in attrs else np.tile([0.0, 1.0, 0.0], (len(pos_g), 1))
            uv_g = read_accessor(j, buf, attrs["TEXCOORD_0"]).astype(np.float64) if "TEXCOORD_0" in attrs else np.zeros((len(pos_g), 2))
            jts = read_accessor(j, buf, attrs["JOINTS_0"]) if "JOINTS_0" in attrs else np.zeros((len(pos_g), 4), dtype=np.int32)
            wts = read_accessor(j, buf, attrs["WEIGHTS_0"]).astype(np.float64) if "WEIGHTS_0" in attrs else np.tile([1.0, 0.0, 0.0, 0.0], (len(pos_g), 1))
            idxs = read_accessor(j, buf, prim["indices"]).reshape(-1)

            pos_c = (pos_g @ M_BASIS.T) * SCALE
            nrm_c = nrm_g @ M_BASIS.T
            nrm_len = np.linalg.norm(nrm_c, axis=1, keepdims=True)
            nrm_c = np.where(nrm_len > 1e-8, nrm_c / np.maximum(nrm_len, 1e-8), [0.0, 0.0, 1.0])
            all_pts.append(pos_c)

            if closed_skin_cs2 is not None:
                pos_ch = np.concatenate([pos_c, np.ones((len(pos_c), 1))], axis=1)
                c_out = np.zeros_like(pos_c)
                wsum = np.maximum(wts.sum(axis=1, keepdims=True), 1e-8)
                wn = wts / wsum
                for k in range(4):
                    wk = wn[:, k:k+1]
                    jk = jts[:, k]
                    for ji in np.unique(jk):
                        m = (jk == ji) & (wn[:, k] > 1e-4)
                        if np.any(m):
                            M = closed_skin_cs2[int(ji)]
                            c_out[m] += (pos_ch[m] @ M.T)[:, :3] * wk[m]
                closed_pts.append(c_out)
            else:
                closed_pts.append(pos_c)

            # SMD expects counter-clockwise winding viewed from outside; keep glTF triangle order (det(M_BASIS)=+1 preserves handedness!)
            for t_i in range(0, len(idxs), 3):
                tri_lines.append(vmat_name)
                for vi in (idxs[t_i], idxs[t_i + 1], idxs[t_i + 2]):
                    px, py, pz = pos_c[vi]
                    nx, ny, nz = nrm_c[vi]
                    u, v = uv_g[vi][0], 1.0 - uv_g[vi][1]  # flip V for Source 2 SMD
                    # Collect non-zero weights
                    links = [(int(jts[vi][k]), float(wts[vi][k])) for k in range(4) if float(wts[vi][k]) > 1e-4]
                    if not links:
                        links = [(0, 1.0)]
                    wsum = sum(w for _, w in links)
                    links = [(b, w / wsum) for b, w in links]
                    lstr = f"{len(links)} " + " ".join(f"{b} {w:.5f}" for b, w in links)
                    tri_lines.append(f"{links[0][0]} {px:.5f} {py:.5f} {pz:.5f} {nx:.5f} {ny:.5f} {nz:.5f} {u:.5f} {v:.5f} {lstr}")
    tri_lines.append("end")

    new_smd_txt = "\n".join(nodes_block + skel_bind + tri_lines) + "\n"
    smd_changed = (not ref_smd.exists()) or (ref_smd.read_text(encoding="utf-8") != new_smd_txt)
    if smd_changed:
        ref_smd.write_text(new_smd_txt, encoding="utf-8")

    pts_cat = np.concatenate(closed_pts, axis=0)
    bmin = pts_cat.min(axis=0)
    bmax = pts_cat.max(axis=0)
    bdim = np.maximum(bmax - bmin, [4.0, 4.0, 4.0])
    bctr = (bmin + bmax) * 0.5

    # 3. Write all 4 real animation SMD clips (idle_closed, open, idle_open, close)
    clip_meta = []
    for clip_name in ("idle_closed", "open", "idle_open", "close"):
        cdata = anims.get(clip_name)
        if not cdata:
            continue
        bones_by_name = {b["name"]: b for b in cdata["bones"]}
        nf = int(cdata["numFrames"])
        fps = float(cdata["fps"])
        dur = float(cdata["duration"])
        # Resample super high-fps clips (like server_rack 543f @ 930fps) cleanly to ~30fps
        if nf > 65 and dur > 0.05:
            target_n = max(12, min(60, int(round(dur * 30.0)) + 1))
            frame_indices = [int(round(i * (nf - 1) / (target_n - 1))) for i in range(target_n)]
            out_fps = (target_n - 1) / dur
        else:
            frame_indices = list(range(nf))
            out_fps = max(10.0, min(60.0, fps))
            if nf == 1:
                frame_indices = [0, 0]
                out_fps = 30.0

        # Build node-local transform lookup for each glTF node (non-bone ancestor nodes keep glTF rest!)
        skel_lines = ["skeleton"]
        for out_f, src_f in enumerate(frame_indices):
            # Compute glTF world matrix for every node in frame src_f
            cache_w = {}
            def get_node_w(ni):
                if ni in cache_w:
                    return cache_w[ni]
                nd = j["nodes"][ni]
                nm = nd.get("name", "")
                if nm in bones_by_name:
                    L = ue_pose_to_gltf_mat4(bones_by_name[nm]["frames"][src_f])
                else:
                    L = node_rest_mat4(ni)
                par = node_parent.get(ni, -1)
                W = (get_node_w(par) @ L) if par >= 0 else L
                cache_w[ni] = W
                return W

            W_frame_cs2 = [gltf_world_to_cs2_mat4(get_node_w(nid)) for nid in joint_node_ids]
            loc_f = world_to_local_smd(W_frame_cs2)
            skel_lines.append(f"time {out_f}")
            for ji, (tx, ty, tz, rx, ry, rz) in enumerate(loc_f):
                skel_lines.append(f"{ji} {tx:.6f} {ty:.6f} {tz:.6f} {rx:.6f} {ry:.6f} {rz:.6f}")
        skel_lines.append("end")

        c_smd = mdl_dir / f"{cid}_{clip_name}.smd"
        new_c_txt = "\n".join(nodes_block + skel_lines) + "\n"
        if (not c_smd.exists()) or (c_smd.read_text(encoding="utf-8") != new_c_txt):
            c_smd.write_text(new_c_txt, encoding="utf-8")
            smd_changed = True
        clip_meta.append((clip_name, f"models/df_containers/{cid}/{cid}_{clip_name}.smd", out_fps, clip_name.startswith("idle_")))

    # 4. Write ModelDoc .vmdl
    remaps_str = ",\n".join(
        f'\t\t\t\t\t\t\t{{ from = "{vn}" to = "{mat_rel_base}/{vn}" }}'
        for vn in slot_vmat_names
    )
    anims_str = ",\n".join(
        f'''\t\t\t\t\t{{
\t\t\t\t\t\t_class = "AnimFile"
\t\t\t\t\t\tname = "{cname}"
\t\t\t\t\t\tactivity_name = "{"ACT_IDLE" if cname == "idle_closed" else ""}"
\t\t\t\t\t\tactivity_weight = 1
\t\t\t\t\t\tweight_list_name = ""
\t\t\t\t\t\tfade_in_time = {0.0 if is_idle else 0.05}
\t\t\t\t\t\tfade_out_time = {0.0 if is_idle else 0.05}
\t\t\t\t\t\tlooping = {"true" if is_idle else "false"}
\t\t\t\t\t\tdelta = false
\t\t\t\t\t\tworldSpace = false
\t\t\t\t\t\thidden = false
\t\t\t\t\t\tanim_markup_ordered = false
\t\t\t\t\t\tdisable_compression = false
\t\t\t\t\t\tsource_filename = "{cfile}"
\t\t\t\t\t\tstart_frame = -1
\t\t\t\t\t\tend_frame = -1
\t\t\t\t\t\tframerate = {cfps:.2f}
\t\t\t\t\t\treverse = false
\t\t\t\t\t}}'''
        for (cname, cfile, cfps, is_idle) in clip_meta
    )

    vmdl_p = mdl_dir / f"{cid}.vmdl"
    new_vmdl_txt = f'''<!-- kv3 encoding:text:version{{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d}} format:modeldoc36:version{{972dada4-b828-45a4-bb93-7795cf0585da}} -->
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
\t\t\t\t\t\tremaps =
\t\t\t\t\t\t[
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
\t\t\t\t\t\tname = "{cid}"
\t\t\t\t\t\tfilename = "models/df_containers/{cid}/{cid}_ref.smd"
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
\t\t\t\t\t\tparent_bone = "{joint_names[0]}"
\t\t\t\t\t\tsurface_prop = "metal"
\t\t\t\t\t\tcollision_prop = "default"
\t\t\t\t\t\torigin = [ {bctr[0]:.3f}, {bctr[1]:.3f}, {bctr[2]:.3f} ]
\t\t\t\t\t\tangles = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\tdimensions = [ {bdim[0]:.3f}, {bdim[1]:.3f}, {bdim[2]:.3f} ]
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t\tleave_body_collision_unmodified = false
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "AnimationList"
\t\t\t\tchildren =
\t\t\t\t[
{anims_str}
\t\t\t\t]
\t\t\t\tdefault_root_bone_name = ""
\t\t\t}},
\t\t]
\t\tmodel_archetype = "animated_model"
\t\tprimary_associated_entity = "prop_dynamic"
\t\tanim_graph_name = ""
\t\tdocument_sub_type = "ModelDocSubType_None"
\t}}
}}
'''
    if (not vmdl_p.exists()) or (vmdl_p.read_text(encoding="utf-8") != new_vmdl_txt):
        vmdl_p.write_text(new_vmdl_txt, encoding="utf-8")
        smd_changed = True

    return vmat_paths, vmdl_p, smd_changed, mat_stats, [round(float(x), 2) for x in bmin], [round(float(x), 2) for x in bmax]


def main():
    force_all_vmdls = "--all-vmdls" in sys.argv
    force_vmats = "--force-vmats" in sys.argv
    specs = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    (GAME_ROOT / "gameinfo.gi").parent.mkdir(parents=True, exist_ok=True)
    # Create minimal addon gameinfo.gi pointing to CS2 core
    gi_src = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single\gameinfo.gi")
    if gi_src.exists() and not (GAME_ROOT / "gameinfo.gi").exists():
        shutil.copy2(gi_src, GAME_ROOT / "gameinfo.gi")

    build_shared_neutral_textures()
    all_vmats = []
    vmdls_to_compile = []
    bounds_out = {}
    em_count = 0
    alpha_count = 0
    trans_count = 0

    for s in specs:
        vmats, vmdl, smd_changed, mstats, bmin, bmax = build_container(s)
        all_vmats.extend(vmats)
        vmdl_c = GAME_ROOT / f"models/df_containers/{s['id']}/{s['id']}.vmdl_c"
        if force_all_vmdls or smd_changed or not vmdl_c.exists():
            vmdls_to_compile.append(vmdl)
        em_count += sum(1 for x in mstats if x["emissive"])
        alpha_count += sum(1 for x in mstats if x["blend"] == "BLEND_Masked")
        trans_count += sum(1 for x in mstats if x["blend"] == "BLEND_Translucent")
        bounds_out[s["id"]] = {"min": bmin, "max": bmax, "vmdl": f"models/df_containers/{s['id']}/{s['id']}.vmdl"}
        print(f"  Built {s['id']:20s} mats={len(vmats)} smd_changed={smd_changed}", flush=True)

    (ROOT / "compiled_containers_bounds.json").write_text(json.dumps(bounds_out, indent=2), encoding="utf-8")
    print(f"Summary: {len(all_vmats)} container vmats (emissive={em_count}, masked={alpha_count}, translucent={trans_count}), {len(vmdls_to_compile)} vmdls to compile", flush=True)

    vmats_to_compile = all_vmats if force_vmats else [
        p for p in all_vmats if not (GAME_ROOT / (p.relative_to(CONTENT_ROOT).as_posix() + "_c")).exists()
    ]
    if vmats_to_compile:
        print(f"\nCompiling {len(vmats_to_compile)} container materials (-f)...", flush=True)
        for i in range(0, len(vmats_to_compile), 40):
            batch = vmats_to_compile[i : i + 40]
            cmd = [str(RC_EXE), "-game", str(GAME_ROOT), "-nop4", "-f"] + [str(p) for p in batch]
            rc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
            if rc.returncode != 0:
                print(rc.stdout[-2000:])
                print(rc.stderr[-2000:])
                sys.exit(rc.returncode)
            print(f"  Compiled container vmats {i+1}..{i+len(batch)} / {len(vmats_to_compile)}", flush=True)
    else:
        print("\nAll container .vmat_c files already exist (pass --force-vmats to recompile).", flush=True)

    if vmdls_to_compile:
        print(f"Compiling {len(vmdls_to_compile)} changed/missing container .vmdl models...", flush=True)
        cmd = [str(RC_EXE), "-game", str(GAME_ROOT), "-nop4", "-f"] + [str(p) for p in vmdls_to_compile]
        rc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
        if rc.returncode != 0:
            print(rc.stdout[-2000:])
            print(rc.stderr[-2000:])
            sys.exit(rc.returncode)
        print("  Changed container VMDLs compiled OK!", flush=True)

    # Verify every .vmdl_c and .vmat_c exists
    ok_mdl = 0
    for s in specs:
        vp = GAME_ROOT / f"models/df_containers/{s['id']}/{s['id']}.vmdl_c"
        assert vp.exists(), f"Missing compiled {vp}"
        ok_mdl += 1
    ok_mat = sum(1 for p in all_vmats if (GAME_ROOT / (p.relative_to(CONTENT_ROOT).as_posix() + "_c")).exists())
    assert ok_mat == len(all_vmats), f"Missing compiled vmats: {ok_mat}/{len(all_vmats)}"
    print(f"VERIFIED {ok_mdl}/{len(specs)} container .vmdl_c and {ok_mat}/{len(all_vmats)} container .vmat_c files!", flush=True)


if __name__ == "__main__":
    main()
