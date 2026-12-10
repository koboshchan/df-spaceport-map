#!/usr/bin/env python3
"""
Black-box automated verification suite for Zero Dam & Tide Prison fixes (SPEC.md §4).
Checks all 7 Acceptance Gates without launching cs2.exe or resourcecompiler.exe,
and never touches 27015 public.

Usage:
  python verify_zd_tp_fixes.py --map both
  python verify_zd_tp_fixes.py --map zerodam --check-deploy
  python verify_zd_tp_fixes.py --map both --check-deploy --check-rcon
"""

import argparse
import collections
import concurrent.futures
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

# ---------------------------------------------------------------------------
# Paths & Constants
# ---------------------------------------------------------------------------
S2V_CLI = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe")
RESOURCEINFO = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourceinfo.exe")
CS_DIR = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
CSGO_PAK01 = CS_DIR / "game" / "csgo" / "pak01_dir.vpk"
CORE_PAK01 = CS_DIR / "game" / "core" / "pak01_dir.vpk"
CLIENT_MAPS_DIR = CS_DIR / "game" / "csgo" / "maps"

DEV_SERVER_DIR = Path(r"F:\dfcs\cs2-spaceport-dev")
RCON_DEV_PY = DEV_SERVER_DIR / "rcon_dev.py"
RAID_REPO = Path(r"F:\dfcs\cs2-raid-repo")
SP_GIT_REPO = Path(r"F:\dfcs\df-spaceport-map-sparse-20261201")

MAX_VPK_BYTES = 2040 * 1024 * 1024  # 2040 MiB

MAP_CFGS = {
    "zerodam": {
        "map_name": "kobosh_dfcs_zerodam",
        "addon": "zerodam",
        "root": Path(r"F:\dfcs\df-zerodam-20261208"),
        "git_dir": SP_GIT_REPO / "maps" / "zerodam",
        "pack_script": "pack_zerodam_vpk.py",
        "asset_prefix": "df_zd",
        "door_prefix": "models/df_zd_doors/",
        "hardcoded_bad_door": "models/df_zd/m_cb13b1b66290835f.vmdl",
        "expected_door_count": 126,
        "origin_offset": (-129600.0, -275760.0, 6120.0),
        "zfight_focus": (581.5, 6764.0, 180.1),
        "vehicles": [
            "pickuptruck_01",
            "truckvehicle_01_a",
            "truckvehicle_01_a_towing",
            "truckvehicle_02_a",
            "truck_02",
            "mixertruck_02",
            "forklift_02",
            "forklift_03",
            "forklift_04",
            "aerialworkplatform_01",
        ],
        "key_baked_shells": ["westbuildingshell", "admin"],
        "pickup_hash": "6af5b25622356917",
        "pickup_expected_rerls": 5,
        "pickup_expected_tris": 39928,
    },
    "tideprison": {
        "map_name": "kobosh_dfcs_tideprison",
        "addon": "tideprison",
        "root": Path(r"F:\dfcs\df-tideprison-20261208"),
        "git_dir": SP_GIT_REPO / "maps" / "tideprison",
        "pack_script": "pack_tideprison_vpk.py",
        "asset_prefix": "df_tp",
        "door_prefix": "models/df_tp_doors/",
        "hardcoded_bad_door": "models/df_tp/m_6214a5062c99e46c.vmdl",
        "expected_door_count": 167,
        "origin_offset": (-18144.0, -18144.0, 3240.0),
        "zfight_focus": None,
        "vehicles": [
            "forklift_02",
            "hydraulicforklift_01",
        ],
        "key_baked_shells": ["sm_h_building_tide_laundryroom"],
        "pickup_hash": None,
        "pickup_expected_rerls": None,
        "pickup_expected_tris": None,
    },
}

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

LIGHT_HOUSING_SKIP_KW = (
    "lamp", "light", "lantern", "chandelier", "sconce", "bulb",
    "tube", "emissive", "fixture", "neon", "leuchtstabe",
)


# ---------------------------------------------------------------------------
# Low-level VPK / RERL / KV3 / DMX / GLB Utilities
# ---------------------------------------------------------------------------
def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_vpk_index(vpk_path: Path) -> dict[str, tuple[int, int, int, bytes]]:
    def read_cstr(f) -> str:
        buf = bytearray()
        while True:
            b = f.read(1)
            if not b or b == b"\x00":
                return buf.decode("utf-8", "replace")
            buf.extend(b)

    entries = {}
    with open(vpk_path, "rb") as f:
        sig, ver, tree_sz = struct.unpack("<III", f.read(12))
        if sig != 0x55AA1234:
            raise ValueError(f"Invalid VPK signature in {vpk_path}: {sig:#x}")
        if ver == 2:
            f.read(16)
        data_start = f.tell() + tree_sz
        while True:
            ext = read_cstr(f)
            if not ext:
                break
            while True:
                path = read_cstr(f)
                if not path:
                    break
                while True:
                    name = read_cstr(f)
                    if not name:
                        break
                    crc, psz, aidx, off, elen, term = struct.unpack("<IHHIIH", f.read(18))
                    pl = f.read(psz) if psz else b""
                    full = (f"{path}/{name}.{ext}" if path != " " else f"{name}.{ext}").lower().replace("\\", "/")
                    entries[full] = (aidx, data_start + off, elen, pl)
    return entries


def read_vpk_entry_bytes(vpk_file, entry: tuple[int, int, int, bytes]) -> bytes:
    _aidx, off, elen, pl = entry
    vpk_file.seek(off)
    return pl + vpk_file.read(elen)


def parse_rerl(blob: bytes) -> list[str]:
    if len(blob) < 16:
        return []
    file_sz, hdr_ver, ver, block_off, block_cnt = struct.unpack_from("<IHHII", blob, 0)
    if block_cnt > 1024 or block_off > len(blob):
        return []
    blk_table = 8 + block_off
    refs = []
    for i in range(block_cnt):
        pos = blk_table + i * 12
        if pos + 12 > len(blob):
            break
        btype = blob[pos : pos + 4]
        boff, bsz = struct.unpack_from("<II", blob, pos + 4)
        if btype == b"RERL":
            rstart = pos + 4 + boff
            if rstart + 8 > len(blob):
                break
            arr_off, arr_cnt = struct.unpack_from("<II", blob, rstart)
            elem_start = rstart + arr_off
            for j in range(arr_cnt):
                epos = elem_start + j * 16
                if epos + 16 > len(blob):
                    break
                _rid, str_off = struct.unpack_from("<QQ", blob, epos)
                spos = epos + 8 + str_off
                end = blob.find(b"\x00", spos)
                if end != -1:
                    refs.append(blob[spos:end].decode("utf-8", "ignore").lower().replace("\\", "/"))
    return refs


# Fast recursive-descent KV3 parser for Source2Viewer-CLI text output
_KV3_TOK_RE = re.compile(
    r"""
    <!--.*?--> |
    //[^\n]* |
    /\*.*?\*/ |
    \#\[[^\]]*\] |
    (?:resource|resource_name):"(?:[^"\\]|\\.)*" |
    "(?:[^"\\]|\\.)*" |
    [{}\[\]=,] |
    [+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)? |
    [A-Za-z_.$][A-Za-z0-9_.$]*
    """,
    re.VERBOSE | re.DOTALL,
)


def parse_kv3_text(text: str):
    tokens = []
    for m in _KV3_TOK_RE.finditer(text):
        tok = m.group(0)
        if tok.startswith(("<!--", "//", "/*")):
            continue
        tokens.append(tok)
    n = len(tokens)
    pos = 0

    def parse_val():
        nonlocal pos
        if pos >= n:
            return None
        t = tokens[pos]
        if t == "{":
            pos += 1
            d = {}
            while pos < n and tokens[pos] != "}":
                if tokens[pos] == ",":
                    pos += 1
                    continue
                k = tokens[pos]
                if k.startswith('"') and k.endswith('"'):
                    k = k[1:-1]
                pos += 1
                if pos < n and tokens[pos] == "=":
                    pos += 1
                d[k] = parse_val()
            if pos < n and tokens[pos] == "}":
                pos += 1
            return d
        if t == "[":
            pos += 1
            arr = []
            while pos < n and tokens[pos] != "]":
                if tokens[pos] == ",":
                    pos += 1
                    continue
                arr.append(parse_val())
            if pos < n and tokens[pos] == "]":
                pos += 1
            return arr
        pos += 1
        if t.startswith("#["):
            return t
        if t.startswith(('resource:"', 'resource_name:"')):
            idx = t.find('"')
            return t[idx + 1 : -1]
        if t.startswith('"') and t.endswith('"'):
            return t[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        if t == "true":
            return True
        if t == "false":
            return False
        if t == "null":
            return None
        try:
            if "." in t or "e" in t or "E" in t:
                return float(t)
            return int(t)
        except ValueError:
            return t

    # Find first '{'
    while pos < n and tokens[pos] != "{":
        pos += 1
    return parse_val()


def split_s2v_block_lists(stdout: str) -> dict[str, list[str]]:
    """Split multi-file Source2Viewer-CLI -b <BLOCK> output into {vpk_path: [block_text, ...]}."""
    results: dict[str, list[str]] = {}
    cur_file = None
    in_block = False
    buf: list[str] = []
    file_hdr_re = re.compile(r"^\[\d+/\d+\]\s+(.+?)\s*$")
    for ln in stdout.splitlines():
        m = file_hdr_re.match(ln)
        if m:
            if cur_file is not None and buf:
                results.setdefault(cur_file, []).append("\n".join(buf))
            cur_file = m.group(1).strip().lower().replace("\\", "/")
            in_block = False
            buf = []
            continue
        if ln.startswith("--- Data for block "):
            if cur_file is not None and buf:
                results.setdefault(cur_file, []).append("\n".join(buf))
            in_block = True
            buf = []
            continue
        if in_block:
            buf.append(ln)
    if cur_file is not None and buf:
        results.setdefault(cur_file, []).append("\n".join(buf))
    return results


def split_s2v_blocks(stdout: str) -> dict[str, str]:
    """Split multi-file Source2Viewer-CLI -b <BLOCK> output into {vpk_path: block_text}."""
    return {k: blocks[-1] for k, blocks in split_s2v_block_lists(stdout).items() if blocks}


def run_s2v_block_list(vpk_path: Path, filepath_filter: str, block: str, ext_filter: str | None = None, timeout: int = 300) -> dict[str, list[str]]:
    cmd = [str(S2V_CLI), "-i", str(vpk_path), "-f", filepath_filter, "-b", block]
    if ext_filter:
        cmd.extend(["-e", ext_filter])
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    if res.returncode != 0 and not res.stdout:
        raise RuntimeError(f"S2V failed ({res.returncode}) on {filepath_filter}: {res.stderr[:400]}")
    return split_s2v_block_lists(res.stdout)


def run_s2v_block(vpk_path: Path, filepath_filter: str, block: str, ext_filter: str | None = None, timeout: int = 300) -> dict[str, str]:
    cmd = [str(S2V_CLI), "-i", str(vpk_path), "-f", filepath_filter, "-b", block]
    if ext_filter:
        cmd.extend(["-e", ext_filter])
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    if res.returncode != 0 and not res.stdout:
        raise RuntimeError(f"S2V failed ({res.returncode}) on {filepath_filter}: {res.stderr[:400]}")
    return split_s2v_blocks(res.stdout)


# Pure-Python DMX binary v9 reader (matches dmx_bin9.py exactly)
class DmxElem:
    __slots__ = ("etype", "name", "uuid_bytes", "attrs")

    def __init__(self, etype: str, name: str, uuid_bytes: bytes):
        self.etype = etype
        self.name = name
        self.uuid_bytes = uuid_bytes
        self.attrs = {}


def parse_dmx_bin9(path: Path) -> tuple[list[DmxElem], DmxElem]:
    data = path.read_bytes()
    hdr_end = data.find(b"\x00")
    if hdr_end < 0:
        raise ValueError(f"Not binary DMX: {path}")
    hdr = data[:hdr_end].decode("ascii", "replace")
    if "encoding binary 9" not in hdr:
        raise ValueError(f"Expected DMX binary 9, got: {hdr}")
    off = hdr_end + 1

    def read_i32():
        nonlocal off
        v = struct.unpack_from("<i", data, off)[0]
        off += 4
        return v

    def read_cstr():
        nonlocal off
        end = data.index(b"\x00", off)
        s = data[off:end].decode("utf-8", "replace")
        off = end + 1
        return s

    prefix_cnt = read_i32()
    if prefix_cnt != 0:
        raise ValueError(f"Unsupported prefix_cnt={prefix_cnt}")

    str_cnt = read_i32()
    strings = [read_cstr() for _ in range(str_cnt)]

    elem_cnt = read_i32()
    elems: list[DmxElem] = []
    for _ in range(elem_cnt):
        ti, ni = struct.unpack_from("<ii", data, off)
        off += 8
        ub = data[off : off + 16]
        off += 16
        elems.append(DmxElem(strings[ti], strings[ni], ub))

    for elem in elems:
        acnt = read_i32()
        for _ in range(acnt):
            ni, at = struct.unpack_from("<iB", data, off)
            off += 5
            aname = strings[ni]
            is_arr = at >= 32
            bt = at - 32 if is_arr else at

            if not is_arr:
                if bt == 1:  # ELEMENT
                    idx = read_i32()
                    if idx == -2:
                        _stub_uuid = read_cstr()
                        val = None
                    elif idx == -1:
                        val = None
                    else:
                        val = elems[idx]
                elif bt == 2:  # INTEGER
                    val = read_i32()
                elif bt == 3:  # FLOAT
                    val = struct.unpack_from("<f", data, off)[0]
                    off += 4
                elif bt == 4:  # BOOL
                    val = data[off] != 0
                    off += 1
                elif bt == 5:  # STRING
                    si = read_i32()
                    val = strings[si] if si >= 0 else ""
                elif bt == 6:  # BINARY
                    bl = read_i32()
                    val = data[off : off + bl]
                    off += bl
                elif bt == 7:  # TIME
                    val = read_i32() / 10000.0
                elif bt == 8:  # COLOR
                    val = struct.unpack_from("<4B", data, off)
                    off += 4
                elif bt == 9:  # VEC2
                    val = struct.unpack_from("<2f", data, off)
                    off += 8
                elif bt in (10, 12):  # VEC3 / ANGLE
                    val = struct.unpack_from("<3f", data, off)
                    off += 12
                elif bt in (11, 13):  # VEC4 / QUATERNION
                    val = struct.unpack_from("<4f", data, off)
                    off += 16
                elif bt == 14:  # MATRIX
                    val = struct.unpack_from("<16f", data, off)
                    off += 64
                elif bt == 15:  # UINT64
                    val = struct.unpack_from("<Q", data, off)[0]
                    off += 8
                else:
                    raise ValueError(f"Unknown DMX attr type {bt}")
            else:
                cnt = read_i32()
                if bt == 1:
                    val = []
                    for _ in range(cnt):
                        idx = read_i32()
                        if idx == -2:
                            _stub_uuid = read_cstr()
                            val.append(None)
                        elif idx == -1:
                            val.append(None)
                        else:
                            val.append(elems[idx])
                elif bt == 2:
                    val = list(struct.unpack_from(f"<{cnt}i", data, off))
                    off += 4 * cnt
                elif bt == 3:
                    val = list(struct.unpack_from(f"<{cnt}f", data, off))
                    off += 4 * cnt
                elif bt == 4:
                    val = [bool(b) for b in data[off : off + cnt]]
                    off += cnt
                elif bt == 5:
                    val = [read_cstr() for _ in range(cnt)]
                elif bt == 6:
                    val = []
                    for _ in range(cnt):
                        bl = read_i32()
                        val.append(data[off : off + bl])
                        off += bl
                elif bt == 8:
                    val = [struct.unpack_from("<4B", data, off + 4 * k) for k in range(cnt)]
                    off += 4 * cnt
                elif bt == 9:
                    val = [struct.unpack_from("<2f", data, off + 8 * k) for k in range(cnt)]
                    off += 8 * cnt
                elif bt in (10, 12):
                    val = [struct.unpack_from("<3f", data, off + 12 * k) for k in range(cnt)]
                    off += 12 * cnt
                elif bt in (11, 13):
                    val = [struct.unpack_from("<4f", data, off + 16 * k) for k in range(cnt)]
                    off += 16 * cnt
                elif bt == 14:
                    val = [struct.unpack_from("<16f", data, off + 64 * k) for k in range(cnt)]
                    off += 64 * cnt
                else:
                    raise ValueError(f"Unknown DMX array attr type {bt}")
            elem.attrs[aname] = val
    return elems, elems[0]


# GLB mesh reader (positions, tris, materials, CS2 bounds)
_COMP_FMT = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
_TYPE_CNT = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def read_glb_meta_and_geom(glb_path: Path, load_tris: bool = False):
    with open(glb_path, "rb") as f:
        magic, _ver, _tot = struct.unpack("<III", f.read(12))
        if magic != 0x46546C67:
            return None
        clen, ctype = struct.unpack("<II", f.read(8))
        gj = json.loads(f.read(clen))
        bin_buf = b""
        if load_tris:
            hdr = f.read(8)
            if len(hdr) == 8:
                blen, _btype = struct.unpack("<II", hdr)
                bin_buf = f.read(blen)

    mn = [1e18, 1e18, 1e18]
    mx = [-1e18, -1e18, -1e18]
    total_tris = 0
    used_mat_indices = set()
    all_verts_cs2 = []
    all_tris = []

    def read_acc(acc_idx: int):
        acc = gj["accessors"][acc_idx]
        bv = gj["bufferViews"][acc["bufferView"]]
        base = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = bv.get("byteStride", 0)
        cfmt, csz = _COMP_FMT[acc["componentType"]]
        nc = _TYPE_CNT[acc["type"]]
        if stride == 0:
            stride = csz * nc
        cnt = acc["count"]
        out = []
        unpack_from = struct.unpack_from
        fmt = "<" + cfmt * nc
        for i in range(cnt):
            out.append(unpack_from(fmt, bin_buf, base + i * stride))
        return out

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
            if "indices" in prim:
                icnt = gj["accessors"][prim["indices"]]["count"]
                total_tris += icnt // 3
            else:
                total_tris += pacc["count"] // 3
            used_mat_indices.add(prim.get("material", 0))

            if load_tris:
                pos_raw = read_acc(attrs["POSITION"])
                for gx, gy, gz in pos_raw:
                    all_verts_cs2.append((36.0 * gx, -36.0 * gz, 36.0 * gy))
                if "indices" in prim:
                    idxs = [x[0] for x in read_acc(prim["indices"])]
                else:
                    idxs = list(range(len(pos_raw)))
                for k in range(0, len(idxs) - 2, 3):
                    all_tris.append((v_off + idxs[k], v_off + idxs[k + 1], v_off + idxs[k + 2]))
                v_off += len(pos_raw)

    cs2_min = (36.0 * mn[0], -36.0 * mx[2], 36.0 * mn[1]) if mx[0] > mn[0] else None
    cs2_max = (36.0 * mx[0], -36.0 * mn[2], 36.0 * mx[1]) if mx[0] > mn[0] else None
    return {
        "materials": gj.get("materials") or [],
        "used_mat_indices": sorted(used_mat_indices),
        "tris": total_tris,
        "cs2_min": cs2_min,
        "cs2_max": cs2_max,
        "verts_cs2": all_verts_cs2,
        "tri_indices": all_tris,
    }


def qangle_mat(pitch: float, yaw: float, roll: float):
    sp, cp = math.sin(math.radians(pitch)), math.cos(math.radians(pitch))
    sy, cy = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    sr, cr = math.sin(math.radians(roll)), math.cos(math.radians(roll))
    # Rz(yaw) @ Ry(pitch) @ Rx(roll)
    return (
        (cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr),
        (sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr),
        (-sp, cp * sr, cp * cr),
    )


def xform_pt(p, pos, R, scl):
    lx, ly, lz = p[0] * scl[0], p[1] * scl[1], p[2] * scl[2]
    return (
        pos[0] + R[0][0] * lx + R[0][1] * ly + R[0][2] * lz,
        pos[1] + R[1][0] * lx + R[1][1] * ly + R[1][2] * lz,
        pos[2] + R[2][0] * lx + R[2][1] * ly + R[2][2] * lz,
    )


def point_tri_dist_sq(p, a, b, c) -> float:
    """Exact squared distance from point p to triangle (a, b, c) in 3D."""
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    ac = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    ap = (p[0] - a[0], p[1] - a[1], p[2] - a[2])
    d1 = ab[0] * ap[0] + ab[1] * ap[1] + ab[2] * ap[2]
    d2 = ac[0] * ap[0] + ac[1] * ap[1] + ac[2] * ap[2]
    if d1 <= 0.0 and d2 <= 0.0:
        return ap[0] * ap[0] + ap[1] * ap[1] + ap[2] * ap[2]

    bp = (p[0] - b[0], p[1] - b[1], p[2] - b[2])
    d3 = ab[0] * bp[0] + ab[1] * bp[1] + ab[2] * bp[2]
    d4 = ac[0] * bp[0] + ac[1] * bp[1] + ac[2] * bp[2]
    if d3 >= 0.0 and d4 <= d3:
        return bp[0] * bp[0] + bp[1] * bp[1] + bp[2] * bp[2]

    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / (d1 - d3) if (d1 - d3) != 0.0 else 0.0
        q = (a[0] + v * ab[0] - p[0], a[1] + v * ab[1] - p[1], a[2] + v * ab[2] - p[2])
        return q[0] * q[0] + q[1] * q[1] + q[2] * q[2]

    cp = (p[0] - c[0], p[1] - c[1], p[2] - c[2])
    d5 = ab[0] * cp[0] + ab[1] * cp[1] + ab[2] * cp[2]
    d6 = ac[0] * cp[0] + ac[1] * cp[1] + ac[2] * cp[2]
    if d6 >= 0.0 and d5 <= d6:
        return cp[0] * cp[0] + cp[1] * cp[1] + cp[2] * cp[2]

    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / (d2 - d6) if (d2 - d6) != 0.0 else 0.0
        q = (a[0] + w * ac[0] - p[0], a[1] + w * ac[1] - p[1], a[2] + w * ac[2] - p[2])
        return q[0] * q[0] + q[1] * q[1] + q[2] * q[2]

    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6)) if ((d4 - d3) + (d5 - d6)) != 0.0 else 0.0
        bc = (c[0] - b[0], c[1] - b[1], c[2] - b[2])
        q = (b[0] + w * bc[0] - p[0], b[1] + w * bc[1] - p[1], b[2] + w * bc[2] - p[2])
        return q[0] * q[0] + q[1] * q[1] + q[2] * q[2]

    denom = 1.0 / (va + vb + vc) if (va + vb + vc) != 0.0 else 0.0
    v = vb * denom
    w = vc * denom
    q = (
        a[0] + ab[0] * v + ac[0] * w - p[0],
        a[1] + ab[1] * v + ac[1] * w - p[1],
        a[2] + ab[2] * v + ac[2] * w - p[2],
    )
    return q[0] * q[0] + q[1] * q[1] + q[2] * q[2]


def parse_vec_floats(s) -> list[float]:
    if isinstance(s, (list, tuple)):
        return [float(x) for x in s]
    return [float(x) for x in str(s).strip().split()]


def angle_diff_deg(a: float, b: float) -> float:
    d = (a - b + 180.0) % 360.0 - 180.0
    return abs(d)


# ---------------------------------------------------------------------------
# Gate Runner
# ---------------------------------------------------------------------------
class GateRecorder:
    def __init__(self, map_key: str):
        self.map_key = map_key
        self.gates = []

    def record(self, gate_id: str, title: str, passed: bool, checks: list[dict], summary: str = ""):
        self.gates.append({
            "gate": gate_id,
            "title": title,
            "passed": passed,
            "summary": summary,
            "checks": checks,
        })
        status = "PASS" if passed else "FAIL"
        print(f"[{self.map_key.upper()}] {gate_id} ({title}): {status} -- {summary}", flush=True)
        for chk in checks:
            c_st = "OK" if chk["ok"] else "FAIL"
            print(f"    [{c_st}] {chk['name']}: {chk['detail']}", flush=True)


def check_vmat_dict(kv: dict) -> dict:
    ints = {p.get("m_name"): p.get("m_nValue") for p in kv.get("m_intParams", []) if isinstance(p, dict)}
    floats = {p.get("m_name"): p.get("m_flValue") for p in kv.get("m_floatParams", []) if isinstance(p, dict)}
    vecs = {p.get("m_name"): p.get("m_value") for p in kv.get("m_vectorParams", []) if isinstance(p, dict)}
    texs = {p.get("m_name"): p.get("m_pValue") for p in kv.get("m_textureParams", []) if isinstance(p, dict)}
    return {
        "shader": kv.get("m_shaderName", ""),
        "ints": ints,
        "floats": floats,
        "vecs": vecs,
        "texs": texs,
    }


def verify_map(map_key: str, vpk_path: Path, check_deploy: bool, check_rcon: bool) -> dict:
    cfg = MAP_CFGS[map_key]
    root = cfg["root"]
    map_name = cfg["map_name"]
    prefix = cfg["asset_prefix"]
    rec = GateRecorder(map_key)

    if not vpk_path.is_file():
        rec.record("Gate 1", "VPK Integrity & Closure", False, [{"name": "vpk_exists", "ok": False, "detail": f"Missing VPK: {vpk_path}"}], "Missing VPK")
        return {"map": map_key, "vpk": str(vpk_path), "passed": False, "gates": rec.gates}

    vpk_idx = read_vpk_index(vpk_path)

    # Load common metadata files (if present)
    mi_path = root / "assets" / "mesh_index.json"
    mm_path = root / "assets" / "materials_meta.json"
    mi = json.loads(mi_path.read_text(encoding="utf-8-sig")) if mi_path.is_file() else {}
    mm = json.loads(mm_path.read_text(encoding="utf-8-sig")) if mm_path.is_file() else {}
    mi_by_hash = {v["hash"]: v for v in mi.values()}
    mm_by_hash = {v["hash"]: (k, v) for k, v in mm.items()}

    # -----------------------------------------------------------------------
    # GATE 1: VPK Integrity & Closure
    # -----------------------------------------------------------------------
    g1_checks = []
    vpk_size = vpk_path.stat().st_size
    vpk_mib = vpk_size / (1024 * 1024)
    g1_checks.append({
        "name": "vpk_size_lt_2040mib",
        "ok": vpk_size < MAX_VPK_BYTES,
        "detail": f"{vpk_mib:.2f} MiB (limit 2040.00 MiB)",
    })

    vr = subprocess.run([str(S2V_CLI), "-i", str(vpk_path), "--vpk_verify"], capture_output=True, text=True, timeout=600)
    g1_checks.append({
        "name": "s2v_vpk_verify",
        "ok": vr.returncode == 0,
        "detail": f"returncode={vr.returncode}" + ("" if vr.returncode == 0 else f" err={vr.stderr[:200]}"),
    })

    csgo_keys = set(read_vpk_index(CSGO_PAK01).keys()) if CSGO_PAK01.is_file() else set()
    core_keys = set(read_vpk_index(CORE_PAK01).keys()) if CORE_PAK01.is_file() else set()
    available = set(vpk_idx.keys()) | csgo_keys | core_keys

    rerl_by_vpk_entry = {}
    missing_rerls = collections.defaultdict(list)
    rerl_exts = (".vmat_c", ".vmdl_c", ".vmap_c", ".vwrld_c", ".vwnod_c", ".vents_c", ".vrman_c", ".vpost_c", ".vxml_c", ".vcss_c")
    with open(vpk_path, "rb") as vf:
        for k, entry in vpk_idx.items():
            if k.endswith(rerl_exts):
                blob = read_vpk_entry_bytes(vf, entry)
                refs = parse_rerl(blob)
                rerl_by_vpk_entry[k] = refs
                for ref in refs:
                    ref_s = ref.strip()
                    if not ref_s or ref_s.startswith("_bakeresourcecache/") or ref_s.endswith(".vmap"):
                        continue
                    if (ref_s not in available) and ((ref_s + "_c") not in available):
                        missing_rerls[ref_s].append(k)

    door_vpk_entries = [k for k in vpk_idx if k.startswith(cfg["door_prefix"]) and k.endswith(".vmdl_c")]
    g1_checks.append({
        "name": "zero_missing_rerls",
        "ok": len(missing_rerls) == 0,
        "detail": f"{len(missing_rerls)} missing RERLs across {len(rerl_by_vpk_entry)} compiled entries" + (
            f" (samples: {list(missing_rerls.keys())[:5]})" if missing_rerls else ""
        ),
    })
    g1_checks.append({
        "name": "door_dir_packed",
        "ok": len(door_vpk_entries) > 0,
        "detail": f"{len(door_vpk_entries)} .vmdl_c files under {cfg['door_prefix']}",
    })
    rec.record("Gate 1", "VPK Integrity & Closure", all(c["ok"] for c in g1_checks), g1_checks,
               f"{vpk_mib:.1f} MiB, missing_rerls={len(missing_rerls)}, doors_packed={len(door_vpk_entries)}")

    # Parse shared VPK resources once for Gates 2-6
    vvis_key = f"maps/{map_name}/world_visibility.vvis_c"
    vents_key = f"maps/{map_name}/entities/default_ents.vents_c"
    vwnod_key = f"maps/{map_name}/worldnodes/n0.vwnod_c"
    cubemap_key = f"maps/{map_name}/cubemaps/env_cubemap_array.vtex_c"
    irr_key = f"maps/{map_name}/lightmaps/irradiance.vtex_c"
    dbg_chart_key = f"maps/{map_name}/lightmaps/debug_chart_color.vtex_c"

    vvis_kv = {}
    if vvis_key in vpk_idx:
        blocks = run_s2v_block(vpk_path, vvis_key, "DATA")
        if vvis_key in blocks:
            vvis_kv = parse_kv3_text(blocks[vvis_key]) or {}

    vents_entities = []
    if vents_key in vpk_idx:
        blocks = run_s2v_block(vpk_path, vents_key, "DATA")
        if vents_key in blocks:
            vents_kv = parse_kv3_text(blocks[vents_key]) or {}
            for item in vents_kv.get("m_entityKeyValues", []):
                kv3 = item.get("keyValues3Data", {})
                vals = kv3.get("values") if isinstance(kv3, dict) else None
                if isinstance(vals, dict):
                    vents_entities.append(vals)

    # Parse source VMAP (for static_props, CMapMesh, worldspawn, bakelighting, visoccluder, disablemerging)
    vmap_path = root / "content" / cfg["addon"] / "maps" / f"{map_name}.vmap"
    vmap_worldspawn = {}
    vmap_static_props = []
    vmap_cmap_meshes = []
    vmap_parse_err = None
    if vmap_path.is_file():
        try:
            elems, _root_elem = parse_dmx_bin9(vmap_path)
            for el in elems:
                if el.etype == "CMapWorld":
                    ep = el.attrs.get("entity_properties")
                    if isinstance(ep, DmxElem):
                        vmap_worldspawn = dict(ep.attrs)
                elif el.etype == "CMapEntity":
                    ep = el.attrs.get("entity_properties")
                    if isinstance(ep, DmxElem):
                        cls = ep.attrs.get("classname", "")
                        if cls == "prop_static":
                            vmap_static_props.append({
                                "model": str(ep.attrs.get("model", "")).lower().replace("\\", "/"),
                                "origin": el.attrs.get("origin", (0.0, 0.0, 0.0)),
                                "angles": el.attrs.get("angles", (0.0, 0.0, 0.0)),
                                "scales": el.attrs.get("scales", (1.0, 1.0, 1.0)),
                                "bakelighting": str(ep.attrs.get("bakelighting", "0")),
                                "disablemerging": str(ep.attrs.get("disablemerging", "false")),
                                "visoccluder": str(ep.attrs.get("visoccluder", "0")),
                                "solid": str(ep.attrs.get("solid", "0")),
                            })
                        elif cls == "worldspawn" and not vmap_worldspawn:
                            vmap_worldspawn = dict(ep.attrs)
                elif el.etype == "CMapMesh":
                    md = el.attrs.get("meshData")
                    mats = []
                    if isinstance(md, DmxElem):
                        raw_m = md.attrs.get("materials")
                        if isinstance(raw_m, list):
                            mats = [str(m).lower().replace("\\", "/") for m in raw_m]
                    vmap_cmap_meshes.append({
                        "name": el.name,
                        "origin": el.attrs.get("origin", (0.0, 0.0, 0.0)),
                        "materials": mats,
                    })
        except Exception as exc:
            vmap_parse_err = str(exc)
    else:
        vmap_parse_err = f"Missing VMAP: {vmap_path}"

    # -----------------------------------------------------------------------
    # GATE 2: Bug 1 (VIS / Merging / LPVs / Lights / Cubemaps)
    # -----------------------------------------------------------------------
    g2_checks = []
    vvis_sz = vpk_idx[vvis_key][2] + len(vpk_idx[vvis_key][3]) if vvis_key in vpk_idx else 0
    base_clusters = int(vvis_kv.get("m_nBaseClusterCount", 0) or 0)
    node_elems = int((vvis_kv.get("m_NodeBlock") or {}).get("m_nElementCount", 0) or 0)
    g2_checks.append({
        "name": "vvis_real_clusters",
        "ok": (vvis_sz > 100_000) and (base_clusters > 1) and (node_elems > 1),
        "detail": f"size={vvis_sz:,} B, base_clusters={base_clusters}, node_elements={node_elems}",
    })

    # CMapMesh skybox hull & zero starter template.vmap brushes
    skybox_meshes = [m for m in vmap_cmap_meshes if any("toolsskybox.vmat" in mat for mat in m["materials"])]
    non_skybox_meshes = [m for m in vmap_cmap_meshes if not any("toolsskybox.vmat" in mat for mat in m["materials"])]
    ws_ents = [e for e in vents_entities if e.get("classname") == "worldspawn"]
    ws_ent = ws_ents[0] if ws_ents else {}
    pvstype_ok = str(ws_ent.get("pvstype", "")) == "11" and (str(vmap_worldspawn.get("pvstype", "11")) == "11" if vmap_worldspawn else True)
    g2_checks.append({
        "name": "skybox_hull_and_pvstype11",
        "ok": (vmap_parse_err is None) and (len(skybox_meshes) > 0) and (len(non_skybox_meshes) == 0) and pvstype_ok,
        "detail": (
            f"err={vmap_parse_err}" if vmap_parse_err else
            f"toolsskybox_meshes={len(skybox_meshes)}, non_skybox_template_meshes={len(non_skybox_meshes)}, vents_pvstype={ws_ent.get('pvstype')}, vmap_pvstype={vmap_worldspawn.get('pvstype')}"
        ),
    })

    # env_cubemap_array.vtex_c
    cubemap_ok = False
    cubemap_detail = "absent from VPK"
    if cubemap_key in vpk_idx:
        cblocks = run_s2v_block(vpk_path, cubemap_key, "DATA")
        ctext = cblocks.get(cubemap_key, "")
        fmt_ok = "VTEX_FORMAT_BC6H" in ctext
        cube_ok = "VTEX_FLAG_CUBE_TEXTURE" in ctext
        arr_ok = "VTEX_FLAG_TEXTURE_ARRAY" in ctext
        m_d = re.search(r"Depth\s*=\s*(\d+)", ctext)
        depth = int(m_d.group(1)) if m_d else 0
        cubemap_ok = fmt_ok and cube_ok and arr_ok and depth >= 1
        cubemap_detail = f"BC6H={fmt_ok}, CUBE={cube_ok}, ARRAY={arr_ok}, Depth={depth}"
    g2_checks.append({"name": "env_cubemap_array", "ok": cubemap_ok, "detail": cubemap_detail})

    # disablemerging == "false" & n0_lr0_agg_merge_*
    n0_rerls = rerl_by_vpk_entry.get(vwnod_key, [])
    agg_merge_cnt = sum(1 for r in n0_rerls if "agg_merge_" in r)
    agg_nomerge_cnt = sum(1 for r in n0_rerls if "agg_nomerge_" in r)
    dm_true_cnt = sum(1 for p in vmap_static_props if p["disablemerging"].lower() == "true")
    visocc_cnt = sum(1 for p in vmap_static_props if p["visoccluder"] == "1")
    g2_checks.append({
        "name": "disablemerging_false_and_agg_merge",
        "ok": (dm_true_cnt == 0) and (len(vmap_static_props) > 0) and (agg_merge_cnt > 0) and (visocc_cnt > 0),
        "detail": f"vmap_disablemerging_true={dm_true_cnt}/{len(vmap_static_props)}, visoccluder_1={visocc_cnt}, n0_agg_merge={agg_merge_cnt}, n0_agg_nomerge={agg_nomerge_cnt}",
    })

    # LPV count <= 49, minimal/zero overlap, directlight="2"/"3" <= 250
    lpvs = [e for e in vents_entities if e.get("classname") == "env_combined_light_probe_volume"]
    interior_lpv_aabbs = []
    for lpv in lpvs:
        tname = str(lpv.get("targetname", "")).lower()
        orig = parse_vec_floats(lpv.get("origin", [0, 0, 0]))
        bmin = parse_vec_floats(lpv.get("box_mins", [0, 0, 0]))
        bmax = parse_vec_floats(lpv.get("box_maxs", [0, 0, 0]))
        ext = [bmax[k] - bmin[k] for k in range(3)]
        if "outer" in tname or max(ext) > 20000.0:
            continue
        interior_lpv_aabbs.append((
            orig[0] + bmin[0], orig[0] + bmax[0],
            orig[1] + bmin[1], orig[1] + bmax[1],
            orig[2] + bmin[2], orig[2] + bmax[2],
        ))
    max_iou = 0.0
    overlap_pairs = 0
    for i in range(len(interior_lpv_aabbs)):
        ax0, ax1, ay0, ay1, az0, az1 = interior_lpv_aabbs[i]
        va = max(0.0, ax1 - ax0) * max(0.0, ay1 - ay0) * max(0.0, az1 - az0)
        for j in range(i + 1, len(interior_lpv_aabbs)):
            bx0, bx1, by0, by1, bz0, bz1 = interior_lpv_aabbs[j]
            ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
            iy = max(0.0, min(ay1, by1) - max(ay0, by0))
            iz = max(0.0, min(az1, bz1) - max(az0, bz0))
            vi = ix * iy * iz
            if vi > 1.0:
                overlap_pairs += 1
                vb = max(0.0, bx1 - bx0) * max(0.0, by1 - by0) * max(0.0, bz1 - bz0)
                iou = vi / max(1.0, va + vb - vi)
                if iou > max_iou:
                    max_iou = iou
    g2_checks.append({
        "name": "lpv_count_and_overlap",
        "ok": (len(lpvs) <= 49) and (len(interior_lpv_aabbs) <= 48) and (max_iou <= 0.02),
        "detail": f"total_lpvs={len(lpvs)} (interior={len(interior_lpv_aabbs)}), overlap_pairs={overlap_pairs}, max_iou={max_iou:.4f}",
    })

    local_light_classes = {"light_omni2", "light_rect", "light_barn", "light_spot", "light_omni"}
    local_lights = [e for e in vents_entities if e.get("classname") in local_light_classes]
    dl23_lights = [e for e in local_lights if str(e.get("directlight", "1")) in ("2", "3")]
    g2_checks.append({
        "name": "directlight_2_3_cap",
        "ok": len(dl23_lights) <= 250,
        "detail": f"directlight 2/3 local lights={len(dl23_lights)} / {len(local_lights)} total (limit 250)",
    })

    rec.record("Gate 2", "Bug 1 (VIS / Merging / LPVs / Lights / Cubemaps)", all(c["ok"] for c in g2_checks), g2_checks,
               f"vvis={vvis_sz//1024}KB(c={base_clusters}), lpvs={len(lpvs)}, dl23={len(dl23_lights)}, agg_merge={agg_merge_cnt}")

    # -----------------------------------------------------------------------
    # GATE 3: Bug 2 (Car Bodies / Glass / Indoor Hotspots)
    # -----------------------------------------------------------------------
    g3_checks = []
    # Dump all .vmat_c DATA blocks from VPK for df_zd / df_tp
    vmat_filter = f"materials/{prefix}/"
    vmat_blocks_raw = run_s2v_block(vpk_path, vmat_filter, "DATA", ext_filter="vmat_c", timeout=300)
    vmat_parsed = {}
    for vk, btxt in vmat_blocks_raw.items():
        kv = parse_kv3_text(btxt)
        if isinstance(kv, dict):
            vmat_parsed[vk] = check_vmat_dict(kv)

    # Multi-material model RERL & triangle audit
    base_vmdls = [k for k in vpk_idx if k.startswith(f"models/{prefix}/m_") and k.endswith(".vmdl_c") and "_ov_" not in k]
    multimat_mismatches = []
    glb_cache = {}

    def get_glb_info(h16: str, load_tris: bool = False):
        key = (h16, load_tris)
        if key in glb_cache:
            return glb_cache[key]
        gp = root / "assets" / "meshes" / h16 / f"{h16}.glb"
        if not gp.is_file():
            return None
        info = read_glb_meta_and_geom(gp, load_tris=load_tris)
        glb_cache[key] = info
        return info

    # Count unique expected remaps per base model from GLB + meta.json
    decal_clone_p = root / "extracted" / "decal_clone_map.json"
    decal_clone_map = json.loads(decal_clone_p.read_text(encoding="utf-8-sig")) if decal_clone_p.is_file() else {}
    for vk in base_vmdls:
        stem = Path(vk).stem  # m_<h16>
        h16 = stem[2:]
        meta_p = root / "assets" / "meshes" / h16 / "meta.json"
        if not meta_p.is_file():
            continue
        ginfo = get_glb_info(h16, load_tris=False)
        if not ginfo:
            continue
        minfo = mi_by_hash.get(h16)
        is_decal_mesh = bool(minfo and "decal" in minfo["name"].lower())
        meta_j = json.loads(meta_p.read_text(encoding="utf-8-sig"))
        mats_meta = meta_j.get("materials") or []
        name_to_mp = {}
        slot_to_mp = {}
        for sm in mats_meta:
            mp = sm.get("material") or ""
            slot_to_mp[sm["slot"]] = mp
            sn = (sm.get("name") or "").strip().lower()
            if sn:
                name_to_mp[sn] = mp
            if mp:
                name_to_mp.setdefault(mp.split(".")[-1].strip().lower(), mp)
        expected_vmats = set()
        for gi in ginfo["used_mat_indices"]:
            gm = ginfo["materials"][gi] if gi < len(ginfo["materials"]) else {}
            gname = (gm.get("name") or "").strip().lower()
            mp = name_to_mp.get(gname) or slot_to_mp.get(gi) or ""
            mh = (mm.get(mp) or {}).get("hash")
            if mh:
                vmat_stem = decal_clone_map[mh] if (is_decal_mesh and mh in decal_clone_map) else f"mat_{mh}"
                expected_vmats.add(f"materials/{prefix}/{vmat_stem}.vmat")
            else:
                expected_vmats.add(f"materials/{prefix}/mat_fallback.vmat")
        vmat_rerls = [r for r in rerl_by_vpk_entry.get(vk, []) if r.endswith(".vmat")]
        if len(vmat_rerls) < len(expected_vmats):
            multimat_mismatches.append((vk, len(vmat_rerls), len(expected_vmats)))

    g3_checks.append({
        "name": "multimat_vmdl_rerl_completeness",
        "ok": len(multimat_mismatches) == 0,
        "detail": f"{len(multimat_mismatches)} truncated multi-material models out of {len(base_vmdls)}" + (
            f" (samples: {multimat_mismatches[:5]})" if multimat_mismatches else ""
        ),
    })

    # PickupTruck_01 + all vehicles MDAT check
    vehicle_hashes = {}
    for mp, info in mi.items():
        nm_lo = info["name"].lower()
        if any(vk in nm_lo for vk in cfg["vehicles"]) and "glass" not in nm_lo and "wheel" not in nm_lo:
            vehicle_hashes[info["hash"]] = info["name"]
    veh_mdat_blocks = {}
    for vh in vehicle_hashes:
        vkey = f"models/{prefix}/m_{vh}.vmdl_c"
        if vkey in vpk_idx:
            veh_mdat_blocks.update(run_s2v_block_list(vpk_path, vkey, "MDAT"))

    veh_failures = []
    pickup_detail = "N/A"
    for vh, vname in sorted(vehicle_hashes.items()):
        vkey = f"models/{prefix}/m_{vh}.vmdl_c"
        if vkey not in vpk_idx:
            if vh == cfg["pickup_hash"]:
                veh_failures.append(f"{vname}({vh}): missing_in_vpk")
            continue
        ginfo = get_glb_info(vh, load_tris=False)
        mblocks = veh_mdat_blocks.get(vkey)
        if not ginfo or not mblocks:
            if vh == cfg["pickup_hash"]:
                veh_failures.append(f"{vname}({vh}): missing_glb_or_mdat")
            continue
        comp_tris = 0
        for mblock in mblocks:
            mkv = parse_kv3_text(mblock) or {}
            for so in mkv.get("m_sceneObjects", []):
                for dc in so.get("m_drawCalls", []):
                    comp_tris += int(dc.get("m_nIndexCount", 0)) // 3
        vmat_rerls = [r for r in rerl_by_vpk_entry.get(vkey, []) if r.endswith(".vmat")]
        if vh == cfg["pickup_hash"]:
            pickup_detail = f"rerls={len(vmat_rerls)}/{cfg['pickup_expected_rerls']}, tris={comp_tris}/{cfg['pickup_expected_tris']}"
            if len(vmat_rerls) != cfg["pickup_expected_rerls"] or comp_tris != cfg["pickup_expected_tris"]:
                veh_failures.append(f"{vname}({vh}): {pickup_detail}")
        elif comp_tris != ginfo["tris"]:
            veh_failures.append(f"{vname}({vh}): tris {comp_tris}!={ginfo['tris']}")
    g3_checks.append({
        "name": "vehicle_models_complete",
        "ok": len(veh_failures) == 0,
        "detail": (f"PickupTruck_01: {pickup_detail}; " if cfg["pickup_hash"] else "") + f"vehicle_failures={len(veh_failures)}" + (
            f" ({veh_failures[:3]})" if veh_failures else ""
        ),
    })

    # Override slot mapping & TP lod0_tris cap check
    bvg_text = (root / "build_vmap_and_gameplay.py").read_text(encoding="utf-8-sig")
    tp_cap_ok = True
    if map_key == "tideprison":
        tp_cap_ok = "lod0_tris <= 2000" not in bvg_text
    # Verify _ov_ models in VPK match UE meta.json slot mapping
    ov_map_p = root / "extracted" / "override_vmdl_map.json"
    ov_slot_errors = []
    if ov_map_p.is_file():
        ov_map = json.loads(ov_map_p.read_text(encoding="utf-8-sig"))
        for key_str, ov_rel in ov_map.items():
            ov_vpk_k = ov_rel.lower() + "_c"
            if ov_vpk_k not in vpk_idx or "_ov_" not in ov_vpk_k:
                continue
            h16, ov_csv = key_str.split("|", 1)
            ov_hashes = ov_csv.split(",")
            meta_p = root / "assets" / "meshes" / h16 / "meta.json"
            ginfo = get_glb_info(h16, load_tris=False)
            if not meta_p.is_file() or not ginfo:
                continue
            minfo = mi_by_hash.get(h16)
            is_decal_mesh = bool(minfo and "decal" in minfo["name"].lower())
            meta_j = json.loads(meta_p.read_text(encoding="utf-8-sig"))
            mats_meta = meta_j.get("materials") or []
            name_to_slot = {}
            for sm in mats_meta:
                sn = (sm.get("name") or "").strip().lower()
                if sn:
                    name_to_slot[sn] = sm["slot"]
                mp = sm.get("material") or ""
                if mp:
                    name_to_slot.setdefault(mp.split(".")[-1].strip().lower(), sm["slot"])
            expected_ov_mats = set()
            for gi in ginfo["used_mat_indices"]:
                gm = ginfo["materials"][gi] if gi < len(ginfo["materials"]) else {}
                gname = (gm.get("name") or "").strip().lower()
                ue_slot = name_to_slot.get(gname, gi)
                oh = ov_hashes[ue_slot] if ue_slot < len(ov_hashes) else ""
                if oh:
                    vmat_stem = decal_clone_map[oh] if (is_decal_mesh and oh in decal_clone_map) else f"mat_{oh}"
                    expected_ov_mats.add(f"materials/{prefix}/{vmat_stem}.vmat")
            actual_rerls = set(r for r in rerl_by_vpk_entry.get(ov_vpk_k, []) if r.endswith(".vmat"))
            missing_ov = expected_ov_mats - actual_rerls
            if missing_ov:
                ov_slot_errors.append((ov_vpk_k, list(missing_ov)[:2]))
    g3_checks.append({
        "name": "override_slot_mapping_and_no_tp_cap",
        "ok": tp_cap_ok and len(ov_slot_errors) == 0,
        "detail": f"tp_no_2k_cap={tp_cap_ok}, ov_slot_mismatches={len(ov_slot_errors)}" + (
            f" ({ov_slot_errors[:3]})" if ov_slot_errors else ""
        ),
    })

    # Glass VMat audit (all is_glass materials)
    glass_hashes = []
    for mp, info in mm.items():
        pc = info.get("parentChain") or []
        rt = pc[-1] if pc else ""
        nm = info.get("name", "").lower()
        bm = info.get("blendMode", "")
        if rt == "M_VariousGlassMaster" or (("glass" in nm or "window" in nm) and bm == "BLEND_Translucent"):
            glass_hashes.append(info["hash"])

    glass_checked = 0
    glass_failures = []
    for gh in glass_hashes:
        vk = f"materials/{prefix}/mat_{gh}.vmat_c"
        vp = vmat_parsed.get(vk)
        if vp is None:
            continue
        glass_checked += 1
        errs = []
        if vp["ints"].get("F_SELF_ILLUM", 0) != 0:
            errs.append(f"F_SELF_ILLUM={vp['ints'].get('F_SELF_ILLUM')}")
        met = float(vp["floats"].get("g_flMetalness", 0.0) or 0.0)
        if abs(met) > 1e-4:
            errs.append(f"metal={met}")
        opac = float(vp["floats"].get("g_flOpacityScale", 0.0) or 0.0)
        if not (0.22 - 1e-4 <= opac <= 0.32 + 1e-4):
            errs.append(f"opacity={opac}")
        tcol = vp["vecs"].get("TextureColor")
        if not tcol or any(float(c) > 0.35 + 1e-4 for c in tcol[:3]):
            errs.append(f"TextureColor={tcol}")
        trgh = vp["vecs"].get("TextureRoughness")
        if not trgh or any(float(r) < 0.25 - 1e-4 for r in trgh[:3]):
            errs.append(f"TextureRoughness={trgh}")
        if errs:
            glass_failures.append(f"mat_{gh}: {','.join(errs)}")

    # Also check other F_TRANSLUCENT=1 materials for glass-like hotspots
    other_translucent_bad = []
    glass_vk_set = {f"materials/{prefix}/mat_{gh}.vmat_c" for gh in glass_hashes}
    for vk, vp in vmat_parsed.items():
        if vk in glass_vk_set or vp["ints"].get("F_TRANSLUCENT", 0) != 1:
            continue
        met = float(vp["floats"].get("g_flMetalness", 0.0) or 0.0)
        trgh = vp["vecs"].get("TextureRoughness")
        tcol = vp["vecs"].get("TextureColor")
        if met > 0.05 and trgh and max(trgh[:3]) < 0.15 and tcol and max(tcol[:3]) > 0.55:
            other_translucent_bad.append(vk)

    g3_checks.append({
        "name": "glass_vmat_audit",
        "ok": (glass_checked > 0) and (len(glass_failures) == 0) and (len(other_translucent_bad) == 0),
        "detail": f"checked={glass_checked}/{len(glass_hashes)} is_glass VMats, failures={len(glass_failures)}, other_shiny_translucent={len(other_translucent_bad)}" + (
            f" (samples: {glass_failures[:3]})" if glass_failures else ""
        ),
    })

    # Exposure & RaidLoop.cs + Indoor lights (lumens <= 750, src_rad >= 6.0, clearance >= 12.0u)
    ppvs = [e for e in vents_entities if e.get("classname") == "post_processing_volume"]
    ppv = ppvs[0] if ppvs else {}
    min_exp = float(ppv.get("minexposure", -1.0) or -1.0)
    max_exp = float(ppv.get("maxexposure", -1.0) or -1.0)
    ppv_ok = (abs(min_exp - 0.85) <= 0.02) and (abs(max_exp - 1.65) <= 0.02)

    raidloop_p = RAID_REPO / "plugins" / "ItemSpawner" / "RaidLoop.cs"
    raidloop_ok = False
    raidloop_detail = "missing RaidLoop.cs"
    if raidloop_p.is_file():
        rl_txt = raidloop_p.read_text(encoding="utf-8-sig")
        has_hard_clamp = "Math.Max(maxExp, 2.25f)" in rl_txt
        has_zd_tp = ("zerodam" in rl_txt.lower()) and ("tideprison" in rl_txt.lower()) and ("1.65f" in rl_txt)
        raidloop_ok = (not has_hard_clamp) and has_zd_tp
        raidloop_detail = f"hard_2.25_clamp={has_hard_clamp}, per_map_1.65f={has_zd_tp}"
    g3_checks.append({
        "name": "exposure_and_raidloop_stateless",
        "ok": ppv_ok and raidloop_ok,
        "detail": f"ppv min={min_exp}, max={max_exp} (expect 0.85/1.65); RaidLoop: {raidloop_detail}",
    })

    # Indoor directlight 2/3 lumens, src_rad_in, and surface clearance >= 12.0u
    over_750_lm = []
    small_rad = []
    for lt in dl23_lights:
        lm = float(lt.get("brightness_lumens", 0.0) or 0.0)
        if lm > 750.0 + 1e-3:
            over_750_lm.append((lt.get("targetname", "?"), lm))
        cls = lt.get("classname", "")
        sp = parse_vec_floats(lt.get("size_params", [0.0, 0.0, 0.0]))
        if cls == "light_omni2":
            if not sp or sp[0] < 6.0 - 1e-3:
                small_rad.append((cls, sp))
        elif cls == "light_barn":
            ls = float(lt.get("luminaire_size", 0.0) or 0.0)
            if ls < 12.0 - 1e-3:
                small_rad.append((cls, ls))
        elif cls == "light_rect":
            if len(sp) < 2 or sp[0] < 12.0 - 1e-3 or sp[1] < 12.0 - 1e-3:
                small_rad.append((cls, sp))

    # Surface clearance >= 12.0u for dl23_lights against nearby solid prop triangles
    # Build spatial grid of solid non-lamp prop world AABBs from source VMAP
    prop_grid = collections.defaultdict(list)
    large_solid_props = []
    prop_world_aabbs = []
    for idx_p, sp in enumerate(vmap_static_props):
        if sp["solid"] == "0":
            continue
        mstem = Path(sp["model"]).stem
        if not mstem.startswith("m_"):
            continue
        h16 = mstem[2:].split("_ov_")[0]
        minfo = mi_by_hash.get(h16)
        mname_lo = (minfo["name"] if minfo else "").lower()
        if any(k in mname_lo for k in LIGHT_HOUSING_SKIP_KW) or "decal" in mname_lo or "glass" in mname_lo:
            continue
        gi = get_glb_info(h16, load_tris=False)
        if not gi or not gi["cs2_min"]:
            continue
        mn, mx = gi["cs2_min"], gi["cs2_max"]
        R = qangle_mat(*sp["angles"])
        pos = sp["origin"]
        scl = sp["scales"]
        cx = 0.5 * (mn[0] + mx[0]) * scl[0]
        cy = 0.5 * (mn[1] + mx[1]) * scl[1]
        cz = 0.5 * (mn[2] + mx[2]) * scl[2]
        hx = 0.5 * (mx[0] - mn[0]) * abs(scl[0])
        hy = 0.5 * (mx[1] - mn[1]) * abs(scl[1])
        hz = 0.5 * (mx[2] - mn[2]) * abs(scl[2])
        wc = (
            pos[0] + R[0][0] * cx + R[0][1] * cy + R[0][2] * cz,
            pos[1] + R[1][0] * cx + R[1][1] * cy + R[1][2] * cz,
            pos[2] + R[2][0] * cx + R[2][1] * cy + R[2][2] * cz,
        )
        wh = (
            abs(R[0][0]) * hx + abs(R[0][1]) * hy + abs(R[0][2]) * hz,
            abs(R[1][0]) * hx + abs(R[1][1]) * hy + abs(R[1][2]) * hz,
            abs(R[2][0]) * hx + abs(R[2][1]) * hy + abs(R[2][2]) * hz,
        )
        wmin = (wc[0] - wh[0], wc[1] - wh[1], wc[2] - wh[2])
        wmax = (wc[0] + wh[0], wc[1] + wh[1], wc[2] + wh[2])
        prop_world_aabbs.append((h16, pos, R, scl, wmin, wmax))
        rec_idx = len(prop_world_aabbs) - 1
        gx0, gx1 = int((wmin[0] - 24.0) // 256.0), int((wmax[0] + 24.0) // 256.0)
        gy0, gy1 = int((wmin[1] - 24.0) // 256.0), int((wmax[1] + 24.0) // 256.0)
        gz0, gz1 = int((wmin[2] - 24.0) // 256.0), int((wmax[2] + 24.0) // 256.0)
        # Keep large meshes (>512 grid cells) in large_solid_props so AABB-filtered checks never miss them
        if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) * (gz1 - gz0 + 1) <= 512:
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    for gz in range(gz0, gz1 + 1):
                        prop_grid[(gx, gy, gz)].append(rec_idx)
        else:
            large_solid_props.append(rec_idx)

    clearance_violations = []
    # Check sampled or all dl23 lights (up to 250 -> fast!)
    for lt in dl23_lights[:300]:
        lp = parse_vec_floats(lt.get("origin", [0, 0, 0]))
        gx, gy, gz = int(lp[0] // 256.0), int(lp[1] // 256.0), int(lp[2] // 256.0)
        min_d2 = 1e18
        for idx_p in prop_grid.get((gx, gy, gz), []) + large_solid_props:
            h16, pos, R, scl, wmin, wmax = prop_world_aabbs[idx_p]
            if (lp[0] < wmin[0] - 12.0 or lp[0] > wmax[0] + 12.0 or
                lp[1] < wmin[1] - 12.0 or lp[1] > wmax[1] + 12.0 or
                lp[2] < wmin[2] - 12.0 or lp[2] > wmax[2] + 12.0):
                continue
            gi_full = get_glb_info(h16, load_tris=True)
            if not gi_full:
                continue
            verts = gi_full["verts_cs2"]
            for a, b, c in gi_full["tri_indices"]:
                va = xform_pt(verts[a], pos, R, scl)
                vb = xform_pt(verts[b], pos, R, scl)
                vc = xform_pt(verts[c], pos, R, scl)
                # Quick tri AABB reject
                if (max(va[0], vb[0], vc[0]) < lp[0] - 12.0 or min(va[0], vb[0], vc[0]) > lp[0] + 12.0 or
                    max(va[1], vb[1], vc[1]) < lp[1] - 12.0 or min(va[1], vb[1], vc[1]) > lp[1] + 12.0 or
                    max(va[2], vb[2], vc[2]) < lp[2] - 12.0 or min(va[2], vb[2], vc[2]) > lp[2] + 12.0):
                    continue
                d2 = point_tri_dist_sq(lp, va, vb, vc)
                if d2 < min_d2:
                    min_d2 = d2
                    if min_d2 < 144.0:
                        break
            if min_d2 < 144.0:
                break
        if min_d2 < 144.0:
            clearance_violations.append((lt.get("targetname", "?"), round(math.sqrt(min_d2), 2), [round(x, 1) for x in lp]))

    g3_checks.append({
        "name": "indoor_lights_lumens_radius_clearance",
        "ok": (len(over_750_lm) == 0) and (len(small_rad) == 0) and (len(clearance_violations) == 0),
        "detail": f"dl23_checked={len(dl23_lights)}, >750lm={len(over_750_lm)}, small_rad={len(small_rad)}, <12u_clearance={len(clearance_violations)}" + (
            f" (samples: clr={clearance_violations[:3]})" if clearance_violations else ""
        ),
    })

    rec.record("Gate 3", "Bug 2 (Car Bodies / Glass / Hotspots)", all(c["ok"] for c in g3_checks), g3_checks,
               f"trunc_models={len(multimat_mismatches)}, glass_fail={len(glass_failures)}, >750lm={len(over_750_lm)}, <12u={len(clearance_violations)}")

    # -----------------------------------------------------------------------
    # GATE 4: Bug 3 (Duplicates & Coplanar Wall Decals)
    # -----------------------------------------------------------------------
    g4_checks = []
    # 4a. Exact (base_hash, round(pos, 1)) duplicates in static_props
    dup_counter = collections.Counter()
    for sp in vmap_static_props:
        mstem = Path(sp["model"]).stem
        base_h = mstem[2:].split("_ov_")[0] if mstem.startswith("m_") else mstem
        pos = sp["origin"]
        dk = (base_h, round(pos[0], 1), round(pos[1], 1), round(pos[2], 1))
        dup_counter[dk] += 1
    dup_groups = {k: v for k, v in dup_counter.items() if v > 1}
    extra_dup_rows = sum(v - 1 for v in dup_groups.values())
    g4_checks.append({
        "name": "zero_static_prop_duplicates",
        "ok": (len(vmap_static_props) > 0) and (extra_dup_rows == 0),
        "detail": f"extra_dup_rows={extra_dup_rows} in {len(dup_groups)} groups (of {len(vmap_static_props)} static props)",
    })

    # 4b. Check Decorations_SQ/SSQ / *_LOD1 overlap & without_event/with_event overlaps in static VMAP
    sq_filtered_in_code = ("Decorations_SQ" in bvg_text) and ("Decorations_SSQ" in bvg_text)
    dam_ev_p = root / "gameplay" / "dam_event_states.json"
    static_vs_ev_overlaps = 0
    cross_ev_overlaps = 0
    if dam_ev_p.is_file():
        dam_ev = json.loads(dam_ev_p.read_text(encoding="utf-8-sig"))
        static_set_1u = {
            (
                Path(sp["model"]).stem[2:].split("_ov_")[0] if Path(sp["model"]).stem.startswith("m_") else Path(sp["model"]).stem,
                round(sp["origin"][0], 0), round(sp["origin"][1], 0), round(sp["origin"][2], 0),
            )
            for sp in vmap_static_props
        }
        ev_sets = {}
        for sc_k in ("without_event", "with_event"):
            ev_sets[sc_k] = set()
            for it in dam_ev.get(sc_k, []):
                st = Path(it["model"]).stem
                bh = st[2:].split("_ov_")[0] if st.startswith("m_") else st
                k1u = (bh, round(it["pos"][0], 0), round(it["pos"][1], 0), round(it["pos"][2], 0))
                ev_sets[sc_k].add(k1u)
                if k1u in static_set_1u:
                    static_vs_ev_overlaps += 1
        cross_ev_overlaps = len(ev_sets["without_event"] & ev_sets["with_event"])
    g4_checks.append({
        "name": "zero_sq_lod1_or_event_overlaps",
        "ok": sq_filtered_in_code and (static_vs_ev_overlaps == 0) and (cross_ev_overlaps == 0),
        "detail": f"sq_ssq_filtered={sq_filtered_in_code}, static_vs_event_overlaps={static_vs_ev_overlaps}, without_vs_with_overlaps={cross_ev_overlaps}",
    })

    # 4c. Material isolation + opaque un-offset coplanar *Decal* wall materials + Z-fighting pairs
    decal_only_mats = set()
    non_decal_arch_mats = set()
    mat_hash_by_path = {k: v["hash"] for k, v in mm.items()}
    for mp, info in mi.items():
        h16 = info["hash"]
        mname_lo = info["name"].lower()
        is_decal_mesh = "decal" in mname_lo
        meta_p = root / "assets" / "meshes" / h16 / "meta.json"
        if not meta_p.is_file():
            continue
        meta_j = json.loads(meta_p.read_text(encoding="utf-8-sig"))
        for sm in meta_j.get("materials") or []:
            mh = mat_hash_by_path.get(sm.get("material") or "")
            if not mh:
                continue
            if is_decal_mesh:
                decal_only_mats.add(mh)
            else:
                non_decal_arch_mats.add(mh)
    pure_decal_mats = decal_only_mats - non_decal_arch_mats
    shared_arch_converted = []
    for mh in (non_decal_arch_mats & decal_only_mats):
        vp = vmat_parsed.get(f"materials/{prefix}/mat_{mh}.vmat_c")
        if not vp:
            continue
        _, m_info = mm_by_hash.get(mh, ("", {}))
        bm = m_info.get("blendMode", "BLEND_Opaque")
        rt = ((m_info.get("parentChain") or [""])[-1]).lower()
        if ("decal" not in rt) and (vp["shader"] == "csgo_static_overlay.vfx" or (bm == "BLEND_Opaque" and vp["ints"].get("F_TRANSLUCENT", 0) == 1 and "glass" not in rt and "water" not in rt and "fogbox" not in rt)):
            shared_arch_converted.append(mh)

    # Check placed *Decal* wall meshes for opaque materials or 0.0u coplanar Z-fighting
    placed_decal_props = []
    for sp in vmap_static_props:
        mstem = Path(sp["model"]).stem
        if not mstem.startswith("m_"):
            continue
        h16 = mstem[2:].split("_ov_")[0]
        minfo = mi_by_hash.get(h16)
        if not minfo or "decal" not in minfo["name"].lower():
            continue
        placed_decal_props.append((h16, minfo["name"], sp))

    opaque_wall_decal_mats = []
    zfight_pairs = []
    zfight_focus_hits = []
    # Check unique placed decal models' compiled materials in VPK
    checked_decal_models = set()
    opaque_decal_vmdls = set()
    for h16, mname, sp in placed_decal_props:
        vpk_mdl = sp["model"] + "_c"
        if vpk_mdl in checked_decal_models:
            continue
        checked_decal_models.add(vpk_mdl)
        gi = get_glb_info(h16, load_tris=False)
        if not gi or not gi["cs2_min"]:
            continue
        exts = [gi["cs2_max"][k] - gi["cs2_min"][k] for k in range(3)]
        if min(exts) >= 3.0:
            continue  # thick 3D block, not a thin coplanar card
        for r in rerl_by_vpk_entry.get(vpk_mdl, []):
            if not r.endswith(".vmat"):
                continue
            vp = vmat_parsed.get(r + "_c")
            if not vp:
                continue
            sh = vp["shader"]
            is_opaque = (
                (sh == "csgo_static_overlay.vfx" and vp["ints"].get("F_BLEND_MODE", 0) == 0)
                or (sh == "csgo_complex.vfx" and vp["ints"].get("F_TRANSLUCENT", 0) == 0 and vp["ints"].get("F_ALPHA_TEST", 0) == 0)
            )
            if is_opaque:
                opaque_wall_decal_mats.append((mname, r))
                opaque_decal_vmdls.add(vpk_mdl)

    # Check spatial 0.0u coplanarity between thin wall decals and non-decal solid wall triangles
    # Focus on ZD (581.5, 6764.0, 180.1) within 2500u + up to 250 wall decals map-wide
    wall_decal_sample = []
    for h16, mname, sp in placed_decal_props:
        gi = get_glb_info(h16, load_tris=False)
        if not gi or not gi["cs2_min"]:
            continue
        exts = [gi["cs2_max"][k] - gi["cs2_min"][k] for k in range(3)]
        if min(exts) >= 2.0:
            continue
        thin_ax = exts.index(min(exts))
        R = qangle_mat(*sp["angles"])
        n_w = (R[0][thin_ax], R[1][thin_ax], R[2][thin_ax])
        if abs(n_w[2]) >= 0.7:
            continue  # ground/floor decal, not wall decal
        focus_dist = math.dist(sp["origin"], cfg["zfight_focus"]) if cfg["zfight_focus"] else 99999.0
        wall_decal_sample.append((focus_dist, h16, mname, sp, gi))
    wall_decal_sample.sort(key=lambda x: x[0])

    for focus_dist, h16, mname, sp, gi in wall_decal_sample:
        vpk_mdl = sp["model"] + "_c"
        # Check if ALL decal material slots use csgo_static_overlay.vfx (proper depth-biased overlay)
        vmat_refs = [r for r in rerl_by_vpk_entry.get(vpk_mdl, []) if r.endswith(".vmat")]
        uses_overlay_vfx = bool(vmat_refs) and all(
            (vmat_parsed.get(r + "_c") or {}).get("shader") == "csgo_static_overlay.vfx"
            for r in vmat_refs
        )
        if uses_overlay_vfx and vpk_mdl not in opaque_decal_vmdls:
            continue
        # Otherwise verify geometry has >= 0.20u clearance from solid walls (no 0.0u coplanar wall Z-fighting!)
        pos = sp["origin"]
        R = qangle_mat(*sp["angles"])
        scl = sp["scales"]
        mn, mx = gi["cs2_min"], gi["cs2_max"]
        lc = (0.5 * (mn[0] + mx[0]), 0.5 * (mn[1] + mx[1]), 0.5 * (mn[2] + mx[2]))
        wp_center = xform_pt(lc, pos, R, scl)
        gx, gy, gz = int(wp_center[0] // 256.0), int(wp_center[1] // 256.0), int(wp_center[2] // 256.0)
        min_d = 999.0
        for idx_p in prop_grid.get((gx, gy, gz), []) + large_solid_props:
            wh16, wpos, wR, wscl, wmin, wmax = prop_world_aabbs[idx_p]
            if (wp_center[0] < wmin[0] - 2.0 or wp_center[0] > wmax[0] + 2.0 or
                wp_center[1] < wmin[1] - 2.0 or wp_center[1] > wmax[1] + 2.0 or
                wp_center[2] < wmin[2] - 2.0 or wp_center[2] > wmax[2] + 2.0):
                continue
            wgi = get_glb_info(wh16, load_tris=True)
            if not wgi:
                continue
            wverts = wgi["verts_cs2"]
            for a, b, c in wgi["tri_indices"]:
                va = xform_pt(wverts[a], wpos, wR, wscl)
                vb = xform_pt(wverts[b], wpos, wR, wscl)
                vc = xform_pt(wverts[c], wpos, wR, wscl)
                if (max(va[0], vb[0], vc[0]) < wp_center[0] - 2.0 or min(va[0], vb[0], vc[0]) > wp_center[0] + 2.0 or
                    max(va[1], vb[1], vc[1]) < wp_center[1] - 2.0 or min(va[1], vb[1], vc[1]) > wp_center[1] + 2.0 or
                    max(va[2], vb[2], vc[2]) < wp_center[2] - 2.0 or min(va[2], vb[2], vc[2]) > wp_center[2] + 2.0):
                    continue
                d = math.sqrt(point_tri_dist_sq(wp_center, va, vb, vc))
                if d < min_d:
                    min_d = d
                if min_d < 0.15:
                    break
            if min_d < 0.15:
                break
        if min_d < 0.15:
            zfight_pairs.append((mname, round(min_d, 3), [round(x, 1) for x in wp_center]))
            if focus_dist <= 2500.0:
                zfight_focus_hits.append((mname, round(min_d, 3), [round(x, 1) for x in wp_center]))

    g4_checks.append({
        "name": "decal_material_isolation_and_no_zfight",
        "ok": (len(shared_arch_converted) == 0) and (len(opaque_wall_decal_mats) == 0) and (len(zfight_pairs) == 0),
        "detail": (
            f"shared_arch_converted={len(shared_arch_converted)}, opaque_wall_decal_mats={len(opaque_wall_decal_mats)}, "
            f"coplanar_wall_zfight_pairs={len(zfight_pairs)} (focus_hits={len(zfight_focus_hits)})"
            + (f" samples={zfight_pairs[:3]}" if zfight_pairs else "")
        ),
    })

    # 4d. Overlay g_tColor VTEX alpha channel validation (must not be RGB-only DXT1)
    ALPHA_CAPABLE_VTEX_FORMATS = {
        "VTEX_FORMAT_BC7",
        "VTEX_FORMAT_DXT5",
        "VTEX_FORMAT_BGRA8888",
        "VTEX_FORMAT_RGBA8888",
        "VTEX_FORMAT_RGBA16161616",
        "VTEX_FORMAT_RGBA16161616F",
        "VTEX_FORMAT_RGBA32323232F",
    }
    vtex_blocks = run_s2v_block(vpk_path, f"materials/{prefix}/", "DATA", ext_filter="vtex_c", timeout=300)
    overlay_vmats_checked = 0
    overlay_alpha_failures = []
    for vk, vp in sorted(vmat_parsed.items()):
        if not vk.startswith(f"materials/{prefix}/mat_") or vp.get("shader") != "csgo_static_overlay.vfx":
            continue
        opac = float(vp["floats"].get("g_flOpacityScale", 0.0) or 0.0)
        if opac <= 0.01:
            continue
        overlay_vmats_checked += 1
        tcol = str(vp["texs"].get("g_tColor") or "").strip().lower().replace("\\", "/")
        if not tcol:
            overlay_alpha_failures.append((vk, "missing_g_tColor"))
            continue
        tkey = tcol if tcol.endswith(".vtex_c") else (tcol + "_c")
        if tkey not in vpk_idx:
            if tkey not in csgo_keys and tkey not in core_keys:
                overlay_alpha_failures.append((vk, f"missing_vtex:{tkey}"))
            continue
        tdata = vtex_blocks.get(tkey)
        if tdata is None:
            tdata = run_s2v_block(vpk_path, tkey, "DATA").get(tkey, "")
        m_fmt = re.search(r"Format\s*=\s*\d+\s*\(([^)]+)\)", tdata or "")
        fmt_name = m_fmt.group(1).strip() if m_fmt else "UNKNOWN"
        m_refl = re.search(r"Reflectivity\s*=\s*\(\s*[^,]+,\s*[^,]+,\s*[^,]+,\s*([+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)\s*\)", tdata or "")
        refl_a = float(m_refl.group(1)) if m_refl else None
        if fmt_name not in ALPHA_CAPABLE_VTEX_FORMATS or refl_a is None or refl_a >= 0.995:
            overlay_alpha_failures.append((vk, tkey, fmt_name, f"refl_a={refl_a}"))

    g4_checks.append({
        "name": "overlay_alpha_channel_valid",
        "ok": (overlay_vmats_checked > 0) and (len(overlay_alpha_failures) == 0),
        "detail": (
            f"checked={overlay_vmats_checked} opaque/translucent overlays, non_alpha_failures={len(overlay_alpha_failures)}"
            + (f" (samples: {overlay_alpha_failures[:5]})" if overlay_alpha_failures else "")
        ),
    })

    rec.record("Gate 4", "Bug 3 (Duplicates & Coplanar Decals)", all(c["ok"] for c in g4_checks), g4_checks,
               f"dups={extra_dup_rows}, ev_ov={static_vs_ev_overlaps}+{cross_ev_overlaps}, opaque_decals={len(opaque_wall_decal_mats)}, zfight={len(zfight_pairs)}, overlay_bad={len(overlay_alpha_failures)}")

    # -----------------------------------------------------------------------
    # GATE 5: Bug 4 (Doors)
    # -----------------------------------------------------------------------
    g5_checks = []
    door_cat_p = root / "extracted" / "door_bp_catalog.json"
    door_man_p = root / "extracted" / "door_models_manifest.json"
    has_door_files = door_cat_p.is_file() and door_man_p.is_file()
    g5_checks.append({
        "name": "door_catalog_and_manifest_exist",
        "ok": has_door_files,
        "detail": f"door_bp_catalog={door_cat_p.is_file()}, door_models_manifest={door_man_p.is_file()}",
    })

    doors_ents = [e for e in vents_entities if e.get("classname") == "prop_door_rotating"]
    bad_hardcoded = [e for e in doors_ents if str(e.get("model", "")).lower().replace("\\", "/") == cfg["hardcoded_bad_door"]]
    non_door_dir = [e for e in doors_ents if not str(e.get("model", "")).lower().replace("\\", "/").startswith(cfg["door_prefix"])]
    missing_door_in_vpk = [
        e for e in doors_ents
        if (str(e.get("model", "")).lower().replace("\\", "/") + "_c") not in vpk_idx
    ]

    # Check if hardcoded door mesh was actually genuine in door_bp_catalog
    genuine_bad_door_count = 0
    door_cat = []
    door_man = {}
    if has_door_files:
        door_cat = json.loads(door_cat_p.read_text(encoding="utf-8-sig"))
        door_man = json.loads(door_man_p.read_text(encoding="utf-8-sig"))
        bad_h16 = Path(cfg["hardcoded_bad_door"]).stem[2:]
        for dc in door_cat:
            for comp in dc.get("components", []):
                if comp.get("role") == "leaf":
                    info = mi.get(comp.get("mesh", ""))
                    if info and info["hash"] == bad_h16:
                        genuine_bad_door_count += 1

    g5_checks.append({
        "name": "doors_use_authentic_catalog_models",
        "ok": (
            has_door_files
            and len(doors_ents) == cfg["expected_door_count"]
            and len(non_door_dir) == 0
            and len(missing_door_in_vpk) == 0
            and (len(bad_hardcoded) <= genuine_bad_door_count)
        ),
        "detail": (
            f"prop_door_rotating={len(doors_ents)} (expect {cfg['expected_door_count']}), "
            f"hardcoded_bad={len(bad_hardcoded)} (ue_genuine={genuine_bad_door_count}), "
            f"outside_door_dir={len(non_door_dir)}, missing_in_vpk={len(missing_door_in_vpk)}"
        ),
    })

    # Duplicate static door leaves overlapping prop_door_rotating
    door_positions = [parse_vec_floats(e.get("origin", [0, 0, 0])) for e in doors_ents]
    static_door_leaves = []
    for sp in vmap_static_props:
        mstem = Path(sp["model"]).stem
        if not mstem.startswith("m_"):
            continue
        h16 = mstem[2:].split("_ov_")[0]
        minfo = mi_by_hash.get(h16)
        nm_lo = (minfo["name"] if minfo else "").lower()
        if "door" in nm_lo and "frame" not in nm_lo and "handle" not in nm_lo and "decal" not in nm_lo:
            pos = sp["origin"]
            if any(math.dist(pos, dp) < 48.0 for dp in door_positions):
                static_door_leaves.append((minfo["name"], [round(x, 1) for x in pos]))
    g5_checks.append({
        "name": "zero_duplicate_static_door_leaves",
        "ok": len(static_door_leaves) == 0,
        "detail": f"overlapping static door leaves={len(static_door_leaves)}" + (f" ({static_door_leaves[:3]})" if static_door_leaves else ""),
    })

    # Local hinge at (0,0,Z) & world origin/yaw flushness against door_bp_catalog
    door_mdat_blocks = run_s2v_block_list(vpk_path, cfg["door_prefix"], "MDAT", ext_filter="vmdl_c") if door_vpk_entries else {}
    hinge_errors = []
    for dk, btxts in door_mdat_blocks.items():
        mn_all = [1e9, 1e9, 1e9]
        mx_all = [-1e9, -1e9, -1e9]
        for btxt in btxts:
            mkv = parse_kv3_text(btxt) or {}
            for so in mkv.get("m_sceneObjects", []):
                mn = so.get("m_vMinBounds")
                mx = so.get("m_vMaxBounds")
                if mn and mx:
                    for k in range(3):
                        mn_all[k] = min(mn_all[k], float(mn[k]))
                        mx_all[k] = max(mx_all[k], float(mx[k]))
        if mx_all[0] > mn_all[0]:
            # Hinge sits on X=0 or Y=0 edge: either min_x or max_x within 3.0u of 0 and Y centered within 5.0u (or vice versa)
            x_hinge_ok = (min(abs(mn_all[0]), abs(mx_all[0])) <= 3.0) and (abs(0.5 * (mn_all[1] + mx_all[1])) <= 5.0)
            y_hinge_ok = (min(abs(mn_all[1]), abs(mx_all[1])) <= 3.0) and (abs(0.5 * (mn_all[0] + mx_all[0])) <= 5.0)
            if not (x_hinge_ok or y_hinge_ok):
                hinge_errors.append((dk, mn_all, mx_all))

    flush_errors = []
    ox, oy, oz = cfg["origin_offset"]
    if has_door_files and doors_ents:
        # Match each prop_door_rotating to nearest catalog leaf/frame entry and check <=2.0u / <=2 deg
        for de in doors_ents:
            dpos = parse_vec_floats(de.get("origin", [0, 0, 0]))
            dang = parse_vec_floats(de.get("angles", [0, 0, 0]))
            best_d = 1e9
            best_entry = None
            for dc in door_cat:
                rp = dc.get("root_pos")
                if not rp:
                    continue
                # Convert UE root_pos -> CS2 rough pos for matching
                cp = (rp[0] * 0.36 + ox, -rp[1] * 0.36 + oy, rp[2] * 0.36 + oz)
                dd = math.dist(dpos, cp)
                if dd < best_d:
                    best_d = dd
                    best_entry = dc
            # Check manifest world transform if catalog provides world_pos/hinge
            if best_entry and best_d > 120.0:
                flush_errors.append((de.get("targetname"), round(best_d, 2), "no_catalog_match_within_120u"))
            elif best_entry:
                # Check if catalog leaf has expected_cs2_hinge_pos / frame opening check
                for comp in best_entry.get("components", []):
                    if comp.get("role") == "leaf":
                        wp = comp.get("world_pos") or best_entry.get("root_pos")
                        wr = comp.get("world_rot") or best_entry.get("root_rot", [0.0, 0.0, 0.0])
                        ws = [float(x) for x in (comp.get("world_scale") or [1.0, 1.0, 1.0])]
                        if wp and wr:
                            info = mi.get(comp.get("mesh", ""))
                            ov_h = [((mm.get(m) or {}).get("hash") or "") for m in (comp.get("overrideMats") or [])]
                            mkey = f"{info['hash']}|" + ",".join(ov_h) if info else ""
                            ment = door_man.get(mkey) or (door_man.get(f"{info['hash']}|") if info else None)
                            if not ment:
                                flush_errors.append((de.get("targetname"), "missing_door_manifest_entry", mkey))
                            else:
                                hoff = ment.get("hinge_offset_cs2", [0.0, 0.0, 0.0])
                                hoff_scaled = (float(hoff[0]) * ws[0], float(hoff[1]) * ws[1], float(hoff[2]) * ws[2])
                                ydelta = float(ment.get("hinge_yaw_delta_deg", 0.0))
                                # Leaf CS2 pos & ang
                                lc_pos = (wp[0] * 0.36 + ox, -wp[1] * 0.36 + oy, wp[2] * 0.36 + oz)
                                lc_pitch = -float(wr[0])
                                lc_yaw = -float(wr[1])
                                lc_roll = float(wr[2])
                                R_l = qangle_mat(lc_pitch, lc_yaw, lc_roll)
                                exp_pos = xform_pt(hoff_scaled, lc_pos, R_l, (1.0, 1.0, 1.0))
                                exp_yaw = lc_yaw + ydelta
                                perr = math.dist(dpos, exp_pos)
                                yerr = angle_diff_deg(dang[1], exp_yaw)
                                if perr > 2.0 or yerr > 2.0:
                                    flush_errors.append((de.get("targetname"), round(perr, 2), round(yerr, 2)))
                        break

    g5_checks.append({
        "name": "door_hinge_pivot_and_flushness",
        "ok": has_door_files and (len(hinge_errors) == 0) and (len(flush_errors) == 0) and (len(door_vpk_entries) > 0),
        "detail": f"hinge_errors={len(hinge_errors)}, flush_errors={len(flush_errors)}" + (
            f" (hinge={hinge_errors[:2]}, flush={flush_errors[:3]})" if (hinge_errors or flush_errors) else ""
        ),
    })

    rec.record("Gate 5", "Bug 4 (Doors)", all(c["ok"] for c in g5_checks), g5_checks,
               f"doors={len(doors_ents)}, bad_hardcoded={len(bad_hardcoded)}, hinge_err={len(hinge_errors)}, flush_err={len(flush_errors)}")

    # -----------------------------------------------------------------------
    # GATE 6: Bug 5 (VRAD3 Lightmap UV2 / Atlas Budget & Axis Parity)
    # -----------------------------------------------------------------------
    g6_checks = []
    baked_non_terrain_props = [
        p for p in vmap_static_props
        if p["bakelighting"] == "1" and f"/{prefix}_terrain/" not in p["model"]
    ]
    baked_models_set = sorted({p["model"] + "_c" for p in baked_non_terrain_props})

    # Compute total baked triangles
    baked_tris = 0
    for p in baked_non_terrain_props:
        st = Path(p["model"]).stem
        h16 = st[2:].split("_ov_")[0] if st.startswith("m_") else ""
        minfo = mi_by_hash.get(h16)
        if minfo:
            baked_tris += int(minfo.get("lod0Tris", 0))

    # Extract baked .vmdl_c from VPK to temp dir & run resourceinfo.exe -b MVTX on 100% of them!
    mvtx_missing_uv1 = []
    mvtx_checked = 0
    mvtx_extract_missing = []
    if baked_models_set:
        tmp_dir = Path(tempfile.mkdtemp(prefix=f"verify_mvtx_{map_key}_"))
        try:
            extracted_paths = []
            with open(vpk_path, "rb") as vf:
                for vk in baked_models_set:
                    if vk not in vpk_idx:
                        mvtx_extract_missing.append(vk)
                        continue
                    out_f = tmp_dir / Path(vk).name
                    out_f.write_bytes(read_vpk_entry_bytes(vf, vpk_idx[vk]))
                    extracted_paths.append((vk, out_f))

            def check_mvtx(item):
                vk, fp = item
                res = subprocess.run(
                    [str(RESOURCEINFO), "-game", str(CS_DIR / "game" / "csgo"), "-i", str(fp), "-b", "MVTX"],
                    capture_output=True, text=True, timeout=30,
                )
                txt_lo = res.stdout.lower()
                has_uv0 = (res.returncode == 0) and ("texcoord0" in txt_lo)
                has_uv1 = (res.returncode == 0) and ("texcoord1" in txt_lo)
                return vk, res.returncode, has_uv0, has_uv1

            workers = min(12, max(4, os.cpu_count() or 8))
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                for vk, rc, has_uv0, has_uv1 in ex.map(check_mvtx, extracted_paths):
                    mvtx_checked += 1
                    if rc != 0 or not (has_uv0 and has_uv1):
                        mvtx_missing_uv1.append((vk, rc, has_uv0, has_uv1))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # Also explicitly report key shells (Laundryroom / WestBuildingShell)
    key_shell_status = []
    for kpat in cfg["key_baked_shells"]:
        matching_hashes = [h for h, info in mi_by_hash.items() if kpat in info["name"].lower()]
        baked_match = [vk for vk in baked_models_set if any(f"m_{h}" in vk for h in matching_hashes)]
        bad_match = [vk for vk, _rc, _, _ in mvtx_missing_uv1 if vk in baked_match]
        key_shell_status.append(f"{kpat}: {len(baked_match)}/{len(matching_hashes)} baked, {len(bad_match)} missing TEXCOORD1")

    g6_checks.append({
        "name": "mvtx_texcoord0_and_texcoord1",
        "ok": (mvtx_checked > 0) and (len(mvtx_missing_uv1) == 0) and (len(mvtx_extract_missing) == 0),
        "detail": f"checked={mvtx_checked}/{len(baked_models_set)} baked models, missing_TEXCOORD1={len(mvtx_missing_uv1)} ({'; '.join(key_shell_status)})" + (
            f" samples={mvtx_missing_uv1[:4]}" if mvtx_missing_uv1 else ""
        ),
    })

    # Axis / winding parity audit (MDAT vs GLB CS2 bounds <= 0.5u)
    mdat_blocks = run_s2v_block_list(vpk_path, f"models/{prefix}/", "MDAT", ext_filter="vmdl_c", timeout=300)
    bounds_mismatches = []
    bounds_checked = 0
    for vk in baked_models_set:
        mtxts = mdat_blocks.get(vk)
        if not mtxts:
            continue
        st = Path(vk).stem
        h16 = st[2:].split("_ov_")[0]
        minfo = mi_by_hash.get(h16)
        if minfo and minfo["name"].lower() in CLIP_MESH_NAMES:
            continue  # world-clipped meshes intentionally differ from unclipped GLB bounds
        gi = get_glb_info(h16, load_tris=False)
        if not gi or not gi["cs2_min"]:
            continue
        mn_all = [1e18, 1e18, 1e18]
        mx_all = [-1e18, -1e18, -1e18]
        for mtxt in mtxts:
            mkv = parse_kv3_text(mtxt) or {}
            for so in mkv.get("m_sceneObjects", []):
                mn = so.get("m_vMinBounds")
                mx = so.get("m_vMaxBounds")
                if mn and mx:
                    for k in range(3):
                        mn_all[k] = min(mn_all[k], float(mn[k]))
                        mx_all[k] = max(mx_all[k], float(mx[k]))
        if mx_all[0] > mn_all[0]:
            bounds_checked += 1
            max_err = max(
                max(abs(mn_all[k] - gi["cs2_min"][k]) for k in range(3)),
                max(abs(mx_all[k] - gi["cs2_max"][k]) for k in range(3)),
            )
            if max_err > 0.5:
                bounds_mismatches.append((vk, round(max_err, 2)))

    g6_checks.append({
        "name": "mdat_glb_bounds_parity",
        "ok": (bounds_checked > 0) and (len(bounds_mismatches) == 0),
        "detail": f"checked={bounds_checked}, >0.5u_mismatches={len(bounds_mismatches)}" + (
            f" ({bounds_mismatches[:4]})" if bounds_mismatches else ""
        ),
    })

    # Lightmap atlas budget & lightmap_queries == 0 & 4096x4096 lightmaps
    lq_ent = ws_ent.get("lightmap_queries", None)
    lq_ok = (lq_ent is False or str(lq_ent) == "0") and (str(vmap_worldspawn.get("lightmap_queries", "0")) == "0" if vmap_worldspawn else True)

    irr_ok = False
    dbg_ok = False
    irr_dim = "missing"
    dbg_dim = "missing"
    if irr_key in vpk_idx:
        ib = run_s2v_block(vpk_path, irr_key, "DATA").get(irr_key, "")
        mw = re.search(r"Width\s*=\s*(\d+)", ib)
        mh = re.search(r"Height\s*=\s*(\d+)", ib)
        if mw and mh:
            irr_dim = f"{mw.group(1)}x{mh.group(1)}"
            irr_ok = (int(mw.group(1)) == 4096 and int(mh.group(1)) == 4096)
    if dbg_chart_key in vpk_idx:
        db = run_s2v_block(vpk_path, dbg_chart_key, "DATA").get(dbg_chart_key, "")
        mw = re.search(r"Width\s*=\s*(\d+)", db)
        mh = re.search(r"Height\s*=\s*(\d+)", db)
        if mw and mh:
            dbg_dim = f"{mw.group(1)}x{mh.group(1)}"
            dbg_ok = (int(mw.group(1)) == 4096 and int(mh.group(1)) == 4096)

    budget_ok = (len(baked_non_terrain_props) <= 2000) and (baked_tris <= 4_500_000)
    g6_checks.append({
        "name": "lightmap_budget_queries_and_4k_atlases",
        "ok": budget_ok and lq_ok and irr_ok and dbg_ok,
        "detail": (
            f"baked_props={len(baked_non_terrain_props)} (<=2000), baked_tris={baked_tris:,} (<=4.5M), "
            f"lightmap_queries={lq_ent}, irradiance={irr_dim}, debug_chart={dbg_dim}"
        ),
    })

    rec.record("Gate 6", "Bug 5 (VRAD3 Lightmap UV2 / Budget / Parity)", all(c["ok"] for c in g6_checks), g6_checks,
               f"missing_uv1={len(mvtx_missing_uv1)}/{mvtx_checked}, bounds_err={len(bounds_mismatches)}, baked={len(baked_non_terrain_props)}")

    # -----------------------------------------------------------------------
    # GATE 7 (Optional): Deploy SHA256 Parity, Git Sync & Headless 27016 RCON
    # -----------------------------------------------------------------------
    if check_deploy or check_rcon:
        g7_checks = []
        if check_deploy:
            dev_vpk = DEV_SERVER_DIR / "latest-20261104" / f"{map_name}.vpk"
            cli_vpk = CLIENT_MAPS_DIR / f"{map_name}.vpk"
            h_out = sha256_file(vpk_path)
            h_dev = sha256_file(dev_vpk) if dev_vpk.is_file() else "MISSING"
            h_cli = sha256_file(cli_vpk) if cli_vpk.is_file() else "MISSING"
            g7_checks.append({
                "name": "vpk_sha256_parity",
                "ok": (h_out == h_dev == h_cli),
                "detail": f"out={h_out[:12]}, dev27016={h_dev[:12]}, client={h_cli[:12]}",
            })

            # ItemSpawner.dll & dam_event_states.json parity
            dll_built_10 = RAID_REPO / "plugins" / "ItemSpawner" / "bin" / "Release" / "net10.0" / "ItemSpawner.dll"
            dll_built_8 = RAID_REPO / "plugins" / "ItemSpawner" / "bin" / "Release" / "net8.0" / "ItemSpawner.dll"
            dll_built = dll_built_10 if dll_built_10.is_file() else dll_built_8
            dll_dev = DEV_SERVER_DIR / "addons-safe7" / "counterstrikesharp" / "plugins" / "ItemSpawner" / "ItemSpawner.dll"
            hd_b = sha256_file(dll_built) if dll_built.is_file() else "MISSING"
            hd_d = sha256_file(dll_dev) if dll_dev.is_file() else "MISSING"
            g7_checks.append({
                "name": "itemspawner_dll_parity",
                "ok": (hd_b != "MISSING") and (hd_b == hd_d),
                "detail": f"built={hd_b[:12]}, dev={hd_d[:12]}",
            })

            if map_key == "zerodam":
                ev_src = root / "gameplay" / "dam_event_states.json"
                ev_dev = DEV_SERVER_DIR / "itemspawner" / "dam_event_states.json"
                he_s = sha256_file(ev_src) if ev_src.is_file() else "MISSING"
                he_d = sha256_file(ev_dev) if ev_dev.is_file() else "MISSING"
                g7_checks.append({
                    "name": "dam_event_states_parity",
                    "ok": (he_s != "MISSING") and (he_s == he_d),
                    "detail": f"src={he_s[:12]}, dev={he_d[:12]}",
                })

            # Git mirror parity
            mirror_files = ["build_materials.py", "build_models_and_terrain.py", "build_vmap_and_gameplay.py", cfg["pack_script"], "tool/Program.cs"]
            mirror_mismatches = []
            for mf in mirror_files:
                p_live = root / mf
                p_git = cfg["git_dir"] / mf
                if not p_live.is_file() or not p_git.is_file() or sha256_file(p_live) != sha256_file(p_git):
                    mirror_mismatches.append(mf)
            g7_checks.append({
                "name": "git_mirror_sha256_parity",
                "ok": len(mirror_mismatches) == 0,
                "detail": f"mismatches={len(mirror_mismatches)}" + (f" ({mirror_mismatches})" if mirror_mismatches else ""),
            })

        if check_rcon:
            assert RCON_DEV_PY.is_file(), f"Missing {RCON_DEV_PY}"
            import time
            r_cl = subprocess.run([sys.executable, str(RCON_DEV_PY), f"changelevel {map_name}"], capture_output=True, text=True, timeout=20)
            time.sleep(6)
            elapsed = 6
            loaded_ok = False
            while elapsed <= 24:
                r_st = subprocess.run([sys.executable, str(RCON_DEV_PY), "status"], capture_output=True, text=True, timeout=20)
                if r_st.returncode == 0 and map_name in r_st.stdout:
                    loaded_ok = True
                    break
                if elapsed >= 24:
                    break
                time.sleep(2)
                elapsed += 2
            g7_checks.append({
                "name": "rcon_27016_changelevel_status",
                "ok": loaded_ok,
                "detail": f"changelevel_rc={r_cl.returncode}, status_has_map={loaded_ok}, wait_s={elapsed}",
            })

        rec.record("Gate 7", "Deploy Parity & 27016 RCON", all(c["ok"] for c in g7_checks), g7_checks,
                   f"checks={len(g7_checks)}")

    all_passed = all(g["passed"] for g in rec.gates)
    return {"map": map_key, "vpk": str(vpk_path), "passed": all_passed, "gates": rec.gates}


def main():
    ap = argparse.ArgumentParser(description="Verify Zero Dam & Tide Prison fixes against SPEC.md §4 Acceptance Gates")
    ap.add_argument("--map", choices=["zerodam", "tideprison", "both"], default="both")
    ap.add_argument("--vpk-zerodam", default=str(MAP_CFGS["zerodam"]["root"] / "out" / "kobosh_dfcs_zerodam.vpk"))
    ap.add_argument("--vpk-tideprison", default=str(MAP_CFGS["tideprison"]["root"] / "out" / "kobosh_dfcs_tideprison.vpk"))
    ap.add_argument("--check-deploy", action="store_true", help="Run Gate 7 SHA256 deploy & git mirror parity checks")
    ap.add_argument("--check-rcon", action="store_true", help="Run Gate 7 headless 27016 dev RCON changelevel check (never touches 27015)")
    ap.add_argument("--json-report", default=None, help="Optional path to write structured JSON verification report")
    args = ap.parse_args()

    targets = ["zerodam", "tideprison"] if args.map == "both" else [args.map]
    vpk_overrides = {"zerodam": Path(args.vpk_zerodam), "tideprison": Path(args.vpk_tideprison)}

    results = []
    for mk in targets:
        print(f"\n==================== VERIFYING {mk.upper()} ====================", flush=True)
        res = verify_map(mk, vpk_overrides[mk], args.check_deploy, args.check_rcon)
        results.append(res)

    if args.json_report:
        Path(args.json_report).write_text(json.dumps(results, indent=2), encoding="utf-8")

    overall = all(r["passed"] for r in results)
    print(f"\nOVERALL RESULT: {'PASS' if overall else 'FAIL'}", flush=True)
    sys.exit(0 if overall else 1)


if __name__ == "__main__":
    main()
