import argparse
import collections
import copy
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

import numpy as np
from PIL import Image
from srctools.dmx import Attribute, Element, ValueType

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT = Path(r"F:\dfcs\df-zerodam-20261208")
ASSETS = ROOT / "assets"
EXTRACTED = ROOT / "extracted"
CONTENT = ROOT / "content" / "zerodam"
GAME = ROOT / "game" / "zerodam"
TEMPLATE_VMAP = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\template.vmap")
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC_EXE = CS / "game" / "bin" / "win64" / "resourcecompiler.exe"
S2V_EXE = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe")


def load_or_compute_model_diags() -> dict[str, float]:
    """Load cached MDAT bounding diagonals for compiled models, or compute via Source2Viewer-CLI."""
    cache_path = ASSETS / "model_diags.json"
    mdl_dir = GAME / "models" / "df_zd"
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

MAP_NAME = "kobosh_dfcs_zerodam"
SCALE = 0.36
OX, OY, OZ = -129600.0, -275760.0, 6120.0
MAX_COORD = 15950.0
CONTAINER_RULES_PATH = Path(r"F:\dfcs\df-containers-20261204\container_orientation_rules.json")


def in_bounds_cs2(pos) -> bool:
    return max(abs(float(pos[0])), abs(float(pos[1])), abs(float(pos[2]))) <= MAX_COORD

# Verified MapInfoConfig_Dam.uasset world bounds for MS23_Dam_4K_Mip1.png
RADAR_CX, RADAR_CY = 358155.7, -750191.75
RADAR_EX_X, RADAR_EX_Y = 81086.305, 80988.5
RADAR_X0, RADAR_X_SPAN = RADAR_CX - RADAR_EX_X, 2.0 * RADAR_EX_X
RADAR_Y0, RADAR_Y_SPAN = RADAR_CY - RADAR_EX_Y, 2.0 * RADAR_EX_Y

NON_SOLID_KEYWORDS = (
    "decal", "rebar", "decor_grass", "litter", "papers", "bullet",
    "trafficcone", "macadam", "weathercloth", "watermesh", "generateriver",
    "water_surface", "puddle", "cobweb", "graffiti", "poster", "sticker",
    "fogbox",
)

# Map Delta Force Zero Dam container BP types -> our 47 animated container IDs (now includes bags, nests, stashes!)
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
    "bp_interact_welllid_c": "wilderness_crate",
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


def is_solid_placement(mesh_name: str, layer: str, col_enabled: str | None, col_profile: str | None) -> bool:
    low = mesh_name.lower()
    if any(k in low for k in NON_SOLID_KEYWORDS):
        return False
    if col_enabled and "NoCollision" in col_enabled:
        return False
    if col_profile and col_profile == "NoCollision":
        return False
    if layer in ("Decorations_SQ", "Decorations_SSQ", "tree", "bush"):
        return False
    return True


def load_or_compute_model_aabbs() -> dict[str, list[list[float]]]:
    """Load cached local CS2 [min_xyz, max_xyz] from m_<h16>.obj files (invalidated by mtime)."""
    cache_path = ASSETS / "model_aabbs.json"
    cached = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    mdl_root = CONTENT / "models" / "df_zd"
    updated = False
    out: dict[str, list[list[float]]] = {}
    for hdir in mdl_root.iterdir():
        if not hdir.is_dir():
            continue
        h16 = hdir.name
        obj_p = hdir / f"m_{h16}.obj"
        if not obj_p.is_file():
            continue
        mt = round(obj_p.stat().st_mtime, 3)
        prev = cached.get(h16)
        if prev and prev.get("mt") == mt:
            out[h16] = prev["aabb"]
            continue
        mn = [1e18, 1e18, 1e18]
        mx = [-1e18, -1e18, -1e18]
        with open(obj_p, "r", encoding="ascii", errors="ignore") as f:
            for ln in f:
                if ln.startswith("v "):
                    p = ln.split()
                    # ModelDoc OBJ (ox, oy, oz) -> CS2 local (oz, ox, oy)
                    cx, cy, cz = float(p[3]), float(p[1]), float(p[2])
                    if cx < mn[0]: mn[0] = cx
                    if cy < mn[1]: mn[1] = cy
                    if cz < mn[2]: mn[2] = cz
                    if cx > mx[0]: mx[0] = cx
                    if cy > mx[1]: mx[1] = cy
                    if cz > mx[2]: mx[2] = cz
        if mn[0] < 1e17:
            aabb = [[round(mn[0], 3), round(mn[1], 3), round(mn[2], 3)], [round(mx[0], 3), round(mx[1], 3), round(mx[2], 3)]]
            out[h16] = aabb
            cached[h16] = {"mt": mt, "aabb": aabb}
            updated = True
    if updated or not cache_path.is_file():
        cache_path.write_text(json.dumps(cached), encoding="utf-8")
    return out


def cs2_qangle_mat(pitch_deg: float, yaw_deg: float, roll_deg: float) -> np.ndarray:
    sp, cp = math.sin(math.radians(pitch_deg)), math.cos(math.radians(pitch_deg))
    sy, cy = math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg))
    sr, cr = math.sin(math.radians(roll_deg)), math.cos(math.radians(roll_deg))
    rz = np.array([[cy, -sy, 0.0], [sy, cy, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    ry = np.array([[cp, 0.0, sp], [0.0, 1.0, 0.0], [-sp, 0.0, cp]], dtype=np.float64)
    rx = np.array([[1.0, 0.0, 0.0], [0.0, cr, -sr], [0.0, sr, cr]], dtype=np.float64)
    return rz @ ry @ rx


def rotated_aabb_in_bounds(aabb: list[list[float]] | None, pos, ang, scl, lim: float = 15950.0) -> bool:
    if aabb is None:
        return in_bounds_cs2(pos)
    mn, mx = aabb
    corners = np.array(
        [[x * scl[0], y * scl[1], z * scl[2]] for x in (mn[0], mx[0]) for y in (mn[1], mx[1]) for z in (mn[2], mx[2])],
        dtype=np.float64,
    )
    R = cs2_qangle_mat(ang[0], ang[1], ang[2])
    wpts = corners @ R.T + np.asarray(pos, dtype=np.float64)
    wmn = wpts.min(axis=0)
    wmx = wpts.max(axis=0)
    return max(abs(float(wmn[0])), abs(float(wmx[0])), abs(float(wmn[1])), abs(float(wmx[1])), abs(float(wmn[2])), abs(float(wmx[2]))) <= lim


def rotated_verts_in_bounds(h16: str, aabb: list[list[float]] | None, pos, ang, scl, lim: float = 15950.0) -> bool:
    if rotated_aabb_in_bounds(aabb, pos, ang, scl, lim):
        return True
    obj_p = CONTENT / "models" / "df_zd" / h16 / f"m_{h16}.obj"
    if not obj_p.is_file():
        return False
    pts = []
    with open(obj_p, "r", encoding="ascii", errors="ignore") as f:
        for ln in f:
            if ln.startswith("v "):
                p = ln.split()
                pts.append([float(p[3]) * scl[0], float(p[1]) * scl[1], float(p[2]) * scl[2]])
    if not pts:
        return True
    R = cs2_qangle_mat(ang[0], ang[1], ang[2])
    wpts = np.asarray(pts, dtype=np.float64) @ R.T + np.asarray(pos, dtype=np.float64)
    wmn = wpts.min(axis=0)
    wmx = wpts.max(axis=0)
    return max(abs(float(wmn[0])), abs(float(wmx[0])), abs(float(wmn[1])), abs(float(wmx[1])), abs(float(wmn[2])), abs(float(wmx[2]))) <= (lim + 0.05)


def build_radar(no_compile: bool = False):
    """Build pixel-accurate 1024x1024 CS2 radar texture (.vtex_c) and overview .txt from MapInfoConfig_Dam."""
    radar_src = EXTRACTED / "radar_raw" / "Dam" / "MS23_Dam_4K_Mip1.png"
    ov_img_dir = CONTENT / "panorama" / "images" / "overheadmaps"
    ov_txt_dir = GAME / "resource" / "overviews"
    ov_img_dir.mkdir(parents=True, exist_ok=True)
    ov_txt_dir.mkdir(parents=True, exist_ok=True)

    # Playable Zero Dam CS2 radar window: X in [-16000..+16000], Y in [-14000..+18000] (32000 square -> scale=31.25)
    # Wait: check exact UE coverage of playable Zero Dam:
    #   CS2 X=[-16000..+16000] -> UE X=[315555.6 .. 404444.4] (well inside [277069..439242]!)
    #   CS2 Y=[+18000..-14000] -> UE Y=[-816000.0 .. -727111.1] (well inside [-831180..-669203]!)
    pos_x, pos_y, span = -16000.0, 18000.0, 32000.0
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

    env = os.environ.copy()
    for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
        p = ROOT / "env" / k
        p.mkdir(parents=True, exist_ok=True)
        env[k] = str(p)
    if not no_compile:
        subprocess.run([str(RC_EXE), "-game", str(GAME), "-nop4", "-f", str(vtex_src)], env=env, check=True)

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
    print(f"Built & compiled calibrated Zero Dam radar (pos_x={pos_x}, pos_y={pos_y}, scale={scale:.2f})", flush=True)


def extract_unique_ziplines():
    """Extract deduplicated Zero Dam zipline (A, B) endpoint pairs in CS2 coordinates."""
    zpath = EXTRACTED / "zipline_details.json"
    if not zpath.exists():
        return []
    zdata = json.loads(zpath.read_text(encoding="utf-8"))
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
    """Export Zero Dam spawns, extractions, containers, loose loot points, and ziplines in exact CS2 coordinates."""
    spawns = []
    extractions = []
    containers = []

    seen_spawn = set()
    seen_exit = []
    seen_cnt = set()

    def _ue_rot_mat(pitch_deg: float, yaw_deg: float, roll_deg: float) -> np.ndarray:
        sp, cp = math.sin(math.radians(pitch_deg)), math.cos(math.radians(pitch_deg))
        sy, cy = math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg))
        sr, cr = math.sin(math.radians(roll_deg)), math.cos(math.radians(roll_deg))
        # Column-vector UE4 rotation matrix (columns = Forward X, Right Y, Up Z)
        return np.array([
            [cp * cy, sr * sp * cy - cr * sy, -(cr * sp * cy + sr * sy)],
            [cp * sy, sr * sp * sy + cr * cy, cy * sr - cr * sp * sy],
            [sp,      -sr * cp,               cr * cp],
        ], dtype=np.float64)

    def _cs2_qangle_mat(pitch_deg: float, yaw_deg: float, roll_deg: float) -> np.ndarray:
        sp, cp = math.sin(math.radians(pitch_deg)), math.cos(math.radians(pitch_deg))
        sy, cy = math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg))
        sr, cr = math.sin(math.radians(roll_deg)), math.cos(math.radians(roll_deg))
        rz = np.array([[cy, -sy, 0.0], [sy, cy, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        ry = np.array([[cp, 0.0, sp], [0.0, 1.0, 0.0], [-sp, 0.0, cp]], dtype=np.float64)
        rx = np.array([[1.0, 0.0, 0.0], [0.0, cr, -sr], [0.0, sr, cr]], dtype=np.float64)
        return rz @ ry @ rx

    def _mat_to_cs2_qangle(R: np.ndarray):
        s_neg = max(-1.0, min(1.0, float(-R[2, 0])))
        pitch = math.degrees(math.asin(s_neg))
        if abs(float(R[2, 0])) < 0.9999:
            yaw = math.degrees(math.atan2(float(R[1, 0]), float(R[0, 0])))
            roll = math.degrees(math.atan2(float(R[2, 1]), float(R[2, 2])))
        else:
            yaw = math.degrees(math.atan2(float(-R[0, 1]), float(R[1, 1])))
            roll = 0.0
        return pitch, yaw, roll

    # Load M5 container_orientation_rules.json + fallback container_bp_offsets.json
    c_rules_data = json.loads(CONTAINER_RULES_PATH.read_text(encoding="utf-8")) if CONTAINER_RULES_PATH.is_file() else {}
    bp_overrides = {k.lower(): v for k, v in (c_rules_data.get("bp_component_overrides") or {}).items()}
    cid_rules = c_rules_data.get("container_rules") or {}

    bp_off_path = EXTRACTED / "container_bp_offsets.json"
    bp_mesh_off = {}
    if bp_off_path.exists():
        for bp_name, bp_info in json.loads(bp_off_path.read_text(encoding="utf-8")).items():
            for comp in bp_info.get("comps") or []:
                if "SkeletalMesh" in comp.get("type", "") and comp.get("mesh"):
                    bp_mesh_off[bp_name.lower()] = (comp.get("loc") or [0.0, 0.0, 0.0], comp.get("rot") or [0.0, 0.0, 0.0])
                    break

    rz_180 = _cs2_qangle_mat(0.0, 180.0, 0.0)

    for ln in open(EXTRACTED / "all_gameplay_actors.jsonl", encoding="utf-8"):
        d = json.loads(ln)
        t = d["type"]
        tl = t.lower()
        pos = ue_to_cs2_pos(d["pos"])
        ang = ue_to_cs2_ang(d["rot"])
        key = (round(pos[0], 0), round(pos[1], 0), round(pos[2], 0))

        if t == "PlayerStart":
            if key not in seen_spawn and in_bounds_cs2([pos[0], pos[1], pos[2] + 16.0]):
                seen_spawn.add(key)
                spawns.append({"name": d["name"], "pos": pos, "yaw": ang[1], "tag": str(d.get("props", {}).get("PlayerStartTag", ""))})
        elif any(k in tl for k in ("playerexit", "solsluiceevacuation", "exitpayment")):
            if in_bounds_cs2(pos) and not any(math.dist(pos, e["pos"]) < 180.0 for e in seen_exit):
                kind = "pay" if "payment" in tl else ("sluice" if "sluice" in tl else "normal")
                ex_obj = {"name": d["name"], "type": t, "kind": kind, "pos": pos, "yaw": ang[1]}
                seen_exit.append(ex_obj)
                extractions.append(ex_obj)
        elif tl in BP_TO_CONTAINER_ID or tl in bp_overrides:
            if key not in seen_cnt:
                cid = (bp_overrides[tl].get("container_id") if tl in bp_overrides else None) or BP_TO_CONTAINER_ID[tl]
                if tl in bp_overrides:
                    rloc = list(bp_overrides[tl].get("rloc") or [0.0, 0.0, 0.0])
                    rrot = list(bp_overrides[tl].get("rrot") or [0.0, 0.0, 0.0])
                elif tl in bp_mesh_off:
                    rloc, rrot = list(bp_mesh_off[tl][0]), list(bp_mesh_off[tl][1])
                else:
                    rloc, rrot = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]

                # Militarybox7/8 base crate StaticMesh (SM_Generic_Militarybox_01/02) is absent from df_zd; zero rloc.z so container rests on floor
                if tl in ("bp_interactorcontainer_militarybox7_c", "bp_interactorcontainer_militarybox8_c"):
                    rloc[2] = 0.0

                pa, ya, ra = float(d["rot"][0]), float(d["rot"][1]), float(d["rot"][2])
                pc, yc, rc = float(rrot[0]), float(rrot[1]), float(rrot[2])

                world_pos_ue = np.asarray(d["pos"], dtype=np.float64) + _ue_rot_mat(pa, ya, ra) @ np.asarray(rloc, dtype=np.float64)
                c_pos = ue_to_cs2_pos(world_pos_ue)

                R_cs2 = _cs2_qangle_mat(-pa, -ya, ra) @ _cs2_qangle_mat(-pc, -yc, rc) @ rz_180
                cp_deg, cy_deg, cr_deg = _mat_to_cs2_qangle(R_cs2)

                rule = cid_rules.get(cid) or {}
                clamp_upright = bool(rule.get("clamp_upright", True))
                max_tilt = float(rule.get("max_tilt_deg", 0.0))
                if clamp_upright or max(abs(cp_deg), abs(cr_deg)) > max_tilt:
                    cp_deg = 0.0
                    cr_deg = 0.0
                    if abs(float(R_cs2[2, 0])) > 0.98:
                        cy_deg = (-ya - yc + 180.0) % 360.0
                    else:
                        cy_deg = math.degrees(math.atan2(float(R_cs2[1, 0]), float(R_cs2[0, 0]))) % 360.0
                else:
                    cp_deg = cp_deg % 360.0
                    cy_deg = cy_deg % 360.0
                    cr_deg = cr_deg % 360.0

                z_off = float(rule.get("z_offset", 0.0))
                if z_off != 0.0:
                    c_pos[2] = round(c_pos[2] + z_off, 3)

                c_ang = [round(cp_deg, 3) % 360.0, round(cy_deg, 3) % 360.0, round(cr_deg, 3) % 360.0]
                if in_bounds_cs2(c_pos):
                    seen_cnt.add(key)
                    containers.append({
                        "id": cid,
                        "bp": t,
                        "name": d["name"],
                        "pos": c_pos,
                        "ang": c_ang,
                    })

    # Space out 32 distinct squad spawns across Zero Dam (>= 500 CS2 units apart!)
    spaced_spawns = []
    for sp in spawns:
        if all(math.dist(sp["pos"], s["pos"]) >= 500.0 for s in spaced_spawns):
            spaced_spawns.append(sp)
            if len(spaced_spawns) >= 32:
                break
    if len(spaced_spawns) < 16:
        spaced_spawns = spawns[::max(1, len(spawns) // 32)][:32]

    # Generate authentic Zero Dam loose loot points cleanly offset beside containers & inside POIs
    # Exact MDAT local bounds (min_xyz, max_xyz) for animated df_containers models
    CONTAINER_LOCAL_BOUNDS = {
        "ammo_crate": ([-18.39, -14.78, 0.0], [18.39, 14.78, 14.4]),
        "aviation_crate": ([-28.79, -32.5, 0.28], [54.46, 34.36, 71.73]),
        "bird_nest": ([-17.24, -12.45, -1.22], [12.7, 14.18, 10.41]),
        "briefcase": ([-18.0, -12.47, 0.0], [18.0, 12.84, 7.39]),
        "clothing": ([-12.65, -11.37, -0.15], [12.2, 11.51, 4.21]),
        "computer_case": ([-5.4, -10.13, 0.13], [5.4, 10.26, 21.73]),
        "drawer_cabinet": ([-14.04, -11.07, 0.03], [14.04, 2.81, 43.05]),
        "dumpster": ([-31.27, -50.46, -0.19], [32.17, 51.08, 69.3]),
        "event_crate": ([-10.86, -5.36, 0.12], [10.86, 10.08, 17.13]),
        "express_box": ([-13.41, -11.81, 0.02], [11.87, 11.8, 27.62]),
        "flight_case": ([-21.78, -14.74, 0.0], [21.78, 14.81, 28.97]),
        "fridge": ([-13.71, -12.11, 0.01], [10.68, 33.72, 66.27]),
        "gold_coin_pile": ([-11.9, -12.87, -0.56], [11.01, 9.18, 8.61]),
        "hacker_laptop": ([-9.47, -8.27, 0.0], [9.47, 5.85, 12.53]),
        "hanging_coat": ([-9.32, -2.14, 0.02], [9.38, 2.15, 29.81]),
        "hazmat_suit": ([-10.93, -7.52, 0.12], [10.8, 11.24, 64.75]),
        "heavy_backpack": ([-9.62, -13.44, 0.03], [9.62, 9.4, 40.68]),
        "insulated_med_box": ([-9.7, -12.03, -0.03], [9.85, 12.03, 18.11]),
        "lab_coat": ([-10.66, -4.1, -23.1], [10.8, 3.7, 23.05]),
        "laptop_bag": ([-5.72, -4.57, 0.02], [5.99, 4.4, 19.41]),
        "large_weapon_crate": ([-23.04, -15.65, 0.0], [23.04, 15.12, 34.28]),
        "luxury_suitcase": ([-12.15, -8.55, 0.19], [11.38, 8.55, 37.89]),
        "medical_kit": ([-13.15, -9.21, 0.0], [13.15, 9.21, 16.24]),
        "med_supply_pile": ([-49.86, -36.91, 0.0], [49.85, 36.91, 64.0]),
        "metal_crate": ([-25.51, -34.85, 0.0], [25.51, 6.05, 41.85]),
        "military_med_bag": ([-2.95, -3.9, 0.01], [4.74, 4.09, 2.75]),
        "office_box": ([-6.16, -7.04, 0.0], [6.16, 7.04, 10.9]),
        "operational_bag": ([-18.57, -8.89, -0.09], [18.08, 9.21, 19.65]),
        "paper_box": ([-8.1, -8.1, 0.0], [8.1, 8.11, 17.31]),
        "personal_locker": ([-15.72, -16.83, -0.85], [15.72, 17.47, 89.87]),
        "plastic_crate": ([-13.09, -9.0, 0.01], [12.81, 9.0, 11.06]),
        "radioactive_crate": ([-33.72, -26.5, 0.0], [33.38, 26.19, 48.49]),
        "safe_box": ([-15.24, -19.7, 0.0], [15.24, 19.69, 42.7]),
        "safe_code": ([-15.2, -19.7, 0.0], [15.2, 19.69, 42.7]),
        "server_rack": ([-13.63, -18.55, 0.17], [13.63, 19.02, 101.41]),
        "shielding_box": ([-8.05, -8.51, 0.01], [9.14, 8.51, 23.51]),
        "small_safe": ([-9.03, -7.94, 0.14], [9.03, 7.79, 10.95]),
        "suitcase": ([-12.3, -9.7, -0.24], [12.3, 10.33, 8.55]),
        "tactical_supply_box": ([-10.86, -5.36, 0.12], [10.86, 10.08, 17.13]),
        "toilet_stash": ([-9.52, -17.25, 0.0], [9.52, 17.25, 43.52]),
        "tool_cabinet": ([-21.54, -20.11, 0.06], [20.41, 14.73, 50.48]),
        "tool_cabinet_b": ([-20.39, -11.76, -0.22], [20.39, 11.76, 43.51]),
        "trash_can": ([-6.93, -7.21, -9.04], [6.93, 7.21, 9.05]),
        "travel_bag": ([-0.93, -4.13, -0.26], [1.81, 3.71, 6.27]),
        "vending_machine": ([-22.5, -15.3, 0.0], [22.5, 15.3, 67.29]),
        "waste_container": ([-85.76, -60.25, 0.05], [85.76, 60.25, 119.54]),
        "wilderness_crate": ([-18.39, -14.78, 0.0], [18.39, 14.78, 14.4]),
    }
    cont_rot_mats = [_cs2_qangle_mat(c["ang"][0], c["ang"][1], c["ang"][2]) for c in containers]
    cont_pos_arrs = [np.asarray(c["pos"], dtype=np.float64) for c in containers]

    def pt_hits_any_container(pt_xyz, margin: float = 4.0) -> bool:
        p = np.asarray(pt_xyz, dtype=np.float64)
        for j, cj in enumerate(containers):
            dp = p - cont_pos_arrs[j]
            if float(np.dot(dp, dp)) > 220.0 * 220.0:
                continue
            loc = cont_rot_mats[j].T @ dp
            mn, mx = CONTAINER_LOCAL_BOUNDS.get(cj["id"], ([-24.0, -24.0, 0.0], [24.0, 24.0, 48.0]))
            if (
                mn[0] - margin <= loc[0] <= mx[0] + margin
                and mn[1] - margin <= loc[1] <= mx[1] + margin
                and mn[2] - margin <= loc[2] <= mx[2] + margin
            ):
                return True
        return False

    def pick_clear_loot_pos(c, front_offset: float, front_ext: float, side_ext: float, top_z_ext: float):
        base_yaw = (c["ang"][1] + front_offset) % 360.0
        base_dist = max(38.0, front_ext + 18.0)
        if c["id"] in ("personal_locker", "server_rack"):
            base_dist = max(46.0, base_dist)
        cands = [
            (base_yaw, base_dist, 6.0),
            (base_yaw, base_dist + 22.0, 6.0),
            ((base_yaw + 90.0) % 360.0, max(38.0, side_ext + 20.0), 6.0),
            ((base_yaw - 90.0) % 360.0, max(38.0, side_ext + 20.0), 6.0),
            (base_yaw, 0.0, top_z_ext + 6.0),
            ((base_yaw + 180.0) % 360.0, base_dist, 6.0),
        ]
        for cyaw, cdist, czoff in cands:
            rad = math.radians(cyaw)
            px = round(max(-MAX_COORD, min(MAX_COORD, c["pos"][0] + math.cos(rad) * cdist)), 2)
            py = round(max(-MAX_COORD, min(MAX_COORD, c["pos"][1] + math.sin(rad) * cdist)), 2)
            pz = round(max(-MAX_COORD, min(MAX_COORD, c["pos"][2] + czoff)), 2)
            if not pt_hits_any_container([px, py, pz], margin=4.0):
                return [px, py, pz], round(cyaw, 3)
        # Fallback: directly above container top
        return [round(c["pos"][0], 2), round(c["pos"][1], 2), round(max(-MAX_COORD, min(MAX_COORD, c["pos"][2] + top_z_ext + 8.0)), 2)], round(base_yaw, 3)

    loose_loot = {"hoa": [], "red": [], "safe": [], "gen": []}
    for ci, c in enumerate(containers):
        cid = c["id"]
        mn, mx = CONTAINER_LOCAL_BOUNDS.get(cid, ([-24.0, -24.0, 0.0], [24.0, 24.0, 48.0]))
        if cid in ("drawer_cabinet", "tool_cabinet"):
            front_offset = 90.0
            front_ext = mx[1]
            side_ext = max(abs(mn[0]), abs(mx[0]))
        elif cid == "medical_kit":
            front_offset = -90.0
            front_ext = -mn[1]
            side_ext = max(abs(mn[0]), abs(mx[0]))
        else:
            front_offset = 0.0
            front_ext = mx[0]
            side_ext = max(abs(mn[1]), abs(mx[1]))

        lpos, loot_yaw = pick_clear_loot_pos(c, front_offset, front_ext, side_ext, mx[2])
        pt = {"pos": lpos, "yaw": loot_yaw, "label": f"zd_{cid}_{ci}"}
        if cid == "safe_code":
            loose_loot["safe"].append(pt)
            if len(loose_loot["hoa"]) < 8:
                # Offset secondary HOA spot laterally from lpos and check against all container OBBs
                hoa_pos = None
                for dyaw in (90.0, -90.0, 0.0):
                    hrad = math.radians((loot_yaw + dyaw) % 360.0)
                    cand_h = [
                        round(max(-MAX_COORD, min(MAX_COORD, lpos[0] + math.cos(hrad) * 20.0)), 2),
                        round(max(-MAX_COORD, min(MAX_COORD, lpos[1] + math.sin(hrad) * 20.0)), 2),
                        lpos[2],
                    ]
                    if not pt_hits_any_container(cand_h, margin=4.0):
                        hoa_pos = cand_h
                        break
                if hoa_pos is None:
                    hoa_pos = [round(c["pos"][0], 2), round(c["pos"][1], 2), round(c["pos"][2] + mx[2] + 8.0, 2)]
                loose_loot["hoa"].append({"pos": hoa_pos, "yaw": loot_yaw, "label": f"zd_hoa_{ci}"})
        elif cid in HIGH_VALUE_CONTAINERS:
            if len(loose_loot["hoa"]) < 8 and cid in ("server_rack", "aviation_crate"):
                loose_loot["hoa"].append(pt)
            else:
                loose_loot["red"].append(pt)
        else:
            loose_loot["gen"].append(pt)

    obb_loot_hits = [pt["label"] for tier in loose_loot.values() for pt in tier if pt_hits_any_container(pt["pos"], margin=2.0)]
    assert len(obb_loot_hits) == 0, f"df_loot_* landed inside container OBBs: {obb_loot_hits}"

    ziplines = extract_unique_ziplines()

    gp_dir = ROOT / "gameplay"
    gp_dir.mkdir(parents=True, exist_ok=True)
    (gp_dir / "zerodam_spawns.json").write_text(json.dumps(spaced_spawns, indent=2), encoding="utf-8")
    (gp_dir / "zerodam_extractions.json").write_text(json.dumps(extractions, indent=2), encoding="utf-8")
    (gp_dir / "zerodam_containers.json").write_text(json.dumps(containers, indent=2), encoding="utf-8")
    (gp_dir / "zerodam_loose_loot.json").write_text(json.dumps(loose_loot, indent=2), encoding="utf-8")
    (gp_dir / "zerodam_ziplines.json").write_text(json.dumps(ziplines, indent=2), encoding="utf-8")
    print(
        f"Exported Zero Dam gameplay specs: spawns={len(spaced_spawns)} (from {len(spawns)}), "
        f"extractions={len(extractions)}, containers={len(containers)}, "
        f"loose_loot={{hoa:{len(loose_loot['hoa'])}, red:{len(loose_loot['red'])}, safe:{len(loose_loot['safe'])}, gen:{len(loose_loot['gen'])}}}, "
        f"ziplines={len(ziplines)}",
        flush=True,
    )
    return spaced_spawns, extractions, containers, loose_loot, ziplines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-compile", action="store_true", help="Write .vpost/.vtex/.obj/.vmdl/.vmap without invoking resourcecompiler.exe")
    args = ap.parse_args()

    t0 = time.time()
    build_radar(no_compile=args.no_compile)
    spawns, extractions, containers, loose_loot, ziplines = export_gameplay_specs()

    # Load compiled VMDLs + override map
    mi = json.loads((ASSETS / "mesh_index.json").read_text(encoding="utf-8"))
    mm = json.loads((ASSETS / "materials_meta.json").read_text(encoding="utf-8"))
    mat_hash_by_path = {mp: info["hash"] for mp, info in mm.items()}
    ov_map_path = EXTRACTED / "override_vmdl_map.json"
    ov_map = json.loads(ov_map_path.read_text(encoding="utf-8")) if ov_map_path.exists() else {}
    compiled_props = {p.name[:-7] for p in (GAME / "models" / "df_zd").glob("m_*.vmdl_c")}
    compiled_terrain = {p.name[:-7] for p in (GAME / "models" / "df_zd_terrain").glob("terrain_*.vmdl_c")}
    if args.no_compile:
        compiled_props |= {p.stem for p in (CONTENT / "models" / "df_zd").glob("m_*.vmdl")}
        compiled_terrain |= {p.stem for p in (CONTENT / "models" / "df_zd_terrain").glob("terrain_*.vmdl")}
    model_aabbs = load_or_compute_model_aabbs()
    print(f"Compiled assets ready: {len(compiled_props)} prop+override models, {len(compiled_terrain)} terrain chunks, aabbs={len(model_aabbs)}", flush=True)

    def resolve_model_rel(h16: str, override_mats) -> str:
        if override_mats and any(override_mats):
            ov_hashes = tuple((mat_hash_by_path.get(m, "") if m else "") for m in override_mats)
            key_str = f"{h16}|" + ",".join(ov_hashes)
            ov_rel = ov_map.get(key_str)
            if ov_rel:
                ov_stem = Path(ov_rel).stem
                if ov_stem in compiled_props:
                    return ov_rel
        return f"models/df_zd/m_{h16}.vmdl"

    # Partition placements: static VMAP (shared + underground + foliage + interactors) vs dynamic dam event
    static_props = []
    dam_event_states = {"without_event": [], "with_event": []}
    seen_static = set()
    ov_applied = 0
    oob_skipped = 0

    SKIP_NAME_SUBSTRS = ("fogbox", "sm_emissive_plane", "_collider")

    for ln in open(EXTRACTED / "placements.jsonl", encoding="utf-8"):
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
        if nm_lo in ("cube", "sm_m_building_industrial_dammain_01") or nm_lo.endswith("collider") or any(k in nm_lo for k in SKIP_NAME_SUBSTRS):
            continue

        pos = ue_to_cs2_pos(d["pos"])
        if abs(d["pos"][0]) < 1.0 and abs(d["pos"][1]) < 1.0:
            continue
        if "pcgmesh_decal" in nm_lo and max(abs(pos[0]), abs(pos[1])) > 15600.0:
            oob_skipped += 1
            continue
        # Strictly clamp ALL scopes (shared, underground, without_event, with_event, etc.) inside [-15950, +15950]!
        if not in_bounds_cs2(pos):
            oob_skipped += 1
            continue

        ang = ue_to_cs2_ang(d["rot"])
        scl = [round(float(s), 4) for s in d["scale"]]
        if any(abs(s) < 1e-4 or abs(s) > 20.0 for s in scl):
            continue
        if not rotated_verts_in_bounds(h16, model_aabbs.get(h16), pos, ang, scl, MAX_COORD):
            oob_skipped += 1
            continue
        solid = is_solid_placement(info["name"], d["layer"], d.get("colEnabled"), d.get("colProfile"))
        model_rel = resolve_model_rel(h16, d.get("overrideMats"))
        if "_ov_" in model_rel:
            ov_applied += 1

        if sc in ("without_event", "with_event"):
            dam_event_states[sc].append({
                "model": model_rel,
                "name": info["name"],
                "layer": d["layer"],
                "pos": pos,
                "ang": ang,
                "scale": scl,
                "solid": solid,
            })
        else:
            dedup_k = (Path(model_rel).stem, round(pos[0], 1), round(pos[1], 1), round(pos[2], 1), round(ang[1], 1))
            if dedup_k in seen_static:
                continue
            seen_static.add(dedup_k)
            static_props.append((model_rel, pos, ang, scl, solid, d["actor"], d["layer"], int(info.get("lod0Tris", 0)), info["name"]))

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
            if not in_bounds_cs2(pos):
                continue
            if layer == "Tree":
                pass
            elif layer == "DecorationFoliage":
                if not (-15950.0 <= pos[0] <= 15950.0 and -14000.0 <= pos[1] <= 15000.0):
                    continue
            else:
                # Playable Zero Dam bounds for Bushes & Grass
                if not (-15950.0 <= pos[0] <= 15500.0 and -13500.0 <= pos[1] <= 14500.0):
                    continue
                if layer == "Bushes" and "small_rock" in mname_lo:
                    # Thin 18k tiny 1000-tri pebbles (17M tris) to 1 in 5 while keeping 100% of real bushes!
                    pebble_seen += 1
                    if (pebble_seen % 5) != 0:
                        continue
                if layer == "Grass":
                    grass_seen += 1
                    # Keep ~18k lush grass clusters (1 in 6, 1.3x scale) -> 6x faster compile & 200+ FPS!
                    if (grass_seen % 6) != 0:
                        continue
                    scl = [round(s * 1.30, 4) for s in scl]
            ang = ue_to_cs2_ang(f["rot"])
            if not rotated_verts_in_bounds(info["hash"], model_aabbs.get(info["hash"]), pos, ang, scl, MAX_COORD):
                oob_skipped += 1
                continue
            mstem = f"m_{info['hash']}"
            dedup_k = (mstem, round(pos[0], 0), round(pos[1], 0), round(pos[2], 0), 0)
            if dedup_k in seen_static:
                continue
            seen_static.add(dedup_k)
            static_props.append((f"models/df_zd/{mstem}.vmdl", pos, ang, scl, False, layer, layer, int(info.get("lod0Tris", 0)), info["name"]))
            fol_added += 1
            fol_cat_counts[layer] += 1
        print(f"Loaded native foliage placements: {fol_added:,} {dict(fol_cat_counts)}", flush=True)
    else:
        fol_path = EXTRACTED / "foliage_placements.json"
        if fol_path.exists():
            for f in json.loads(fol_path.read_text(encoding="utf-8")):
                info = mi.get(f["mesh"])
                if not info or f"m_{info['hash']}" not in compiled_props:
                    continue
                pos = ue_to_cs2_pos(f["pos"])
                if not in_bounds_cs2(pos):
                    continue
                ang = ue_to_cs2_ang(f["rot"])
                scl = [round(float(s), 4) for s in f["scale"]]
                if any(abs(s) < 1e-3 or abs(s) > 20.0 for s in scl):
                    continue
                if not rotated_verts_in_bounds(info["hash"], model_aabbs.get(info["hash"]), pos, ang, scl, MAX_COORD):
                    oob_skipped += 1
                    continue
                mstem = f"m_{info['hash']}"
                dedup_k = (mstem, round(pos[0], 0), round(pos[1], 0), round(pos[2], 0), 0)
                if dedup_k in seen_static:
                    continue
                seen_static.add(dedup_k)
                static_props.append((f"models/df_zd/{mstem}.vmdl", pos, ang, scl, False, f["layer"], f["layer"], int(info.get("lod0Tris", 0)), info["name"]))
                fol_added += 1

    # Add extracted InterActor doors & vehicle glass panels (interactor_meshes.json)
    ia_added = 0
    ia_path = EXTRACTED / "interactor_meshes.json"
    if ia_path.exists():
        for ia in json.loads(ia_path.read_text(encoding="utf-8")):
            info = mi.get(ia["mesh"])
            if not info or f"m_{info['hash']}" not in compiled_props:
                continue
            pos = ue_to_cs2_pos(ia["pos"])
            if not in_bounds_cs2(pos):
                continue
            ang = ue_to_cs2_ang(ia["rot"])
            scl = [round(float(s), 4) for s in ia["scale"]]
            if any(abs(s) < 1e-4 or abs(s) > 20.0 for s in scl):
                continue
            if not rotated_verts_in_bounds(info["hash"], model_aabbs.get(info["hash"]), pos, ang, scl, MAX_COORD):
                oob_skipped += 1
                continue
            mstem = f"m_{info['hash']}"
            dedup_k = (mstem, round(pos[0], 1), round(pos[1], 1), round(pos[2], 1), round(ang[1], 1))
            if dedup_k in seen_static:
                continue
            seen_static.add(dedup_k)
            # Keep doors non-blocking so players can walk into buildings cleanly, glass solid/non-blocking!
            is_door = "door" in ia.get("actorType", "").lower() or "door" in info["name"].lower()
            static_props.append((f"models/df_zd/{mstem}.vmdl", pos, ang, scl, not is_door, ia["actor"], "InterActors", int(info.get("lod0Tris", 0)), info["name"]))
            ia_added += 1

    (ROOT / "gameplay" / "dam_event_states.json").write_text(json.dumps(dam_event_states, indent=2), encoding="utf-8")
    print(
        f"Partitioned placements: static={len(static_props):,} (overrides={ov_applied:,}, foliage={fol_added:,}, interactors={ia_added:,}, oob_skipped={oob_skipped:,}), "
        f"without_event={len(dam_event_states['without_event'])}, with_event={len(dam_event_states['with_event'])}",
        flush=True,
    )

    # Write and compile calibrated Zero Dam .vpost tonemapper asset (SPEC.md §3.1.5)
    vpost_src = CONTENT / "lighting" / "postprocessing" / "zerodam_postprocess.vpost"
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
        '\t\t\t\tm_flExposureBias = 0.0\n'
        '\t\t\t\tm_flShoulderStrength = 0.15\n'
        '\t\t\t\tm_flLinearStrength = 0.50\n'
        '\t\t\t\tm_flLinearAngle = 0.10\n'
        '\t\t\t\tm_flToeStrength = 0.18\n'
        '\t\t\t\tm_flToeNum = 0.02\n'
        '\t\t\t\tm_flToeDenom = 0.30\n'
        '\t\t\t\tm_flWhitePoint = 3.8\n'
        '\t\t\t\tm_flLuminanceSource = 0.0\n'
        '\t\t\t\tm_flExposureBiasShadows = 0.25\n'
        '\t\t\t\tm_flExposureBiasHighlights = 0.0\n'
        '\t\t\t\tm_flMinShadowLum = 0.0\n'
        '\t\t\t\tm_flMaxShadowLum = 0.0\n'
        '\t\t\t\tm_flMinHighlightLum = 0.0\n'
        '\t\t\t\tm_flMaxHighlightLum = 0.0\n'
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
        '\t\t\t\tm_flBloomStrength = 0.03\n'
        '\t\t\t\tm_flScreenBloomStrength = 1.0\n'
        '\t\t\t\tm_flBlurBloomStrength = 0.0\n'
        '\t\t\t\tm_flBloomThreshold = 1.15\n'
        '\t\t\t\tm_flBloomThresholdWidth = 1.0\n'
        '\t\t\t\tm_flSkyboxBloomStrength = 1.0\n'
        '\t\t\t\tm_flBloomStartValue = 1.0\n'
        '\t\t\t\tm_flComputeBloomStrength = 0.03\n'
        '\t\t\t\tm_flComputeBloomThreshold = 1.15\n'
        '\t\t\t\tm_flComputeBloomRadius = 0.6\n'
        '\t\t\t\tm_flBlurWeight = [ 0.2, 0.2, 0.2, 0.2, 0.2 ]\n'
        '\t\t\t\tm_vBlurTint = [ [ 1.0, 1.0, 1.0 ], [ 1.0, 1.0, 1.0 ], [ 1.0, 1.0, 1.0 ], [ 1.0, 1.0, 1.0 ], [ 1.0, 1.0, 1.0 ] ]\n'
        '\t\t\t}\n'
        '\t\t},\n'
        '\t]\n'
        '}\n',
        encoding="utf-8",
    )
    rc_env = os.environ.copy()
    for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
        p = ROOT / "env" / k
        p.mkdir(parents=True, exist_ok=True)
        rc_env[k] = str(p)
    if not args.no_compile:
        subprocess.run([str(RC_EXE), "-game", str(GAME), "-nop4", "-f", str(vpost_src)], env=rc_env, check=True)

    # Assemble CS2 VMAP from template.vmap with calibrated SPEC.md §3.1 lighting!
    root = parse_vmap(TEMPLATE_VMAP.read_text(encoding="utf-8"))
    world = root["world"].val_elem
    proto_prop = next(e for e in walk_dmx(root) if elem_cls(e) == "prop_static")

    spawn_proto_t = None
    spawn_proto_ct = None
    kept_ppv = False
    kept_outer_probe = False

    def strip_and_fix_lighting(e):
        nonlocal spawn_proto_t, spawn_proto_ct, kept_ppv, kept_outer_probe
        if "children" not in e:
            return
        keep = []
        for child in e["children"].iter_elem():
            c = elem_cls(child)
            if c == "info_player_terrorist" and spawn_proto_t is None:
                spawn_proto_t = copy.deepcopy(child)
            elif c == "info_player_counterterrorist" and spawn_proto_ct is None:
                spawn_proto_ct = copy.deepcopy(child)
            # Strip old template props, spawns, triggers, and fog volumes
            if c in (
                "prop_static", "prop_dynamic", "prop_dynamic_override", "prop_physics",
                "info_player_terrorist", "info_player_counterterrorist",
                "func_bomb_target", "func_buyzone", "light_omni2",
                "env_cubemap_fog", "env_gradient_fog",
            ):
                continue

            if c == "post_processing_volume":
                if kept_ppv:
                    continue
                kept_ppv = True
                child["origin"] = Attribute.vec3("origin", [0.0, 0.0, 0.0])
                child["angles"] = Attribute.angle("angles", [0.0, 0.0, 0.0])
                ep_pp = child["entity_properties"].val_elem
                for k, v in {
                    "targetname": "zd_master_postprocess",
                    "startdisabled": "0",
                    "master": "1",
                    "enableexposure": "1",
                    "minexposure": "0.85",
                    "maxexposure": "2.25",
                    "fadetime": "1.0",
                    "exposurespeedup": "1.5",
                    "exposurespeeddown": "1.0",
                    "exposurecompensation": "0.0",
                    "postprocessing": "lighting/postprocessing/zerodam_postprocess.vpost",
                }.items():
                    ep_pp[k] = v

            # Calibrated SPEC.md §3.1.1 Zero Dam light_environment
            if c == "light_environment":
                child["angles"] = Attribute.angle("angles", [48.32, 244.86, 0.0])
                ep_le = child["entity_properties"].val_elem
                for k, v in {
                    "brightness": "3.0",
                    "color": "255 247 236",
                    "bouncescale": "1.2",
                    "angulardiameter": "1.2",
                    "skytexturescale": "1.1",
                    "skybouncescale": "1.25",
                    "skyambientbounce": "145 148 155",
                    "skytexture": "df_v25_sky",
                    "directlight": "3",
                    "enabled": "1",
                    "castshadows": "1",
                }.items():
                    ep_le[k] = v

            # Calibrated env_sky
            if c == "env_sky":
                ep_sky = child["entity_properties"].val_elem
                ep_sky["targetname"] = "df_v25_sky"
                ep_sky["skyname"] = "materials/skybox/sky_de_nuke.vmat"
                ep_sky["brightnessscale"] = "1.0"

            # Outer playable fallback env_combined_light_probe_volume (zoned interior volumes added below!)
            if c == "env_combined_light_probe_volume":
                if kept_outer_probe:
                    continue
                kept_outer_probe = True
                child["origin"] = Attribute.vec3("origin", [0.0, 0.0, 500.0])
                ep_lp = child["entity_properties"].val_elem
                for k, v in {
                    "targetname": "zd_outer_probe",
                    "box_mins": "-15950 -15950 -2500",
                    "box_maxs": "15950 15950 4500",
                    "voxel_size": "108.0",
                    "flood_fill": "0",
                    "voxelize": "1",
                    "indoor_outdoor_level": "0",
                    "bakenearz": "2.0",
                    "bakefarz": "16384.0",
                    "edge_fade_dists": "64 64 32",
                }.items():
                    ep_lp[k] = v

            strip_and_fix_lighting(child)
            keep.append(child)
        e["children"] = Attribute.array("children", ValueType.ELEMENT, keep)

    strip_and_fix_lighting(world)
    next_id = 1 + max(e["nodeID"].val_int for e in walk_dmx(root) if "nodeID" in e)
    new_children = []
    idx_counter = 0

    def add_prop_static(model_rel, pos, ang, scl, solid, tag, bake_light=False, cast_shadow=True, fade_min=None, fade_max=None, in_cubemap=None):
        nonlocal idx_counter
        ep = Element("entity_properties", "EditGameClassProps", uuid.uuid5(uuid.NAMESPACE_URL, f"df-zerodam/prop/{idx_counter}/ep"))
        ep["classname"] = "prop_static"
        ep["model"] = model_rel
        ep["solid"] = "6" if solid else "0"
        ep["disableshadows"] = "0" if cast_shadow else "1"
        ep["baketoworld"] = "false"
        ep["bakelighting"] = "1" if bake_light else "0"
        ep["disablemerging"] = "true"
        ep["rendertocubemaps"] = "1" if (in_cubemap if in_cubemap is not None else solid) else "0"
        if fade_min is not None and fade_max is not None:
            ep["fademindist"] = str(fade_min)
            ep["fademaxdist"] = str(fade_max)
        e = Element("", "CMapEntity", uuid.uuid5(uuid.NAMESPACE_URL, f"df-zerodam/prop/{idx_counter}/e"))
        e["nodeID"] = next_id + idx_counter
        e["origin"] = Attribute.vec3("origin", pos)
        e["angles"] = Attribute.angle("angles", ang)
        e["scales"] = Attribute.vec3("scales", scl)
        e["children"] = Attribute.array("children", ValueType.ELEMENT, [])
        e["entity_properties"] = ep
        e["connectionsData"] = Attribute.array("connectionsData", ValueType.ELEMENT, [])
        new_children.append(e)
        idx_counter += 1

    def add_point_entity(classname: str, pos, ang, props_dict: dict, tag: str):
        nonlocal idx_counter
        ep = Element("entity_properties", "EditGameClassProps", uuid.uuid5(uuid.NAMESPACE_URL, f"df-zerodam/pt/{tag}/{idx_counter}/ep"))
        ep["classname"] = classname
        for k, v in props_dict.items():
            ep[k] = str(v)
        e = Element("", "CMapEntity", uuid.uuid5(uuid.NAMESPACE_URL, f"df-zerodam/pt/{tag}/{idx_counter}/e"))
        e["nodeID"] = next_id + idx_counter
        e["origin"] = Attribute.vec3("origin", pos)
        e["angles"] = Attribute.angle("angles", ang)
        e["scales"] = Attribute.vec3("scales", [1.0, 1.0, 1.0])
        e["children"] = Attribute.array("children", ValueType.ELEMENT, [])
        e["entity_properties"] = ep
        e["connectionsData"] = Attribute.array("connectionsData", ValueType.ELEMENT, [])
        new_children.append(e)
        idx_counter += 1

    # 1. Add all Zero Dam terrain chunks (lightmapped + shadows, clamped to +-15950!)
    ter_man = json.loads((EXTRACTED / "terrain_chunks_manifest.json").read_text(encoding="utf-8"))
    ter_added = 0
    for tc in ter_man:
        if tc["name"] in compiled_terrain and in_bounds_cs2(tc["origin"]):
            add_prop_static(tc["model"], tc["origin"], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], True, tc["name"], bake_light=True, cast_shadow=True, in_cubemap=True)
            ter_added += 1

    # 2. Add all Zero Dam static props, foliage & interactors (bakelighting="1" on diag >= 150u structural/building/rock/cliff props, sized <= 2040 MiB!)
    model_diags = load_or_compute_model_diags()
    NO_BAKE_KW = (
        "lamp", "chandelier", "coin", "tree", "bush", "grass", "hedge",
        "strelitzia", "datepalm", "door", "glass", "foliage",
    )
    STRUCT_SHELL_KW = (
        "building", "wall", "floor", "ceiling", "roof", "stair", "bridge", "dammain",
        "tunnel", "warehouse", "factory", "pavilion", "office", "substation", "cement",
        "barracks", "pillar", "arch", "corridor", "room", "hall", "gate", "platform",
        "shelter", "bunker", "cellar",
    )
    baked_prop_cnt = 0
    baked_ge150_cnt = 0
    struct_ge150_cnt = 0
    baked_tris = 0
    for model_rel, pos, ang, scl, solid, actor, layer, tris, mesh_name in static_props:
        mlo = mesh_name.lower()
        mstem = Path(model_rel).stem.lower()
        diag = model_diags.get(mstem, 0.0)
        is_structural = layer in ("BigMeshGroup", "MidMeshGroup", "Landmark", "LandmarkWater", "Default")
        is_decal_or_water = (layer == "WaterMesh") or any(k in mlo for k in NON_SOLID_KEYWORDS)
        if is_structural and diag >= 150.0 and "glass" not in mlo and "foliage" not in mlo:
            struct_ge150_cnt += 1
        is_arch_shell = (layer in ("Landmark", "LandmarkWater")) or (
            is_structural
            and diag >= 150.0
            and not is_decal_or_water
            and not any(k in mlo for k in NO_BAKE_KW)
            and ((tris <= 7000) or (tris <= 25000 and any(k in mlo for k in STRUCT_SHELL_KW)))
        )
        cast_shadow = (layer in ("BigMeshGroup", "MidMeshGroup", "Landmark", "LandmarkWater", "Default") and (tris <= 15000)) or (layer == "Tree" and (tris <= 8000))
        bake_light = is_arch_shell and in_bounds_cs2(pos)
        if bake_light:
            baked_prop_cnt += 1
            baked_tris += tris
            if diag >= 150.0:
                baked_ge150_cnt += 1
        fmin, fmax = (2400, 3400) if layer == "Grass" else (None, None)
        add_prop_static(model_rel, pos, ang, scl, solid, actor, bake_light=bake_light, cast_shadow=cast_shadow, fade_min=fmin, fade_max=fmax, in_cubemap=is_structural)
    print(f"Static props placed: {len(static_props):,} (bakelighting=1 total: {baked_prop_cnt:,}, diag>=150: {baked_ge150_cnt:,}/{struct_ge150_cnt:,} + {ter_added} terrain, baked_tris={baked_tris:,})", flush=True)

    # 3. Calibrated Zero Dam UE4 Local Lights + Emissive Fixtures (SPEC.md §2.2 & §2.3)
    lights_added = 0
    lights_path = EXTRACTED / "interior_lights.json"
    emissives_path = EXTRACTED / "zerodam_emissives.json"
    kept_light_records = []
    candidates = []

    if lights_path.exists():
        raw_lights = json.loads(lights_path.read_text(encoding="utf-8"))
        for lt in raw_lights:
            pos = list(lt.get("cs2_pos") or ue_to_cs2_pos(lt["pos"]))
            if not in_bounds_cs2(pos):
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
            src_rad_in = max(0.0, (float(lt.get("src_rad_cs2", 0.0)) / SCALE) * 0.3937)

            if "RectLight" in ltype:
                cls = "light_rect"
                K_type, L_min, L_max = 780.0, 240.0, 2600.0
                # Offset +6u off sconce/ceiling along forward vector
                pr, yr = math.radians(ang[0]), math.radians(ang[1])
                fwd = [math.cos(pr) * math.cos(yr), math.cos(pr) * math.sin(yr), -math.sin(pr)]
                pos = [
                    round(max(-MAX_COORD, min(MAX_COORD, pos[0] + fwd[0] * 6.0)), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, pos[1] + fwd[1] * 6.0)), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, pos[2] + fwd[2] * 6.0)), 3),
                ]
            elif "SpotLight" in ltype:
                if outer_cone >= 75.0:
                    cls = "light_omni2"
                    K_type, L_min, L_max = 680.0, 220.0, 2600.0
                    ang = [0.0, 0.0, 0.0]
                else:
                    cls = "light_barn"
                    K_type, L_min, L_max = 900.0, 260.0, 3600.0
                    # Housing-safe -6u Z offset for downward recessed ceiling downlights (pitch in [55..90])
                    fwd_z = -math.sin(math.radians(ang[0]))
                    if fwd_z <= -0.819:
                        pos[2] = round(max(-MAX_COORD, min(MAX_COORD, pos[2] - 6.0)), 3)
            else:
                cls = "light_omni2"
                K_type, L_min, L_max = 680.0, 220.0, 2600.0
                ang = [0.0, 0.0, 0.0]

            L_cs2 = max(L_min, min(L_max, K_type * ((L_ue / 8000.0) ** 0.45)))
            atten_ue = float(lt.get("atten_ue", lt.get("atten", 800.0)))
            rng = max(128.0, min(960.0, atten_ue * 0.3937))
            indirect = float(lt.get("indirect", 1.0))
            bscale = 0.0 if indirect == 0.0 else max(1.25, min(2.0, 1.25 + 0.40 * max(0.0, indirect - 1.0)))
            cast_sh = "2" if lt.get("cast_shadows", True) else "0"
            if cast_sh == "0" and cls == "light_omni2":
                pos[2] = round(max(-MAX_COORD, min(MAX_COORD, pos[2] - 4.0)), 3)

            c = lt.get("color", [255, 247, 236])
            cr, cg, cb = float(c[0]), float(c[1]), float(c[2])
            if lt.get("use_temp", False):
                kr, kg, kb = kelvin_to_rgb01(float(lt.get("temp", 6500.0)))
                cr, cg, cb = cr * kr, cg * kg, cb * kb
            cr_i = max(0, min(255, int(round(cr))))
            cg_i = max(0, min(255, int(round(cg))))
            cb_i = max(0, min(255, int(round(cb))))
            w_in = max(6.0, min(128.0, (float(lt.get("rect_w_cs2", 64.0 * SCALE)) / SCALE) * 0.3937))
            h_in = max(6.0, min(128.0, (float(lt.get("rect_h_cs2", 64.0 * SCALE)) / SCALE) * 0.3937))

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

    # 3a. Convert extracted emissive static mesh fixtures (zerodam_emissives.json) per SPEC.md §2.2
    emissive_converted = 0
    if emissives_path.exists():
        raw_em = json.loads(emissives_path.read_text(encoding="utf-8"))
        planar_items = []
        for em in raw_em:
            pos = list(em.get("cs2_pos") or ue_to_cs2_pos(em["ue_pos"]))
            if not in_bounds_cs2(pos):
                continue
            ang = list(em.get("cs2_ang") or ue_to_cs2_ang(em.get("ue_rot", [0.0, 0.0, 0.0])))
            scl = [float(s) for s in em.get("scale", [1.0, 1.0, 1.0])]
            mesh_lo = str(em.get("mesh", "")).lower()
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
                L_em = max(280.0, min(1400.0, base_lm * ((max(boost, 1.0) / 1000.0) ** 0.35)))
                is_horiz = abs(float(R_em[2, 2])) > 0.7
                off_vec = np.array([0.0, 0.0, -6.0]) if is_horiz else (R_em[:, 2] * 6.0)
                if "sm_emissive_cylinder" in mesh_lo and 180.0 * abs(scl[0]) > 120.0:
                    pts_off = [-45.0 * scl[0], 45.0 * scl[0]]
                    per_lm = max(280.0, round(L_em * 0.7, 1))
                else:
                    pts_off = [0.0]
                    per_lm = L_em
                for d_x in pts_off:
                    p_em = np.asarray(pos, dtype=np.float64) + R_em[:, 0] * d_x + off_vec
                    p_list = [round(max(-MAX_COORD, min(MAX_COORD, float(p_em[k]))), 3) for k in range(3)]
                    candidates.append({
                        "cls": "light_omni2", "pos": p_list, "ang": [0.0, 0.0, 0.0],
                        "lumens": per_lm, "L_min": 220.0, "L_max": 1400.0, "range": 384.0,
                        "bouncescale": 1.6, "castshadows": "0", "color": col,
                        "src_rad_in": 4.0, "w_in": 24.0, "h_in": 24.0,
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
            L_em = max(280.0, min(1400.0, base_lm * ((max(max_boost, 1.0) / 1000.0) ** 0.35) * area_factor))

            if abs(float(n_vec[2])) > 0.7:
                # Horizontal ceiling panel -> downward light_rect offset -6u Z
                p_list = [
                    round(max(-MAX_COORD, min(MAX_COORD, float(c_pos[0]))), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, float(c_pos[1]))), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, float(c_pos[2]) - 6.0)), 3),
                ]
                candidates.append({
                    "cls": "light_rect", "pos": p_list, "ang": [90.0, ref["ang"][1], 0.0],
                    "lumens": L_em, "L_min": 240.0, "L_max": 1400.0, "range": 420.0,
                    "bouncescale": 1.6, "castshadows": "0", "color": ref["color"],
                    "src_rad_in": 4.0, "w_in": w_in, "h_in": h_in,
                    "inner_cone": 0.0, "outer_cone": 44.0,
                    "is_emissive": True, "source_kind": "emissive_mesh",
                })
            else:
                # Vertical wall strip/panel -> omni fill at panel center (+6u clear) so light never shines into wall
                p_list = [
                    round(max(-MAX_COORD, min(MAX_COORD, float(c_pos[0]))), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, float(c_pos[1]))), 3),
                    round(max(-MAX_COORD, min(MAX_COORD, float(c_pos[2]))), 3),
                ]
                candidates.append({
                    "cls": "light_omni2", "pos": p_list, "ang": [0.0, 0.0, 0.0],
                    "lumens": L_em, "L_min": 220.0, "L_max": 1400.0, "range": 400.0,
                    "bouncescale": 1.6, "castshadows": "0", "color": ref["color"],
                    "src_rad_in": max(4.0, min(24.0, 0.25 * max(w_in, h_in))),
                    "w_in": w_in, "h_in": h_in,
                    "inner_cone": 0.0, "outer_cone": 44.0,
                    "is_emissive": True, "source_kind": "emissive_mesh",
                })
            emissive_converted += 1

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
            lt["lumens"] = max(lt["L_min"], lt["lumens"] / max(1.0, W_i ** 0.55))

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
                        deduped[j]["lumens"] = round(max(deduped[j]["L_min"], deduped[j]["lumens"] * scale_f), 1)
                    while len(nbrs) > 1 and sum(round(deduped[j]["lumens"], 1) for j in nbrs) > 5490.0:
                        weakest = min(nbrs, key=lambda j: (deduped[j]["lumens"], 0 if deduped[j]["castshadows"] == "0" else 1))
                        dropped.add(weakest)
                        nbrs.remove(weakest)
                    changed = True
            if not changed:
                break

        for i, lt in enumerate(deduped):
            lt["lumens"] = round(lt["lumens"], 1)
            lt["directlight"] = "1"

        # Assign directlight="3" (Baked + Dynamic, castshadows="0" on dynamic fills) on primary representative interior lights per 240u room cluster
        room_cells = collections.defaultdict(list)
        for i, lt in enumerate(deduped):
            if i in dropped:
                continue
            px, py, pz = lt["pos"]
            room_cells[(int(math.floor(px / 240.0)), int(math.floor(py / 240.0)), int(math.floor(pz / 180.0)))].append(i)
        dl3_count = 0
        for cell_idxs in room_cells.values():
            best_i = max(cell_idxs, key=lambda idx: (deduped[idx]["lumens"], 0 if deduped[idx]["is_emissive"] else 1))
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
                props["size_params"] = f"{max(lt['src_rad_in'], 2.0):.2f} 0.0 0.15"
            elif cls == "light_rect":
                props["shape"] = "0"
                props["size_params"] = f"{lt['w_in']:.2f} {lt['h_in']:.2f} 0.15"
            elif cls == "light_barn":
                soft_val = max(0.15, min(0.90, (lt["outer_cone"] - lt["inner_cone"]) / max(lt["outer_cone"], 1.0)))
                spread = max(0.04, min(0.85, lt["outer_cone"] / 90.0 * 0.5))
                props["luminaire_shape"] = "1"
                props["luminaire_size"] = f"{max(6.0, min(48.0, lt['src_rad_in'] * 2.0)):.2f}"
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

    # 3a. Zoned Interior env_combined_light_probe_volume Boxes (<= 119 interior + 1 outer <= 120, respecting CS2 128-LPV engine cap!)
    if kept_light_records:
        zone_bins = collections.defaultdict(list)
        for lt in kept_light_records:
            px, py, pz = lt["pos"]
            gx = int(math.floor(px / 1800.0))
            gy = int(math.floor(py / 1800.0))
            gz = int(math.floor(pz / 560.0))
            zone_bins[(gx, gy, gz)].append((px, py, pz))
        probe_boxes = []
        for (gx, gy, gz), pts in sorted(zone_bins.items()):
            if len(pts) < 2:
                continue
            x0 = max(-15900.0, min(p[0] for p in pts) - 240.0)
            x1 = min(15900.0, max(p[0] for p in pts) + 240.0)
            y0 = max(-15900.0, min(p[1] for p in pts) - 240.0)
            y1 = min(15900.0, max(p[1] for p in pts) + 240.0)
            z0 = max(-15900.0, min(p[2] for p in pts) - 180.0)
            z1 = min(15900.0, max(p[2] for p in pts) + 240.0)
            if (x1 - x0) < 512.0:
                mid = (x0 + x1) * 0.5; x0, x1 = mid - 256.0, mid + 256.0
            if (y1 - y0) < 512.0:
                mid = (y0 + y1) * 0.5; y0, y1 = mid - 256.0, mid + 256.0
            if (z1 - z0) < 384.0:
                mid = (z0 + z1) * 0.5; z0, z1 = mid - 192.0, mid + 192.0
            probe_boxes.append([x0, x1, y0, y1, z0, z1])

        # Greedily merge adjacent/Z-sharing interior boxes until <= 115 interior (<= 116 total <= 120 cap)
        MAX_INT_PROBES = 115
        while len(probe_boxes) > MAX_INT_PROBES:
            best_pair = None
            best_cost = 1e30
            n_pb = len(probe_boxes)
            for i in range(n_pb):
                ax0, ax1, ay0, ay1, az0, az1 = probe_boxes[i]
                va = (ax1 - ax0) * (ay1 - ay0) * (az1 - az0)
                for j in range(i + 1, n_pb):
                    bx0, bx1, by0, by1, bz0, bz1 = probe_boxes[j]
                    mx0, mx1 = min(ax0, bx0), max(ax1, bx1)
                    my0, my1 = min(ay0, by0), max(ay1, by1)
                    mz0, mz1 = min(az0, bz0), max(az1, bz1)
                    if (mx1 - mx0) > 2600.0 or (my1 - my0) > 2600.0 or (mz1 - mz0) > 960.0:
                        continue
                    z_gap = max(0.0, max(az0, bz0) - min(az1, bz1))
                    if z_gap > 160.0:
                        continue
                    xy_gap = math.hypot(max(0.0, max(ax0, bx0) - min(ax1, bx1)), max(0.0, max(ay0, by0) - min(ay1, by1)))
                    vb = (bx1 - bx0) * (by1 - by0) * (bz1 - bz0)
                    vm = (mx1 - mx0) * (my1 - my0) * (mz1 - mz0)
                    cost = (vm - (va + vb)) + (xy_gap * 1e4) + (z_gap * 5e4)
                    if cost < best_cost:
                        best_cost = cost
                        best_pair = (i, j, [mx0, mx1, my0, my1, mz0, mz1])
            if best_pair is None:
                break
            i, j, merged_b = best_pair
            probe_boxes[i] = merged_b
            probe_boxes.pop(j)

        probe_idx = 0
        for x0, x1, y0, y1, z0, z1 in probe_boxes:
            cx, cy, cz = round((x0 + x1) * 0.5, 1), round((y0 + y1) * 0.5, 1), round((z0 + z1) * 0.5, 1)
            hx = max(256.0, round((x1 - x0) * 0.5, 1))
            hy = max(256.0, round((y1 - y0) * 0.5, 1))
            hz = max(192.0, round((z1 - z0) * 0.5, 1))
            if max(abs(cx), abs(cy), abs(cz)) > MAX_COORD:
                continue
            vox = "32.0" if max(hx, hy) <= 640.0 else "48.0"
            add_point_entity(
                "env_combined_light_probe_volume",
                [cx, cy, cz],
                [0.0, 0.0, 0.0],
                {
                    "targetname": f"zd_interior_probe_{probe_idx}",
                    "startdisabled": "0",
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
                f"probe_int_{probe_idx}",
            )
            probe_idx += 1
        cov_lt = sum(
            1 for lt in kept_light_records
            if any(x0 <= lt["pos"][0] <= x1 and y0 <= lt["pos"][1] <= y1 and z0 <= lt["pos"][2] <= z1 for x0, x1, y0, y1, z0, z1 in probe_boxes)
        )
        assert probe_idx + 1 <= 120, f"LPV count {probe_idx + 1} exceeds 120 cap!"
        print(f"Placed {probe_idx} zoned interior env_combined_light_probe_volume boxes (total LPVs={probe_idx + 1}/120, light_cov={cov_lt}/{len(kept_light_records)}={100.0*cov_lt/len(kept_light_records):.1f}%, flood_fill=0, voxel_size=32..48)", flush=True)

    # 3b. Add interactive [E]-openable CS2 prop_door_rotating doors for Zero Dam BP_Interactor_RotateDoor* & KickDoor*!
    doors_added = 0
    door_model = "models/df_zd/m_cb13b1b66290835f.vmdl"  # SM_Small_Door_06 (hinge at X=0, leaf along -X, convex hull!)
    if "m_cb13b1b66290835f" in compiled_props:
        seen_doors = []
        for ln in open(EXTRACTED / "all_gameplay_actors.jsonl", encoding="utf-8"):
            d = json.loads(ln)
            tl = d["type"].lower()
            if not any(k in tl for k in ("rotatedoor", "kickdoor")):
                continue
            pos = ue_to_cs2_pos(d["pos"])
            if not in_bounds_cs2(pos):
                continue
            if any(math.dist(pos, p) < 28.0 for p in seen_doors):
                continue
            seen_doors.append(pos)
            ang = ue_to_cs2_ang(d["rot"])
            add_point_entity(
                "prop_door_rotating",
                pos,
                [0.0, ang[1], 0.0],
                {
                    "targetname": f"zd_door_{doors_added}",
                    "model": door_model,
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
            )
            doors_added += 1
    print(f"Added interactive prop_door_rotating doors: {doors_added}", flush=True)

    # 4. Add CS2 native spawns (16 CT + 16 T) so map loads cleanly even without plugins
    for si, sp in enumerate(spawns[:32]):
        proto_sp = spawn_proto_ct if (si % 2 == 0 and spawn_proto_ct is not None) else (spawn_proto_t or spawn_proto_ct)
        if proto_sp is None:
            continue
        e = copy.deepcopy(proto_sp)
        for j, node in enumerate(walk_dmx(e)):
            node.uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"df-zerodam/spawn/{si}/{j}")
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

    # 5e. Zipline Endpoints (df_zip_<id>_a & _b) + VISIBLE 3D STEEL CABLE & YELLOW ANCHOR MODELS (zip_01..zip_11)!
    zip_dir = CONTENT / "models" / "df_zd_ziplines"
    zip_dir.mkdir(parents=True, exist_ok=True)
    zip_mat_dir = CONTENT / "materials" / "df_zd"
    cable_vmat = zip_mat_dir / "mat_zipline_cable.vmat"
    anchor_vmat = zip_mat_dir / "mat_zipline_anchor.vmat"
    cable_vmat.write_text(
        'Layer0\n{\n\tshader "csgo_complex.vfx"\n\tg_vColorTint "[0.16 0.17 0.19 1.0]"\n'
        '\tTextureColor "materials/df_zd/shared/white.png"\n\tTextureNormal "materials/df_zd/shared/normal_flat.png"\n'
        '\tTextureRoughness "materials/df_zd/shared/white.png"\n\tTextureMetalness "materials/df_zd/shared/white.png"\n'
        '\tTextureAmbientOcclusion "materials/df_zd/shared/white.png"\n}\n',
        encoding="utf-8",
    )
    anchor_vmat.write_text(
        'Layer0\n{\n\tshader "csgo_complex.vfx"\n\tg_vColorTint "[0.96 0.72 0.08 1.0]"\n'
        '\tTextureColor "materials/df_zd/shared/white.png"\n\tTextureNormal "materials/df_zd/shared/normal_flat.png"\n'
        '\tTextureRoughness "materials/df_zd/shared/white.png"\n\tTextureMetalness "materials/df_zd/shared/black.png"\n'
        '\tTextureAmbientOcclusion "materials/df_zd/shared/white.png"\n}\n',
        encoding="utf-8",
    )
    zip_compile_targets = [str(cable_vmat), str(anchor_vmat)]
    for zi, z in enumerate(ziplines):
        a = np.array(z["a"], dtype=np.float64)
        b = np.array(z["b"], dtype=np.float64)
        if not (in_bounds_cs2(a) and in_bounds_cs2(b)):
            continue
        add_point_entity("info_target", z["a"], [0.0, 0.0, 0.0], {"targetname": f"df_zip_{z['id']}_a"}, f"df_zip_{z['id']}_a")
        add_point_entity("info_target", z["b"], [0.0, 0.0, 0.0], {"targetname": f"df_zip_{z['id']}_b"}, f"df_zip_{z['id']}_b")
        meta_counts["zipline"] += 1

        mid = (a + b) * 0.5
        dvec = b - a
        dlen = float(np.linalg.norm(dvec))
        if dlen >= 20.0:
            fwd = dvec / dlen
            up_ref = np.array([0.0, 0.0, 1.0]) if abs(fwd[2]) < 0.95 else np.array([1.0, 0.0, 0.0])
            side1 = np.cross(fwd, up_ref)
            side1 /= np.linalg.norm(side1)
            side2 = np.cross(fwd, side1)
            v_ls, f_ls = [], []
            vi = 1

            def add_cyl(p0, p1, rad, mat_name, sides=8):
                nonlocal vi
                f_ls.append(f"g g_{mat_name}_{vi}\nusemtl {mat_name}\n")
                for k in range(sides):
                    ang_k = 2.0 * math.pi * k / sides
                    off = (side1 * math.cos(ang_k) + side2 * math.sin(ang_k)) * rad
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
            zname = f"zip_{zi + 1:02d}"
            (zip_dir / f"{zname}.obj").write_text("".join(v_ls) + "".join(f_ls), encoding="ascii")
            zvmdl = zip_dir / f"{zname}.vmdl"
            zvmdl.write_text(
                '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:modeldoc32:version{c5dcef98-b629-46ab-88e3-a17c005c935e} -->\n'
                '{\n\trootNode =\n\t{\n\t\t_class = "RootNode"\n\t\tchildren =\n\t\t[\n'
                '\t\t\t{\n\t\t\t\t_class = "MaterialGroupList"\n\t\t\t\tchildren =\n\t\t\t\t[\n'
                '\t\t\t\t\t{\n\t\t\t\t\t\t_class = "DefaultMaterialGroup"\n'
                '\t\t\t\t\t\tremaps = [\n'
                '\t\t\t\t\t\t\t{ from = "cable_mat.vmat" to = "materials/df_zd/mat_zipline_cable.vmat" },\n'
                '\t\t\t\t\t\t\t{ from = "anchor_mat.vmat" to = "materials/df_zd/mat_zipline_anchor.vmat" },\n'
                '\t\t\t\t\t\t]\n'
                '\t\t\t\t\t\tuse_global_default = false\n\t\t\t\t\t\tglobal_default_material = ""\n'
                '\t\t\t\t\t},\n'
                '\t\t\t\t]\n\t\t\t},\n'
                '\t\t\t{\n\t\t\t\t_class = "RenderMeshList"\n\t\t\t\tchildren =\n\t\t\t\t[\n'
                '\t\t\t\t\t{\n\t\t\t\t\t\t_class = "RenderMeshFile"\n'
                f'\t\t\t\t\t\tfilename = "models/df_zd_ziplines/{zname}.obj"\n\t\t\t\t\t\timport_scale = 1.0\n\t\t\t\t\t}},\n'
                '\t\t\t\t]\n\t\t\t},\n'
                '\t\t]\n\t\tmodel_archetype = ""\n\t\tprimary_associated_entity = ""\n\t\tanim_graph_name = ""\n\t}\n}\n',
                encoding="utf-8",
            )
            zip_compile_targets.append(str(zvmdl))
            add_prop_static(
                f"models/df_zd_ziplines/{zname}.vmdl",
                [round(float(mid[0]), 2), round(float(mid[1]), 2), round(float(mid[2]), 2)],
                [0.0, 0.0, 0.0],
                [1.0, 1.0, 1.0],
                False,
                zname,
                bake_light=False,
                cast_shadow=False,
                in_cubemap=False,
            )
    if zip_compile_targets and not args.no_compile:
        subprocess.run([str(RC_EXE), "-game", str(GAME), "-nop4", "-f"] + zip_compile_targets, env=rc_env, check=True)
        print(f"Compiled {len(zip_compile_targets) - 2} visible Zero Dam zipline cable models!", flush=True)

    print(f"Embedded VMAP gameplay metadata info_target entities: {dict(meta_counts)} | lights={lights_added}", flush=True)

    world["children"].extend(new_children)
    out_vmap = CONTENT / "maps" / f"{MAP_NAME}.vmap"
    out_vmap.parent.mkdir(parents=True, exist_ok=True)
    from dmx_bin9 import export_vmap_bin9
    export_vmap_bin9(root, out_vmap, fmt_name="vmap", fmt_ver=40)
    print(
        f"WROTE BINARY DMX v9 {out_vmap} ({out_vmap.stat().st_size/1048576:.2f} MiB) in {time.time()-t0:.1f}s! "
        f"terrain={ter_added}, props={len(static_props):,}, lights={lights_added}, spawns={len(spawns)}",
        flush=True,
    )


if __name__ == "__main__":
    main()
