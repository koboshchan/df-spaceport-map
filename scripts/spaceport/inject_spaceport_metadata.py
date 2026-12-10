import collections
import copy
import hashlib
import io
import json
import os
import re
import shutil
import sys
import time
import uuid
from pathlib import Path

from srctools.dmx import Attribute, Element, ValueType

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

VMAP_PATH = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single\maps\df_spaceport_release30_0.vmap")
BACKUP_PATH = VMAP_PATH.with_name("df_spaceport_release30_0.pre_meta.bak.vmap")
SP_CNT_PATH = Path(r"F:\dfcs\cs2-spaceport-dev\itemspawner\spaceport_containers.json")
SP_LOOT_PATH = Path(r"F:\dfcs\cs2-spaceport-dev\itemspawner\spaceport_loot_points.json")
SP_ZIP_PATH = Path(r"F:\dfcs\zipline-v268-hotload-20261109\src\plugins\Zipline\Endpoints.json")

SPACEPORT_SPAWNS = [
    (7114.96, 8056.47, -153.35, -90.0),
    (10003.61, 2420.41, -136.50, 180.0),
    (6658.52, -3788.97, -153.13, 135.0),
    (-9901.14, -1260.53, -25.81, 0.0),
    (-10078.71, 5226.15, 119.10, 0.0),
    (3431.54, 3946.40, 73.00, 0.0),
    (-1797.99, 7724.34, 223.61, 0.0),
]

SPACEPORT_LEVERS = [
    ("Blue_Room_Lever", 2066.8, -183.9, 137.4, 0.0),
    ("Centrifuge_Lever", -2815.8, -3177.1, 229.8, 0.0),
    ("Black_Chamber_Lever", 1349.8, -1253.4, 201.9, 180.0),
    ("Buoyancy_Lab_Lever", -1237.8, 192.4, 183.0, 90.0),
]

EXTRACTION_POLY = [
    (715.278076, -6013.118164, 100.0),
    (1039.138794, -6369.889648, 100.0),
    (1484.720825, -5940.820312, 100.0),
    (1095.046509, -5576.641113, 100.0),
]


def parse_vmap(text: str):
    hdr = text[: text.index('"CMapRootElement"')]
    m = re.search(r"format vmap (\d+)", hdr)
    fmt_ver = int(m.group(1)) if m else 40
    body = f"<!-- dmx encoding keyvalues2 4 format vmap {fmt_ver} -->\n" + text[text.index('"CMapRootElement"'):]
    body = re.sub(r'"uint64"\s+"([^"]+)"', r'"string" "__U64__\1"', body)
    return Element.parse(io.BytesIO(body.encode("utf-8")), unicode=True)[0], fmt_ver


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


def elem_tn(e):
    if "entity_properties" not in e:
        return ""
    ep = e["entity_properties"].val_elem
    return ep["targetname"].val_str if "targetname" in ep else ""


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--vmap", type=Path, default=None)
    ap.add_argument("--map-name", default=None)
    ap.add_argument("--containers-json", type=Path, default=SP_CNT_PATH)
    args, _ = ap.parse_known_args()
    vmap_path = VMAP_PATH
    if args.vmap is not None:
        vmap_path = args.vmap
    elif args.map_name:
        vmap_path = VMAP_PATH.with_name(f"{args.map_name.strip()}.vmap")
    backup_path = vmap_path.with_name(vmap_path.stem + ".pre_meta.bak.vmap")

    t0 = time.time()
    if not backup_path.exists() and vmap_path.name == "df_spaceport_release30_0.vmap":
        shutil.copy2(vmap_path, backup_path)
        print(f"Backed up {vmap_path.name} -> {backup_path.name}", flush=True)

    root, fmt_ver = parse_vmap(vmap_path.read_text(encoding="utf-8"))
    world = root["world"].val_elem

    # Find an existing point entity prototype (info_player_counterterrorist / info_player_terrorist)
    proto = None
    for e in walk_dmx(root):
        if elem_cls(e) in ("info_player_counterterrorist", "info_player_terrorist"):
            proto = copy.deepcopy(e)
            break
    assert proto is not None, "No info_player_* prototype found in Spaceport VMAP!"

    # Remove any prior df_* info_target markers so injection is 100% idempotent
    removed = 0

    def strip_prev_meta(e):
        nonlocal removed
        if "children" not in e:
            return
        keep = []
        for ch in e["children"].iter_elem():
            if elem_cls(ch) == "info_target" and elem_tn(ch).lower().startswith("df_"):
                removed += 1
                continue
            strip_prev_meta(ch)
            keep.append(ch)
        e["children"] = Attribute.array("children", ValueType.ELEMENT, keep)

    strip_prev_meta(world)
    next_id = 1 + max(e["nodeID"].val_int for e in walk_dmx(root) if "nodeID" in e)
    added = []
    idx = 0
    counts = collections.Counter()

    def add_target(tname: str, pos, ang):
        nonlocal idx
        e = copy.deepcopy(proto)
        for j, node in enumerate(walk_dmx(e)):
            node.uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"df-spaceport-meta/{tname}/{idx}/{j}")
        e["nodeID"] = next_id + idx
        e["referenceID"] = "__U64__0x" + hashlib.sha256(f"sp_meta_{tname}_{idx}".encode()).hexdigest()[:16]
        e["origin"] = Attribute.vec3("origin", [float(pos[0]), float(pos[1]), float(pos[2])])
        e["angles"] = Attribute.angle("angles", [float(ang[0]), float(ang[1]), float(ang[2])])
        e["scales"] = Attribute.vec3("scales", [1.0, 1.0, 1.0])
        e["children"] = Attribute.array("children", ValueType.ELEMENT, [])
        ep = e["entity_properties"].val_elem
        for k in list(ep.keys()):
            del ep[k]
        ep["classname"] = "info_target"
        ep["targetname"] = tname
        added.append(e)
        idx += 1

    # 1. Root marker
    add_target("df_meta_map", (0, 0, 0), (0, 0, 0))
    counts["root"] += 1

    # 2. Squad Spawns
    for i, (x, y, z, yaw) in enumerate(SPACEPORT_SPAWNS):
        add_target(f"df_spawn_{i}", (x, y, z), (0, yaw, 0))
        counts["spawn"] += 1

    # 3. Extraction Levers
    for name, x, y, z, yaw in SPACEPORT_LEVERS:
        add_target(f"df_lever_{name}", (x, y, z), (0, yaw, 0))
        counts["lever"] += 1

    # 4. Helipad Extraction Polygon
    for i, (x, y, z) in enumerate(EXTRACTION_POLY):
        add_target(f"df_extract_poly_{i}", (x, y, z), (0, 0, 0))
        counts["extract_poly"] += 1

    # 5. Containers (spaceport_containers.json)
    cnts_path = Path(args.containers_json)
    cnts = json.loads(cnts_path.read_text(encoding="utf-8"))
    for i, c in enumerate(cnts):
        cid = c["id"]
        add_target(
            f"df_cnt_{cid}_{i}",
            (c["x"], c["y"], c["z"]),
            (c.get("pitch", 0.0), c.get("yaw", 0.0), c.get("roll", 0.0)),
        )
        counts["container"] += 1

    # 6. Loose Loot Points (spaceport_loot_points.json)
    loot = json.loads(SP_LOOT_PATH.read_text(encoding="utf-8"))
    for src_key, tier in (("hoa", "hoa"), ("red", "red"), ("safe", "safe"), ("general", "gen")):
        for i, pt in enumerate(loot.get(src_key, [])):
            add_target(f"df_loot_{tier}_{i}", (pt["x"], pt["y"], pt["z"]), (0, 0, 0))
            counts[f"loot_{tier}"] += 1

    # 7. Ziplines (Endpoints.json)
    zips = json.loads(SP_ZIP_PATH.read_text(encoding="utf-8"))
    for z in zips:
        zid = z["Id"]
        add_target(f"df_zip_{zid}_a", z["A"], (0, 0, 0))
        add_target(f"df_zip_{zid}_b", z["B"], (0, 0, 0))
        counts["zipline"] += 1

    world["children"].extend(added)
    b = io.BytesIO()
    root.export_kv2(b, fmt_name="vmap", fmt_ver=fmt_ver, unicode="silent", flat=True)
    text = re.sub(r'"string"\s+"__U64__([^"]+)"', r'"uint64" "\1"', b.getvalue().decode("utf-8"))
    text = text.replace(f"encoding keyvalues2 1 format vmap {fmt_ver}", f"encoding keyvalues2 4 format vmap {fmt_ver}")
    assert "__U64__" not in text
    vmap_path.write_text(text, encoding="utf-8")
    print(f"Injected {len(added)} Spaceport info_target markers (removed prior {removed}) in {time.time()-t0:.1f}s -> {vmap_path} ({vmap_path.stat().st_size/1048576:.2f} MiB)", flush=True)
    print("Breakdown:", dict(counts), flush=True)


if __name__ == "__main__":
    main()
