import argparse
import collections
import concurrent.futures
import copy
import hashlib
import io
import json
import math
import os
import re
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

import numpy as np
from PIL import Image
from srctools.dmx import Attribute, Element, ValueType, Vec3

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT = Path(r"F:\dfcs\df-tideprison-20261208")
ASSETS = ROOT / "assets"
EXTRACTED = ROOT / "extracted"
CONTENT = ROOT / "content" / "tideprison"
GAME = ROOT / "game" / "tideprison"
TEMPLATE_VMAP = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\template.vmap")
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC_EXE = CS / "game" / "bin" / "win64" / "resourcecompiler.exe"
RESOURCEINFO_EXE = CS / "game" / "bin" / "win64" / "resourceinfo.exe"
S2V_EXE = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe")

MAP_NAME = "kobosh_dfcs_tideprison"
SCALE = 0.36
OX, OY, OZ = -18144.0, -18144.0, 3240.0
MAX_COORD = 15950.0
PROP_X_MIN, PROP_X_MAX = -9500.0, 12500.0
PROP_Y_MIN, PROP_Y_MAX = -11500.0, 10100.0


def in_bounds_cs2(pos) -> bool:
    return max(abs(float(pos[0])), abs(float(pos[1])), abs(float(pos[2]))) <= MAX_COORD

# Verified MapInfoConfig_Dam.uasset world bounds for MS23_Dam_4K_Mip1.png
RADAR_CX, RADAR_CY = 50400.0, -50400.0
RADAR_EX_X, RADAR_EX_Y = 50400.0, 50400.0
RADAR_X0, RADAR_X_SPAN = RADAR_CX - RADAR_EX_X, 2.0 * RADAR_EX_X
RADAR_Y0, RADAR_Y_SPAN = RADAR_CY - RADAR_EX_Y, 2.0 * RADAR_EX_Y

NON_SOLID_KEYWORDS = (
    "decal", "rebar", "decor_grass", "litter", "papers", "bullet",
    "trafficcone", "macadam", "weathercloth", "watermesh", "generateriver",
    "water_surface", "waterplan", "puddle", "cobweb", "graffiti", "poster", "sticker",
    "fogbox",
)

# Map Delta Force Tide Prison container BP types -> our 47 animated container IDs (now includes bags, nests, stashes!)
BP_TO_CONTAINER_ID = {
    "bp_interactorcontainer_plasticcrate_c": "plastic_crate",
    "bp_interactorcontainer_toolcabinetlarge_c": "tool_cabinet_b",
    "bp_interactorcontainer_toolcabinetlarge_2_c": "tool_cabinet",
    "bp_interactorcontainer_computercase_c": "computer_case",
    "bp_interactorcontainer_militarybox2_c": "ammo_crate",
    "bp_interactorcontainer_militarybox6_c": "large_weapon_crate",
    "bp_interactorcontainer_militarybox7_c": "wilderness_crate",
    "bp_interactorcontainer_militarybox8_c": "metal_crate",
    "bp_interactorcontainer_cloth_hdsresearcher_c": "lab_coat",
    "bp_interactorcontainer_cloth_ground_c": "clothing",
    "bp_interactorcontainer_cloth_grab2_c": "hanging_coat",
    "bp_interactorcontainer_medicalkit_c": "medical_kit",
    "bp_interactorcontainer_medsupplypile_c": "med_supply_pile",
    "bp_interactorcontainer_server_c": "server_rack",
    "bp_interactorcontainer_handsuitcase_c": "suitcase",
    "bp_interactorcontainer_lxrysuitcase_c": "luxury_suitcase",
    "bp_interactorcontainer_aircargocontainer_c": "aviation_crate",
    "bp_interactorcontainer_cabinetdrawer_c": "drawer_cabinet",
    "bp_interactorcontainer_dupmster_c": "dumpster",
    "bp_interactorcontainer_paperbox_c": "paper_box",
    "bp_interactorcontainer_irongauze_c": "tactical_supply_box",
    "bp_interactorcontainer_officebox_c": "office_box",
    "bp_interactorcontainer_flightcase_c": "flight_case",
    "bp_interactorcontainer_operationalbag_c": "operational_bag",
    "bp_interactor_singleitemcontainer_cabinet_c": "personal_locker",
    "bp_interactor_singleitemcontainer_filecabinet_c": "drawer_cabinet",
    "bp_interactor_singleitemcontainer_weaponbox_c": "large_weapon_crate",
    "bp_interactor_singleitemcontainer_agitatinglorry_c": "safe_code",
    "bp_interact_shoppingbag_c": "travel_bag",
    "bp_interact_nest_c": "bird_nest",
    "bp_interact_welllid_c": "well_lid",
    "bp_interact_smallsafebox_c": "safe_code",
    "bp_interactor_singleitemcontainer_deltashell_c": "tactical_supply_box",
}

HIGH_VALUE_CONTAINERS = {"safe_code", "server_rack", "aviation_crate", "luxury_suitcase", "flight_case", "medical_kit", "computer_case"}


def ue_to_cs2_pos(pos):
    return [
        round(SCALE * float(pos[0]) + OX, 3),
        round(-SCALE * float(pos[1]) + OY, 3),
        round(SCALE * float(pos[2]) + OZ, 3),
    ]


def ue_to_cs2_ang(rot):
    return [
        round((-float(rot[0])) % 360.0, 3),
        round((-float(rot[1])) % 360.0, 3),
        round(float(rot[2]) % 360.0, 3),
    ]


def kelvin_to_rgb01(temp_k: float) -> tuple[float, float, float]:
    """Convert Kelvin color temperature [1500..15000] to sRGB [0..1] multiplier (Tanner Helland)."""
    t = max(1000.0, min(40000.0, float(temp_k))) / 100.0
    if t <= 66.0:
        r = 255.0
        g = 99.4708025861 * math.log(max(t, 1.0)) - 161.1195681661
        b = 0.0 if t <= 19.0 else 138.5177312231 * math.log(max(t - 10.0, 1.0)) - 305.0447927307
    else:
        r = 329.698727446 * ((t - 60.0) ** -0.1332047592)
        g = 288.1221695283 * ((t - 60.0) ** -0.0755148492)
        b = 255.0
    return (
        max(0.0, min(1.0, r / 255.0)),
        max(0.0, min(1.0, g / 255.0)),
        max(0.0, min(1.0, b / 255.0)),
    )


def forward_from_cs2_ang(ang) -> tuple[float, float, float]:
    """Return unit forward (+X at [0,0,0]) vector for Source 2 QAngle [pitch, yaw, roll]."""
    pr = math.radians(float(ang[0]))
    yr = math.radians(float(ang[1]))
    cp, sp = math.cos(pr), math.sin(pr)
    cy, sy = math.cos(yr), math.sin(yr)
    return (cp * cy, cp * sy, -sp)


def qangle_mat_global(pitch_deg: float, yaw_deg: float, roll_deg: float) -> np.ndarray:
    """Source 2 QAngle(pitch, yaw, roll) = Rz(yaw) @ Ry(pitch) @ Rx(roll)."""
    sp, cp = math.sin(math.radians(pitch_deg)), math.cos(math.radians(pitch_deg))
    sy, cy = math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg))
    sr, cr = math.sin(math.radians(roll_deg)), math.cos(math.radians(roll_deg))
    rz = np.array([[cy, -sy, 0.0], [sy, cy, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    ry = np.array([[cp, 0.0, sp], [0.0, 1.0, 0.0], [-sp, 0.0, cp]], dtype=np.float64)
    rx = np.array([[1.0, 0.0, 0.0], [0.0, cr, -sr], [0.0, sr, cr]], dtype=np.float64)
    return rz @ ry @ rx


def load_or_compute_model_diags() -> dict[str, float]:
    """Load cached MDAT bounding diagonals for compiled models, or compute via Source2Viewer-CLI."""
    cache_path = ASSETS / "model_diags.json"
    mdl_dir = GAME / "models" / "df_tp"
    files = sorted(mdl_dir.glob("*.vmdl_c"))
    if cache_path.is_file():
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if len(cached) >= len(files) and all(f.stem.lower() in cached for f in files[:50]):
            return cached
    import shutil
    from concurrent.futures import ThreadPoolExecutor
    tmp = ROOT / "env" / "diag_bins"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    for i in range(8):
        (tmp / f"b{i}").mkdir(parents=True, exist_ok=True)
    for idx_f, fp in enumerate(files):
        os.link(fp, tmp / f"b{idx_f % 8}" / fp.name)
    def run_b(sd: Path) -> str:
        return subprocess.run([str(S2V_EXE), "-i", str(sd), "--recursive", "--threads", "1", "-b", "MDAT"], capture_output=True, text=True).stdout
    with ThreadPoolExecutor(max_workers=8) as ex:
        outs = list(ex.map(run_b, [tmp / f"b{i}" for i in range(8)]))
    shutil.rmtree(tmp, ignore_errors=True)
    file_pat = re.compile(r"^\[\d+/\d+\]\s+(.+?\.vmdl_c)\s*$")
    min_pat = re.compile(r"m_vMinBounds\s*=\s*\[\s*([-\d.eE+]+),\s*([-\d.eE+]+),\s*([-\d.eE+]+)\s*\]")
    max_pat = re.compile(r"m_vMaxBounds\s*=\s*\[\s*([-\d.eE+]+),\s*([-\d.eE+]+),\s*([-\d.eE+]+)\s*\]")
    diags: dict[str, float] = {}
    for out in outs:
        cur = None
        mn = None
        for ln in out.splitlines():
            fm = file_pat.match(ln)
            if fm:
                cur = Path(fm.group(1)).stem.lower()
                mn = None
                continue
            if cur is None:
                continue
            if mn is None:
                m1 = min_pat.search(ln)
                if m1:
                    mn = [float(m1.group(j)) for j in (1, 2, 3)]
            else:
                m2 = max_pat.search(ln)
                if m2:
                    mx = [float(m2.group(j)) for j in (1, 2, 3)]
                    diags[cur] = round(math.sqrt(sum((mx[j] - mn[j]) ** 2 for j in range(3))), 3)
                    cur = None
                    mn = None
    cache_path.write_text(json.dumps(diags, indent=2), encoding="utf-8")
    return diags


cs2_qangle_mat = qangle_mat_global

_COMP_FMT = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
_TYPE_CNT = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
_GLB_CACHE: dict[tuple[str, bool], dict | None] = {}


def get_glb_geom(h16: str, load_tris: bool = False) -> dict | None:
    key = (h16, load_tris)
    if key in _GLB_CACHE:
        return _GLB_CACHE[key]
    gp = ASSETS / "meshes" / h16 / f"{h16}.glb"
    if not gp.is_file():
        _GLB_CACHE[key] = None
        return None
    with open(gp, "rb") as f:
        magic, _ver, _tot = struct.unpack("<III", f.read(12))
        if magic != 0x46546C67:
            _GLB_CACHE[key] = None
            return None
        clen, _ctype = struct.unpack("<II", f.read(8))
        gj = json.loads(f.read(clen))
        bin_buf = b""
        if load_tris:
            hdr = f.read(8)
            if len(hdr) == 8:
                blen, _btype = struct.unpack("<II", hdr)
                bin_buf = f.read(blen)

    def read_acc(acc_idx: int):
        acc = gj["accessors"][acc_idx]
        bv = gj["bufferViews"][acc["bufferView"]]
        base = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = bv.get("byteStride", 0)
        cfmt, csz = _COMP_FMT[acc["componentType"]]
        nc = _TYPE_CNT[acc["type"]]
        if stride == 0:
            stride = csz * nc
        fmt = "<" + cfmt * nc
        return [struct.unpack_from(fmt, bin_buf, base + i * stride) for i in range(acc["count"])]

    mn = [1e18, 1e18, 1e18]
    mx = [-1e18, -1e18, -1e18]
    verts_cs2 = []
    tris = []
    nrm_sum = [0.0, 0.0, 0.0]
    nrm_cnt = 0
    v_off = 0
    for mesh in gj.get("meshes", []):
        for prim in mesh.get("primitives", []):
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                continue
            pacc = gj["accessors"][attrs["POSITION"]]
            if "min" in pacc and "max" in pacc:
                for ax in range(3):
                    mn[ax] = min(mn[ax], pacc["min"][ax])
                    mx[ax] = max(mx[ax], pacc["max"][ax])
            if load_tris:
                pos_raw = read_acc(attrs["POSITION"])
                for gx, gy, gz in pos_raw:
                    verts_cs2.append((36.0 * gx, -36.0 * gz, 36.0 * gy))
                if "NORMAL" in attrs:
                    for nx, ny, nz in read_acc(attrs["NORMAL"]):
                        nrm_sum[0] += nx
                        nrm_sum[1] += -nz
                        nrm_sum[2] += ny
                        nrm_cnt += 1
                if "indices" in prim:
                    idxs = [x[0] for x in read_acc(prim["indices"])]
                else:
                    idxs = list(range(len(pos_raw)))
                for k in range(0, len(idxs) - 2, 3):
                    tris.append((v_off + idxs[k], v_off + idxs[k + 1], v_off + idxs[k + 2]))
                v_off += len(pos_raw)

    cs2_min = (36.0 * mn[0], -36.0 * mx[2], 36.0 * mn[1]) if mx[0] > mn[0] else None
    cs2_max = (36.0 * mx[0], -36.0 * mn[2], 36.0 * mx[1]) if mx[0] > mn[0] else None
    avg_nrm = None
    if nrm_cnt > 0:
        nlen = math.sqrt(nrm_sum[0] ** 2 + nrm_sum[1] ** 2 + nrm_sum[2] ** 2)
        if nlen > 1e-6:
            avg_nrm = (nrm_sum[0] / nlen, nrm_sum[1] / nlen, nrm_sum[2] / nlen)
    out = {
        "cs2_min": cs2_min,
        "cs2_max": cs2_max,
        "verts_cs2": verts_cs2,
        "tri_indices": tris,
        "avg_nrm_cs2": avg_nrm,
    }
    _GLB_CACHE[key] = out
    return out


def closest_point_on_tri(p, a, b, c):
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    ac = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    ap = (p[0] - a[0], p[1] - a[1], p[2] - a[2])
    d1 = ab[0] * ap[0] + ab[1] * ap[1] + ab[2] * ap[2]
    d2 = ac[0] * ap[0] + ac[1] * ap[1] + ac[2] * ap[2]
    if d1 <= 0.0 and d2 <= 0.0:
        return a, ap[0] * ap[0] + ap[1] * ap[1] + ap[2] * ap[2]

    bp = (p[0] - b[0], p[1] - b[1], p[2] - b[2])
    d3 = ab[0] * bp[0] + ab[1] * bp[1] + ab[2] * bp[2]
    d4 = ac[0] * bp[0] + ac[1] * bp[1] + ac[2] * bp[2]
    if d3 >= 0.0 and d4 <= d3:
        return b, bp[0] * bp[0] + bp[1] * bp[1] + bp[2] * bp[2]

    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / (d1 - d3) if (d1 - d3) != 0.0 else 0.0
        q = (a[0] + v * ab[0], a[1] + v * ab[1], a[2] + v * ab[2])
        return q, (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2

    cp = (p[0] - c[0], p[1] - c[1], p[2] - c[2])
    d5 = ab[0] * cp[0] + ab[1] * cp[1] + ab[2] * cp[2]
    d6 = ac[0] * cp[0] + ac[1] * cp[1] + ac[2] * cp[2]
    if d6 >= 0.0 and d5 <= d6:
        return c, cp[0] * cp[0] + cp[1] * cp[1] + cp[2] * cp[2]

    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / (d2 - d6) if (d2 - d6) != 0.0 else 0.0
        q = (a[0] + w * ac[0], a[1] + w * ac[1], a[2] + w * ac[2])
        return q, (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2

    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6)) if ((d4 - d3) + (d5 - d6)) != 0.0 else 0.0
        q = (b[0] + w * (c[0] - b[0]), b[1] + w * (c[1] - b[1]), b[2] + w * (c[2] - b[2]))
        return q, (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2

    denom = 1.0 / (va + vb + vc) if (va + vb + vc) != 0.0 else 0.0
    v = vb * denom
    w = vc * denom
    q = (a[0] + ab[0] * v + ac[0] * w, a[1] + ab[1] * v + ac[1] * w, a[2] + ab[2] * v + ac[2] * w)
    return q, (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2


def verify_models_mvtx_uv1(model_rels: set[str]) -> set[str]:
    """Return subset of model_rels whose compiled .vmdl_c MVTX contains both TEXCOORD0 and TEXCOORD1."""
    if not RESOURCEINFO_EXE.is_file():
        return set(model_rels)
    csgo_game = str(CS / "game" / "csgo")
    pairs = []
    for rel in sorted(model_rels):
        p = GAME / (rel + "_c")
        if p.is_file():
            pairs.append((rel, p))

    def check_one(item):
        rel, fp = item
        r = subprocess.run([str(RESOURCEINFO_EXE), "-game", csgo_game, "-i", str(fp), "-b", "MVTX"], capture_output=True, text=True, timeout=30)
        txt_lo = r.stdout.lower()
        ok = (r.returncode == 0) and ("texcoord0" in txt_lo) and ("texcoord1" in txt_lo)
        return rel, ok

    verified = set()
    workers = min(12, max(4, os.cpu_count() or 8))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for rel, ok in ex.map(check_one, pairs):
            if ok:
                verified.add(rel)
    return verified


def build_cubemap_array_vtex_c(out_path: Path, depth: int):
    """Generate a valid BC6H CUBE_TEXTURE | TEXTURE_ARRAY env_cubemap_array.vtex_c matching Valve schema."""
    red2_bytes = b""
    shared_dir = GAME / "materials" / "df_tp" / "shared"
    if shared_dir.is_dir():
        for sv in sorted(shared_dir.glob("*.vtex_c")):
            sb = sv.read_bytes()
            if len(sb) >= 16:
                _, _, _, s_boff, s_bcnt = struct.unpack_from("<IHHII", sb, 0)
                for i in range(min(s_bcnt, 16)):
                    p = 8 + s_boff + i * 12
                    if sb[p : p + 4] == b"RED2":
                        bo, bs = struct.unpack_from("<II", sb, p + 4)
                        red2_bytes = sb[p + 4 + bo : p + 4 + bo + bs]
                        break
            if red2_bytes:
                break
    if not red2_bytes:
        raise RuntimeError("Could not find template RED2 block from compiled .vtex_c")

    width, height, num_mips = 256, 256, 7
    fmt = 19  # VTEX_FORMAT_BC6H
    flags = 0x50  # VTEX_FLAG_CUBE_TEXTURE | VTEX_FLAG_TEXTURE_ARRAY
    refl = (0.20, 0.22, 0.25, 1.0)
    mip_sizes = []
    for m in range(num_mips):
        mw = max(1, width >> m)
        mh = max(1, height >> m)
        bx = max(1, (mw + 3) // 4)
        by = max(1, (mh + 3) // 4)
        mip_sizes.append(bx * by * 16 * 6 * depth)

    sh_cnt = depth * 27
    ex0_payload = struct.pack(f"<III{num_mips}I", 0, 8, num_mips, *mip_sizes)
    sh_vals = []
    for _ in range(depth):
        sh_vals.extend([0.52, 0.0, 0.08, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        sh_vals.extend([0.55, 0.0, 0.10, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        sh_vals.extend([0.60, 0.0, 0.14, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    ex1_payload = struct.pack(f"<II{sh_cnt}f", 8, sh_cnt, *sh_vals)

    ex0_rel = 64 - (40 + 4)
    ex1_rel = (64 + len(ex0_payload)) - (52 + 4)
    data_hdr = struct.pack("<HH4fHHHBBIII", 1, flags, *refl, width, height, depth, fmt, num_mips, 0, 8, 2)
    ex_entries = struct.pack("<IIIIII", 4, ex0_rel, 12, 5, ex1_rel, 8)
    data_block = data_hdr + ex_entries + ex0_payload + ex1_payload

    red2_off = 48
    data_off = (red2_off + len(red2_bytes) + 15) & ~15
    hdr_end = data_off + len(data_block)
    res_hdr = struct.pack("<IHHII", hdr_end, 12, 1, 8, 2)
    blk_tbl = struct.pack("<4sII4sII", b"RED2", red2_off - 20, len(red2_bytes), b"DATA", data_off - 32, len(data_block))
    hdr_pad = b"\x00" * (red2_off - (len(res_hdr) + len(blk_tbl)))
    mid_pad = b"\x00" * (data_off - (red2_off + len(red2_bytes)))

    # BC6H Mode 3 constant HDR ambient/sky block (linear ~0.18 RGB)
    val = 3 | (415 << 5) | (422 << 15) | (435 << 25) | (415 << 35) | (422 << 45) | (435 << 55)
    bc6_blk = val.to_bytes(16, "little")
    mip_chunks = [bc6_blk * (m_sz // 16) for m_sz in reversed(mip_sizes)]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(res_hdr + blk_tbl + hdr_pad + red2_bytes + mid_pad + data_block + b"".join(mip_chunks))


def ensure_gameinfo_visbuilder():
    """Ensure game/tideprison/gameinfo.gi has Spaceport-tuned VisBuilder settings for fast VVIS."""
    gi_path = GAME / "gameinfo.gi"
    if not gi_path.is_file():
        return
    txt = gi_path.read_text(encoding="utf-8")
    nl = "\r\n" if "\r\n" in txt else "\n"
    target_block = nl.join([
        "\t\tVisBuilder",
        "\t\t{",
        '\t\t\tBaseVoxelSize "32"',
        '\t\t\tMaxVisClusters "2048"',
        '\t\t\tPreMergeOpenSpaceDistanceThreshold "256.0"',
        '\t\t\tPreMergeOpenSpaceMaxDimension "2048.0"',
        '\t\t\tPreMergeOpenSpaceMaxRatio "8.0"',
        '\t\t\tPreMergeSmallRegionsSizeThreshold "64.0"',
        '\t\t\tDeterministicBuild "1"',
        "\t\t}",
    ])
    new_txt, n = re.subn(r"[ \t]*VisBuilder[ \t]*\r?\n[ \t]*\{[^}]*\}", target_block, txt, count=1)
    if n == 1 and new_txt != txt:
        gi_path.write_text(new_txt, encoding="utf-8")
        print(f"Updated VisBuilder settings in {gi_path}", flush=True)


def build_and_compile_vpost(no_compile: bool = False) -> str:
    """Write calibrated Tide Prison .vpost and compile to .vpost_c."""
    vpost_rel = "lighting/postprocessing/tideprison_post.vpost"
    vpost_src = CONTENT / vpost_rel
    vpost_src.parent.mkdir(parents=True, exist_ok=True)
    vpost_src.write_text(
        '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->\n'
        '{\n'
        '\t_class = "CPostProcessData"\n'
        '\tm_layers =\n'
        '\t[\n'
        '\t\t{\n'
        '\t\t\t_class = "CToneMappingLayer"\n'
        '\t\t\tm_name = "Tone Mapping"\n'
        '\t\t\tm_nOpacityPercent = 100\n'
        '\t\t\tm_bVisible = true\n'
        '\t\t\tm_pLayerMask = null\n'
        '\t\t\tm_params =\n'
        '\t\t\t{\n'
        '\t\t\t\tm_flExposureBias = 0.05\n'
        '\t\t\t\tm_flShoulderStrength = 0.15\n'
        '\t\t\t\tm_flLinearStrength = 0.50\n'
        '\t\t\t\tm_flLinearAngle = 0.10\n'
        '\t\t\t\tm_flToeStrength = 0.16\n'
        '\t\t\t\tm_flToeNum = 0.02\n'
        '\t\t\t\tm_flToeDenom = 0.30\n'
        '\t\t\t\tm_flWhitePoint = 3.8\n'
        '\t\t\t\tm_flLuminanceSource = 0.0\n'
        '\t\t\t\tm_flExposureBiasShadows = 0.26\n'
        '\t\t\t\tm_flExposureBiasHighlights = 0.0\n'
        '\t\t\t\tm_flMinShadowLum = 0.0\n'
        '\t\t\t\tm_flMaxShadowLum = 0.6\n'
        '\t\t\t\tm_flMinHighlightLum = 2.0\n'
        '\t\t\t\tm_flMaxHighlightLum = 8.0\n'
        '\t\t\t}\n'
        '\t\t},\n'
        '\t\t{\n'
        '\t\t\t_class = "CBloomLayer"\n'
        '\t\t\tm_name = "Bloom"\n'
        '\t\t\tm_nOpacityPercent = 100\n'
        '\t\t\tm_bVisible = true\n'
        '\t\t\tm_pLayerMask = null\n'
        '\t\t\tm_params =\n'
        '\t\t\t{\n'
        '\t\t\t\tm_blendMode = "BLOOM_BLEND_SCREEN"\n'
        '\t\t\t\tm_flBloomStrength = 0.0\n'
        '\t\t\t\tm_flScreenBloomStrength = 0.0112\n'
        '\t\t\t\tm_flBlurBloomStrength = 0.0\n'
        '\t\t\t\tm_flBloomThreshold = 1.055\n'
        '\t\t\t\tm_flBloomThresholdWidth = 2.421\n'
        '\t\t\t\tm_flSkyboxBloomStrength = 1.0\n'
        '\t\t\t\tm_flBloomStartValue = 1.0\n'
        '\t\t\t\tm_flComputeBloomStrength = 0.03\n'
        '\t\t\t\tm_flComputeBloomThreshold = 1.15\n'
        '\t\t\t\tm_flComputeBloomRadius = 0.6\n'
        '\t\t\t\tm_flComputeBloomEffectsScale = 1.0\n'
        '\t\t\t\tm_flComputeBloomLensDirtStrength = 0.0\n'
        '\t\t\t\tm_flComputeBloomLensDirtBlackLevel = 0.1\n'
        '\t\t\t\tm_flBlurWeight = [ 0.11108, 0.11108, 0.11108, 0.11108, 0.555679 ]\n'
        '\t\t\t\tm_vBlurTint =\n'
        '\t\t\t\t[\n'
        '\t\t\t\t\t[ 1.0, 1.0, 1.0 ],\n'
        '\t\t\t\t\t[ 1.0, 1.0, 1.0 ],\n'
        '\t\t\t\t\t[ 1.0, 1.0, 1.0 ],\n'
        '\t\t\t\t\t[ 1.0, 1.0, 1.0 ],\n'
        '\t\t\t\t\t[ 1.0, 1.0, 1.0 ],\n'
        '\t\t\t\t]\n'
        '\t\t\t}\n'
        '\t\t},\n'
        '\t]\n'
        '}\n',
        encoding="utf-8",
    )
    if not no_compile:
        env = os.environ.copy()
        for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
            p = ROOT / "env" / k
            p.mkdir(parents=True, exist_ok=True)
            env[k] = str(p)
        subprocess.run([str(RC_EXE), "-game", str(GAME), "-nop4", "-f", str(vpost_src)], env=env, check=True)
        print(f"Compiled calibrated post-processing asset: {vpost_rel} -> .vpost_c", flush=True)
    else:
        print(f"Wrote calibrated post-processing source (skipped compile): {vpost_rel}", flush=True)
    return vpost_rel


def parse_vmap(text: str):
    text = '<!-- dmx encoding keyvalues2 4 format vmap 40 -->\n' + text[text.index('"CMapRootElement"'):]
    text = re.sub(r'"uint64"\s+"([^"]+)"', r'"string" "__U64__\1"', text)
    return Element.parse(io.BytesIO(text.encode("utf-8")), unicode=True)[0]


def walk_dmx(root):
    seen = set()

    def visit(e):
        if e.uuid in seen:
            return
        seen.add(e.uuid)
        yield e
        for a in e.values():
            if a.type == ValueType.ELEMENT:
                for c in (a.iter_elem() if a.is_array else [a.val_elem]):
                    if not c.is_null:
                        yield from visit(c)

    return visit(root)


def elem_cls(e):
    return e["entity_properties"].val_elem["classname"].val_str if "entity_properties" in e else ""


STRUCTURAL_SMALL_KW = (
    "building", "jail", "stairs", "stair", "step", "wall", "floor", "hall", "deepjail",
    "government", "corridor", "cell", "room", "bridge", "dock", "platform",
    "rock", "cliff", "crate", "container", "pillar", "column", "fence", "gate",
    "roof", "ground", "road", "ramp", "ladder", "catwalk", "deck", "beam",
    "slab", "arch", "tunnel", "bunker", "window", "frame", "doorway", "cellar",
)
CLUTTER_NO_PHYS_KW = (
    "pipe", "cable", "wire", "lamp", "light", "sign", "flag", "banner",
    "vine", "ivy", "moss", "trash", "debris", "rubbish", "chain", "rope",
    "cloth", "curtain", "net", "grid", "vent", "duct", "console", "monitor",
    "computer", "chair", "table", "bed", "shelf", "cabinet", "rack", "book",
    "bottle", "box_small", "prop_small",
    "towel", "uniform", "bodybag", "doll", "arm_01", "leg_01", "closetool",
    "mound_pile", "washbasin", "alarmbell", "stool", "mirror", "cart_",
    "carton", "rowseats", "instrumenttra", "horn_", "stigma", "bucket",
    "floormat", "carpet", "woodshaving", "rag_", "fabric", "roadmap",
    "wok", "fan_", "storagejar", "dirtylaundry", "cementbag", "storagebasket",
    "newspaper", "supplybox", "packingbox", "ammunitionbox", "electricbox",
    "toolbox", "washer", "shower", "toilet", "soap", "brush", "pillow",
    "sheet", "firebox", "shield_", "display_", "conferenceboard", "chandelier",
    "tarp", "corpsetruck", "batterystation", "tigerbone",
)


def is_solid_placement(mesh_name: str, layer: str, col_enabled: str | None, col_profile: str | None, lod0_tris: int = 0) -> bool:
    low = mesh_name.lower()
    if any(k in low for k in NON_SOLID_KEYWORDS):
        return False
    if col_enabled and "NoCollision" in col_enabled:
        return False
    if col_profile and col_profile == "NoCollision":
        return False
    if layer in ("Decorations", "Decorations_HQ", "Decorations_SQ", "Decorations_SSQ", "tree", "bush"):
        return False
    if layer == "SmallMeshGroup":
        # Keep architectural/structural SmallMeshGroup modules solid regardless of lod0_tris; skip genuine clutter
        if any(k in low for k in CLUTTER_NO_PHYS_KW):
            return False
        if any(k in low for k in STRUCTURAL_SMALL_KW):
            return True
        if lod0_tris > 600:
            return False
    if layer == "MidMeshGroup" and lod0_tris > 8000 and any(k in low for k in CLUTTER_NO_PHYS_KW):
        return False
    return True


def build_radar(no_compile: bool = False):
    """Build pixel-accurate 1024x1024 CS2 radar texture (.vtex_c) and overview .txt from MapInfoConfig_Dam."""
    radar_src = EXTRACTED / "radar_raw" / "Tide" / "Tide_She2_8K.png"
    ov_img_dir = CONTENT / "panorama" / "images" / "overheadmaps"
    ov_txt_dir = GAME / "resource" / "overviews"
    ov_img_dir.mkdir(parents=True, exist_ok=True)
    ov_txt_dir.mkdir(parents=True, exist_ok=True)

    # Playable Tide Prison CS2 radar window: X in [-16000..+16000], Y in [-14000..+18000] (32000 square -> scale=31.25)
    # Wait: check exact UE coverage of playable Tide Prison:
    #   CS2 X=[-16000..+16000] -> UE X=[315555.6 .. 404444.4] (well inside [277069..439242]!)
    #   CS2 Y=[+18000..-14000] -> UE Y=[-816000.0 .. -727111.1] (well inside [-831180..-669203]!)
    pos_x, pos_y, span = -14000.0, 14000.0, 28000.0
    scale = span / 1024.0  # 31.25

    ue_x_min = (pos_x - OX) / SCALE
    ue_x_max = (pos_x + span - OX) / SCALE
    ue_y_min = -(pos_y - OY) / SCALE       # top of radar (CS2 +Y = UE -Y)
    ue_y_max = -(pos_y - span - OY) / SCALE  # bottom of radar (CS2 -Y = UE +Y)

    with Image.open(radar_src) as im:
        im_rgb = im.convert("RGB")
        W, H = im_rgb.size
        px0 = (ue_x_min - RADAR_X0) / RADAR_X_SPAN * W
        px1 = (ue_x_max - RADAR_X0) / RADAR_X_SPAN * W
        py0 = (ue_y_min - RADAR_Y0) / RADAR_Y_SPAN * H
        py1 = (ue_y_max - RADAR_Y0) / RADAR_Y_SPAN * H
        # Use float-accurate affine crop via transform(EXTENT) for sub-pixel precision!
        crop = im_rgb.transform((1024, 1024), Image.Transform.EXTENT, (px0, py0, px1, py1), Image.Resampling.BICUBIC)
        arr = np.asarray(crop, dtype=np.float32) * 1.55
        crop_bright = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGB")
        png_dst = ov_img_dir / f"{MAP_NAME}_radar.png"
        crop_bright.save(png_dst)

    vtex_src = ov_img_dir / f"{MAP_NAME}_radar_psd.vtex"
    vtex_src.write_text(
        '<!-- dmx encoding keyvalues2_noids 1 format vtex 1 -->\n'
        '"CDmeVtex"\n'
        '{\n'
        '\t"m_inputTextureArray" "element_array"\n'
        '\t[\n'
        '\t\t"CDmeInputTexture"\n'
        '\t\t{\n'
        '\t\t\t"m_name" "string" "0"\n'
        f'\t\t\t"m_fileName" "string" "panorama/images/overheadmaps/{MAP_NAME}_radar.png"\n'
        '\t\t\t"m_colorSpace" "string" "srgb"\n'
        '\t\t\t"m_typeString" "string" "2D"\n'
        '\t\t\t"m_imageProcessorArray" "element_array"\n\t\t\t[\n\t\t\t]\n'
        '\t\t}\n'
        '\t]\n'
        '\t"m_outputTypeString" "string" "2D"\n'
        '\t"m_outputFormat" "string" "BGRA8888"\n'
        '\t"m_outputClearColor" "vector4" "0 0 0 0"\n'
        '\t"m_nOutputMinDimension" "int" "0"\n'
        '\t"m_nOutputMaxDimension" "int" "1024"\n'
        '\t"m_textureOutputChannelArray" "element_array"\n'
        '\t[\n'
        '\t\t"CDmeTextureOutputChannel"\n'
        '\t\t{\n'
        '\t\t\t"m_inputTextureArray" "string_array"\n\t\t\t[\n\t\t\t\t"0"\n\t\t\t]\n'
        '\t\t\t"m_srcChannels" "string" "rgba"\n'
        '\t\t\t"m_dstChannels" "string" "rgba"\n'
        '\t\t\t"m_mipAlgorithm" "CDmeImageProcessor"\n'
        '\t\t\t{\n'
        '\t\t\t\t"m_algorithm" "string" "None"\n'
        '\t\t\t\t"m_stringArg" "string" ""\n'
        '\t\t\t\t"m_vFloat4Arg" "vector4" "0 0 0 0"\n'
        '\t\t\t}\n'
        '\t\t\t"m_outputColorSpace" "string" "srgb"\n'
        '\t\t}\n'
        '\t]\n'
        '\t"m_vClamp" "vector3" "1 1 0"\n'
        '\t"m_bNoLod" "bool" "1"\n'
        '}\n',
        encoding="utf-8",
    )

    if not no_compile:
        env = os.environ.copy()
        for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
            p = ROOT / "env" / k
            p.mkdir(parents=True, exist_ok=True)
            env[k] = str(p)
        subprocess.run([str(RC_EXE), "-game", str(GAME), "-nop4", "-f", str(vtex_src)], env=env, check=True)
    else:
        print(f"Wrote Tide Prison radar source (skipped compile): {vtex_src}", flush=True)

    ov_txt = (
        f'"{MAP_NAME}"\n'
        '{\n'
        f'\t"material"\t"overviews/{MAP_NAME}_radar"\n'
        f'\t"pos_x"\t"{int(pos_x)}"\n'
        f'\t"pos_y"\t"{int(pos_y)}"\n'
        f'\t"scale"\t"{scale:.2f}"\n'
        '\t"rotate"\t"0"\n'
        '\t"zoom"\t"1.0"\n'
        '}\n'
    )
    (ov_txt_dir / f"{MAP_NAME}.txt").write_text(ov_txt, encoding="utf-8")
    print(f"Built & compiled calibrated Tide Prison radar (pos_x={pos_x}, pos_y={pos_y}, scale={scale:.2f})", flush=True)


def extract_unique_ziplines():
    """Extract deduplicated Tide Prison zipline (A, B) endpoint pairs in CS2 coordinates."""
    zpath = EXTRACTED / "zipline_details.json"
    if not zpath.exists():
        return []
    zdata = json.loads(zpath.read_text(encoding="utf-8-sig"))
    by_actor = collections.defaultdict(dict)
    for z in zdata:
        key = (z["umap"], z["actor"])
        cname = z["comp"].lower()
        if cname == "redstartpoint1":
            by_actor[key]["a"] = ue_to_cs2_pos(z["pos"])
        elif cname == "greenstartpoint1":
            by_actor[key]["b"] = ue_to_cs2_pos(z["pos"])

    # Deduplicate by rounded endpoints (InterActor & Gameplay sublevels overlap)
    unique = []
    seen = set()
    for (umap, actor), pts in sorted(by_actor.items()):
        if "a" not in pts or "b" not in pts:
            continue
        a, b = pts["a"], pts["b"]
        dist = math.dist(a, b)
        if dist < 50.0 or dist > 10000.0:
            continue
        k1 = (round(a[0] / 30), round(a[1] / 30), round(a[2] / 30), round(b[0] / 30), round(b[1] / 30), round(b[2] / 30))
        k2 = (round(b[0] / 30), round(b[1] / 30), round(b[2] / 30), round(a[0] / 30), round(a[1] / 30), round(a[2] / 30))
        if k1 in seen or k2 in seen:
            continue
        seen.add(k1)
        unique.append({"id": f"zd_{len(unique)+1:02d}", "actor": actor, "a": a, "b": b, "length": round(dist, 1)})
    return unique


def export_gameplay_specs():
    """Export Tide Prison spawns, extractions, containers, loose loot points, and ziplines in exact CS2 coordinates."""
    spawns = []
    extractions = []
    containers = []

    seen_spawn = set()
    seen_exit = []
    seen_cnt = set()

    # Load per-container-BP internal SkeletalMesh offsets, base StaticMesh components, & M5 container_orientation_rules.json
    bp_off_path = EXTRACTED / "container_bp_offsets.json"
    bp_mesh_off = {}
    bp_base_static = {}
    if bp_off_path.exists():
        for bp_name, bp_info in json.loads(bp_off_path.read_text(encoding="utf-8-sig")).items():
            bkl = bp_name.lower()
            for comp in bp_info.get("comps") or []:
                if "SkeletalMesh" in comp.get("type", "") and comp.get("mesh") and bkl not in bp_mesh_off:
                    bp_mesh_off[bkl] = (comp.get("loc") or [0.0, 0.0, 0.0], comp.get("rot") or [0.0, 0.0, 0.0])
                elif "StaticMesh" in comp.get("type", "") and comp.get("mesh"):
                    m_leaf = str(comp["mesh"]).split(".")[-1].lower()
                    if "fill" not in m_leaf and m_leaf not in ("0", "none"):
                        bp_base_static.setdefault(bkl, []).append(comp["mesh"])

    mi_for_bp = json.loads((ASSETS / "mesh_index.json").read_text(encoding="utf-8-sig"))
    compiled_tp_for_bp = {p.name[:-7] for p in (GAME / "models" / "df_tp").glob("m_*.vmdl_c")}

    rules_path = Path(r"F:\dfcs\df-containers-20261204\container_orientation_rules.json")
    assert rules_path.is_file(), f"Missing M5 container_orientation_rules.json: {rules_path}"
    ori_rules = json.loads(rules_path.read_text(encoding="utf-8-sig"))
    bp_overrides = {k.lower(): v for k, v in (ori_rules.get("bp_component_overrides") or {}).items()}
    container_rules = ori_rules.get("container_rules") or {}

    def ue_rot_mat_col(pitch_deg: float, yaw_deg: float, roll_deg: float) -> np.ndarray:
        """UE4 FRotationMatrix as column vectors (transforms local vec via R @ v)."""
        sp, cp = math.sin(math.radians(pitch_deg)), math.cos(math.radians(pitch_deg))
        sy, cy = math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg))
        sr, cr = math.sin(math.radians(roll_deg)), math.cos(math.radians(roll_deg))
        return np.array([
            [cp * cy, sr * sp * cy - cr * sy, -(cr * sp * cy + sr * sy)],
            [cp * sy, sr * sp * sy + cr * cy, cy * sr - cr * sp * sy],
            [sp,      -sr * cp,               cr * cp],
        ], dtype=np.float64)

    def qangle_mat(pitch_deg: float, yaw_deg: float, roll_deg: float) -> np.ndarray:
        """Source 2 QAngle(pitch, yaw, roll) = Rz(yaw) @ Ry(pitch) @ Rx(roll)."""
        sp, cp = math.sin(math.radians(pitch_deg)), math.cos(math.radians(pitch_deg))
        sy, cy = math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg))
        sr, cr = math.sin(math.radians(roll_deg)), math.cos(math.radians(roll_deg))
        rz = np.array([[cy, -sy, 0.0], [sy, cy, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        ry = np.array([[cp, 0.0, sp], [0.0, 1.0, 0.0], [-sp, 0.0, cp]], dtype=np.float64)
        rx = np.array([[1.0, 0.0, 0.0], [0.0, cr, -sr], [0.0, sr, cr]], dtype=np.float64)
        return rz @ ry @ rx

    RZ_180 = np.array([[-1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)

    def mat_to_qangle(R: np.ndarray) -> tuple[float, float, float]:
        sp = max(-1.0, min(1.0, -float(R[2, 0])))
        pitch = math.degrees(math.asin(sp))
        if abs(sp) < 0.9999:
            yaw = math.degrees(math.atan2(float(R[1, 0]), float(R[0, 0])))
            roll = math.degrees(math.atan2(float(R[2, 1]), float(R[2, 2])))
        else:
            yaw = math.degrees(math.atan2(-float(R[0, 1]), float(R[1, 1])))
            roll = 0.0
        return (pitch, yaw, roll)

    for ln in open(EXTRACTED / "all_gameplay_actors.jsonl", encoding="utf-8-sig"):
        d = json.loads(ln)
        t = d["type"]
        tl = t.lower()
        pos = ue_to_cs2_pos(d["pos"])
        ang = ue_to_cs2_ang(d["rot"])
        key = (round(pos[0], 0), round(pos[1], 0), round(pos[2], 0))

        if t == "PlayerStart":
            if key not in seen_spawn and abs(pos[0]) < 15800 and abs(pos[1]) < 15800:
                seen_spawn.add(key)
                spawns.append({"name": d["name"], "pos": pos, "yaw": ang[1], "tag": str(d.get("props", {}).get("PlayerStartTag", ""))})
        elif any(k in tl for k in ("playerexit", "solsluiceevacuation", "exitpayment")):
            if abs(float(d["pos"][0])) < 1.0 and abs(float(d["pos"][1])) < 1.0:
                continue
            if max(abs(pos[0]), abs(pos[1]), abs(pos[2])) > 15950.0:
                continue
            if not any(math.dist(pos, e["pos"]) < 180.0 for e in seen_exit):
                kind = "pay" if "payment" in tl else ("sluice" if "sluice" in tl else "normal")
                ex_obj = {"name": d["name"], "type": t, "kind": kind, "pos": pos, "yaw": ang[1]}
                seen_exit.append(ex_obj)
                extractions.append(ex_obj)
        elif tl in BP_TO_CONTAINER_ID:
            if key not in seen_cnt and abs(pos[0]) < 15800 and abs(pos[1]) < 15800:
                seen_cnt.add(key)
                cid = BP_TO_CONTAINER_ID[tl]
                arot = [float(d["rot"][0]), float(d["rot"][1]), float(d["rot"][2])]
                apos = np.array([float(d["pos"][0]), float(d["pos"][1]), float(d["pos"][2])], dtype=np.float64)

                ov = bp_overrides.get(tl)
                if ov is not None:
                    rloc = [float(x) for x in ov.get("rloc", [0.0, 0.0, 0.0])]
                    rrot = [float(x) for x in ov.get("rrot", [0.0, 0.0, 0.0])]
                elif tl in bp_mesh_off:
                    rloc, rrot = bp_mesh_off[tl]
                    rloc = [float(x) for x in rloc]
                    rrot = [float(x) for x in rrot]
                else:
                    rloc, rrot = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]

                # Militarybox7 (wilderness_crate) & Militarybox8 (metal_crate) sit atop SM_Generic_Militarybox_02/01;
                # if that base StaticMesh is not compiled in df_tp, zero rloc so the crate rests solidly on the floor!
                if tl in ("bp_interactorcontainer_militarybox7_c", "bp_interactorcontainer_militarybox8_c"):
                    has_compiled_base = any(
                        (m in mi_for_bp) and (f"m_{mi_for_bp[m]['hash']}" in compiled_tp_for_bp)
                        for m in bp_base_static.get(tl, [])
                    )
                    if not has_compiled_base:
                        rloc = [0.0, 0.0, 0.0]

                world_pos_ue = apos + ue_rot_mat_col(arot[0], arot[1], arot[2]) @ np.array(rloc, dtype=np.float64)
                c_pos = ue_to_cs2_pos(world_pos_ue)

                R_cs2 = (
                    qangle_mat(-arot[0], -arot[1], arot[2])
                    @ qangle_mat(-rrot[0], -rrot[1], rrot[2])
                    @ RZ_180
                )
                cp, cyaw, croll = mat_to_qangle(R_cs2)
                rule = container_rules.get(cid) or {}
                clamp_upright = bool(rule.get("clamp_upright", True))
                max_tilt = float(rule.get("max_tilt_deg", 0.0))
                z_offset = float(rule.get("z_offset", 0.0))
                if z_offset != 0.0:
                    c_pos[2] = round(c_pos[2] + z_offset, 3)
                if clamp_upright or max(abs(cp), abs(croll)) > max_tilt:
                    cp = 0.0
                    croll = 0.0
                    if abs(float(R_cs2[2, 0])) > 0.98:
                        cyaw = (-arot[1] - rrot[1] + 180.0) % 360.0
                    else:
                        cyaw = math.degrees(math.atan2(float(R_cs2[1, 0]), float(R_cs2[0, 0]))) % 360.0
                else:
                    cp = cp % 360.0
                    cyaw = cyaw % 360.0
                    croll = croll % 360.0

                c_ang = [round(cp, 3), round(cyaw, 3), round(croll, 3)]
                containers.append({
                    "id": cid,
                    "bp": t,
                    "name": d["name"],
                    "pos": c_pos,
                    "ang": c_ang,
                })

    # Space out 32 distinct squad spawns across Tide Prison (>= 500 CS2 units apart!)
    spaced_spawns = []
    for sp in spawns:
        if all(math.dist(sp["pos"], s["pos"]) >= 500.0 for s in spaced_spawns):
            spaced_spawns.append(sp)
            if len(spaced_spawns) >= 32:
                break
    if len(spaced_spawns) < 16:
        spaced_spawns = spawns[::max(1, len(spawns) // 32)][:32]

    # Exact MDAT-verified animated container local bounds (in models/df_containers/<cid>/<cid>.vmdl_c frame)
    CONTAINER_LOCAL_BOUNDS = {
        "ammo_crate": ([-18.39, -14.78, 0.0], [18.39, 14.78, 14.4]),
        "aviation_crate": ([-28.79, -32.5, 0.28], [54.46, 34.36, 71.73]),
        "bird_nest": ([-17.24, -12.45, -1.22], [12.7, 14.18, 10.41]),
        "clothing": ([-12.65, -11.37, -0.15], [12.2, 11.51, 4.21]),
        "computer_case": ([-5.4, -10.13, 0.13], [5.4, 10.26, 21.73]),
        "drawer_cabinet": ([-14.04, -11.07, 0.03], [14.04, 2.81, 43.05]),
        "flight_case": ([-21.78, -14.74, 0.0], [21.78, 14.81, 28.97]),
        "hanging_coat": ([-9.32, -2.14, 0.02], [9.38, 2.15, 29.81]),
        "lab_coat": ([-10.66, -4.1, -23.1], [10.8, 3.7, 23.05]),
        "large_weapon_crate": ([-23.04, -15.65, 0.0], [23.04, 15.12, 34.28]),
        "luxury_suitcase": ([-12.15, -8.55, 0.19], [11.38, 8.55, 37.89]),
        "med_supply_pile": ([-49.86, -36.91, 0.0], [49.85, 36.91, 64.0]),
        "medical_kit": ([-13.15, -9.21, 0.0], [13.15, 9.21, 16.24]),
        "office_box": ([-6.16, -7.04, 0.0], [6.16, 7.04, 10.9]),
        "operational_bag": ([-18.57, -8.89, -0.09], [18.08, 9.21, 19.65]),
        "paper_box": ([-8.1, -8.1, 0.0], [8.1, 8.11, 17.31]),
        "personal_locker": ([-15.72, -16.83, -0.85], [15.72, 17.47, 89.87]),
        "plastic_crate": ([-13.09, -9.0, 0.01], [12.81, 9.0, 11.06]),
        "safe_code": ([-15.2, -19.7, 0.0], [15.2, 19.69, 42.7]),
        "server_rack": ([-13.63, -18.55, 0.17], [13.63, 19.02, 101.41]),
        "suitcase": ([-12.3, -9.7, -0.24], [12.3, 10.33, 8.55]),
        "tactical_supply_box": ([-10.86, -5.36, 0.12], [10.86, 10.08, 17.13]),
        "tool_cabinet": ([-21.54, -20.11, 0.06], [20.41, 14.73, 50.48]),
        "tool_cabinet_b": ([-20.39, -11.76, -0.22], [20.39, 11.76, 43.51]),
        "travel_bag": ([-0.93, -4.13, -0.26], [1.81, 3.71, 6.27]),
        "wilderness_crate": ([-18.39, -14.78, 0.0], [18.39, 14.78, 14.4]),
        "well_lid": ([-18.0, -18.0, 0.0], [18.0, 18.0, 9.11]),
    }

    def get_container_bounds(cid: str):
        if cid in CONTAINER_LOCAL_BOUNDS:
            return CONTAINER_LOCAL_BOUNDS[cid]
        rule = container_rules.get(cid) or {}
        rmn = rule.get("bounds_min")
        rmx = rule.get("bounds_max")
        if rmn and rmx:
            return ([-rmx[1], rmn[0], rmn[2]], [-rmn[1], rmx[0], rmx[2]])
        return ([-18.0, -18.0, 0.0], [18.0, 18.0, 36.0])

    container_obbs = []
    for c in containers:
        bmin, bmax = get_container_bounds(c["id"])
        R_c = qangle_mat_global(c["ang"][0], c["ang"][1], c["ang"][2])
        container_obbs.append((
            np.asarray(c["pos"], dtype=np.float64),
            R_c,
            np.asarray(bmin, dtype=np.float64),
            np.asarray(bmax, dtype=np.float64),
        ))

    def point_in_any_container_obb(pt_xyz, margin: float = 2.0) -> bool:
        p = np.asarray(pt_xyz, dtype=np.float64)
        for cpos, Rc, bmin, bmax in container_obbs:
            # Quick distance reject (max radius < 120u)
            if float(np.sum((p - cpos) ** 2)) > 14400.0:
                continue
            loc = Rc.T @ (p - cpos)
            if (
                (bmin[0] - margin) <= loc[0] <= (bmax[0] + margin)
                and (bmin[1] - margin) <= loc[1] <= (bmax[1] + margin)
                and (bmin[2] - margin) <= loc[2] <= (bmax[2] + margin)
            ):
                return True
        return False

    FRONT_CLEARANCE_MIN = {
        "aviation_crate": 72.0,
        "med_supply_pile": 68.0,
        "personal_locker": 46.0,
    }

    def find_clear_loot_pos(c, front_offset: float, loot_yaw: float):
        cid = c["id"]
        bmin, bmax = get_container_bounds(cid)
        if cid in ("drawer_cabinet", "tool_cabinet"):
            front_ext = float(bmax[1])
        elif cid == "medical_kit":
            front_ext = float(-bmin[1])
        else:
            front_ext = float(bmax[0])
        base_dist = max(38.0, front_ext + 18.0, FRONT_CLEARANCE_MIN.get(cid, 38.0))
        lz = round(c["pos"][2] + 6.0, 2)
        for d_add in (0.0, 14.0, 28.0, 44.0):
            dist = base_dist + d_add
            for ang_delta in (0.0, 45.0, -45.0, 90.0, -90.0, 135.0, -135.0, 180.0):
                rad = math.radians((loot_yaw + ang_delta) % 360.0)
                cand = [
                    round(c["pos"][0] + math.cos(rad) * dist, 2),
                    round(c["pos"][1] + math.sin(rad) * dist, 2),
                    lz,
                ]
                if not point_in_any_container_obb(cand, margin=2.0):
                    return cand
        # Fallback: directly atop the container if completely enclosed horizontally
        top_cand = [round(c["pos"][0], 2), round(c["pos"][1], 2), round(c["pos"][2] + float(bmax[2]) + 6.0, 2)]
        return top_cand

    # Generate authentic Tide Prison loose loot points cleanly offset beside containers & inside POIs
    # (respecting per-container front opening axis + OBB clearance against all containers!)
    loose_loot = {"hoa": [], "red": [], "safe": [], "gen": []}
    for ci, c in enumerate(containers):
        cid = c["id"]
        if cid in ("drawer_cabinet", "tool_cabinet"):
            front_offset = 90.0
        elif cid == "medical_kit":
            front_offset = -90.0
        else:
            front_offset = 0.0
        loot_yaw = round((c["ang"][1] + front_offset) % 360.0, 3)
        pos_l = find_clear_loot_pos(c, front_offset, loot_yaw)
        pt = {"pos": pos_l, "yaw": loot_yaw, "label": f"zd_{cid}_{ci}"}
        if cid == "safe_code":
            loose_loot["safe"].append(pt)
            if len(loose_loot["hoa"]) < 8:
                perp_rad = math.radians((loot_yaw + 90.0) % 360.0)
                hoa_pos = [round(pos_l[0] + math.cos(perp_rad) * 20.0, 2), round(pos_l[1] + math.sin(perp_rad) * 20.0, 2), pos_l[2]]
                if point_in_any_container_obb(hoa_pos, margin=2.0):
                    hoa_pos = [round(pos_l[0] + math.cos(math.radians(loot_yaw)) * 20.0, 2), round(pos_l[1] + math.sin(math.radians(loot_yaw)) * 20.0, 2), pos_l[2]]
                if not point_in_any_container_obb(hoa_pos, margin=2.0):
                    loose_loot["hoa"].append({"pos": hoa_pos, "yaw": loot_yaw, "label": f"zd_hoa_{ci}"})
        elif cid in HIGH_VALUE_CONTAINERS:
            if len(loose_loot["hoa"]) < 8 and cid in ("server_rack", "aviation_crate"):
                loose_loot["hoa"].append(pt)
            else:
                loose_loot["red"].append(pt)
        else:
            loose_loot["gen"].append(pt)

    obb_violations = sum(
        1 for tier in ("hoa", "red", "safe", "gen") for pt in loose_loot[tier]
        if point_in_any_container_obb(pt["pos"], margin=0.0)
    )
    assert obb_violations == 0, f"Found {obb_violations} df_loot_* points inside container OBBs!"

    ziplines = extract_unique_ziplines()

    gp_dir = ROOT / "gameplay"
    gp_dir.mkdir(parents=True, exist_ok=True)
    (gp_dir / "tideprison_spawns.json").write_text(json.dumps(spaced_spawns, indent=2), encoding="utf-8")
    (gp_dir / "tideprison_extractions.json").write_text(json.dumps(extractions, indent=2), encoding="utf-8")
    (gp_dir / "tideprison_containers.json").write_text(json.dumps(containers, indent=2), encoding="utf-8")
    (gp_dir / "tideprison_loose_loot.json").write_text(json.dumps(loose_loot, indent=2), encoding="utf-8")
    (gp_dir / "tideprison_ziplines.json").write_text(json.dumps(ziplines, indent=2), encoding="utf-8")
    print(
        f"Exported Tide Prison gameplay specs: spawns={len(spaced_spawns)} (from {len(spawns)}), "
        f"extractions={len(extractions)}, containers={len(containers)}, "
        f"loose_loot={{hoa:{len(loose_loot['hoa'])}, red:{len(loose_loot['red'])}, safe:{len(loose_loot['safe'])}, gen:{len(loose_loot['gen'])}}}, "
        f"ziplines={len(ziplines)}",
        flush=True,
    )
    return spaced_spawns, extractions, containers, loose_loot, ziplines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-compile", "--skip-rc", dest="no_compile", action="store_true", help="Write .vpost/.vtex/.obj/.vmdl/.vmap without invoking resourcecompiler.exe")
    args = ap.parse_args()

    t0 = time.time()
    build_radar(no_compile=args.no_compile)
    spawns, extractions, containers, loose_loot, ziplines = export_gameplay_specs()

    # Load compiled VMDLs + override map
    mi = json.loads((ASSETS / "mesh_index.json").read_text(encoding="utf-8-sig"))
    mm = json.loads((ASSETS / "materials_meta.json").read_text(encoding="utf-8-sig"))
    mat_hash_by_path = {mp: info["hash"] for mp, info in mm.items()}
    ov_map_path = EXTRACTED / "override_vmdl_map.json"
    ov_map = json.loads(ov_map_path.read_text(encoding="utf-8-sig")) if ov_map_path.exists() else {}
    compiled_props = {p.name[:-7] for p in (GAME / "models" / "df_tp").glob("m_*.vmdl_c")}
    compiled_terrain = {p.name[:-7] for p in (GAME / "models" / "df_tp_terrain").glob("*.vmdl_c")}
    if args.no_compile:
        compiled_props |= {p.stem for p in (CONTENT / "models" / "df_tp").rglob("m_*.vmdl")}
        compiled_terrain |= {p.stem for p in (CONTENT / "models" / "df_tp_terrain").glob("*.vmdl")}
    print(f"Compiled assets ready: {len(compiled_props)} prop+override models, {len(compiled_terrain)} terrain chunks", flush=True)

    def resolve_model_rel(h16: str, override_mats) -> str:
        if override_mats and any(override_mats):
            ov_hashes = tuple((mat_hash_by_path.get(m, "") if m else "") for m in override_mats)
            key_str = f"{h16}|" + ",".join(ov_hashes)
            ov_rel = ov_map.get(key_str)
            if ov_rel:
                ov_stem = Path(ov_rel).stem
                if ov_stem in compiled_props:
                    return ov_rel
        return f"models/df_tp/m_{h16}.vmdl"

    # Load decal isolation metadata (Bug 3) & door catalog (Bug 4) & UV2 eligibility (Bug 5)
    decal_clone_map = json.loads((EXTRACTED / "decal_clone_map.json").read_text(encoding="utf-8-sig")) if (EXTRACTED / "decal_clone_map.json").is_file() else {}
    decal_mat_info = json.loads((EXTRACTED / "decal_materials_info.json").read_text(encoding="utf-8-sig")) if (EXTRACTED / "decal_materials_info.json").is_file() else {}
    uv2_elig = json.loads((EXTRACTED / "uv2_eligibility.json").read_text(encoding="utf-8-sig")) if (EXTRACTED / "uv2_eligibility.json").is_file() else {}
    door_cat = json.loads((EXTRACTED / "door_bp_catalog.json").read_text(encoding="utf-8-sig")) if (EXTRACTED / "door_bp_catalog.json").is_file() else []
    door_man = json.loads((EXTRACTED / "door_models_manifest.json").read_text(encoding="utf-8-sig")) if (EXTRACTED / "door_models_manifest.json").is_file() else {}

    mm_by_hash = {info["hash"]: info for info in mm.values()}
    mesh_base_mats_cache: dict[str, list[str]] = {}

    def get_mesh_base_mat_hashes(h16: str) -> list[str]:
        if h16 in mesh_base_mats_cache:
            return mesh_base_mats_cache[h16]
        mp_json = ASSETS / "meshes" / h16 / "meta.json"
        out_h = []
        if mp_json.is_file():
            mj = json.loads(mp_json.read_text(encoding="utf-8-sig"))
            for sm in sorted(mj.get("materials") or [], key=lambda x: int(x.get("slot", 0))):
                mh = mat_hash_by_path.get(sm.get("material") or "")
                if mh:
                    out_h.append(mh)
        mesh_base_mats_cache[h16] = out_h
        return out_h

    def check_thin_decal_and_offset(h16: str, mesh_name: str, override_mats, pos, ang, scl):
        """Return (keep_bool, adjusted_pos). Strips opaque/skip thin decals & offsets wall decals +0.35u."""
        if "decal" not in mesh_name.lower():
            return True, pos
        gi = get_glb_geom(h16, load_tris=False)
        if not gi or not gi["cs2_min"]:
            return True, pos
        exts = [gi["cs2_max"][k] - gi["cs2_min"][k] for k in range(3)]
        if min(exts) < 3.0:
            base_hs = get_mesh_base_mat_hashes(h16)
            eff_stems = []
            if override_mats and any(override_mats):
                for idx_s, om_p in enumerate(override_mats):
                    mh = mat_hash_by_path.get(om_p) if om_p else (base_hs[idx_s] if idx_s < len(base_hs) else None)
                    if mh:
                        eff_stems.append(decal_clone_map.get(mh, f"mat_{mh}"))
            else:
                for mh in base_hs:
                    eff_stems.append(decal_clone_map.get(mh, f"mat_{mh}"))
            if eff_stems:
                if all(decal_mat_info.get(st) == "decal_skip" for st in eff_stems):
                    return False, pos
                for st in eff_stems:
                    if st not in decal_mat_info:
                        mh = st[4:].split("_decal")[0] if st.startswith("mat_") else ""
                        minfo = mm_by_hash.get(mh) or {}
                        if minfo.get("blendMode", "BLEND_Opaque") == "BLEND_Opaque":
                            return False, pos
        if min(exts) < 2.0:
            thin_ax = exts.index(min(exts))
            R = cs2_qangle_mat(ang[0], ang[1], ang[2])
            n_w = np.array([float(R[0, thin_ax]), float(R[1, thin_ax]), float(R[2, thin_ax])], dtype=np.float64)
            if abs(n_w[2]) < 0.7:
                gi_t = get_glb_geom(h16, load_tris=True)
                if gi_t and gi_t["avg_nrm_cs2"]:
                    an = np.asarray(gi_t["avg_nrm_cs2"], dtype=np.float64)
                    an_w = R @ an
                    if float(np.dot(an_w, n_w)) < 0.0:
                        n_w = -n_w
                n_norm = float(np.linalg.norm(n_w))
                if n_norm > 1e-6:
                    n_w /= n_norm
                    pos = [
                        round(max(-MAX_COORD, min(MAX_COORD, pos[0] + n_w[0] * 0.35)), 3),
                        round(max(-MAX_COORD, min(MAX_COORD, pos[1] + n_w[1] * 0.35)), 3),
                        round(max(-MAX_COORD, min(MAX_COORD, pos[2] + n_w[2] * 0.35)), 3),
                    ]
        return True, pos

    # Precompute CS2 local mesh bounds (from .glb accessors) for exact rotated AABB filtering
    bounds_by_hash = {}
    ext_by_hash = {}
    for g in (ASSETS / "meshes").rglob("*.glb"):
        h = g.stem.replace("m_", "")
        with open(g, "rb") as gf:
            gf.read(12)
            clen, _ = struct.unpack("<II", gf.read(8))
            gj = json.loads(gf.read(clen))
        mn = [1e9, 1e9, 1e9]
        mx = [-1e9, -1e9, -1e9]
        for gm in gj.get("meshes", []):
            for prim in gm.get("primitives", []):
                pi = prim.get("attributes", {}).get("POSITION")
                if pi is not None:
                    acc = gj["accessors"][pi]
                    if "min" in acc and "max" in acc:
                        for ax in range(3):
                            mn[ax] = min(mn[ax], acc["min"][ax])
                            mx[ax] = max(mx[ax], acc["max"][ax])
        if mx[0] > mn[0]:
            mn_c = np.array([36.0 * mn[0], -36.0 * mx[2], 36.0 * mn[1]], dtype=np.float64)
            mx_c = np.array([36.0 * mx[0], -36.0 * mn[2], 36.0 * mx[1]], dtype=np.float64)
            bounds_by_hash[h] = (mn_c, mx_c)
            ext_by_hash[h] = (float(mx_c[0] - mn_c[0]), float(mx_c[1] - mn_c[1]), float(mx_c[2] - mn_c[2]))

    def in_playable_aabb(h16: str, pos, ang, scl) -> bool:
        b = bounds_by_hash.get(h16)
        if b is None:
            return (PROP_X_MIN <= pos[0] <= PROP_X_MAX) and (PROP_Y_MIN <= pos[1] <= PROP_Y_MAX) and (abs(pos[2]) <= MAX_COORD)
        mn_c, mx_c = b
        R = qangle_mat_global(ang[0], ang[1], ang[2])
        scl_arr = np.asarray(scl, dtype=np.float64)
        c_w = np.asarray(pos, dtype=np.float64) + R @ (0.5 * (mn_c + mx_c) * scl_arr)
        h_w = np.abs(R) @ (0.5 * (mx_c - mn_c) * np.abs(scl_arr))
        amin = c_w - h_w
        amax = c_w + h_w
        return (
            amin[0] >= PROP_X_MIN and amax[0] <= PROP_X_MAX
            and amin[1] >= PROP_Y_MIN and amax[1] <= PROP_Y_MAX
            and amin[2] >= -MAX_COORD and amax[2] <= MAX_COORD
        )

    # Partition placements: static VMAP (shared + foliage + interactors) vs dynamic event
    static_props = []
    dam_event_states = {"without_event": [], "with_event": []}
    seen_static = set()
    ov_applied = 0
    far_props_dropped = 0
    decal_stripped = 0
    dup_skipped = 0

    # Skip FogBox, giant white UE4 airwalls (SM_EFX_BlockPlane / BlockWallCube / Default Cube / SM_Emissive_Plane),
    # far-prop outlier SM_WaterPlan_Out_Tide, and duplicate PC unified water meshes!
    SKIP_NAME_SUBSTRS = (
        "fogbox", "sm_waterplan_50cm", "sm_waterplan_tide_test_01_mobile",
        "sm_waterplan_out_tide", "sm_waterplan_tide_pc_01", "sm_waterplan_tide_pc_05", "sm_waterplan_tide_pc_06",
        "sm_efx_blockplane", "blockwallcube", "sm_emissive_plane", "_collider",
    )
    LAYER_PRIORITY = {
        "BigMeshGroup": 5,
        "MidMeshGroup": 5,
        "SmallMeshGroup": 5,
        "Decorations_HQ": 4,
        "Decorations": 3,
        "Landmark": 3,
        "LandmarkWater": 3,
        "Default": 2,
    }

    static_candidates = []
    raw_event_items = {"without_event": [], "with_event": []}

    for ln in open(EXTRACTED / "placements.jsonl", encoding="utf-8-sig"):
        d = json.loads(ln)
        sc = d["scope"]
        mp = d["mesh"]
        info = mi.get(mp)
        if not info:
            continue
        h16 = info["hash"]
        if f"m_{h16}" not in compiled_props:
            continue
        if d["layer"] in ("Decorations_SQ", "Decorations_SSQ"):
            continue
        nm_lo = info["name"].lower()
        if ("_lod1" in d.get("umap", "").lower()) or ("_lod1" in d["layer"].lower()) or ("_lod1" in nm_lo):
            continue
        if nm_lo == "cube" or nm_lo.endswith("collider") or any(k in nm_lo for k in SKIP_NAME_SUBSTRS):
            continue
        if "_decal" in nm_lo and int(info.get("lod0Tris", 0)) > 15000:
            continue

        pos = ue_to_cs2_pos(d["pos"])
        if abs(d["pos"][0]) < 1.0 and abs(d["pos"][1]) < 1.0:
            continue
        ang = ue_to_cs2_ang(d["rot"])
        scl = [round(float(s), 4) for s in d["scale"]]
        if any(abs(s) < 1e-4 or abs(s) > 20.0 for s in scl):
            continue
        # Filter out placements whose transformed mesh vertex AABB lies outside playable island bounds
        if not in_playable_aabb(h16, pos, ang, scl):
            far_props_dropped += 1
            continue

        keep_dec, pos = check_thin_decal_and_offset(h16, info["name"], d.get("overrideMats"), pos, ang, scl)
        if not keep_dec:
            decal_stripped += 1
            continue

        solid = is_solid_placement(info["name"], d["layer"], d.get("colEnabled"), d.get("colProfile"), int(info.get("lod0Tris", 0)))
        model_rel = resolve_model_rel(h16, d.get("overrideMats"))
        if "_ov_" in model_rel:
            ov_applied += 1

        if sc in ("without_event", "with_event"):
            raw_event_items[sc].append({
                "model": model_rel,
                "h16": h16,
                "name": info["name"],
                "layer": d["layer"],
                "pos": pos,
                "ang": ang,
                "scale": scl,
                "solid": solid,
                "actor": d["actor"],
                "tris": int(info.get("lod0Tris", 0)),
            })
        else:
            prio = (LAYER_PRIORITY.get(d["layer"], 1), 1 if "_ov_" in model_rel else 0)
            static_candidates.append((prio, h16, model_rel, pos, ang, scl, solid, d["actor"], d["layer"], int(info.get("lod0Tris", 0)), info["name"]))

    # Highest quality tier wins 1u deduplication across all static placements
    static_candidates.sort(key=lambda x: x[0], reverse=True)
    for _prio, h16, model_rel, pos, ang, scl, solid, actor, layer, tris, mname in static_candidates:
        dedup_k = (h16, round(pos[0], 0), round(pos[1], 0), round(pos[2], 0))
        if dedup_k in seen_static:
            dup_skipped += 1
            continue
        seen_static.add(dedup_k)
        static_props.append((model_rel, pos, ang, scl, solid, actor, layer, tris, mname))

    # Deduplicate without_event vs with_event & move invariant shared props into static_props (0 overlaps!)
    ev_by_key = {"without_event": {}, "with_event": {}}
    for sc in ("without_event", "with_event"):
        for it in raw_event_items[sc]:
            k1u = (it["h16"], round(it["pos"][0], 0), round(it["pos"][1], 0), round(it["pos"][2], 0))
            if k1u not in ev_by_key[sc]:
                ev_by_key[sc][k1u] = it
    shared_ev_keys = set(ev_by_key["without_event"]) & set(ev_by_key["with_event"])
    ev_moved_static = 0
    for k1u in sorted(shared_ev_keys):
        it = ev_by_key["without_event"].pop(k1u)
        ev_by_key["with_event"].pop(k1u, None)
        if k1u not in seen_static:
            seen_static.add(k1u)
            static_props.append((it["model"], it["pos"], it["ang"], it["scale"], it["solid"], it["actor"], it["layer"], it["tris"], it["name"]))
            ev_moved_static += 1
    for sc in ("without_event", "with_event"):
        for k1u, it in ev_by_key[sc].items():
            if k1u in seen_static:
                continue
            dam_event_states[sc].append({
                "model": it["model"],
                "name": it["name"],
                "layer": it["layer"],
                "pos": it["pos"],
                "ang": it["ang"],
                "scale": it["scale"],
                "solid": it["solid"],
            })

    # Add decoded native foliage (Trees, Bushes, DecorationFoliage, Grass) from foliage_native_placements.jsonl
    fol_added = 0
    fol_cat_counts = collections.Counter()
    fol_native_path = EXTRACTED / "foliage_native_placements.jsonl"
    if fol_native_path.exists():
        grass_seen = 0
        pebble_seen = 0
        for ln in open(fol_native_path, encoding="utf-8-sig"):
            f = json.loads(ln)
            layer = f["layer"]
            if layer in ("Decorations_SQ", "Decorations_SSQ"):
                continue
            info = mi.get(f["mesh"])
            if not info or f"m_{info['hash']}" not in compiled_props:
                continue
            pos = ue_to_cs2_pos(f["pos"])
            mname_lo = info["name"].lower()
            scl = [round(float(s), 4) for s in f["scale"]]
            if any(s < 0.05 or s > 20.0 for s in scl):
                continue
            ang = ue_to_cs2_ang(f["rot"])
            if not in_playable_aabb(info["hash"], pos, ang, scl):
                far_props_dropped += 1
                continue
            if layer == "Tree":
                pass
            elif layer == "DecorationFoliage":
                pass
            else:
                if layer == "Bushes" and "small_rock" in mname_lo:
                    # Thin 18k tiny 1000-tri pebbles (17M tris) to 1 in 5 while keeping 100% of real bushes!
                    pebble_seen += 1
                    if (pebble_seen % 5) != 0:
                        continue
                if layer == "Grass":
                    grass_seen += 1
                    # Keep ~18k lush grass clusters (1 in 3, 1.3x scale)
                    if (grass_seen % 3) != 0:
                        continue
                    scl = [round(s * 1.30, 4) for s in scl]
            mstem = f"m_{info['hash']}"
            dedup_k = (info["hash"], round(pos[0], 0), round(pos[1], 0), round(pos[2], 0))
            if dedup_k in seen_static:
                continue
            seen_static.add(dedup_k)
            static_props.append((f"models/df_tp/{mstem}.vmdl", pos, ang, scl, False, layer, layer, int(info.get("lod0Tris", 0)), info["name"]))
            fol_added += 1
            fol_cat_counts[layer] += 1
        print(f"Loaded native foliage placements: {fol_added:,} {dict(fol_cat_counts)}", flush=True)
    else:
        fol_path = EXTRACTED / "foliage_placements.json"
        if fol_path.exists():
            for f in json.loads(fol_path.read_text(encoding="utf-8-sig")):
                info = mi.get(f["mesh"])
                if not info or f"m_{info['hash']}" not in compiled_props:
                    continue
                pos = ue_to_cs2_pos(f["pos"])
                ang = ue_to_cs2_ang(f["rot"])
                scl = [round(float(s), 4) for s in f["scale"]]
                if any(abs(s) < 1e-3 or abs(s) > 20.0 for s in scl):
                    continue
                if not in_playable_aabb(info["hash"], pos, ang, scl):
                    far_props_dropped += 1
                    continue
                mstem = f"m_{info['hash']}"
                dedup_k = (info["hash"], round(pos[0], 0), round(pos[1], 0), round(pos[2], 0))
                if dedup_k in seen_static:
                    continue
                seen_static.add(dedup_k)
                static_props.append((f"models/df_tp/{mstem}.vmdl", pos, ang, scl, False, f["layer"], f["layer"], int(info.get("lod0Tris", 0)), info["name"]))
                fol_added += 1

    # Collect interactive rotate/kick door positions first so static door leaves are never placed inside doorways
    rot_door_actors = []
    seen_door_pos = []
    for ln in open(EXTRACTED / "all_gameplay_actors.jsonl", encoding="utf-8-sig"):
        da = json.loads(ln)
        tl = da["type"].lower()
        if not any(k in tl for k in ("rotatedoor", "kickdoor")):
            continue
        dpos = ue_to_cs2_pos(da["pos"])
        if not in_bounds_cs2(dpos):
            continue
        if any(math.dist(dpos, p) < 28.0 for p in seen_door_pos):
            continue
        seen_door_pos.append(dpos)
        rot_door_actors.append((da, dpos))

    # Add extracted InterActor frames, glass, locks & non-rotate doors (skip rotate/kick static door leaves!)
    ia_added = 0
    ia_door_leaves_skipped = 0
    ia_path = EXTRACTED / "interactor_meshes.json"
    if ia_path.exists():
        for ia in json.loads(ia_path.read_text(encoding="utf-8-sig")):
            info = mi.get(ia["mesh"])
            if not info or f"m_{info['hash']}" not in compiled_props:
                continue
            pos = ue_to_cs2_pos(ia["pos"])
            ang = ue_to_cs2_ang(ia["rot"])
            scl = [round(float(s), 4) for s in ia["scale"]]
            if any(abs(s) < 1e-4 or abs(s) > 20.0 for s in scl):
                continue
            if not in_playable_aabb(info["hash"], pos, ang, scl):
                far_props_dropped += 1
                continue

            at_lo = ia.get("actorType", "").lower()
            comp_lo = ia.get("comp", "").lower()
            nm_lo = info["name"].lower()
            is_frame = ("frame" in comp_lo) or ("frame" in nm_lo)
            is_lock_or_handle = ("lock" in comp_lo) or ("handle" in comp_lo) or ("lock" in nm_lo)
            is_rot_door_bp = any(k in at_lo for k in ("rotatedoor", "kickdoor"))
            is_door_leaf = (not is_frame) and (not is_lock_or_handle) and ("decal" not in nm_lo) and (
                (is_rot_door_bp and ("door" in comp_lo or "sm_small_door" in nm_lo or "door" in nm_lo))
                or ("door" in nm_lo and any(math.dist(pos, dp) < 64.0 for dp in seen_door_pos))
            )
            if is_door_leaf:
                ia_door_leaves_skipped += 1
                continue

            model_rel = resolve_model_rel(info["hash"], ia.get("overrideMats"))
            dedup_k = (info["hash"], round(pos[0], 0), round(pos[1], 0), round(pos[2], 0))
            if dedup_k in seen_static:
                dup_skipped += 1
                continue
            seen_static.add(dedup_k)
            is_solid_ia = True if is_frame else ("glass" not in nm_lo and "door" not in nm_lo)
            static_props.append((model_rel, pos, ang, scl, is_solid_ia, ia["actor"], "InterActors", int(info.get("lod0Tris", 0)), info["name"]))
            ia_added += 1

    (ROOT / "gameplay" / "dam_event_states.json").write_text(json.dumps(dam_event_states, indent=2), encoding="utf-8")
    print(
        f"Partitioned placements: static={len(static_props):,} (overrides={ov_applied:,}, foliage={fol_added:,}, "
        f"interactors={ia_added:,}, skipped_door_leaves={ia_door_leaves_skipped}, dups_skipped={dup_skipped}, "
        f"decals_stripped={decal_stripped}, ev_moved_static={ev_moved_static}, far_props_dropped={far_props_dropped:,}), "
        f"without_event={len(dam_event_states['without_event'])}, with_event={len(dam_event_states['with_event'])}",
        flush=True,
    )

    # Compile calibrated .vpost -> .vpost_c before assembling VMAP
    vpost_rel = build_and_compile_vpost(no_compile=args.no_compile)

    # Assemble CS2 VMAP from template.vmap with calibrated SPEC.md §3.1/§3.2 Tide Prison lighting + real VIS skybox hull!
    root = parse_vmap(TEMPLATE_VMAP.read_text(encoding="utf-8-sig"))
    world = root["world"].val_elem
    ep_w = world["entity_properties"].val_elem
    ep_w["pvstype"] = "11"
    ep_w["lightmap_queries"] = "0"

    proto_ppv_mesh = None
    for e in walk_dmx(root):
        if elem_cls(e) == "post_processing_volume" and "children" in e:
            for c in e["children"].iter_elem():
                if c.type == "CMapMesh":
                    proto_ppv_mesh = copy.deepcopy(c)
                    break
            if proto_ppv_mesh is not None:
                break
    assert proto_ppv_mesh is not None, "template.vmap missing post_processing_volume CMapMesh"

    def make_box_mesh(
        x0: float, x1: float, y0: float, y1: float, z0: float, z1: float,
        node_id: int, tag_uid: str, *,
        mat: str = "materials/tools/toolsskybox.vmat",
        visexclude: bool = False,
        bake_lighting: bool = True,
        render_to_cubemaps: bool = True,
        disable_shadows: bool = False,
    ):
        m = copy.deepcopy(proto_ppv_mesh)
        for j, node in enumerate(walk_dmx(m)):
            node.uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"{tag_uid}/{j}")
        cx, cy, cz = (x0 + x1) * 0.5, (y0 + y1) * 0.5, (z0 + z1) * 0.5
        hx, hy, hz = (x1 - x0) * 0.5, (y1 - y0) * 0.5, (z1 - z0) * 0.5
        m["nodeID"] = node_id
        m["referenceID"] = "__U64__0x" + hashlib.sha256(tag_uid.encode()).hexdigest()[:16]
        m["origin"] = Attribute.vec3("origin", [cx, cy, cz])
        m["angles"] = Attribute.angle("angles", [0.0, 0.0, 0.0])
        m["scales"] = Attribute.vec3("scales", [1.0, 1.0, 1.0])
        m["visexclude"] = bool(visexclude)
        m["disablemerging"] = False
        m["bakelighting"] = bool(bake_lighting)
        m["rendertocubemaps"] = bool(render_to_cubemaps)
        m["disableshadows"] = 1 if disable_shadows else 0
        md = m["meshData"].val_elem
        md["materials"] = Attribute.array("materials", ValueType.STRING, [mat])
        vd = md["vertexData"].val_elem
        for s in vd["streams"].iter_elem():
            if s["name"].val_str.startswith("position"):
                new_vecs = [
                    [hx if v.x >= 0 else -hx, hy if v.y >= 0 else -hy, hz if v.z >= 0 else -hz]
                    for v in s["data"].iter_vec3()
                ]
                s["data"] = Attribute.array("data", ValueType.VEC3, new_vecs)
        return m

    spawn_proto_t = None
    spawn_proto_ct = None
    kept_post_proc = False
    ppv_entity = None
    kept_outer_probe = False

    def strip_and_fix_lighting(e):
        nonlocal spawn_proto_t, spawn_proto_ct, kept_post_proc, ppv_entity, kept_outer_probe
        if "children" not in e:
            return
        keep = []
        for child in e["children"].iter_elem():
            # Strip ALL starter CMapMesh brushes from template.vmap (4/5 starter blocks + PPV brush)
            if child.type == "CMapMesh":
                continue
            c = elem_cls(child)
            if c == "info_player_terrorist" and spawn_proto_t is None:
                spawn_proto_t = copy.deepcopy(child)
            elif c == "info_player_counterterrorist" and spawn_proto_ct is None:
                spawn_proto_ct = copy.deepcopy(child)
            if c in (
                "prop_static", "prop_dynamic", "prop_dynamic_override", "prop_physics",
                "info_player_terrorist", "info_player_counterterrorist",
                "func_bomb_target", "func_buyzone", "light_omni2",
                "env_cubemap_fog", "env_gradient_fog",
            ):
                continue

            if c == "post_processing_volume":
                if kept_post_proc:
                    continue
                kept_post_proc = True
                ppv_entity = child
                child["origin"] = Attribute.vec3("origin", [0.0, 0.0, 0.0])
                child["angles"] = Attribute.angle("angles", [0.0, 0.0, 0.0])
                ep_pp = child["entity_properties"].val_elem
                for k, v in {
                    "targetname": "df_tp_post_process",
                    "StartDisabled": "0",
                    "spawnflags": "4097",
                    "postprocessing": vpost_rel,
                    "master": "1",
                    "enableexposure": "1",
                    "minexposure": "0.85",
                    "maxexposure": "1.65",
                    "fadetime": "1.0",
                    "exposurespeedup": "1.5",
                    "exposurespeeddown": "1.0",
                    "exposurecompensation": "0.0",
                }.items():
                    ep_pp[k] = v

            # Calibrated light_environment (SPEC.md §3.1.1 & §3.2 + Stage 2 shadow crush fix)
            if c == "light_environment":
                child["origin"] = Attribute.vec3("origin", [0.0, 0.0, 1200.0])
                child["angles"] = Attribute.angle("angles", [51.87, 222.72, 0.0])
                ep_le = child["entity_properties"].val_elem
                for k, v in {
                    "brightness": "2.9",
                    "color": "255 247 236",
                    "skyintensity": "1.0",
                    "skycolor": "220 232 248",
                    "bouncescale": "1.45",
                    "angulardiameter": "1.2",
                    "skytexturescale": "1.1",
                    "skybouncescale": "1.6",
                    "skyambientbounce": "180 188 205",
                    "sunlightminbrightness": "36",
                    "skytexture": "df_v25_sky",
                    "directlight": "3",
                    "enabled": "1",
                    "castshadows": "1",
                }.items():
                    ep_le[k] = v

            # Calibrated env_sky (SPEC.md §3.1.1 & §3.2)
            if c == "env_sky":
                child["origin"] = Attribute.vec3("origin", [0.0, 0.0, 1264.0])
                ep_sky = child["entity_properties"].val_elem
                ep_sky["targetname"] = "df_v25_sky"
                ep_sky["skyname"] = "materials/skybox/sky_de_nuke.vmat"
                ep_sky["brightnessscale"] = "1.0"

            # Outer playable fallback env_combined_light_probe_volume (open sky origin, indoor_outdoor_level=0, flood_fill=0)
            if c == "env_combined_light_probe_volume":
                if kept_outer_probe:
                    continue
                kept_outer_probe = True
                child["origin"] = Attribute.vec3("origin", [1500.0, -700.0, 1800.0])
                ep_lp = child["entity_properties"].val_elem
                for k, v in {
                    "targetname": "df_lpv_outer",
                    "StartDisabled": "0",
                    "box_mins": "-11500 -11500 -5500",
                    "box_maxs": "11500 11500 2800",
                    "voxel_size": "108.0",
                    "flood_fill": "0",
                    "voxelize": "1",
                    "indoor_outdoor_level": "0",
                    "edge_fade_dists": "64 64 32",
                    "bakenearz": "2.0",
                    "bakefarz": "16384.0",
                }.items():
                    ep_lp[k] = v

            strip_and_fix_lighting(child)
            keep.append(child)
        e["children"] = Attribute.array("children", ValueType.ELEMENT, keep)

    strip_and_fix_lighting(world)
    assert kept_post_proc, "Template VMAP missing post_processing_volume!"
    assert kept_outer_probe, "Template VMAP missing env_combined_light_probe_volume!"
    next_id = 1 + max(e["nodeID"].val_int for e in walk_dmx(root) if "nodeID" in e)
    new_children = []
    idx_counter = 0

    if ppv_entity is not None:
        ppv_mesh = make_box_mesh(
            -15950.0, 15950.0, -15950.0, 15950.0, -5500.0, 6500.0,
            next_id + idx_counter, "df-tideprison/ppv_box",
            mat="materials/tools/toolsskybox.vmat",
            visexclude=True, bake_lighting=False, render_to_cubemaps=False, disable_shadows=True,
        )
        idx_counter += 1
        ppv_entity["children"] = Attribute.array("children", ValueType.ELEMENT, [ppv_mesh])

    # Closed outer skybox hull (6 hollow slabs at +-15950 / [-5500..6500]) enclosing all TP terrain, props & df_lpv_outer
    SKY_T = 64.0
    SX0, SX1, SY0, SY1, SZ0, SZ1 = -15950.0, 15950.0, -15950.0, 15950.0, -5500.0, 6500.0
    for sname, bx0, bx1, by0, by1, bz0, bz1 in (
        ("sky_floor", SX0 - SKY_T, SX1 + SKY_T, SY0 - SKY_T, SY1 + SKY_T, SZ0 - SKY_T, SZ0),
        ("sky_ceil",  SX0 - SKY_T, SX1 + SKY_T, SY0 - SKY_T, SY1 + SKY_T, SZ1,         SZ1 + SKY_T),
        ("sky_west",  SX0 - SKY_T, SX0,         SY0,         SY1,         SZ0,         SZ1),
        ("sky_east",  SX1,         SX1 + SKY_T, SY0,         SY1,         SZ0,         SZ1),
        ("sky_south", SX0 - SKY_T, SX1 + SKY_T, SY0 - SKY_T, SY0,         SZ0,         SZ1),
        ("sky_north", SX0 - SKY_T, SX1 + SKY_T, SY1,         SY1 + SKY_T, SZ0,         SZ1),
    ):
        new_children.append(make_box_mesh(
            bx0, bx1, by0, by1, bz0, bz1,
            next_id + idx_counter, f"df-tideprison/{sname}",
            mat="materials/tools/toolsskybox.vmat",
            visexclude=False, bake_lighting=True, render_to_cubemaps=True, disable_shadows=False,
        ))
        idx_counter += 1

    def add_prop_static(model_rel, pos, ang, scl, solid, tag, bake_light=False, cast_shadow=True, fade_min=None, fade_max=None, in_cubemap=None, vis_occluder=False):
        nonlocal idx_counter
        ep = Element("entity_properties", "EditGameClassProps", uuid.uuid5(uuid.NAMESPACE_URL, f"df-tideprison/prop/{idx_counter}/ep"))
        ep["classname"] = "prop_static"
        ep["model"] = model_rel
        ep["solid"] = "6" if solid else "0"
        ep["disableshadows"] = "0" if cast_shadow else "1"
        ep["baketoworld"] = "false"
        ep["bakelighting"] = "1" if bake_light else "0"
        ep["disablemerging"] = "false"
        ep["visoccluder"] = "1" if vis_occluder else "0"
        ep["rendertocubemaps"] = "1" if (in_cubemap if in_cubemap is not None else solid) else "0"
        if fade_min is not None and fade_max is not None:
            ep["fademindist"] = str(fade_min)
            ep["fademaxdist"] = str(fade_max)
        e = Element("", "CMapEntity", uuid.uuid5(uuid.NAMESPACE_URL, f"df-tideprison/prop/{idx_counter}/e"))
        e["nodeID"] = next_id + idx_counter
        e["origin"] = Attribute.vec3("origin", pos)
        e["angles"] = Attribute.angle("angles", ang)
        e["scales"] = Attribute.vec3("scales", scl)
        e["children"] = Attribute.array("children", ValueType.ELEMENT, [])
        e["entity_properties"] = ep
        e["connectionsData"] = Attribute.array("connectionsData", ValueType.ELEMENT, [])
        new_children.append(e)
        idx_counter += 1

    def add_point_entity(classname: str, pos, ang, props_dict: dict, tag: str, scl=None):
        nonlocal idx_counter
        ep = Element("entity_properties", "EditGameClassProps", uuid.uuid5(uuid.NAMESPACE_URL, f"df-tideprison/pt/{tag}/{idx_counter}/ep"))
        ep["classname"] = classname
        for k, v in props_dict.items():
            ep[k] = str(v)
        e = Element("", "CMapEntity", uuid.uuid5(uuid.NAMESPACE_URL, f"df-tideprison/pt/{tag}/{idx_counter}/e"))
        e["nodeID"] = next_id + idx_counter
        e["origin"] = Attribute.vec3("origin", pos)
        e["angles"] = Attribute.angle("angles", ang)
        e["scales"] = Attribute.vec3("scales", scl if scl is not None else [1.0, 1.0, 1.0])
        e["children"] = Attribute.array("children", ValueType.ELEMENT, [])
        e["entity_properties"] = ep
        e["connectionsData"] = Attribute.array("connectionsData", ValueType.ELEMENT, [])
        new_children.append(e)
        idx_counter += 1

    # Pre-compute authentic prop_door_rotating placements so static_props can drop any overlapping static door meshes
    door_cat_pts = [(dc, ue_to_cs2_pos(dc["root_pos"])) for dc in door_cat if dc.get("root_pos")]
    placed_doors = []
    if door_cat_pts and door_man:
        for da, dpos in rot_door_actors:
            dc, cp = min(door_cat_pts, key=lambda t: math.dist(dpos, t[1]))
            if math.dist(dpos, cp) > 24.0:
                continue
            leaves = [c for c in dc.get("components", []) if c.get("role") == "leaf"]
            if not leaves:
                continue
            lf = leaves[0]
            linfo = mi.get(lf.get("mesh", ""))
            if not linfo:
                continue
            ov_h = [(mat_hash_by_path.get(m, "") if m else "") for m in (lf.get("overrideMats") or [])]
            mkey = f"{linfo['hash']}|" + ",".join(ov_h)
            ment = door_man.get(mkey) or door_man.get(f"{linfo['hash']}|")
            if not ment:
                continue
            wp = lf.get("world_pos") or dc["root_pos"]
            wr = lf.get("world_rot") or dc.get("root_rot", [0.0, 0.0, 0.0])
            ws = [float(x) for x in (lf.get("world_scale") or [1.0, 1.0, 1.0])]
            lc_pos = np.asarray(ue_to_cs2_pos(wp), dtype=np.float64)
            lc_ang = ue_to_cs2_ang(wr)
            R_l = cs2_qangle_mat(lc_ang[0], lc_ang[1], lc_ang[2])
            hoff = np.asarray(ment.get("hinge_offset_cs2", [0.0, 0.0, 0.0]), dtype=np.float64) * np.asarray(ws, dtype=np.float64)
            w_origin = lc_pos + (R_l @ hoff)
            w_yaw = (lc_ang[1] + float(ment.get("hinge_yaw_delta_deg", 0.0))) % 360.0
            placed_doors.append({
                "model": ment["vmdl"],
                "origin": [round(float(w_origin[0]), 3), round(float(w_origin[1]), 3), round(float(w_origin[2]), 3)],
                "angles": [0.0, round(float(w_yaw), 4), 0.0],
                "scales": [round(abs(ws[0]), 4), round(abs(ws[1]), 4), round(abs(ws[2]), 4)],
            })
    door_origins = [d["origin"] for d in placed_doors]
    if door_origins:
        before_sp = len(static_props)
        filtered_sp = []
        for rec in static_props:
            nm_lo = rec[8].lower()
            if "door" in nm_lo and "frame" not in nm_lo and "handle" not in nm_lo and "decal" not in nm_lo:
                if any(math.dist(rec[1], dp) < 48.0 for dp in door_origins):
                    continue
            filtered_sp.append(rec)
        if len(filtered_sp) != before_sp:
            print(f"Filtered {before_sp - len(filtered_sp)} residual static door leaves within 48u of placed prop_door_rotating", flush=True)
        static_props = filtered_sp

    # 1. Add all Tide Prison terrain chunks (lightmapped + visoccluder on solid chunks!)
    ter_man = json.loads((EXTRACTED / "terrain_chunks_manifest.json").read_text(encoding="utf-8-sig"))
    ter_added = 0
    for tc in ter_man:
        if tc["name"] in compiled_terrain:
            is_ter_solid = tc.get("solid", True)
            add_prop_static(tc["model"], tc["origin"], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], is_ter_solid, tc["name"], bake_light=is_ter_solid, cast_shadow=is_ter_solid, in_cubemap=True, vis_occluder=is_ter_solid)
            ter_added += 1

    # 2. Add all Tide Prison static props, foliage & interactors (MVTX TEXCOORD1-verified bakelighting="1" capped <=1900 & <=4.2M tris, visoccluder="1" on large opaque shells, disablemerging="false")
    model_diags = load_or_compute_model_diags()
    NO_BAKE_KW = (
        "lamp", "chandelier", "coin", "tree", "bush", "grass", "hedge",
        "strelitzia", "datepalm", "door", "glass", "foliage",
        "crate", "barrel", "chair", "table", "desk", "shelf", "cabinet",
        "vehicle", "truck", "car", "tank", "heli",
    )
    NO_OCCLUDER_KW = (
        "lamp", "chandelier", "coin", "tree", "bush", "grass", "hedge",
        "strelitzia", "datepalm", "door", "glass", "foliage",
        "window", "fence", "railing", "wire", "cable", "pipe",
        "vehicle", "truck", "bus", "forklift", "car", "tank", "heli",
        "fragments", "debris", "rubble", "crate", "container", "scaffold",
        "rock", "cliff",
    )
    STRUCT_SHELL_KW = (
        "building", "wall", "floor", "ceiling", "roof", "stair", "bridge", "laundryroom",
        "tunnel", "warehouse", "factory", "pavilion", "office", "substation", "cement",
        "barracks", "pillar", "arch", "corridor", "room", "hall", "gate", "platform",
        "shelter", "bunker", "cellar", "jail", "deepjail", "cell", "dock", "catwalk",
        "government", "research", "medical", "slab",
    )

    # First pass: determine candidate UV1 models and inspect compiled .vmdl_c MVTX for TEXCOORD1
    sp_meta = []
    cand_models = set()
    for idx_sp, (model_rel, pos, ang, scl, solid, actor, layer, tris, mesh_name) in enumerate(static_props):
        mlo = mesh_name.lower()
        base_stem = Path(model_rel).stem.lower().split("_ov_")[0]
        h16 = base_stem[2:18] if base_stem.startswith("m_") else ""
        diag = model_diags.get(base_stem, model_diags.get(Path(model_rel).stem.lower(), 0.0))
        is_structural = layer in ("BigMeshGroup", "MidMeshGroup", "Landmark", "LandmarkWater", "Default")
        is_decal_or_water = (layer == "WaterMesh") or any(k in mlo for k in NON_SOLID_KEYWORDS)
        uv_ok_json = bool(uv2_elig.get(h16, {}).get("uv1_valid", False)) if h16 else False
        bake_cand = (
            in_bounds_cs2(pos)
            and solid
            and is_structural
            and diag >= 240.0
            and not is_decal_or_water
            and not any(k in mlo for k in NO_BAKE_KW)
            and uv_ok_json
            and ((tris <= 7000) or (tris <= 25000 and any(k in mlo for k in STRUCT_SHELL_KW)))
        )
        if bake_cand:
            cand_models.add(model_rel)
        vis_occ = bool(solid and is_structural and diag >= 420.0 and not is_decal_or_water and not any(k in mlo for k in NO_OCCLUDER_KW))
        sp_meta.append((base_stem, h16, diag, is_structural, is_decal_or_water, bake_cand, vis_occ))

    mvtx_uv1_ok = verify_models_mvtx_uv1(cand_models) if cand_models else set()
    bake_candidates = []
    for idx_sp, (model_rel, pos, ang, scl, solid, actor, layer, tris, mesh_name) in enumerate(static_props):
        base_stem, h16, diag, is_structural, is_decal_or_water, bake_cand, vis_occ = sp_meta[idx_sp]
        if bake_cand and (model_rel in mvtx_uv1_ok):
            mlo = mesh_name.lower()
            prio = (
                2 if (layer in ("Landmark", "LandmarkWater") or any(k in mlo for k in STRUCT_SHELL_KW)) else 1,
                diag,
                -tris,
            )
            bake_candidates.append((prio, idx_sp, tris))
    bake_candidates.sort(key=lambda x: x[0], reverse=True)
    selected_bake = set()
    baked_prop_cnt = 0
    baked_tris = 0
    for _, idx_sp, tris in bake_candidates:
        if baked_prop_cnt >= 1900:
            break
        if baked_tris + tris > 4_200_000:
            continue
        selected_bake.add(idx_sp)
        baked_prop_cnt += 1
        baked_tris += tris

    visocc_cnt = sum(1 for tc in ter_man if tc["name"] in compiled_terrain and tc.get("solid", True))
    laundry_baked = 0
    for idx_sp, (model_rel, pos, ang, scl, solid, actor, layer, tris, mesh_name) in enumerate(static_props):
        _, _, diag, is_structural, _, _, vis_occ = sp_meta[idx_sp]
        cast_shadow = (layer in ("BigMeshGroup", "MidMeshGroup", "Landmark", "LandmarkWater", "Default") and (tris <= 15000)) or (layer == "Tree" and (tris <= 8000))
        bake_light = idx_sp in selected_bake
        if bake_light and "laundryroom" in mesh_name.lower():
            laundry_baked += 1
        if vis_occ:
            visocc_cnt += 1
        fmin, fmax = (2400, 3400) if layer == "Grass" else (None, None)
        add_prop_static(model_rel, pos, ang, scl, solid, actor, bake_light=bake_light, cast_shadow=cast_shadow, fade_min=fmin, fade_max=fmax, in_cubemap=is_structural, vis_occluder=vis_occ)
    print(f"Static props placed: {len(static_props):,} (bakelighting=1: {baked_prop_cnt:,}/{len(bake_candidates):,} UV1-verified + {ter_added} terrain, laundryroom_baked={laundry_baked}, baked_tris={baked_tris:,}, visoccluder=1: {visocc_cnt:,})", flush=True)

    # 3. Calibrated Tide Prison UE4 Local Lights + Emissive Fixtures (SPEC.md §2.2 & §2.3)
    lights_added = 0
    lights_path = EXTRACTED / "interior_lights.json"
    emissives_path = EXTRACTED / "tideprison_emissives.json"
    kept_light_records = []
    candidates = []

    if lights_path.exists():
        raw_lights = json.loads(lights_path.read_text(encoding="utf-8-sig"))
        for lt in raw_lights:
            pos = list(lt.get("cs2_pos") or ue_to_cs2_pos(lt["pos"]))
            if not (PROP_X_MIN <= pos[0] <= PROP_X_MAX and PROP_Y_MIN <= pos[1] <= PROP_Y_MAX and abs(pos[2]) <= MAX_COORD):
                continue
            if not lt.get("visible", True) or not lt.get("affects_world", True):
                continue
            raw_int = float(lt.get("intensity", 0.0))
            if raw_int <= 0.0:
                continue

            ltype = str(lt.get("type") or lt.get("class") or "PointLightComponent")
            inv_sq = bool(lt.get("bUseInverseSquaredFalloff", True))
            units = str(lt.get("units", "Default"))
            if (not inv_sq) or (units in ("Default", "None", "ELightUnits::Unitless") and raw_int <= 5000.0):
                L_ue = max(150.0, min(8000.0, raw_int * 3.0))
            else:
                L_ue = max(150.0, raw_int)

            ang = list(lt.get("cs2_ang") or ue_to_cs2_ang(lt.get("ue_rot", [0.0, 0.0, 0.0])))
            outer_cone = float(lt.get("outer_cone", 44.0))
            inner_cone = float(lt.get("inner_cone", 0.0))
            src_rad_in = max(6.0, min(24.0, (float(lt.get("src_rad_cs2", 0.0)) / SCALE) * 0.3937))

            if "RectLight" in ltype:
                cls = "light_rect"
                K_type, L_min, L_max = 620.0, 220.0, 750.0
                pr, yr = math.radians(ang[0]), math.radians(ang[1])
                fwd = [math.cos(pr) * math.cos(yr), math.cos(pr) * math.sin(yr), -math.sin(pr)]
                pos = [
                    round(max(-MAX_COORD, min(MAX_COORD, pos[0] + fwd[0] * 14.0)), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, pos[1] + fwd[1] * 14.0)), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, pos[2] + fwd[2] * 14.0)), 3),
                ]
            elif "SpotLight" in ltype:
                if outer_cone >= 75.0:
                    cls = "light_omni2"
                    K_type, L_min, L_max = 580.0, 200.0, 750.0
                    ang = [0.0, 0.0, 0.0]
                else:
                    cls = "light_barn"
                    K_type, L_min, L_max = 680.0, 240.0, 750.0
                    fwd_z = -math.sin(math.radians(ang[0]))
                    if fwd_z <= -0.819:
                        pos[2] = round(max(-MAX_COORD, min(MAX_COORD, pos[2] - 14.0)), 3)
            else:
                cls = "light_omni2"
                K_type, L_min, L_max = 580.0, 200.0, 750.0
                ang = [0.0, 0.0, 0.0]

            L_cs2 = max(L_min, min(L_max, K_type * ((L_ue / 8000.0) ** 0.45)))
            atten_ue = float(lt.get("atten_ue", lt.get("atten", 800.0)))
            rng = max(128.0, min(960.0, atten_ue * 0.3937))
            indirect = float(lt.get("indirect", 1.0))
            bscale = 0.0 if indirect == 0.0 else max(1.25, min(2.0, 1.25 + 0.40 * max(0.0, indirect - 1.0)))
            cast_sh = "2" if lt.get("cast_shadows", True) else "0"
            if cls == "light_omni2":
                pos[2] = round(max(-MAX_COORD, min(MAX_COORD, pos[2] - 10.0)), 3)

            c = lt.get("color", [255, 247, 236])
            cr, cg, cb = float(c[0]), float(c[1]), float(c[2])
            if lt.get("use_temp", False):
                kr, kg, kb = kelvin_to_rgb01(float(lt.get("temp", 6500.0)))
                cr, cg, cb = cr * kr, cg * kg, cb * kb
            cr_i = max(0, min(255, int(round(cr))))
            cg_i = max(0, min(255, int(round(cg))))
            cb_i = max(0, min(255, int(round(cb))))
            w_in = max(12.0, min(128.0, (float(lt.get("rect_w_cs2", 64.0 * SCALE)) / SCALE) * 0.3937))
            h_in = max(12.0, min(128.0, (float(lt.get("rect_h_cs2", 64.0 * SCALE)) / SCALE) * 0.3937))

            candidates.append({
                "cls": cls, "pos": pos, "ang": ang, "lumens": L_cs2,
                "L_min": L_min, "L_max": L_max, "range": rng,
                "bouncescale": bscale, "castshadows": cast_sh,
                "color": [cr_i, cg_i, cb_i],
                "src_rad_in": src_rad_in, "w_in": w_in, "h_in": h_in,
                "inner_cone": inner_cone, "outer_cone": outer_cone,
                "is_emissive": False,
                "source_kind": lt.get("source_kind", "direct_light"),
            })
    else:
        raw_lights = []

    # 3a. Convert extracted emissive static mesh fixtures (tideprison_emissives.json) per SPEC.md §2.2
    emissive_converted = 0
    if emissives_path.exists():
        raw_em = json.loads(emissives_path.read_text(encoding="utf-8-sig"))
        planar_items = []
        for em in raw_em:
            pos = list(em.get("cs2_pos") or ue_to_cs2_pos(em["ue_pos"]))
            if not (PROP_X_MIN <= pos[0] <= PROP_X_MAX and PROP_Y_MIN <= pos[1] <= PROP_Y_MAX and abs(pos[2]) <= MAX_COORD):
                continue
            ang = list(em.get("cs2_ang") or ue_to_cs2_ang(em.get("ue_rot", [0.0, 0.0, 0.0])))
            scl = [float(s) for s in em.get("scale", [1.0, 1.0, 1.0])]
            mesh_lo = str(em.get("mesh_name") or em.get("mesh") or "").lower()
            boost = float(em.get("emissive_boost", 1000.0))
            use_em = bool(em.get("use_em", False))
            col = [int(v) for v in (em.get("color") or [255, 244, 224])]
            R_em = cs2_qangle_mat(ang[0], ang[1], ang[2])
            if "sm_emissive_plane" in mesh_lo:
                planar_items.append({
                    "pos": np.asarray(pos, dtype=np.float64),
                    "ang": ang,
                    "scl": scl,
                    "R": R_em,
                    "normal": R_em[:, 2],
                    "boost": boost,
                    "use_em": use_em,
                    "color": col,
                })
            else:
                is_tube = ("sm_emissive_cylinder" in mesh_lo) or ("leuchtstabe" in mesh_lo)
                base_lm = 520.0 if (use_em or "sm_emissive_" in mesh_lo or is_tube) else 320.0
                L_em = max(240.0, min(750.0, base_lm * ((max(boost, 1.0) / 1000.0) ** 0.35)))
                is_horiz = abs(float(R_em[2, 2])) > 0.7
                off_vec = np.array([0.0, 0.0, -14.0]) if is_horiz else (R_em[:, 2] * 14.0)
                if "sm_emissive_cylinder" in mesh_lo and 180.0 * abs(scl[0]) > 120.0:
                    pts_off = [-45.0 * scl[0], 45.0 * scl[0]]
                    per_lm = max(240.0, round(L_em * 0.7, 1))
                else:
                    pts_off = [0.0]
                    per_lm = L_em
                for d_x in pts_off:
                    p_em = np.asarray(pos, dtype=np.float64) + R_em[:, 0] * d_x + off_vec
                    p_list = [round(max(-MAX_COORD, min(MAX_COORD, float(p_em[k]))), 3) for k in range(3)]
                    candidates.append({
                        "cls": "light_omni2", "pos": p_list, "ang": [0.0, 0.0, 0.0],
                        "lumens": per_lm, "L_min": 200.0, "L_max": 750.0, "range": 384.0,
                        "bouncescale": 1.6, "castshadows": "0", "color": col,
                        "src_rad_in": 6.0, "w_in": 24.0, "h_in": 24.0,
                        "inner_cone": 0.0, "outer_cone": 44.0,
                        "is_emissive": True, "source_kind": "emissive_mesh",
                    })
                    emissive_converted += 1

        # Coalesce dense stacked/adjacent SM_Emissive_Plane panels (<= 40u apart on same plane)
        used_p = [False] * len(planar_items)
        for i in range(len(planar_items)):
            if used_p[i]:
                continue
            used_p[i] = True
            cluster = [planar_items[i]]
            changed = True
            while changed:
                changed = False
                for j in range(len(planar_items)):
                    if used_p[j]:
                        continue
                    pj = planar_items[j]
                    if any(
                        float(np.linalg.norm(pj["pos"] - pc["pos"])) <= 40.0
                        and abs(float(np.dot(pj["normal"], pc["normal"]))) >= 0.90
                        for pc in cluster
                    ):
                        used_p[j] = True
                        cluster.append(pj)
                        changed = True
            ref = cluster[0]
            c_pos = np.mean([c["pos"] for c in cluster], axis=0)
            ax_x, ax_y, n_vec = ref["R"][:, 0], ref["R"][:, 1], ref["normal"]
            proj_x = [float(np.dot(c["pos"] - c_pos, ax_x)) for c in cluster]
            proj_y = [float(np.dot(c["pos"] - c_pos, ax_y)) for c in cluster]
            span_x = (max(proj_x) - min(proj_x)) if len(cluster) > 1 else 0.0
            span_y = (max(proj_y) - min(proj_y)) if len(cluster) > 1 else 0.0
            max_sx = max(abs(c["scl"][0]) for c in cluster)
            max_sy = max(abs(c["scl"][1]) for c in cluster)
            w_in = max(12.0, min(128.0, (36.0 * max_sx + span_x) * (0.3937 / SCALE)))
            h_in = max(12.0, min(128.0, (36.0 * max_sy + span_y) * (0.3937 / SCALE)))
            area_factor = max(1.0, min(2.2, math.sqrt(len(cluster))))
            max_boost = max(c["boost"] for c in cluster)
            use_em_any = any(c["use_em"] for c in cluster)
            base_lm = 520.0 if use_em_any else 320.0
            L_em = max(240.0, min(750.0, base_lm * ((max(max_boost, 1.0) / 1000.0) ** 0.35) * area_factor))

            if abs(float(n_vec[2])) > 0.7:
                # Horizontal ceiling panel -> downward light_rect offset -14u Z
                p_list = [
                    round(max(-MAX_COORD, min(MAX_COORD, float(c_pos[0]))), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, float(c_pos[1]))), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, float(c_pos[2]) - 14.0)), 3),
                ]
                candidates.append({
                    "cls": "light_rect", "pos": p_list, "ang": [90.0, ref["ang"][1], 0.0],
                    "lumens": L_em, "L_min": 220.0, "L_max": 750.0, "range": 420.0,
                    "bouncescale": 1.6, "castshadows": "0", "color": ref["color"],
                    "src_rad_in": 6.0, "w_in": w_in, "h_in": h_in,
                    "inner_cone": 0.0, "outer_cone": 44.0,
                    "is_emissive": True, "source_kind": "emissive_mesh",
                })
            else:
                # Vertical wall strip/panel -> omni fill offset +14u along panel normal
                p_off = c_pos + n_vec * 14.0
                p_list = [
                    round(max(-MAX_COORD, min(MAX_COORD, float(p_off[0]))), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, float(p_off[1]))), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, float(p_off[2]))), 3),
                ]
                candidates.append({
                    "cls": "light_omni2", "pos": p_list, "ang": [0.0, 0.0, 0.0],
                    "lumens": L_em, "L_min": 200.0, "L_max": 750.0, "range": 400.0,
                    "bouncescale": 1.6, "castshadows": "0", "color": ref["color"],
                    "src_rad_in": max(6.0, min(24.0, 0.25 * max(w_in, h_in))),
                    "w_in": w_in, "h_in": h_in,
                    "inner_cone": 0.0, "outer_cone": 44.0,
                    "is_emissive": True, "source_kind": "emissive_mesh",
                })
            emissive_converted += 1

    total_lpvs = 1
    if candidates:
        # Sort descending by lumens (non-emissive primary lights win ties) so brightest key lights win 36u dedup
        candidates.sort(key=lambda x: (-x["lumens"], 1 if x["is_emissive"] else 0))
        dedup_grid = collections.defaultdict(list)
        deduped = []
        for cand in candidates:
            px, py, pz = cand["pos"]
            gx, gy, gz = int(px // 36.0), int(py // 36.0), int(pz // 36.0)
            dup = False
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for prev in dedup_grid[(gx + dx, gy + dy, gz + dz)]:
                            if prev["cls"] == cand["cls"] and math.dist(cand["pos"], prev["pos"]) < 36.0:
                                dup = True
                                break
                        if dup:
                            break
                    if dup:
                        break
                if dup:
                    break
            if not dup:
                dedup_grid[(gx, gy, gz)].append(cand)
                deduped.append(cand)

        # Enforce >=12.0u surface clearance from all solid non-lamp/non-decal/non-glass prop triangles
        LIGHT_HOUSING_SKIP_KW = (
            "lamp", "light", "lantern", "sconce", "chandelier", "bulb",
            "emissive", "fixture", "leucht", "neon", "led", "decal", "glass",
        )
        clr_grid = collections.defaultdict(list)
        clr_aabbs = []
        large_clr_indices = []
        for model_rel, pos_sp, ang_sp, scl_sp, solid_sp, _, _, _, mname_sp in static_props:
            if not solid_sp:
                continue
            mstem_sp = Path(model_rel).stem.lower()
            if not mstem_sp.startswith("m_"):
                continue
            mname_lo = mname_sp.lower()
            if any(k in mname_lo for k in LIGHT_HOUSING_SKIP_KW):
                continue
            h16_sp = mstem_sp[2:].split("_ov_")[0]
            gi_sp = get_glb_geom(h16_sp, load_tris=False)
            if not gi_sp or not gi_sp["cs2_min"]:
                continue
            mn, mx = gi_sp["cs2_min"], gi_sp["cs2_max"]
            R_sp = cs2_qangle_mat(*ang_sp)
            cx_l = 0.5 * (mn[0] + mx[0]) * scl_sp[0]
            cy_l = 0.5 * (mn[1] + mx[1]) * scl_sp[1]
            cz_l = 0.5 * (mn[2] + mx[2]) * scl_sp[2]
            hx_l = 0.5 * (mx[0] - mn[0]) * abs(scl_sp[0])
            hy_l = 0.5 * (mx[1] - mn[1]) * abs(scl_sp[1])
            hz_l = 0.5 * (mx[2] - mn[2]) * abs(scl_sp[2])
            wc = (
                pos_sp[0] + R_sp[0, 0] * cx_l + R_sp[0, 1] * cy_l + R_sp[0, 2] * cz_l,
                pos_sp[1] + R_sp[1, 0] * cx_l + R_sp[1, 1] * cy_l + R_sp[1, 2] * cz_l,
                pos_sp[2] + R_sp[2, 0] * cx_l + R_sp[2, 1] * cy_l + R_sp[2, 2] * cz_l,
            )
            wh = (
                abs(R_sp[0, 0]) * hx_l + abs(R_sp[0, 1]) * hy_l + abs(R_sp[0, 2]) * hz_l,
                abs(R_sp[1, 0]) * hx_l + abs(R_sp[1, 1]) * hy_l + abs(R_sp[1, 2]) * hz_l,
                abs(R_sp[2, 0]) * hx_l + abs(R_sp[2, 1]) * hy_l + abs(R_sp[2, 2]) * hz_l,
            )
            wmin = (wc[0] - wh[0], wc[1] - wh[1], wc[2] - wh[2])
            wmax = (wc[0] + wh[0], wc[1] + wh[1], wc[2] + wh[2])
            rec_idx = len(clr_aabbs)
            clr_aabbs.append((h16_sp, np.asarray(pos_sp, dtype=np.float64), R_sp, np.asarray(scl_sp, dtype=np.float64), wmin, wmax))
            gx0, gx1 = int((wmin[0] - 24.0) // 256.0), int((wmax[0] + 24.0) // 256.0)
            gy0, gy1 = int((wmin[1] - 24.0) // 256.0), int((wmax[1] + 24.0) // 256.0)
            gz0, gz1 = int((wmin[2] - 24.0) // 256.0), int((wmax[2] + 24.0) // 256.0)
            if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) * (gz1 - gz0 + 1) <= 512:
                for gx in range(gx0, gx1 + 1):
                    for gy in range(gy0, gy1 + 1):
                        for gz in range(gz0, gz1 + 1):
                            clr_grid[(gx, gy, gz)].append(rec_idx)
            else:
                large_clr_indices.append(rec_idx)

        glb_np_cache = {}

        def nearest_tri_point_and_dist(p_arr):
            gx, gy, gz = int(p_arr[0] // 256.0), int(p_arr[1] // 256.0), int(p_arr[2] // 256.0)
            best_d2 = 1e18
            best_q = None
            best_n = None
            for rec_idx in list(clr_grid.get((gx, gy, gz), [])) + large_clr_indices:
                h16_sp, p_sp, R_sp, s_sp, wmin, wmax = clr_aabbs[rec_idx]
                if (
                    p_arr[0] < wmin[0] - 13.5 or p_arr[0] > wmax[0] + 13.5
                    or p_arr[1] < wmin[1] - 13.5 or p_arr[1] > wmax[1] + 13.5
                    or p_arr[2] < wmin[2] - 13.5 or p_arr[2] > wmax[2] + 13.5
                ):
                    continue
                if h16_sp not in glb_np_cache:
                    gi_full = get_glb_geom(h16_sp, load_tris=True)
                    if not gi_full or not gi_full["verts_cs2"] or not gi_full["tri_indices"]:
                        glb_np_cache[h16_sp] = None
                    else:
                        glb_np_cache[h16_sp] = (
                            np.asarray(gi_full["verts_cs2"], dtype=np.float64),
                            np.asarray(gi_full["tri_indices"], dtype=np.int32),
                        )
                cached = glb_np_cache[h16_sp]
                if cached is None:
                    continue
                verts_np, tris_idx = cached
                wverts = (verts_np * s_sp) @ R_sp.T + p_sp
                ta = wverts[tris_idx[:, 0]]
                tb = wverts[tris_idx[:, 1]]
                tc = wverts[tris_idx[:, 2]]
                t_min = np.minimum(np.minimum(ta, tb), tc)
                t_max = np.maximum(np.maximum(ta, tb), tc)
                mask = (
                    (t_max[:, 0] >= p_arr[0] - 13.5) & (t_min[:, 0] <= p_arr[0] + 13.5)
                    & (t_max[:, 1] >= p_arr[1] - 13.5) & (t_min[:, 1] <= p_arr[1] + 13.5)
                    & (t_max[:, 2] >= p_arr[2] - 13.5) & (t_min[:, 2] <= p_arr[2] + 13.5)
                )
                for ti in np.nonzero(mask)[0]:
                    va, vb, vc = ta[ti], tb[ti], tc[ti]
                    q, d2 = closest_point_on_tri(p_arr, va, vb, vc)
                    if d2 < best_d2:
                        best_d2 = d2
                        best_q = np.asarray(q, dtype=np.float64)
                        n_raw = np.cross(vb - va, vc - va)
                        nlen = float(np.linalg.norm(n_raw))
                        best_n = (n_raw / nlen) if nlen > 1e-6 else None
            return math.sqrt(best_d2), best_q, best_n

        pushed_cnt = 0
        clear_ok_cnt = 0
        for lt in deduped:
            p_cur = np.asarray(lt["pos"], dtype=np.float64)
            for _ in range(4):
                d_min, q_pt, n_tri = nearest_tri_point_and_dist(p_cur)
                if d_min >= 12.6 or q_pt is None:
                    break
                diff = p_cur - q_pt
                dlen = float(np.linalg.norm(diff))
                if dlen > 0.25:
                    push_dir = diff / dlen
                elif n_tri is not None:
                    push_dir = n_tri if float(np.dot(n_tri, np.array([0.0, 0.0, -1.0]))) >= 0.0 else -n_tri
                else:
                    push_dir = np.array([0.0, 0.0, -1.0])
                p_cur = np.clip(q_pt + push_dir * 13.5, -MAX_COORD, MAX_COORD)
                pushed_cnt += 1
            d_fin, _, _ = nearest_tri_point_and_dist(p_cur)
            lt["pos"] = [round(float(p_cur[0]), 3), round(float(p_cur[1]), 3), round(float(p_cur[2]), 3)]
            lt["clear_ok"] = (d_fin >= 12.2)
            if lt["clear_ok"]:
                clear_ok_cnt += 1
        print(f"Light triangle clearance check: deduped={len(deduped)}, push_steps={pushed_cnt}, clear>=12.2u={clear_ok_cnt}/{len(deduped)}", flush=True)

        # Density weighting W_i over 240u (W_i^0.55) & 256u sphere <= 5,500 lm enforcement
        norm_grid = collections.defaultdict(list)
        for i, lt in enumerate(deduped):
            px, py, pz = lt["pos"]
            norm_grid[(int(px // 256.0), int(py // 256.0), int(pz // 256.0))].append(i)

        def neighbors_within(idx: int, rad: float):
            p = deduped[idx]["pos"]
            gx, gy, gz = int(p[0] // 256.0), int(p[1] // 256.0), int(p[2] // 256.0)
            out = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for j in norm_grid[(gx + dx, gy + dy, gz + dz)]:
                            if math.dist(p, deduped[j]["pos"]) <= rad:
                                out.append(j)
            return out

        for i, lt in enumerate(deduped):
            nbrs = neighbors_within(i, 240.0)
            W_i = sum(math.exp(-(math.dist(lt["pos"], deduped[j]["pos"]) ** 2) / (2.0 * 160.0 * 160.0)) for j in nbrs)
            lt["lumens"] = max(lt["L_min"], min(750.0, lt["lumens"] / max(1.0, W_i ** 0.55)))

        # Enforce 256u-radius sphere sum <= 5,500 lm (5490.0 pre-rounding margin)
        dropped = set()
        for _ in range(16):
            changed = False
            for i in range(len(deduped)):
                if i in dropped:
                    continue
                nbrs = [j for j in neighbors_within(i, 256.0) if j not in dropped]
                tot = sum(round(deduped[j]["lumens"], 1) for j in nbrs)
                if tot > 5490.0:
                    scale_f = 5490.0 / tot
                    for j in nbrs:
                        deduped[j]["lumens"] = round(max(deduped[j]["L_min"], min(750.0, deduped[j]["lumens"] * scale_f)), 1)
                    while len(nbrs) > 1 and sum(round(deduped[j]["lumens"], 1) for j in nbrs) > 5490.0:
                        weakest = min(nbrs, key=lambda j: (deduped[j]["lumens"], 0 if deduped[j]["castshadows"] == "0" else 1))
                        dropped.add(weakest)
                        nbrs.remove(weakest)
                    changed = True
            if not changed:
                break

        for i, lt in enumerate(deduped):
            lt["lumens"] = min(750.0, round(lt["lumens"], 1))
            lt["directlight"] = "1"

        # Assign directlight="3" (Baked + Dynamic, castshadows="0") to at most 250 highest-importance clear room lights
        room_cells = collections.defaultdict(list)
        for i, lt in enumerate(deduped):
            if i in dropped or not lt.get("clear_ok", True):
                continue
            px, py, pz = lt["pos"]
            room_cells[(int(math.floor(px / 360.0)), int(math.floor(py / 360.0)), int(math.floor(pz / 220.0)))].append(i)
        cell_reps = []
        for cell_idxs in room_cells.values():
            best_i = max(cell_idxs, key=lambda idx: (0 if deduped[idx]["is_emissive"] else 1, deduped[idx]["lumens"]))
            cell_reps.append(best_i)
        cell_reps.sort(key=lambda idx: (0 if not deduped[idx]["is_emissive"] else 1, -deduped[idx]["lumens"]))
        dl3_count = 0
        for best_i in cell_reps[:250]:
            deduped[best_i]["directlight"] = "3"
            deduped[best_i]["castshadows"] = "0"
            dl3_count += 1

        max_256_sum = 0.0
        for i in range(len(deduped)):
            if i in dropped:
                continue
            s_i = sum(deduped[j]["lumens"] for j in neighbors_within(i, 256.0) if j not in dropped)
            if s_i > max_256_sum:
                max_256_sum = s_i

        cls_counts = collections.Counter()
        for i, lt in enumerate(deduped):
            if i in dropped:
                continue
            cls = lt["cls"]
            c = lt["color"]
            rad_clamped = max(6.0, min(24.0, lt["src_rad_in"]))
            props = {
                "enabled": "1",
                "color": f"{c[0]} {c[1]} {c[2]}",
                "colormode": "0",
                "brightness_units": "1",
                "brightness_lumens": f"{lt['lumens']:.1f}",
                "range": f"{lt['range']:.1f}",
                "directlight": lt["directlight"],
                "castshadows": lt["castshadows"],
                "bouncescale": f"{lt['bouncescale']:.2f}",
                "fade_size_start": "0.025",
                "fade_size_end": "0.01",
            }
            if cls == "light_omni2":
                props["shape"] = "0"
                props["size_params"] = f"{rad_clamped:.2f} 0.0 0.15"
            elif cls == "light_rect":
                props["shape"] = "0"
                props["size_params"] = f"{max(12.0, lt['w_in']):.2f} {max(12.0, lt['h_in']):.2f} 0.15"
            elif cls == "light_barn":
                soft_val = max(0.15, min(0.90, (lt["outer_cone"] - lt["inner_cone"]) / max(lt["outer_cone"], 1.0)))
                spread = max(0.04, min(0.85, lt["outer_cone"] / 90.0 * 0.5))
                props["luminaire_shape"] = "1"
                props["luminaire_size"] = f"{max(12.0, min(48.0, rad_clamped * 2.0)):.2f}"
                props["shape"] = "1"
                props["size_params"] = f"16.0 16.0 {spread:.4f}"
                props["soft_x"] = f"{soft_val:.3f}"
                props["soft_y"] = f"{soft_val:.3f}"
                props["skirt"] = "0.15"
            add_point_entity(cls, lt["pos"], lt["ang"], props, f"lt_{lights_added}")
            kept_light_records.append(lt)
            cls_counts[cls] += 1
            lights_added += 1
        print(f"Calibrated local lights placed: {lights_added} (raw={len(raw_lights)}, emissive={emissive_converted}, deduped={len(deduped)}, dropped={len(dropped)}, directlight3={dl3_count}, max_256u={max_256_sum:.1f}lm) -> {dict(cls_counts)}", flush=True)

    # 3a. Disjoint BSP Interior env_combined_light_probe_volume Boxes (<= 48 interior + 1 outer <= 49 total, 0 pairwise overlap!)
    #     Includes all kept lights AND all named interior combat POIs!
    tp_named_pois = {
        "Reading Room": (-2791.5, 2696.7, 180.0),
        "Main Hall": (-172.0, -1252.0, -116.0),
        "Cellblocks": (-1773.0, 2861.0, -388.8),
        "Deep Jail": (869.0, 2063.2, -1287.2),
        "Research": (-574.0, 2659.6, 332.6),
        "Medical": (2431.1, -1478.2, 81.7),
    }
    if kept_light_records:
        all_pts = [tuple(lt["pos"]) for lt in kept_light_records] + list(tp_named_pois.values())

        def tight_box_clamped(pts, dom):
            x0 = max(dom[0], min(p[0] for p in pts) - 240.0)
            x1 = min(dom[1], max(p[0] for p in pts) + 240.0)
            y0 = max(dom[2], min(p[1] for p in pts) - 240.0)
            y1 = min(dom[3], max(p[1] for p in pts) + 240.0)
            z0 = max(dom[4], min(p[2] for p in pts) - 180.0)
            z1 = min(dom[5], max(p[2] for p in pts) + 240.0)
            return [x0, x1, y0, y1, z0, z1]

        root_dom = [PROP_X_MIN, PROP_X_MAX, PROP_Y_MIN, PROP_Y_MAX, -3500.0, 4500.0]
        bsp_nodes = [(all_pts, root_dom, tight_box_clamped(all_pts, root_dom))]
        MAX_INT_PROBES = 48
        while len(bsp_nodes) < MAX_INT_PROBES:
            best_idx = -1
            best_score = -1.0
            best_split = None
            for ni, (pts_n, dom_n, box_n) in enumerate(bsp_nodes):
                if len(pts_n) < 4:
                    continue
                spans = [(box_n[2 * ax + 1] - box_n[2 * ax], ax) for ax in (0, 1, 2)]
                spans.sort(reverse=True)
                for span, ax in spans:
                    if span < 512.0:
                        continue
                    s_pts = sorted(pts_n, key=lambda p: p[ax])
                    lo = max(2, len(s_pts) // 3)
                    hi = min(len(s_pts) - 2, (2 * len(s_pts)) // 3)
                    if hi < lo:
                        lo, hi = 1, len(s_pts) - 1
                    best_k = max(range(lo, hi + 1), key=lambda k: s_pts[k][ax] - s_pts[k - 1][ax])
                    gap = s_pts[best_k][ax] - s_pts[best_k - 1][ax]
                    if gap < 1.0:
                        continue
                    split_v = 0.5 * (s_pts[best_k - 1][ax] + s_pts[best_k][ax])
                    dom_l = list(dom_n); dom_l[2 * ax + 1] = split_v
                    dom_r = list(dom_n); dom_r[2 * ax] = split_v
                    pts_l = s_pts[:best_k]
                    pts_r = s_pts[best_k:]
                    box_l = tight_box_clamped(pts_l, dom_l)
                    box_r = tight_box_clamped(pts_r, dom_r)
                    if (box_l[2 * ax + 1] - box_l[2 * ax]) < 64.0 or (box_r[2 * ax + 1] - box_r[2 * ax]) < 64.0:
                        continue
                    score = span * math.sqrt(len(pts_n))
                    if score > best_score:
                        best_score = score
                        best_idx = ni
                        best_split = ((pts_l, dom_l, box_l), (pts_r, dom_r, box_r))
                    break
            if best_idx < 0 or best_split is None:
                break
            left_n, right_n = best_split
            bsp_nodes.pop(best_idx)
            bsp_nodes.append(left_n)
            bsp_nodes.append(right_n)

        probe_boxes = [bn[2] for bn in bsp_nodes]
        probe_idx = 0
        for x0, x1, y0, y1, z0, z1 in probe_boxes:
            cx, cy, cz = round((x0 + x1) * 0.5, 1), round((y0 + y1) * 0.5, 1), round((z0 + z1) * 0.5, 1)
            hx = max(32.0, round((x1 - x0) * 0.5, 1))
            hy = max(32.0, round((y1 - y0) * 0.5, 1))
            hz = max(32.0, round((z1 - z0) * 0.5, 1))
            if max(abs(cx), abs(cy), abs(cz)) > MAX_COORD:
                continue
            vox = "32.0" if max(hx, hy) <= 640.0 else "48.0"
            add_point_entity(
                "env_combined_light_probe_volume",
                [cx, cy, cz],
                [0.0, 0.0, 0.0],
                {
                    "targetname": f"df_lpv_int_{probe_idx}",
                    "StartDisabled": "0",
                    "box_mins": f"{-hx:.1f} {-hy:.1f} {-hz:.1f}",
                    "box_maxs": f"{hx:.1f} {hy:.1f} {hz:.1f}",
                    "voxel_size": vox,
                    "flood_fill": "0",
                    "voxelize": "1",
                    "indoor_outdoor_level": "2",
                    "bakenearz": "2.0",
                    "bakefarz": "8192.0",
                    "edge_fade_dists": "24 24 16",
                },
                f"lpv_{probe_idx}",
            )
            probe_idx += 1
        total_lpvs = probe_idx + 1
        cov_lt = sum(
            1 for lt in kept_light_records
            if any(x0 - 1.0 <= lt["pos"][0] <= x1 + 1.0 and y0 - 1.0 <= lt["pos"][1] <= y1 + 1.0 and z0 - 1.0 <= lt["pos"][2] <= z1 + 1.0 for x0, x1, y0, y1, z0, z1 in probe_boxes)
        )
        cov_pois = sum(
            1 for px, py, pz in tp_named_pois.values()
            if any(x0 - 1.0 <= px <= x1 + 1.0 and y0 - 1.0 <= py <= y1 + 1.0 and z0 - 1.0 <= pz <= z1 + 1.0 for x0, x1, y0, y1, z0, z1 in probe_boxes)
        )
        assert total_lpvs <= 49, f"LPV count {total_lpvs} exceeds 49 cap!"
        assert cov_pois == len(tp_named_pois), f"POI LPV coverage {cov_pois}/{len(tp_named_pois)}"
        print(f"Placed {probe_idx} disjoint BSP interior env_combined_light_probe_volume boxes (total LPVs={total_lpvs}/49, POIs={cov_pois}/{len(tp_named_pois)}, light_cov={cov_lt}/{len(kept_light_records)}={100.0*cov_lt/len(kept_light_records):.1f}%)", flush=True)

    # 3b. Authentic flush CS2 prop_door_rotating doors (from door_bp_catalog.json + door_models_manifest.json)
    doors_added = 0
    for dinfo in placed_doors:
        add_point_entity(
            "prop_door_rotating",
            dinfo["origin"],
            dinfo["angles"],
            {
                "targetname": f"tp_door_{doors_added}",
                "model": dinfo["model"],
                "spawnflags": "8192",
                "distance": "90",
                "speed": "110",
                "spawnpos": "0",
                "opendir": "0",
                "hardware": "0",
                "health": "0",
                "returndelay": "-1",
                "forceclosed": "0",
                "solid": "6",
            },
            f"door_{doors_added}",
            scl=dinfo["scales"],
        )
        doors_added += 1
    print(f"Added authentic flush prop_door_rotating doors: {doors_added}", flush=True)

    # 4. Add CS2 native spawns (16 CT + 16 T) so map loads cleanly even without plugins
    for si, sp in enumerate(spawns[:32]):
        proto_sp = spawn_proto_ct if (si % 2 == 0 and spawn_proto_ct is not None) else (spawn_proto_t or spawn_proto_ct)
        if proto_sp is None:
            continue
        e = copy.deepcopy(proto_sp)
        for j, node in enumerate(walk_dmx(e)):
            node.uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"df-tideprison/spawn/{si}/{j}")
        e["nodeID"] = next_id + idx_counter
        e["referenceID"] = "__U64__0x" + hashlib.sha256(f"spawn_{si}".encode()).hexdigest()[:16]
        e["origin"] = Attribute.vec3("origin", [sp["pos"][0], sp["pos"][1], sp["pos"][2] + 16.0])
        e["angles"] = Attribute.angle("angles", [0.0, sp["yaw"], 0.0])
        new_children.append(e)
        idx_counter += 1

    # 5. EMBED MAP-AGNOSTIC GAMEPLAY METADATA DIRECTLY IN VMAP AS LIGHTWEIGHT INVISIBLE info_target ENTITIES!
    #    Plugins (ItemSpawner, RaidZipline) auto-discover these on ANY map without hardcoded coords or external JSON!
    meta_counts = collections.Counter()
    add_point_entity("info_target", [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], {"targetname": "df_meta_map"}, "meta_root")
    meta_counts["root"] += 1

    # 5a. Squad Spawns: df_spawn_<n>
    for i, sp in enumerate(spawns):
        add_point_entity("info_target", [sp["pos"][0], sp["pos"][1], sp["pos"][2] + 12.0], [0.0, sp["yaw"], 0.0], {"targetname": f"df_spawn_{i}"}, f"df_spawn_{i}")
        meta_counts["spawn"] += 1

    # 5b. Extraction Zones: df_extract_<kind>_<n>
    for i, ex in enumerate(extractions):
        add_point_entity("info_target", ex["pos"], [0.0, ex["yaw"], 0.0], {"targetname": f"df_extract_{ex['kind']}_{i}"}, f"df_extract_{i}")
        meta_counts["extract"] += 1

    # 5c. Searchable Containers: df_cnt_<container_id>_<n>
    for i, c in enumerate(containers):
        add_point_entity("info_target", c["pos"], c["ang"], {"targetname": f"df_cnt_{c['id']}_{i}"}, f"df_cnt_{i}")
        meta_counts["container"] += 1

    # 5d. Loose Loot Spots: df_loot_<tier>_<n> (tier in hoa, red, safe, gen)
    for tier in ("hoa", "red", "safe", "gen"):
        for i, pt in enumerate(loose_loot[tier]):
            add_point_entity("info_target", pt["pos"], [0.0, pt["yaw"], 0.0], {"targetname": f"df_loot_{tier}_{i}"}, f"df_loot_{tier}_{i}")
            meta_counts[f"loot_{tier}"] += 1

    # 5e. Zipline Endpoints (df_zip_<id>_a & _b) + VISIBLE 3D STEEL CABLE & YELLOW ANCHOR MODELS!
    zip_dir = CONTENT / "models" / "df_tp_ziplines"
    zip_dir.mkdir(parents=True, exist_ok=True)
    zip_mat_dir = CONTENT / "materials" / "df_tp"
    cable_vmat = zip_mat_dir / "mat_zipline_cable.vmat"
    anchor_vmat = zip_mat_dir / "mat_zipline_anchor.vmat"
    cable_vmat.write_text(
        'Layer0\n{\n\tshader "csgo_complex.vfx"\n\tg_vColorTint "[0.16 0.17 0.19 1.0]"\n'
        '\tTextureColor "materials/df_tp/shared/white.png"\n\tTextureNormal "materials/df_tp/shared/normal_flat.png"\n'
        '\tTextureRoughness "materials/df_tp/shared/white.png"\n\tTextureMetalness "materials/df_tp/shared/white.png"\n'
        '\tTextureAmbientOcclusion "materials/df_tp/shared/white.png"\n}\n',
        encoding="utf-8",
    )
    anchor_vmat.write_text(
        'Layer0\n{\n\tshader "csgo_complex.vfx"\n\tg_vColorTint "[0.96 0.72 0.08 1.0]"\n'
        '\tTextureColor "materials/df_tp/shared/white.png"\n\tTextureNormal "materials/df_tp/shared/normal_flat.png"\n'
        '\tTextureRoughness "materials/df_tp/shared/white.png"\n\tTextureMetalness "materials/df_tp/shared/black.png"\n'
        '\tTextureAmbientOcclusion "materials/df_tp/shared/white.png"\n}\n',
        encoding="utf-8",
    )
    zip_compile_targets = [str(cable_vmat), str(anchor_vmat)]
    for zi, z in enumerate(ziplines):
        a = np.array(z["a"], dtype=np.float64)
        b = np.array(z["b"], dtype=np.float64)
        if max(abs(a[0]), abs(a[1]), abs(b[0]), abs(b[1])) > 15900.0:
            continue
        add_point_entity("info_target", z["a"], [0.0, 0.0, 0.0], {"targetname": f"df_zip_{z['id']}_a"}, f"df_zip_{z['id']}_a")
        add_point_entity("info_target", z["b"], [0.0, 0.0, 0.0], {"targetname": f"df_zip_{z['id']}_b"}, f"df_zip_{z['id']}_b")
        meta_counts["zipline"] += 1

        # Build visible 8-sided steel cable cylinder (+ yellow anchor collars at A & B) centered at midpoint
        mid = (a + b) * 0.5
        dvec = b - a
        dlen = float(np.linalg.norm(dvec))
        if dlen >= 20.0:
            fwd = dvec / dlen
            up_ref = np.array([0.0, 0.0, 1.0]) if abs(fwd[2]) < 0.95 else np.array([1.0, 0.0, 0.0])
            side1 = np.cross(fwd, up_ref); side1 /= np.linalg.norm(side1)
            side2 = np.cross(fwd, side1)
            v_ls, f_ls = [], []
            vi = 1
            def add_cyl(p0, p1, rad, mat_name, sides=8):
                nonlocal vi
                f_ls.append(f"g g_{mat_name}_{vi}\nusemtl {mat_name}\n")
                for k in range(sides):
                    ang = 2.0 * math.pi * k / sides
                    off = (side1 * math.cos(ang) + side2 * math.sin(ang)) * rad
                    for pt in (p0 + off, p1 + off):
                        # ModelDoc OBJ: (obj_x, obj_y, obj_z) = (cs2_y, cs2_z, cs2_x)
                        v_ls.append(f"v {pt[1]:.4f} {pt[2]:.4f} {pt[0]:.4f}\n")
                for k in range(sides):
                    k2 = (k + 1) % sides
                    a0, b0 = vi + 2 * k, vi + 2 * k + 1
                    a1, b1 = vi + 2 * k2, vi + 2 * k2 + 1
                    f_ls.append(f"f {a0} {b0} {b1}\nf {a0} {b1} {a1}\n")
                vi += 2 * sides
            pa, pb = a - mid, b - mid
            add_cyl(pa, pb, 2.2, "cable_mat", 8)
            add_cyl(pa, pa + fwd * min(22.0, dlen * 0.2), 5.5, "anchor_mat", 8)
            add_cyl(pb - fwd * min(22.0, dlen * 0.2), pb, 5.5, "anchor_mat", 8)
            zname = f"zip_{zi:02d}"
            (zip_dir / f"{zname}.obj").write_text("".join(v_ls) + "".join(f_ls), encoding="ascii")
            zvmdl = zip_dir / f"{zname}.vmdl"
            zvmdl.write_text(
                '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:modeldoc32:version{c5dcef98-b629-46ab-88e3-a17c005c935e} -->\n'
                '{\n\trootNode =\n\t{\n\t\t_class = "RootNode"\n\t\tchildren =\n\t\t[\n'
                '\t\t\t{\n\t\t\t\t_class = "MaterialGroupList"\n\t\t\t\tchildren =\n\t\t\t\t[\n'
                '\t\t\t\t\t{\n\t\t\t\t\t\t_class = "DefaultMaterialGroup"\n'
                '\t\t\t\t\t\tremaps = [\n'
                '\t\t\t\t\t\t\t{ from = "cable_mat.vmat" to = "materials/df_tp/mat_zipline_cable.vmat" },\n'
                '\t\t\t\t\t\t\t{ from = "anchor_mat.vmat" to = "materials/df_tp/mat_zipline_anchor.vmat" },\n'
                '\t\t\t\t\t\t]\n'
                '\t\t\t\t\t\tuse_global_default = false\n\t\t\t\t\t\tglobal_default_material = ""\n'
                '\t\t\t\t\t},\n'
                '\t\t\t\t]\n\t\t\t},\n'
                '\t\t\t{\n\t\t\t\t_class = "RenderMeshList"\n\t\t\t\tchildren =\n\t\t\t\t[\n'
                '\t\t\t\t\t{\n\t\t\t\t\t\t_class = "RenderMeshFile"\n'
                f'\t\t\t\t\t\tfilename = "models/df_tp_ziplines/{zname}.obj"\n\t\t\t\t\t\timport_scale = 1.0\n\t\t\t\t\t}},\n'
                '\t\t\t\t]\n\t\t\t},\n'
                '\t\t]\n\t\tmodel_archetype = ""\n\t\tprimary_associated_entity = ""\n\t\tanim_graph_name = ""\n\t}\n}\n',
                encoding="utf-8",
            )
            zip_compile_targets.append(str(zvmdl))
            add_prop_static(f"models/df_tp_ziplines/{zname}.vmdl", [round(float(mid[0]), 2), round(float(mid[1]), 2), round(float(mid[2]), 2)], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], False, zname, bake_light=False, cast_shadow=False, in_cubemap=False)
    if zip_compile_targets and not args.no_compile:
        env = os.environ.copy()
        for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
            p = ROOT / "env" / k
            p.mkdir(parents=True, exist_ok=True)
            env[k] = str(p)
        subprocess.run([str(RC_EXE), "-game", str(GAME), "-nop4", "-f"] + zip_compile_targets, env=env, check=True)
        print(f"Compiled {len(zip_compile_targets)-2} visible Tide Prison zipline cable models!", flush=True)

    # 5f. Swimmable Ocean & Flooded Channel Rectangles: df_water_rect_<hx>_<hy>_<depth>_<n>
    wrects_path = EXTRACTED / "water_swim_rects.json"
    if wrects_path.exists():
        for wi, wr in enumerate(json.loads(wrects_path.read_text(encoding="utf-8-sig"))):
            tn = f"df_water_rect_{wr['hx']:.1f}_{wr['hy']:.1f}_{wr['depth']:.1f}_{wi}"
            add_point_entity("info_target", [wr["cx"], wr["cy"], wr["surface_z"]], [0.0, 0.0, 0.0], {"targetname": tn}, f"df_wrect_{wi}")
            meta_counts["water_rect"] += 1

    print(f"Embedded VMAP gameplay metadata info_target entities: {dict(meta_counts)} | lights={lights_added}", flush=True)

    world["children"].extend(new_children)
    if "visbility" in root:
        vis_mgr = root["visbility"].val_elem
        if not vis_mgr.is_null:
            vis_mgr["nodes"] = Attribute.array("nodes", ValueType.ELEMENT, [])
            vis_mgr["hiddenFlags"] = Attribute.array("hiddenFlags", ValueType.INTEGER, [])
    out_vmap = CONTENT / "maps" / f"{MAP_NAME}.vmap"
    out_vmap.parent.mkdir(parents=True, exist_ok=True)
    from dmx_bin9 import export_vmap_bin9
    export_vmap_bin9(root, out_vmap, fmt_name="vmap", fmt_ver=40)
    print(
        f"WROTE BINARY DMX v9 {out_vmap} ({out_vmap.stat().st_size/1048576:.2f} MiB) in {time.time()-t0:.1f}s! "
        f"terrain={ter_added}, props={len(static_props):,}, doors={doors_added}, lights={lights_added}, LPVs={total_lpvs}, spawns={len(spawns)}",
        flush=True,
    )

    if not args.no_compile:
        ensure_gameinfo_visbuilder()
        env = os.environ.copy()
        for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
            p = ROOT / "env" / k
            p.mkdir(parents=True, exist_ok=True)
            env[k] = str(p)
        stale_vpk = GAME / "maps" / f"{MAP_NAME}.vpk"
        if stale_vpk.exists():
            print(f"Removing stale compiled map VPK: {stale_vpk}", flush=True)
            stale_vpk.unlink()
        print(f"Running full resourcecompiler.exe bake on {out_vmap} (timeout=7200s) ...", flush=True)
        t_rc = time.time()
        subprocess.run(
            [str(RC_EXE), "-i", str(out_vmap), "-game", str(GAME), "-nop4", "-f"],
            env=env,
            timeout=7200,
            check=True,
        )
        print(f"Compiled map VPK in {time.time() - t_rc:.1f}s -> {stale_vpk} ({stale_vpk.stat().st_size/1048576:.2f} MiB)", flush=True)

        # Check if native headless RC emitted cubemaps/env_cubemap_array.vtex_c; if not, generate & verify BC6H cubemap array
        cubemap_rel = f"maps/{MAP_NAME}/cubemaps/env_cubemap_array.vtex_c"
        cubemap_out = GAME / cubemap_rel
        has_native_cm = False
        if stale_vpk.is_file():
            with open(stale_vpk, "rb") as vf:
                sig, ver, tree_sz = struct.unpack("<III", vf.read(12))
                if ver == 2:
                    vf.read(16)
                vpk_head = vf.read(min(tree_sz, 2 * 1024 * 1024))
                if b"env_cubemap_array" in vpk_head:
                    has_native_cm = True
        if not has_native_cm and not cubemap_out.is_file():
            build_cubemap_array_vtex_c(cubemap_out, depth=max(1, total_lpvs))
            print(f"Generated BC6H cubemap array ({cubemap_out.stat().st_size:,} B, depth={total_lpvs}) -> {cubemap_out}", flush=True)
        elif has_native_cm:
            print(f"Native RC emitted {cubemap_rel} inside {stale_vpk}", flush=True)


if __name__ == "__main__":
    main()
