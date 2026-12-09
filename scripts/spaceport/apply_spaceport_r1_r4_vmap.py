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


def build_calibrated_lights():
    raw = json.loads(LIGHTS_JSON.read_text(encoding="utf-8"))
    cands = []
    for x in raw:
        cls = x.get("class", "")
        if cls == "InteractorLightComponent":
            continue
        if not x.get("visible", True) or x.get("hidden", False) or not x.get("affects_world", True):
            continue
        inten = float(x.get("intensity", 0.0))
        if inten <= 0.0:
            continue
        pos = x["cs2_pos"]
        if not (-16000.0 <= pos[0] <= 16000.0 and -16000.0 <= pos[1] <= 16000.0 and -4000.0 <= pos[2] <= 8000.0):
            continue

        units = str(x.get("units", ""))
        outer = float(x.get("outer_cone", 60.0))
        inner = float(x.get("inner_cone", 20.0))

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
            K, lmin, lmax = 550.0, 120.0, 1800.0
        elif cls == "SpotLightComponent":
            if outer >= 75.0:
                cs2_cls = "light_omni2"
                K, lmin, lmax = 420.0, 120.0, 1600.0
            else:
                cs2_cls = "light_barn"
                K, lmin, lmax = 650.0, 150.0, 2800.0
        elif cls == "PointLightComponent":
            cs2_cls = "light_omni2"
            K, lmin, lmax = 450.0, 120.0, 1800.0
        else:
            continue

        l_cs2 = clamp(K * ((l_ue / 8000.0) ** 0.52), lmin, lmax)
        ang = list(x["cs2_ang"])
        npos = list(pos)
        if cs2_cls == "light_rect":
            fx, fy, fz = angle_to_fwd(ang[0], ang[1], ang[2])
            npos = [npos[0] + 3.0 * fx, npos[1] + 3.0 * fy, npos[2] + 3.0 * fz]

        cands.append({
            "cls": cs2_cls,
            "pos": npos,
            "ang": ang,
            "l_cs2": l_cs2,
            "src": x,
        })

    # 36u same-type dedup keeping brightest first
    cands.sort(key=lambda c: -c["l_cs2"])
    deduped = []
    grid = defaultdict(list)
    CELL = 36.0
    for c in cands:
        px, py, pz = c["pos"]
        cx, cy, cz = int(math.floor(px / CELL)), int(math.floor(py / CELL)), int(math.floor(pz / CELL))
        dup = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for other in grid[(cx + dx, cy + dy, cz + dz)]:
                        if other["cls"] != c["cls"]:
                            continue
                        ox, oy, oz = other["pos"]
                        if (px - ox) ** 2 + (py - oy) ** 2 + (pz - oz) ** 2 <= 36.0 ** 2:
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
        c["l_cs2"] = c["l_cs2"] / max(1.0, w ** 0.65)

    # Cap summed lumens inside any 256u sphere at <= 4500 lm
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
            if s > 4500.0:
                scale = 4500.0 / s
                for j in nbrs:
                    deduped[j]["l_cs2"] *= scale
                changed = True
        if not changed:
            break

    # Enforce 120 lm floor AFTER cluster normalization while keeping 256u-sphere sums <= 4500 lm
    for c in deduped:
        c["l_cs2"] = max(120.0, c["l_cs2"])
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
            if s > 4500.0:
                excess = s - 4500.0
                headroom = sum(max(0.0, deduped[j]["l_cs2"] - 120.0) for j in nbrs)
                if headroom > 0.0:
                    ratio = max(0.0, 1.0 - excess / headroom)
                    for j in nbrs:
                        deduped[j]["l_cs2"] = 120.0 + (deduped[j]["l_cs2"] - 120.0) * ratio
                    changed = True
        if not changed:
            break

    return deduped


def build_interior_lpv_zones(lights_list):
    pts = [c["pos"] for c in lights_list]
    n = len(pts)
    visited = [False] * n
    zones = []
    for i in range(n):
        if visited[i]:
            continue
        comp = [i]
        visited[i] = True
        q = [i]
        while q:
            u = q.pop()
            ux, uy, uz = pts[u]
            for v in range(n):
                if visited[v]:
                    continue
                vx, vy, vz = pts[v]
                if abs(ux - vx) <= 280.0 and abs(uy - vy) <= 280.0 and abs(uz - vz) <= 160.0:
                    if (ux - vx) ** 2 + (uy - vy) ** 2 <= 300.0 ** 2:
                        visited[v] = True
                        comp.append(v)
                        q.append(v)
        if len(comp) >= 5:
            xs = [pts[k][0] for k in comp]
            ys = [pts[k][1] for k in comp]
            zs = [pts[k][2] for k in comp]
            x0, x1 = min(xs) - 160.0, max(xs) + 160.0
            y0, y1 = min(ys) - 160.0, max(ys) + 160.0
            z0, z1 = min(zs) - 112.0, max(zs) + 96.0
            cx, cy, cz = (x0 + x1) * 0.5, (y0 + y1) * 0.5, (z0 + z1) * 0.5
            dx, dy, dz = x1 - x0, y1 - y0, z1 - z0
            vs = 48.0 if (dx * dy * dz) / (40.0 ** 3) > 18000 else (40.0 if (dx * dy * dz) / (32.0 ** 3) > 16000 else 32.0)
            zones.append({
                "origin": (cx, cy, cz),
                "mins": (-dx * 0.5, -dy * 0.5, -dz * 0.5),
                "maxs": (dx * 0.5, dy * 0.5, dz * 0.5),
                "voxel_size": vs,
                "lights": len(comp),
            })
    zones.sort(key=lambda z: -z["lights"])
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
    world_idx = -1
    for idx, b in enumerate(blocks):
        gid = get_block_id(b)
        if gid:
            blocks_by_id[gid] = b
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
                if tn == "df_lpv_playable":
                    b = set_dmx_str_prop(b, "flood_fill", "1")
                    b = set_dmx_str_prop(b, "voxelize", "1")
                    b = set_dmx_str_prop(b, "indoor_outdoor_level", "0")
                    b = set_dmx_str_prop(b, "voxel_size", "108.0")
                    b = set_dmx_str_prop(b, "edge_fade_dists", "64 64 32")
                    b = set_dmx_str_prop(b, "bakefarz", "16384.0")
                    stats["updated_lpv_playable"] += 1
            elif cls == "prop_static":
                mm = re.search(r'"model" "string" "([^"]+)"', b)
                if mm:
                    mdl = mm.group(1)
                    if "sp_planter_ground_fix" in mdl or "df_mark_" in mdl or "df_v264" in mdl or "df_v265" in mdl:
                        new_bl = "1"
                    elif "df_v269_foliage" in mdl or "df_v263_water" in mdl or "df_v263_puddle" in mdl or "df_v270_basins" in mdl:
                        new_bl = "0"
                    elif mdl in bake_table:
                        new_bl = bake_table[mdl]
                    elif "df_v262_terrain" in mdl or "df_compact" in mdl:
                        new_bl = "1"
                    else:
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
                "minexposure": "0.80",
                "maxexposure": "1.35",
                "fadetime": "1.0",
                "exposurespeedup": "1.2",
                "exposurespeeddown": "0.85",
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
        cast_sh = "0" if not src.get("cast_shadows", True) else "2"
        atten_cs2 = clamp(float(src.get("atten_ue", 500.0)) * 0.3937, 128.0, 960.0)
        indirect = float(src.get("indirect", 1.0))
        if indirect <= 0.0:
            bounce_light = "0"
            bounce_scale = "0.0"
        else:
            bounce_light = "1"
            bounce_scale = f"{clamp(1.0 + 0.35 * (indirect - 1.0), 1.0, 1.85):.2f}"
        use_temp = bool(src.get("use_temp", True))
        temp = int(clamp(float(src.get("temp", 6500)), 1500.0, 15000.0))
        col = src.get("color", [255, 255, 255])
        col_str = f"{int(col[0])} {int(col[1])} {int(col[2])}"

        props = {
            "enabled": "1",
            "directlight": "1",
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

    # 4. Zoned interior env_combined_light_probe_volume boxes
    zones = build_interior_lpv_zones(lights)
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
                    "flood_fill": "1",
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
