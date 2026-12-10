import argparse
import json
import math
import re
import uuid
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201")
DEFAULT_VMAP = ROOT / "content" / "single" / "maps" / "df_spaceport_release30_0.vmap"
LIGHTS_JSON = ROOT / "light_export" / "spaceport_lights.json"
EMISSIVES_JSON = ROOT / "light_export" / "spaceport_emissives.json"
BAKE_TABLE_JSON = ROOT / "light_export" / "prop_bake_table.json"

NS = uuid.UUID("a4b8e110-2026-4f5b-9c3d-77e89100aa01")


def uid(tag: str) -> str:
    return str(uuid.uuid5(NS, tag))


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def angle_to_fwd(p: float, y: float, r: float):
    pr = math.radians(p)
    yr = math.radians(y)
    return (math.cos(pr) * math.cos(yr), math.cos(pr) * math.sin(yr), -math.sin(pr))


def angle_to_axes(p: float, y: float, r: float):
    sp, cp = math.sin(math.radians(p)), math.cos(math.radians(p))
    sy, cy = math.sin(math.radians(y)), math.cos(math.radians(y))
    sr, cr = math.sin(math.radians(r)), math.cos(math.radians(r))
    fwd = (cp * cy, cp * sy, -sp)
    right = (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, sr * cp)
    up = (cr * sp * cy + sr * sy, cr * sp * sy - sr * cy, cr * cp)
    return fwd, right, up


def parse_dmx_blocks(txt: str):
    """Split DMX ASCII text into (header, list_of_element_blocks) preserving exact text."""
    # Find end of <!-- dmx ... --> header + newline
    hdr_end = txt.find("\n")
    # Actually first quoted element starts at first '\n"' or index 0 after header
    first_elem = txt.find('\n"')
    if first_elem == -1:
        raise ValueError("No DMX top-level element found")
    header = txt[: first_elem + 1]

    blocks = []
    pos = first_elem + 1
    n = len(txt)
    brace_pat = re.compile(r'"(?:\\.|[^"\\])*"|[{}]')

    while pos < n:
        # skip whitespace
        while pos < n and txt[pos] in " \t\r\n":
            pos += 1
        if pos >= n:
            break
        blk_start = pos
        b_open = txt.find("{", pos)
        if b_open == -1:
            break
        depth = 0
        end = -1
        for m in brace_pat.finditer(txt, b_open):
            tok = m.group(0)
            if tok == "{":
                depth += 1
            elif tok == "}":
                depth -= 1
                if depth == 0:
                    end = m.end()
                    break
        if end == -1:
            raise ValueError(f"Unclosed DMX block near {blk_start}")
        blocks.append(txt[blk_start:end])
        pos = end
    return header, blocks


def get_block_id(blk: str) -> str:
    m = re.search(r'"id" "elementid" "([0-9a-f-]+)"', blk)
    return m.group(1) if m else ""


def get_block_name(blk: str) -> str:
    m = re.search(r'"name" "string" "([^"]*)"', blk)
    return m.group(1) if m else ""


def get_block_classname(blk: str) -> str:
    m = re.search(r'"classname" "string" "([^"]*)"', blk)
    return m.group(1) if m else ""


def set_dmx_str_prop(blk: str, key: str, val: str) -> str:
    pat = re.compile(rf'("{re.escape(key)}" "string" )"[^"]*"')
    if pat.search(blk):
        return pat.sub(rf'\g<1>"{val}"', blk, count=1)
    # Insert before final closing brace
    idx = blk.rfind("}")
    return blk[:idx] + f'\t"{key}" "string" "{val}"\n\n' + blk[idx:]


def set_dmx_typed_prop(blk: str, key: str, typ: str, val: str) -> str:
    pat = re.compile(rf'("{re.escape(key)}" "{re.escape(typ)}" )"[^"]*"')
    if pat.search(blk):
        return pat.sub(rf'\g<1>"{val}"', blk, count=1)
    return blk


def make_egcp_block(gid: str, classname: str, props: dict) -> str:
    lines = [
        '"EditGameClassProps"',
        '{',
        f'\t"id" "elementid" "{gid}"',
        '\t"name" "string" "entity_properties"',
        f'\t"classname" "string" "{classname}"',
    ]
    for k, v in props.items():
        lines.append(f'\t"{k}" "string" "{v}"')
    lines.append('}')
    return "\n\n".join(lines)


def make_cmapentity_block(
    gid: str,
    name: str,
    node_id: int,
    origin: str,
    angles: str,
    props_gid: str,
    children_ids=None,
    extra_lines=None,
) -> str:
    ch = children_ids or []
    ch_block = '\t"children" "element_array"\n\n\t[\n\n'
    if ch:
        ch_block += ",\n\n".join(f'\t\t"element" "{c}"' for c in ch) + "\n\n"
    ch_block += '\t]'
    lines = [
        '"CMapEntity"',
        '{',
        f'\t"id" "elementid" "{gid}"',
        f'\t"name" "string" "{name}"',
        f'\t"nodeID" "int" "{node_id}"',
        f'\t"origin" "vector3" "{origin}"',
        f'\t"angles" "qangle" "{angles}"',
        '\t"scales" "vector3" "1 1 1"',
        ch_block,
        f'\t"entity_properties" "element" "{props_gid}"',
        '\t"connectionsData" "element_array"\n\n\t[\n\n\t]',
    ]
    if extra_lines:
        lines.extend(extra_lines)
    lines.append('}')
    return "\n\n".join(lines)


def build_emissive_lights():
    if not EMISSIVES_JSON.is_file():
        return []
    raw = json.loads(EMISSIVES_JSON.read_text(encoding="utf-8"))
    valid = []
    for x in raw:
        pos = x.get("cs2_pos", [0.0, 0.0, 0.0])
        if not (-16000.0 <= pos[0] <= 16000.0 and -16000.0 <= pos[1] <= 16000.0 and -4000.0 <= pos[2] <= 8000.0):
            continue
        use_em = bool(x.get("use_em", False))
        boost = float(x.get("emissive_boost", 1.0))
        mesh = str(x.get("mesh", ""))
        if not (use_em or (("SM_Emissive_" in mesh or "Leuchtstabe" in mesh or "WallLamp" in mesh or "DecorativeLamp" in mesh or "Sculpture_02B" in mesh) and boost > 0.0)):
            continue
        valid.append(x)

    em_cands = []
    planes = [x for x in valid if "SM_Emissive_Plane" in x.get("mesh", "")]
    others = [x for x in valid if "SM_Emissive_Plane" not in x.get("mesh", "")]

    # Coalesce dense stacked/adjacent planar panels <= 40u apart
    n_p = len(planes)
    used_p = [False] * n_p
    for i in range(n_p):
        if used_p[i]:
            continue
        used_p[i] = True
        comp = [planes[i]]
        q = [planes[i]]
        while q:
            u = q.pop()
            ux, uy, uz = u["cs2_pos"]
            for j in range(n_p):
                if used_p[j]:
                    continue
                vx, vy, vz = planes[j]["cs2_pos"]
                if (ux - vx) ** 2 + (uy - vy) ** 2 + (uz - vz) ** 2 <= 40.0 ** 2:
                    used_p[j] = True
                    comp.append(planes[j])
                    q.append(planes[j])

        # Split overly tall/long clusters (>128u span) into at most 2 sub-emitters
        xs = [c["cs2_pos"][0] for c in comp]
        ys = [c["cs2_pos"][1] for c in comp]
        zs = [c["cs2_pos"][2] for c in comp]
        span = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
        subgroups = [comp]
        if span > 128.0 and len(comp) >= 2:
            # Sort along dominant axis and split in half
            spans = [max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)]
            ax = spans.index(max(spans))
            comp_sorted = sorted(comp, key=lambda c: c["cs2_pos"][ax])
            mid = len(comp_sorted) // 2
            subgroups = [comp_sorted[:mid], comp_sorted[mid:]]

        for sg in subgroups:
            cx = sum(c["cs2_pos"][0] for c in sg) / len(sg)
            cy = sum(c["cs2_pos"][1] for c in sg) / len(sg)
            cz = sum(c["cs2_pos"][2] for c in sg) / len(sg)
            rep = max(sg, key=lambda c: float(c.get("emissive_boost", 1.0)))
            ang = list(rep["cs2_ang"])
            sx = max(float(c["scale"][0]) for c in sg)
            sy = max(float(c["scale"][1]) for c in sg)
            min_s = min(float(c["scale"][0]) for c in sg)
            w_in = clamp(36.0 * sx + (max(xs) - min(xs) if len(sg) > 1 else 0.0) * 0.5, 12.0, 128.0)
            h_in = clamp(36.0 * sy + (max(zs) - min(zs) if len(sg) > 1 else 0.0) * 0.5, 12.0, 128.0)
            use_em = any(bool(c.get("use_em", False)) for c in sg)
            boost = max(float(c.get("emissive_boost", 1.0)) for c in sg)
            base_lm = 520.0
            area_factor = clamp(math.sqrt(max(w_in * h_in, 144.0) / (36.0 * 36.0)), 0.75, 1.75)
            l_em = clamp(base_lm * ((max(boost, 1.0) / 1000.0) ** 0.35) * area_factor, 280.0, 1400.0)

            _, _, up = angle_to_axes(ang[0], ang[1], ang[2])
            if min_s < 0.25:
                # Thin LED strip / cove strip -> omni2 fill (illuminates ceiling + walls + floor)
                npos = [cx, cy, cz - 4.0 if cz > 150.0 else cz]
                em_cands.append({
                    "cls": "light_omni2",
                    "pos": npos,
                    "ang": [0.0, 0.0, 0.0],
                    "l_cs2": l_em,
                    "is_emissive": True,
                    "src": {
                        "color": rep.get("color", [255, 244, 224]),
                        "use_temp": False,
                        "temp": 5500,
                        "atten_ue": 520.0,
                        "src_rad_cs2": clamp(max(w_in, h_in) * 0.25, 4.0, 18.0),
                        "cast_shadows": False,
                        "indirect": 2.7,
                    },
                })
            else:
                # Wide planar panel -> light_rect oriented into room
                if abs(up[2]) > 0.7:
                    # Horizontal ceiling panel: point downward (+90 pitch) and offset -6u Z
                    r_ang = [90.0, ang[1], 0.0]
                    npos = [cx, cy, cz - 6.0]
                else:
                    # Angled/vertical panel: aim along +up normal and offset +6u outward
                    yaw_deg = math.degrees(math.atan2(up[1], up[0])) % 360.0
                    pitch_deg = math.degrees(math.asin(clamp(-up[2], -1.0, 1.0))) % 360.0
                    r_ang = [pitch_deg, yaw_deg, 0.0]
                    npos = [cx + 6.0 * up[0], cy + 6.0 * up[1], cz + 6.0 * up[2]]
                em_cands.append({
                    "cls": "light_rect",
                    "pos": npos,
                    "ang": r_ang,
                    "l_cs2": l_em,
                    "is_emissive": True,
                    "src": {
                        "color": rep.get("color", [255, 244, 224]),
                        "use_temp": False,
                        "temp": 5500,
                        "atten_ue": 580.0,
                        "rect_w_cs2": w_in,
                        "rect_h_cs2": h_in,
                        "src_rad_cs2": 6.0,
                        "cast_shadows": False,
                        "indirect": 2.7,
                    },
                })

    for x in others:
        mesh = str(x.get("mesh", ""))
        cx, cy, cz = x["cs2_pos"]
        ang = list(x["cs2_ang"])
        sx, sy, sz = [float(v) for v in x.get("scale", [1.0, 1.0, 1.0])]
        use_em = bool(x.get("use_em", False))
        boost = float(x.get("emissive_boost", 1.0))
        is_tube = ("SM_Emissive_Cylinder_01" in mesh) or ("Leuchtstabe" in mesh)
        base_lm = 520.0 if (use_em or "SM_Emissive_" in mesh) else 320.0
        if "Sculpture_02B" in mesh:
            area_factor = 1.5
        elif is_tube:
            area_factor = clamp(max(sx, 0.5), 0.75, 1.5)
        else:
            area_factor = 1.0
        l_em = clamp(base_lm * ((max(boost, 1.0) / 1000.0) ** 0.35) * area_factor, 280.0, 1400.0)

        fwd, _, up = angle_to_axes(ang[0], ang[1], ang[2])
        positions = []
        if "SM_Emissive_Cylinder_01" in mesh and 180.0 * abs(sx) > 120.0:
            half = 0.25 * 180.0 * abs(sx)
            z_off = -6.0 if abs(fwd[2]) < 0.5 else 0.0
            for sgn in (-1.0, 1.0):
                positions.append([cx + sgn * half * fwd[0], cy + sgn * half * fwd[1], cz + sgn * half * fwd[2] + z_off])
        else:
            z_off = -6.0 if abs(up[2]) > 0.7 else 0.0
            positions.append([cx, cy, cz + z_off])

        for p in positions:
            em_cands.append({
                "cls": "light_omni2",
                "pos": p,
                "ang": [0.0, 0.0, 0.0],
                "l_cs2": l_em / (1.3 if len(positions) == 2 else 1.0),
                "is_emissive": True,
                "src": {
                    "color": x.get("color", [255, 244, 224]),
                    "use_temp": False,
                    "temp": 5500,
                    "atten_ue": 520.0 if is_tube else 420.0,
                    "src_rad_cs2": 8.0 if is_tube else 4.0,
                    "cast_shadows": False,
                    "indirect": 2.7,
                },
            })

    return em_cands


def build_calibrated_lights():
    raw = json.loads(LIGHTS_JSON.read_text(encoding="utf-8"))
    cands = []
    for x in raw:
        cls = x.get("class", "")
        if cls in ("DirectionalLightComponent", "SkyLightComponent"):
            continue
        if not x.get("visible", True) or x.get("hidden", False) or not x.get("affects_world", True):
            continue
        ue_pos = x.get("ue_pos", [0.0, 0.0, 0.0])
        if abs(ue_pos[0]) < 1.0 and abs(ue_pos[1]) < 1.0 and abs(ue_pos[2]) < 1.0:
            continue
        inten = float(x.get("intensity", 0.0))
        if inten <= 0.0:
            continue
        pos = x["cs2_pos"]
        if not (-16000.0 <= pos[0] <= 16000.0 and -16000.0 <= pos[1] <= 16000.0 and -4000.0 <= pos[2] <= 8000.0):
            continue

        units = str(x.get("units", ""))
        outer = float(x.get("outer_cone", 60.0))

        if units == "Default" and inten <= 5000.0:
            l_ue = clamp(inten * 3.0, 150.0, 8000.0)
        elif "Candelas" in units:
            if cls == "SpotLightComponent":
                omega = 2.0 * math.pi * (1.0 - math.cos(math.radians(clamp(outer, 5.0, 89.0))))
            else:
                omega = 4.0 * math.pi
            l_ue = inten * omega
        else:
            l_ue = inten

        if cls == "RectLightComponent":
            cs2_cls = "light_rect"
            K, lmin, lmax = 780.0, 240.0, 2600.0
        elif cls == "SpotLightComponent":
            if outer >= 75.0:
                cs2_cls = "light_omni2"
                K, lmin, lmax = 680.0, 220.0, 2600.0
            else:
                cs2_cls = "light_barn"
                K, lmin, lmax = 900.0, 260.0, 3600.0
        elif cls == "PointLightComponent":
            cs2_cls = "light_omni2"
            K, lmin, lmax = 680.0, 220.0, 2600.0
        else:
            continue

        l_cs2 = clamp(K * ((l_ue / 8000.0) ** 0.45), lmin, lmax)
        ang = list(x["cs2_ang"])
        npos = list(pos)
        if cs2_cls == "light_rect":
            fx, fy, fz = angle_to_fwd(ang[0], ang[1], ang[2])
            npos = [npos[0] + 6.0 * fx, npos[1] + 6.0 * fy, npos[2] + 6.0 * fz]
        elif cs2_cls == "light_barn" and 55.0 <= ang[0] <= 125.0:
            # Offset downward-pointing recessed ceiling spots -6u in Z out of fixture housings
            npos = [npos[0], npos[1], npos[2] - 6.0]

        cands.append({
            "cls": cs2_cls,
            "pos": npos,
            "ang": ang,
            "l_cs2": l_cs2,
            "is_emissive": False,
            "src": x,
        })

    cands.extend(build_emissive_lights())

    # 36u same-type dedup (and 48u emissive-vs-existing-light dedup) keeping non-emissive & brightest first
    cands.sort(key=lambda c: (0 if not c.get("is_emissive") else 1, -c["l_cs2"]))
    deduped = []
    grid = defaultdict(list)
    CELL = 48.0
    for c in cands:
        px, py, pz = c["pos"]
        cx, cy, cz = int(math.floor(px / CELL)), int(math.floor(py / CELL)), int(math.floor(pz / CELL))
        dup = False
        is_em = bool(c.get("is_emissive"))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for other in grid[(cx + dx, cy + dy, cz + dz)]:
                        ox, oy, oz = other["pos"]
                        d2 = (px - ox) ** 2 + (py - oy) ** 2 + (pz - oz) ** 2
                        if is_em and not other.get("is_emissive"):
                            # Skip emissive proxy if a real UE light already sits within 44u
                            if d2 <= 44.0 ** 2:
                                dup = True
                                break
                        elif is_em and other.get("is_emissive") and c["cls"] == "light_omni2" and other["cls"] == "light_omni2":
                            if d2 <= 56.0 ** 2:
                                dup = True
                                break
                        elif other["cls"] == c["cls"] and d2 <= 36.0 ** 2:
                            dup = True
                            break
                    if dup:
                        break
                if dup:
                    break
            if dup:
                break
        if not dup:
            grid[(cx, cy, cz)].append(c)
            deduped.append(c)

    # Local density weight W_i within 240u, sigma=160u
    C256 = 256.0
    g256 = defaultdict(list)
    for idx, c in enumerate(deduped):
        px, py, pz = c["pos"]
        g256[(int(math.floor(px / C256)), int(math.floor(py / C256)), int(math.floor(pz / C256)))].append(idx)

    for c in deduped:
        px, py, pz = c["pos"]
        cx, cy, cz = int(math.floor(px / C256)), int(math.floor(py / C256)), int(math.floor(pz / C256))
        w = 0.0
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in g256[(cx + dx, cy + dy, cz + dz)]:
                        qx, qy, qz = deduped[j]["pos"]
                        d2 = (px - qx) ** 2 + (py - qy) ** 2 + (pz - qz) ** 2
                        if d2 <= 240.0 ** 2:
                            w += math.exp(-d2 / (2.0 * 160.0 ** 2))
        c["l_cs2"] = c["l_cs2"] / max(1.0, w ** 0.55)

    # Assign directlight="3" BEFORE sphere capping so primary room keys retain strong viewmodel/room lumens
    order = sorted(range(len(deduped)), key=lambda idx: -deduped[idx]["l_cs2"])
    primary_pts = []
    shadowed_primary_pts = []
    for idx in order:
        c = deduped[idx]
        px, py, pz = c["pos"]
        has_key = any(
            (px - kx) ** 2 + (py - ky) ** 2 <= 240.0 ** 2 and abs(pz - kz) <= 140.0
            for kx, ky, kz in primary_pts
        )
        if not has_key:
            c["directlight"] = "3"
            primary_pts.append((px, py, pz))
            if (not c.get("is_emissive")) and c["cls"] in ("light_barn", "light_rect") and c["src"].get("cast_shadows", True):
                near_sh = any((px - sx) ** 2 + (py - sy) ** 2 <= 320.0 ** 2 and abs(pz - sz) <= 180.0 for sx, sy, sz in shadowed_primary_pts)
                c["castshadows"] = "0" if near_sh else "2"
                if not near_sh:
                    shadowed_primary_pts.append((px, py, pz))
            else:
                c["castshadows"] = "0"
        else:
            c["directlight"] = "1"
            if c.get("is_emissive") or c["cls"] == "light_omni2":
                c["castshadows"] = "0"
            else:
                near_key = any((px - kx) ** 2 + (py - ky) ** 2 <= 96.0 ** 2 and abs(pz - kz) <= 96.0 for kx, ky, kz in primary_pts)
                c["castshadows"] = "0" if (near_key or not c["src"].get("cast_shadows", True)) else "2"

    # Cap summed lumens inside any 256u sphere at <= 5500 lm proportionally (preserving key-vs-fill hierarchy!)
    MAX_SPHERE_LM = 5500.0
    for _ in range(4):
        changed = False
        for c in deduped:
            px, py, pz = c["pos"]
            cx, cy, cz = int(math.floor(px / C256)), int(math.floor(py / C256)), int(math.floor(pz / C256))
            nbrs = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for j in g256[(cx + dx, cy + dy, cz + dz)]:
                            qx, qy, qz = deduped[j]["pos"]
                            if (px - qx) ** 2 + (py - qy) ** 2 + (pz - qz) ** 2 <= 256.0 ** 2:
                                nbrs.append(j)
            s = sum(deduped[j]["l_cs2"] for j in nbrs)
            if s > MAX_SPHERE_LM:
                scale = MAX_SPHERE_LM / s
                for j in nbrs:
                    deduped[j]["l_cs2"] *= scale
                changed = True
        if not changed:
            break

    # Apply per-light floor (220 lm when headroom exists in 256u sphere, else min 120 lm)
    for c in deduped:
        c["l_cs2"] = max(120.0, c["l_cs2"])
    return deduped


def build_interior_lpv_zones(lights_list, max_zones: int = 118):
    # Explicit tight interior LPV covering Spaceport Dorm 2 (-9335.2, 4317.0, 198.6)
    d2x, d2y, d2z = -9335.2, 4317.0, 198.6
    dorm2_zone = {
        "origin": (d2x, d2y, 210.0),
        "mins": (-420.0, -420.0, -180.0),
        "maxs": (420.0, 420.0, 220.0),
        "voxel_size": 32.0,
        "lights": 0,
    }

    rem_pts = []
    for c in lights_list:
        px, py, pz = c["pos"]
        if (
            (d2x - 420.0 <= px <= d2x + 420.0)
            and (d2y - 420.0 <= py <= d2y + 420.0)
            and (210.0 - 180.0 <= pz <= 210.0 + 220.0)
        ):
            dorm2_zone["lights"] += 1
        else:
            rem_pts.append((px, py, pz))

    # Bin remaining lights into 1800x1800x540 grid cells (cluster threshold >= 2 lights)
    CELL_X, CELL_Y, CELL_Z = 1800.0, 1800.0, 540.0
    bins = defaultdict(list)
    for px, py, pz in rem_pts:
        bins[(
            int(math.floor(px / CELL_X)),
            int(math.floor(py / CELL_Y)),
            int(math.floor(pz / CELL_Z)),
        )].append((px, py, pz))

    raw_zones = []
    for plist in bins.values():
        if len(plist) >= 2:
            xs = [p[0] for p in plist]
            ys = [p[1] for p in plist]
            zs = [p[2] for p in plist]
            raw_zones.append({
                "x0": min(xs) - 160.0,
                "x1": max(xs) + 160.0,
                "y0": min(ys) - 160.0,
                "y1": max(ys) + 160.0,
                "z0": min(zs) - 112.0,
                "z1": max(zs) + 96.0,
                "lights": len(plist),
            })

    # Merge smallest cells into nearest bounded neighbor (<= 2500x2500x800) until <= (max_zones - 1)
    cap_rem = max(1, max_zones - 1)
    raw_zones.sort(key=lambda z: -z["lights"])
    while len(raw_zones) > cap_rem:
        small = raw_zones.pop()
        best_i = -1
        best_cost = 1e18
        for idx, z in enumerate(raw_zones):
            nx0, nx1 = min(z["x0"], small["x0"]), max(z["x1"], small["x1"])
            ny0, ny1 = min(z["y0"], small["y0"]), max(z["y1"], small["y1"])
            nz0, nz1 = min(z["z0"], small["z0"]), max(z["z1"], small["z1"])
            if (nx1 - nx0) <= 2500.0 and (ny1 - ny0) <= 2500.0 and (nz1 - nz0) <= 800.0:
                cur_vol = (z["x1"] - z["x0"]) * (z["y1"] - z["y0"]) * (z["z1"] - z["z0"])
                new_vol = (nx1 - nx0) * (ny1 - ny0) * (nz1 - nz0)
                if new_vol - cur_vol < best_cost:
                    best_cost = new_vol - cur_vol
                    best_i = idx
        if best_i >= 0:
            z = raw_zones[best_i]
            z["x0"] = min(z["x0"], small["x0"])
            z["x1"] = max(z["x1"], small["x1"])
            z["y0"] = min(z["y0"], small["y0"])
            z["y1"] = max(z["y1"], small["y1"])
            z["z0"] = min(z["z0"], small["z0"])
            z["z1"] = max(z["z1"], small["z1"])
            z["lights"] += small["lights"]
        raw_zones.sort(key=lambda z: -z["lights"])

    zones = [dorm2_zone]
    for rz in raw_zones:
        dx, dy, dz = rz["x1"] - rz["x0"], rz["y1"] - rz["y0"], rz["z1"] - rz["z0"]
        vol = dx * dy * dz
        if vol / (32.0 ** 3) <= 10000:
            vs = 32.0
        elif vol / (40.0 ** 3) <= 14000:
            vs = 40.0
        else:
            vs = 48.0
        zones.append({
            "origin": ((rz["x0"] + rz["x1"]) * 0.5, (rz["y0"] + rz["y1"]) * 0.5, (rz["z0"] + rz["z1"]) * 0.5),
            "mins": (-dx * 0.5, -dy * 0.5, -dz * 0.5),
            "maxs": (dx * 0.5, dy * 0.5, dz * 0.5),
            "voxel_size": vs,
            "lights": rz["lights"],
        })
    return zones


def clone_mesh_subtree_for_ppv(blocks_by_id: dict, seed_mesh_id: str, new_tag: str):
    """Clone trigger_hurt CMapMesh + CDmePolygonMesh subtree with fresh UUIDs and large playable box."""
    # BFS over all "element" "<uuid>" references inside seed_mesh_id subtree
    old_ids = []
    seen = set()
    q = [seed_mesh_id]
    elem_ref_re = re.compile(r'"element"\s+"([0-9a-f-]{36})"')
    while q:
        cur = q.pop(0)
        if cur in seen or cur not in blocks_by_id:
            continue
        seen.add(cur)
        old_ids.append(cur)
        for m in elem_ref_re.finditer(blocks_by_id[cur]):
            ref = m.group(1)
            if ref not in seen and ref in blocks_by_id:
                q.append(ref)

    id_map = {oid: uid(f"{new_tag}:sub:{i}") for i, oid in enumerate(old_ids)}
    # Playable AABB: [-14000..14000, -16000..16000, -1500..2500]
    verts_box = [
        "-14000 -16000 2500",
        "14000 -16000 2500",
        "14000 16000 2500",
        "-14000 16000 2500",
        "-14000 -16000 -1500",
        "14000 -16000 -1500",
        "14000 16000 -1500",
        "-14000 16000 -1500",
    ]
    cloned = []
    for oid in old_ids:
        b = blocks_by_id[oid]
        # Remap all old IDs inside block
        for k_old, k_new in id_map.items():
            b = b.replace(k_old, k_new)
        if oid == seed_mesh_id:
            b = set_dmx_typed_prop(b, "origin", "vector3", "0 0 0")
            b = set_dmx_typed_prop(b, "angles", "qangle", "0 0 0")
            b = set_dmx_typed_prop(b, "scales", "vector3", "1 1 1")
            b = set_dmx_typed_prop(b, "nodeID", "int", "96000002")
            b = re.sub(r'"referenceID" "uint64" "[^"]*"', '"referenceID" "uint64" "0x0"', b)
        elif '"name" "string" "position:0"' in b:
            arr_str = "\n\n".join(f'\t\t"{v}"' for v in verts_box)
            b = re.sub(
                r'("data" "vector3_array"\s*\[).*?(\])',
                rf'\g<1>\n\n{arr_str}\n\n\t\g<2>',
                b,
                flags=re.DOTALL,
            )
        cloned.append(b)
    return id_map[seed_mesh_id], cloned


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vmap", type=Path, default=DEFAULT_VMAP)
    args = ap.parse_args()

    vmap_path: Path = args.vmap
    print(f"Loading {vmap_path} ...")
    txt = vmap_path.read_text(encoding="utf-8", errors="replace")
    header, blocks = parse_dmx_blocks(txt)
    print(f"Parsed {len(blocks)} top-level DMX blocks.")

    bake_table = json.loads(BAKE_TABLE_JSON.read_text(encoding="utf-8"))

    # Index blocks by id and locate CMapWorld
    blocks_by_id = {}
    egp_origin = {}
    world_idx = -1
    for idx, b in enumerate(blocks):
        gid = get_block_id(b)
        if gid:
            blocks_by_id[gid] = b
        if b.startswith('"CMapEntity"'):
            mep = re.search(r'"entity_properties" "element" "([0-9a-f-]+)"', b)
            mo = re.search(r'"origin" "vector3" "([^"]+)"', b)
            if mep and mo:
                egp_origin[mep.group(1)] = tuple(map(float, mo.group(1).split()))
        if b.startswith('"CMapWorld"'):
            world_idx = idx
    assert world_idx != -1, "CMapWorld not found"

    # Identify blocks to strip (old df_lt_*, old df_lpv_zone_*, old df_sp_planter_ground_fix, old df_sp_master_ppv + its mesh subtree)
    remove_ent_ids = set()
    remove_prop_ids = set()
    # Identify sub-blocks of prior df_sp_master_ppv
    seed_mesh_id = "26f670ea-24e9-47fa-ad0b-bbdc598bdced"

    for b in blocks:
        if b.startswith('"CMapEntity"'):
            nm = get_block_name(b)
            gid = get_block_id(b)
            if (
                nm.startswith("df_lt_")
                or nm.startswith("df_lpv_zone_")
                or nm in ("df_sp_planter_ground_fix", "df_sp_master_ppv")
            ):
                remove_ent_ids.add(gid)
                mp = re.search(r'"entity_properties" "element" "([0-9a-f-]+)"', b)
                if mp:
                    remove_prop_ids.add(mp.group(1))
                # If df_sp_master_ppv, also collect its child mesh subtree
                if nm == "df_sp_master_ppv":
                    q = re.findall(r'"element" "([0-9a-f-]{36})"', b)
                    seen = set()
                    while q:
                        cur = q.pop(0)
                        if cur in seen or cur == mp.group(1) or cur not in blocks_by_id:
                            continue
                        seen.add(cur)
                        remove_prop_ids.add(cur)
                        for ref in re.findall(r'"element" "([0-9a-f-]{36})"', blocks_by_id[cur]):
                            if ref not in seen:
                                q.append(ref)

    print(f"Removing {len(remove_ent_ids)} stale entity blocks and {len(remove_prop_ids)} stale prop/mesh blocks.")

    # Filter & update existing blocks
    new_blocks = []
    stats = Counter()
    for idx, b in enumerate(blocks):
        gid = get_block_id(b)
        if gid in remove_ent_ids or gid in remove_prop_ids:
            continue
        if b.startswith('"EditGameClassProps"'):
            cls = get_block_classname(b)
            if cls == "light_environment":
                b = set_dmx_str_prop(b, "brightness", "2.8")
                b = set_dmx_str_prop(b, "skytexturescale", "1.1")
                b = set_dmx_str_prop(b, "bouncescale", "1.2")
                b = set_dmx_str_prop(b, "skybouncescale", "1.25")
                b = set_dmx_str_prop(b, "skyambientbounce", "145 148 155")
                b = set_dmx_str_prop(b, "color", "255 247 236")
                b = set_dmx_str_prop(b, "angulardiameter", "1.2")
                b = set_dmx_str_prop(b, "directlight", "3")
                b = set_dmx_str_prop(b, "castshadows", "1")
                stats["updated_light_env"] += 1
            elif cls == "env_sky":
                b = set_dmx_str_prop(b, "brightnessscale", "1.0")
                stats["updated_env_sky"] += 1
            elif cls == "env_combined_light_probe_volume":
                m_tn = re.search(r'"targetname" "string" "([^"]*)"', b)
                tn = m_tn.group(1) if m_tn else ""
                b = set_dmx_str_prop(b, "flood_fill", "0")
                b = set_dmx_str_prop(b, "voxelize", "1")
                if tn == "df_lpv_playable":
                    b = set_dmx_str_prop(b, "indoor_outdoor_level", "0")
                    b = set_dmx_str_prop(b, "voxel_size", "108.0")
                    b = set_dmx_str_prop(b, "edge_fade_dists", "64 64 32")
                    b = set_dmx_str_prop(b, "bakefarz", "16384.0")
                    stats["updated_lpv_playable"] += 1
                else:
                    stats["updated_lpv_other"] += 1
            elif cls == "post_processing_volume":
                b = set_dmx_str_prop(b, "minexposure", "0.85")
                b = set_dmx_str_prop(b, "maxexposure", "2.25")
                b = set_dmx_str_prop(b, "exposurespeedup", "1.5")
                b = set_dmx_str_prop(b, "exposurespeeddown", "1.0")
                stats["updated_ppv_existing"] += 1
            elif cls == "prop_static":
                mm = re.search(r'"model" "string" "([^"]+)"', b)
                if mm:
                    mdl = mm.group(1)
                    if "sp_planter_ground_fix" in mdl or "df_mark_" in mdl or "df_v264" in mdl or "df_v265" in mdl:
                        new_bl = "1"
                    elif "df_v269_foliage" in mdl or "df_v263_water" in mdl or "df_v263_puddle" in mdl or "df_v270_basins" in mdl:
                        new_bl = "0"
                    elif "df_v262_terrain" in mdl:
                        # Bake all 36 playable island df_v262_terrain tiles overlapping [-12000..12000, -15000..10500]
                        # while keeping the 132 outer off-map skybox terrain tiles at '0' to fit the 16.7M luxel atlas.
                        new_bl = bake_table.get(mdl, "1")
                    elif mdl in bake_table:
                        new_bl = bake_table[mdl]
                    elif "df_compact" in mdl:
                        new_bl = "1"
                    else:
                        new_bl = "0"
                    if new_bl == "1" and "df_v262_terrain" not in mdl and gid in egp_origin:
                        ox, oy, _ = egp_origin[gid]
                        if not (-12000.0 <= ox <= 12000.0 and -11000.0 <= oy <= 10500.0):
                            new_bl = "0"
                    b = set_dmx_str_prop(b, "bakelighting", new_bl)
                    stats[f"prop_static_bl_{new_bl}"] += 1
        new_blocks.append(b)

    # Locate world block in new_blocks
    world_idx = next(i for i, b in enumerate(new_blocks) if b.startswith('"CMapWorld"'))

    added_world_child_ids = []
    added_entities = []
    added_props = []

    # 1. Planter Ground Fix prop_static
    pl_ent_id = uid("sp_planter_ground_fix:ent")
    pl_prop_id = uid("sp_planter_ground_fix:prop")
    added_world_child_ids.append(pl_ent_id)
    added_entities.append(
        make_cmapentity_block(
            pl_ent_id,
            "df_sp_planter_ground_fix",
            96000001,
            "-2856.0 3730.0 0.0",
            "0 0 0",
            pl_prop_id,
        )
    )
    added_props.append(
        make_egcp_block(
            pl_prop_id,
            "prop_static",
            {
                "model": "models/df_v24/sp_planter_ground_fix.vmdl",
                "solid": "6",
                "disableshadows": "0",
                "baketoworld": "false",
                "disablemerging": "true",
                "materialoverride": "",
                "bakelighting": "1",
            },
        )
    )

    # 2. Master post_processing_volume + cloned CMapMesh subtree
    ppv_mesh_root_id, ppv_mesh_blocks = clone_mesh_subtree_for_ppv(
        blocks_by_id, seed_mesh_id, "df_sp_master_ppv"
    )
    ppv_ent_id = uid("df_sp_master_ppv:ent")
    ppv_prop_id = uid("df_sp_master_ppv:prop")
    added_world_child_ids.append(ppv_ent_id)
    added_entities.append(
        make_cmapentity_block(
            ppv_ent_id,
            "df_sp_master_ppv",
            96000003,
            "0 0 0",
            "0 0 0",
            ppv_prop_id,
            children_ids=[ppv_mesh_root_id],
        )
    )
    added_props.append(
        make_egcp_block(
            ppv_prop_id,
            "post_processing_volume",
            {
                "targetname": "df_sp_master_ppv",
                "postprocessing": "lighting/postprocessing/spaceport_postprocess.vpost",
                "master": "1",
                "enableexposure": "1",
                "minexposure": "0.85",
                "maxexposure": "2.25",
                "fadetime": "1.0",
                "exposurespeedup": "1.5",
                "exposurespeeddown": "1.0",
                "StartDisabled": "0",
                "spawnflags": "0",
            },
        )
    )
    added_props.extend(ppv_mesh_blocks)

    # 3. Calibrated local lights
    lights = build_calibrated_lights()
    for i, c in enumerate(lights):
        name = f"df_lt_{i:04d}"
        ent_id = uid(f"{name}:ent")
        prop_id = uid(f"{name}:prop")
        src = c["src"]
        px, py, pz = c["pos"]
        ax, ay, az = c["ang"]
        cast_sh = c.get("castshadows", "0" if not src.get("cast_shadows", True) else "2")
        direct_lt = c.get("directlight", "1")
        atten_cs2 = clamp(float(src.get("atten_ue", 500.0)) * 0.3937, 128.0, 960.0)
        indirect = float(src.get("indirect", 1.0))
        if indirect <= 0.0:
            bounce_light = "0"
            bounce_scale = "0.0"
        else:
            bounce_light = "1"
            bounce_scale = f"{clamp(1.25 + 0.35 * (indirect - 1.0), 1.25, 2.0):.2f}"
            if c.get("is_emissive"):
                bounce_scale = "1.60"
        use_temp = bool(src.get("use_temp", True))
        temp = int(clamp(float(src.get("temp", 6500)), 1500.0, 15000.0))
        col = src.get("color", [255, 255, 255])
        col_str = f"{int(col[0])} {int(col[1])} {int(col[2])}"

        props = {
            "enabled": "1",
            "directlight": direct_lt,
            "bouncelight": bounce_light,
            "bouncescale": bounce_scale,
            "brightness_units": "1",
            "brightness_lumens": f"{c['l_cs2']:.1f}",
            "colormode": "1" if use_temp else "0",
            "color": col_str,
            "colortemperature": str(temp),
            "range": f"{atten_cs2:.1f}",
            "skirt": "0.15",
            "castshadows": cast_sh,
            "rendertocubemaps": "1",
        }
        src_rad = float(src.get("src_rad_cs2", 2.0))
        if c["cls"] == "light_rect":
            rw = clamp(float(src.get("rect_w_cs2", 24.0)), 6.0, 128.0)
            rh = clamp(float(src.get("rect_h_cs2", 24.0)), 6.0, 128.0)
            props["shape"] = "0"
            props["size_params"] = f"{rw:.1f} {rh:.1f} 0.15"
        elif c["cls"] == "light_barn":
            outer = float(src.get("outer_cone", 60.0))
            inner = float(src.get("inner_cone", 20.0))
            lum_sz = clamp(src_rad * 2.0, 6.0, 48.0)
            soft = clamp((outer - inner) / max(outer, 1.0), 0.15, 0.9)
            ap_r = clamp(src_rad, 4.0, 24.0)
            spread = clamp(math.tan(math.radians(clamp(outer * 0.5, 5.0, 74.0))) * 0.5, 0.0625, 0.65)
            props["skirt_near"] = "0.05"
            props["luminaire_shape"] = "1"
            props["luminaire_size"] = f"{lum_sz:.1f}"
            props["luminaire_anisotropy"] = "0"
            props["shape"] = "0"
            props["size_params"] = f"{ap_r:.1f} {ap_r:.1f} {spread:.4f}"
            props["soft_x"] = f"{soft:.2f}"
            props["soft_y"] = f"{soft:.2f}"
        else:
            # light_omni2
            rad = max(src_rad, 2.0)
            props["shape"] = "0"
            props["size_params"] = f"{rad:.1f} 0.0 0.15"

        added_world_child_ids.append(ent_id)
        added_entities.append(
            make_cmapentity_block(
                ent_id,
                name,
                95000001 + i,
                f"{px:.3f} {py:.3f} {pz:.3f}",
                f"{ax:.3f} {ay:.3f} {az:.3f}",
                prop_id,
            )
        )
        added_props.append(make_egcp_block(prop_id, c["cls"], props))
        stats[f"light_{c['cls']}"] += 1

    # 4. Zoned interior env_combined_light_probe_volume boxes (capped <= 120 total LPVs!)
    existing_lpv_count = stats["updated_lpv_playable"] + stats["updated_lpv_other"]
    max_interior_zones = 120 - existing_lpv_count
    zones = build_interior_lpv_zones(lights, max_zones=max_interior_zones)
    total_lpvs = existing_lpv_count + len(zones)
    assert total_lpvs <= 120, f"Total LPV count {total_lpvs} exceeds 120 engine cap!"
    covered_lights = sum(
        1 for c in lights
        if any(
            z["origin"][0] + z["mins"][0] <= c["pos"][0] <= z["origin"][0] + z["maxs"][0]
            and z["origin"][1] + z["mins"][1] <= c["pos"][1] <= z["origin"][1] + z["maxs"][1]
            and z["origin"][2] + z["mins"][2] <= c["pos"][2] <= z["origin"][2] + z["maxs"][2]
            and z["voxel_size"] <= 48.0
            for z in zones
        )
    )
    cov_ratio = covered_lights / max(1, len(lights))
    assert cov_ratio >= 0.90, f"Interior LPV light coverage {cov_ratio:.3%} < 90%"
    assert zones[0]["voxel_size"] <= 32.0, f"Dorm 2 LPV voxel_size={zones[0]['voxel_size']} > 32.0"
    print(f"LPV verification: total={total_lpvs} (outer={existing_lpv_count}, interior={len(zones)}), light_coverage={covered_lights}/{len(lights)} ({cov_ratio:.1%}) at vox<=48")
    for zi, z in enumerate(zones):
        name = f"df_lpv_zone_{zi:03d}"
        ent_id = uid(f"{name}:ent")
        prop_id = uid(f"{name}:prop")
        ox, oy, oz = z["origin"]
        mnx, mny, mnz = z["mins"]
        mxx, mxy, mxz = z["maxs"]
        added_world_child_ids.append(ent_id)
        added_entities.append(
            make_cmapentity_block(
                ent_id,
                name,
                95500001 + zi,
                f"{ox:.2f} {oy:.2f} {oz:.2f}",
                "0 0 0",
                prop_id,
            )
        )
        added_props.append(
            make_egcp_block(
                prop_id,
                "env_combined_light_probe_volume",
                {
                    "targetname": name,
                    "box_mins": f"{mnx:.1f} {mny:.1f} {mnz:.1f}",
                    "box_maxs": f"{mxx:.1f} {mxy:.1f} {mxz:.1f}",
                    "voxel_size": f"{z['voxel_size']:.1f}",
                    "indoor_outdoor_level": "2",
                    "flood_fill": "0",
                    "voxelize": "1",
                    "light_probe_volume_from_cubemap": "0",
                    "bakenearz": "2.0",
                    "bakefarz": "8192.0",
                    "edge_fade_dists": "24 24 16",
                    "clientSideEntity": "1",
                },
            )
        )
        stats["lpv_interior_zones"] += 1

    # Update CMapWorld.children: remove old stale ent IDs + append new ent IDs
    wblk = new_blocks[world_idx]
    m_ch = re.search(r'("children" "element_array"\s*\[\s*)(.*?)(\n\t\])', wblk, re.DOTALL)
    assert m_ch, "CMapWorld children array not found"
    existing_ids = re.findall(r'"element" "([0-9a-f-]+)"', m_ch.group(2))
    filtered_ids = [eid for eid in existing_ids if eid not in remove_ent_ids]
    final_ids = filtered_ids + added_world_child_ids
    new_ch_body = ",\n\n".join(f'\t\t"element" "{eid}"' for eid in final_ids)
    new_blocks[world_idx] = (
        wblk[: m_ch.start(2)] + new_ch_body + wblk[m_ch.end(2) :]
    )

    # Insert added_entities right before EditGameClassProps / end of CMapEntity blocks, or append at end
    out_blocks = new_blocks + added_entities + added_props
    out_txt = header + "\n\n\n\n".join(out_blocks) + "\n"
    vmap_path.write_text(out_txt, encoding="utf-8")

    print("Stats:", dict(stats))
    print(f"Wrote {vmap_path} ({len(out_txt):,} bytes, {len(out_blocks)} blocks).")


if __name__ == "__main__":
    main()
