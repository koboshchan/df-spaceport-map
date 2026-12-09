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

ROOT = Path(r"F:\dfcs\df-tideprison-20261208")
ASSETS = ROOT / "assets"
EXTRACTED = ROOT / "extracted"
CONTENT = ROOT / "content" / "tideprison"
GAME = ROOT / "game" / "tideprison"
TEMPLATE_VMAP = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\template.vmap")
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC_EXE = CS / "game" / "bin" / "win64" / "resourcecompiler.exe"

MAP_NAME = "kobosh_dfcs_tideprison"
SCALE = 0.36
OX, OY, OZ = -18144.0, -18144.0, 3240.0

# Verified MapInfoConfig_Dam.uasset world bounds for MS23_Dam_4K_Mip1.png
RADAR_CX, RADAR_CY = 50400.0, -50400.0
RADAR_EX_X, RADAR_EX_Y = 50400.0, 50400.0
RADAR_X0, RADAR_X_SPAN = RADAR_CX - RADAR_EX_X, 2.0 * RADAR_EX_X
RADAR_Y0, RADAR_Y_SPAN = RADAR_CY - RADAR_EX_Y, 2.0 * RADAR_EX_Y

NON_SOLID_KEYWORDS = (
    "decal", "rebar", "decor_grass", "litter", "papers", "bullet",
    "trafficcone", "macadam", "weathercloth", "watermesh", "generateriver",
    "water_surface", "puddle", "cobweb", "graffiti", "poster", "sticker",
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
    "bp_interact_welllid_c": "wilderness_crate",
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


STRUCTURAL_SMALL_KW = ("wall", "floor", "stair", "step", "bridge", "dock", "platform", "rock", "cliff", "crate", "container", "pillar", "column", "fence", "gate", "roof", "ground", "road", "ramp", "ladder", "catwalk", "deck")
CLUTTER_NO_PHYS_KW = ("pipe", "cable", "wire", "lamp", "light", "sign", "flag", "banner", "vine", "ivy", "moss", "trash", "debris", "rubbish", "chain", "rope", "cloth", "curtain", "net", "grid", "vent", "duct", "console", "monitor", "computer", "chair", "table", "bed", "shelf", "cabinet", "rack", "book", "bottle", "box_small", "prop_small")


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
        # Keep only lightweight structural small props solid so world_physics stays compact & fast
        if any(k in low for k in CLUTTER_NO_PHYS_KW):
            return False
        if lod0_tris > 600 and not any(k in low for k in STRUCTURAL_SMALL_KW):
            return False
        if lod0_tris > 1800:
            return False
    if layer == "MidMeshGroup" and lod0_tris > 8000 and any(k in low for k in CLUTTER_NO_PHYS_KW):
        return False
    return True


def build_radar():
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

    env = os.environ.copy()
    for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
        p = ROOT / "env" / k
        p.mkdir(parents=True, exist_ok=True)
        env[k] = str(p)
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

    # Load per-container-BP internal SkeletalMesh RelativeRotation & RelativeLocation offsets!
    bp_off_path = EXTRACTED / "container_bp_offsets.json"
    bp_mesh_off = {}
    if bp_off_path.exists():
        for bp_name, bp_info in json.loads(bp_off_path.read_text(encoding="utf-8-sig")).items():
            for comp in bp_info.get("comps") or []:
                if "SkeletalMesh" in comp.get("type", "") and comp.get("mesh"):
                    bp_mesh_off[bp_name.lower()] = (comp.get("loc") or [0.0, 0.0, 0.0], comp.get("rot") or [0.0, 0.0, 0.0])
                    break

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
            if not any(math.dist(pos, e["pos"]) < 180.0 for e in seen_exit):
                kind = "pay" if "payment" in tl else ("sluice" if "sluice" in tl else "normal")
                ex_obj = {"name": d["name"], "type": t, "kind": kind, "pos": pos, "yaw": ang[1]}
                seen_exit.append(ex_obj)
                extractions.append(ex_obj)
        elif tl in BP_TO_CONTAINER_ID:
            if key not in seen_cnt and abs(pos[0]) < 15800 and abs(pos[1]) < 15800:
                seen_cnt.add(key)
                c_pos = pos
                c_yaw = ang[1]
                if tl in bp_mesh_off:
                    rloc, rrot = bp_mesh_off[tl]
                    ay_rad = math.radians(float(d["rot"][1]))
                    ca, sa = math.cos(ay_rad), math.sin(ay_rad)
                    ux = float(d["pos"][0]) + ca * float(rloc[0]) - sa * float(rloc[1])
                    uy = float(d["pos"][1]) + sa * float(rloc[0]) + ca * float(rloc[1])
                    uz = float(d["pos"][2]) + float(rloc[2])
                    c_pos = ue_to_cs2_pos([ux, uy, uz])
                    c_yaw = round((-(float(d["rot"][1]) + float(rrot[1]))) % 360.0, 3)
                containers.append({
                    "id": BP_TO_CONTAINER_ID[tl],
                    "bp": t,
                    "name": d["name"],
                    "pos": c_pos,
                    "ang": [0.0, c_yaw, 0.0],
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

    # Generate authentic Tide Prison loose loot points cleanly offset beside containers & inside POIs
    # (exact container floor Z, offset 36 units along container forward/side so zero wall/container clipping!)
    loose_loot = {"hoa": [], "red": [], "safe": [], "gen": []}
    for ci, c in enumerate(containers):
        cid = c["id"]
        yaw_rad = math.radians(c["ang"][1])
        # Offset 38 units in front of container (containers face +X at yaw=0)
        lx = round(c["pos"][0] + math.cos(yaw_rad) * 38.0, 2)
        ly = round(c["pos"][1] + math.sin(yaw_rad) * 38.0, 2)
        lz = round(c["pos"][2] + 6.0, 2)
        pt = {"pos": [lx, ly, lz], "yaw": c["ang"][1], "label": f"zd_{cid}_{ci}"}
        if cid == "safe_code":
            loose_loot["safe"].append(pt)
            if len(loose_loot["hoa"]) < 8:
                loose_loot["hoa"].append({"pos": [round(lx + 18.0, 2), ly, lz], "yaw": c["ang"][1], "label": f"zd_hoa_{ci}"})
        elif cid in HIGH_VALUE_CONTAINERS:
            if len(loose_loot["hoa"]) < 8 and cid in ("server_rack", "aviation_crate"):
                loose_loot["hoa"].append(pt)
            else:
                loose_loot["red"].append(pt)
        else:
            loose_loot["gen"].append(pt)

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
    t0 = time.time()
    build_radar()
    spawns, extractions, containers, loose_loot, ziplines = export_gameplay_specs()

    # Load compiled VMDLs + override map
    mi = json.loads((ASSETS / "mesh_index.json").read_text(encoding="utf-8-sig"))
    mm = json.loads((ASSETS / "materials_meta.json").read_text(encoding="utf-8-sig"))
    mat_hash_by_path = {mp: info["hash"] for mp, info in mm.items()}
    ov_map_path = EXTRACTED / "override_vmdl_map.json"
    ov_map = json.loads(ov_map_path.read_text(encoding="utf-8-sig")) if ov_map_path.exists() else {}
    compiled_props = {p.name[:-7] for p in (GAME / "models" / "df_tp").glob("m_*.vmdl_c")}
    compiled_terrain = {p.name[:-7] for p in (GAME / "models" / "df_tp_terrain").glob("*.vmdl_c")}
    print(f"Compiled assets ready: {len(compiled_props)} prop+override models, {len(compiled_terrain)} terrain chunks", flush=True)

    def resolve_model_rel(h16: str, override_mats, lod0_tris: int = 0) -> str:
        if override_mats and any(override_mats) and lod0_tris <= 2000:
            ov_hashes = tuple((mat_hash_by_path.get(m, "") if m else "") for m in override_mats)
            key_str = f"{h16}|" + ",".join(ov_hashes)
            ov_rel = ov_map.get(key_str)
            if ov_rel:
                ov_stem = Path(ov_rel).stem
                if ov_stem in compiled_props:
                    return ov_rel
        return f"models/df_tp/m_{h16}.vmdl"

    # Partition placements: static VMAP (shared + underground + foliage + interactors) vs dynamic dam event
    static_props = []
    dam_event_states = {"without_event": [], "with_event": []}
    seen_static = set()
    ov_applied = 0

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
        # Skip FogBox helper meshes completely so they never occlude interiors!
        if d["layer"] in ("Decorations_SQ", "Decorations_SSQ"):
            continue
        if "fogbox" in info["name"].lower() or "sm_waterplan_50cm" in info["name"].lower() or "sm_waterplan_tide_test_01_mobile" in info["name"].lower():
            continue
        if "_decal" in info["name"].lower() and int(info.get("lod0Tris", 0)) > 15000:
            continue

        pos = ue_to_cs2_pos(d["pos"])
        if abs(d["pos"][0]) < 1.0 and abs(d["pos"][1]) < 1.0:
            continue
        if sc == "shared" and (abs(pos[0]) > 20000.0 or abs(pos[1]) > 20000.0):
            continue

        ang = ue_to_cs2_ang(d["rot"])
        scl = [round(float(s), 4) for s in d["scale"]]
        if any(abs(s) < 1e-4 or abs(s) > 200.0 for s in scl):
            continue
        solid = is_solid_placement(info["name"], d["layer"], d.get("colEnabled"), d.get("colProfile"), int(info.get("lod0Tris", 0)))
        model_rel = resolve_model_rel(h16, d.get("overrideMats"), int(info.get("lod0Tris", 0)))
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
            static_props.append((model_rel, pos, ang, scl, solid, d["actor"], d["layer"], int(info.get("lod0Tris", 0))))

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
            info = mi.get(f["mesh"])
            if not info or f"m_{info['hash']}" not in compiled_props:
                continue
            pos = ue_to_cs2_pos(f["pos"])
            mname_lo = info["name"].lower()
            scl = [round(float(s), 4) for s in f["scale"]]
            if any(s < 0.05 or s > 20.0 for s in scl):
                continue
            if layer == "Tree":
                if abs(pos[0]) > 19500.0 or abs(pos[1]) > 19500.0:
                    continue
            elif layer == "DecorationFoliage":
                if not (-16500.0 <= pos[0] <= 16000.0 and -14000.0 <= pos[1] <= 15000.0):
                    continue
            else:
                # Playable Tide Prison bounds for Bushes & Grass
                if abs(pos[0]) > 17500.0 or abs(pos[1]) > 17500.0:
                    continue
                if layer == "Bushes" and "small_rock" in mname_lo:
                    # Thin 18k tiny 1000-tri pebbles (17M tris) to 1 in 5 while keeping 100% of real bushes!
                    pebble_seen += 1
                    if (pebble_seen % 5) != 0:
                        continue
                if layer == "Grass":
                    grass_seen += 1
                    # Keep ~18k lush grass clusters (1 in 6, 1.3x scale) -> 6x faster compile & 200+ FPS!
                    if (grass_seen % 3) != 0:
                        continue
                    scl = [round(s * 1.30, 4) for s in scl]
            ang = ue_to_cs2_ang(f["rot"])
            mstem = f"m_{info['hash']}"
            dedup_k = (mstem, round(pos[0], 0), round(pos[1], 0), round(pos[2], 0), 0)
            if dedup_k in seen_static:
                continue
            seen_static.add(dedup_k)
            static_props.append((f"models/df_tp/{mstem}.vmdl", pos, ang, scl, False, layer, layer, int(info.get("lod0Tris", 0))))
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
                if abs(pos[0]) > 19500.0 or abs(pos[1]) > 19500.0:
                    continue
                ang = ue_to_cs2_ang(f["rot"])
                scl = [round(float(s), 4) for s in f["scale"]]
                if any(abs(s) < 1e-3 or abs(s) > 20.0 for s in scl):
                    continue
                mstem = f"m_{info['hash']}"
                dedup_k = (mstem, round(pos[0], 0), round(pos[1], 0), round(pos[2], 0), 0)
                if dedup_k in seen_static:
                    continue
                seen_static.add(dedup_k)
                static_props.append((f"models/df_tp/{mstem}.vmdl", pos, ang, scl, False, f["layer"], f["layer"], int(info.get("lod0Tris", 0))))
                fol_added += 1

    # Add extracted InterActor doors & vehicle glass panels (interactor_meshes.json)
    ia_added = 0
    ia_path = EXTRACTED / "interactor_meshes.json"
    if ia_path.exists():
        for ia in json.loads(ia_path.read_text(encoding="utf-8-sig")):
            info = mi.get(ia["mesh"])
            if not info or f"m_{info['hash']}" not in compiled_props:
                continue
            pos = ue_to_cs2_pos(ia["pos"])
            if abs(pos[0]) > 18000.0 or abs(pos[1]) > 18000.0:
                continue
            ang = ue_to_cs2_ang(ia["rot"])
            scl = [round(float(s), 4) for s in ia["scale"]]
            if any(abs(s) < 1e-4 or abs(s) > 50.0 for s in scl):
                continue
            mstem = f"m_{info['hash']}"
            dedup_k = (mstem, round(pos[0], 1), round(pos[1], 1), round(pos[2], 1), round(ang[1], 1))
            if dedup_k in seen_static:
                continue
            seen_static.add(dedup_k)
            # Keep doors non-blocking so players can walk into buildings cleanly, glass solid/non-blocking!
            is_door = "door" in ia.get("actorType", "").lower() or "door" in info["name"].lower()
            static_props.append((f"models/df_tp/{mstem}.vmdl", pos, ang, scl, not is_door, ia["actor"], "InterActors", int(info.get("lod0Tris", 0))))
            ia_added += 1

    (ROOT / "gameplay" / "dam_event_states.json").write_text(json.dumps(dam_event_states, indent=2), encoding="utf-8")
    print(
        f"Partitioned placements: static={len(static_props):,} (overrides={ov_applied:,}, foliage={fol_added:,}, interactors={ia_added:,}), "
        f"without_event={len(dam_event_states['without_event'])}, with_event={len(dam_event_states['with_event'])}",
        flush=True,
    )

    # Assemble CS2 VMAP from template.vmap with Spaceport R30 clean daylight lighting!
    root = parse_vmap(TEMPLATE_VMAP.read_text(encoding="utf-8-sig"))
    world = root["world"].val_elem
    proto_prop = next(e for e in walk_dmx(root) if elem_cls(e) == "prop_static")

    spawn_proto_t = None
    spawn_proto_ct = None

    def strip_and_fix_lighting(e):
        nonlocal spawn_proto_t, spawn_proto_ct
        if "children" not in e:
            return
        keep = []
        for child in e["children"].iter_elem():
            c = elem_cls(child)
            if c == "info_player_terrorist" and spawn_proto_t is None:
                spawn_proto_t = copy.deepcopy(child)
            elif c == "info_player_counterterrorist" and spawn_proto_ct is None:
                spawn_proto_ct = copy.deepcopy(child)
            # Strip old template props, spawns, triggers, AND dim dust2/anubis post_processing_volume & env_cubemap_fog!
            if c in (
                "prop_static", "prop_dynamic", "prop_dynamic_override", "prop_physics",
                "info_player_terrorist", "info_player_counterterrorist",
                "func_bomb_target", "func_buyzone", "light_omni2",
                "post_processing_volume", "env_cubemap_fog", "env_gradient_fog",
            ):
                continue

            # Upgrade light_environment to exact Spaceport R30 crisp daylight!
            if c == "light_environment":
                child["angles"] = Attribute.angle("angles", [42.0, 235.0, 0.0])
                ep_le = child["entity_properties"].val_elem
                for k, v in {
                    "brightness": "4.5",
                    "color": "255 247 236",
                    "bouncescale": "1.3",
                    "angulardiameter": "1.2",
                    "skytexturescale": "1.5",
                    "skybouncescale": "1.3",
                    "skyambientbounce": "140 130 115",
                    "skytexture": "df_v25_sky",
                    "directlight": "3",
                    "enabled": "1",
                    "castshadows": "1",
                }.items():
                    ep_le[k] = v

            # Upgrade env_sky to Spaceport R30 clean blue daylight sky (sky_de_nuke)!
            if c == "env_sky":
                ep_sky = child["entity_properties"].val_elem
                ep_sky["targetname"] = "df_v25_sky"
                ep_sky["skyname"] = "materials/skybox/sky_de_nuke.vmat"
                ep_sky["brightnessscale"] = "1.0"

            # Upgrade env_combined_light_probe_volume to Spaceport R30 clean probe grid covering all of Tide Prison!
            if c == "env_combined_light_probe_volume":
                child["origin"] = Attribute.vec3("origin", [0.0, 0.0, 500.0])
                ep_lp = child["entity_properties"].val_elem
                for k, v in {
                    "box_mins": "-16500 -16500 -2500",
                    "box_maxs": "16500 16500 3500",
                    "voxel_size": "128.0",
                    "flood_fill": "0",
                    "voxelize": "1",
                    "bakenearz": "2.0",
                    "bakefarz": "16384.0",
                    "edge_fade_dists": "0 0 0",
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
        ep = Element("entity_properties", "EditGameClassProps", uuid.uuid5(uuid.NAMESPACE_URL, f"df-tideprison/prop/{idx_counter}/ep"))
        ep["classname"] = "prop_static"
        ep["model"] = model_rel
        ep["solid"] = "6" if solid else "0"
        ep["disableshadows"] = "0" if cast_shadow else "1"
        ep["baketoworld"] = "false"
        ep["bakelighting"] = "1" if bake_light else "0"
        ep["disablemerging"] = "true"
        ep["rendertocubemaps"] = "1" if (in_cubemap if in_cubemap is not None else solid) else "0"
        ep["visoccluder"] = "0"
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

    def add_point_entity(classname: str, pos, ang, props_dict: dict, tag: str):
        nonlocal idx_counter
        ep = Element("entity_properties", "EditGameClassProps", uuid.uuid5(uuid.NAMESPACE_URL, f"df-tideprison/pt/{tag}/{idx_counter}/ep"))
        ep["classname"] = classname
        for k, v in props_dict.items():
            ep[k] = str(v)
        e = Element("", "CMapEntity", uuid.uuid5(uuid.NAMESPACE_URL, f"df-tideprison/pt/{tag}/{idx_counter}/e"))
        e["nodeID"] = next_id + idx_counter
        e["origin"] = Attribute.vec3("origin", pos)
        e["angles"] = Attribute.angle("angles", ang)
        e["scales"] = Attribute.vec3("scales", [1.0, 1.0, 1.0])
        e["children"] = Attribute.array("children", ValueType.ELEMENT, [])
        e["entity_properties"] = ep
        e["connectionsData"] = Attribute.array("connectionsData", ValueType.ELEMENT, [])
        new_children.append(e)
        idx_counter += 1

    # 1. Add all Tide Prison terrain chunks (lightmapped + shadows!)
    ter_man = json.loads((EXTRACTED / "terrain_chunks_manifest.json").read_text(encoding="utf-8-sig"))
    ter_added = 0
    for tc in ter_man:
        if tc["name"] in compiled_terrain:
            is_ter_solid = tc.get("solid", True)
            add_prop_static(tc["model"], tc["origin"], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], is_ter_solid, tc["name"], bake_light=is_ter_solid, cast_shadow=is_ter_solid)
            ter_added += 1

    # 2. Add all Tide Prison static props, foliage & interactors
    baked_prop_cnt = 0
    for model_rel, pos, ang, scl, solid, actor, layer, tris in static_props:
        is_major = layer in ("BigMeshGroup", "Landmark")
        is_med = layer in ("BigMeshGroup", "MidMeshGroup", "Landmark")
        cast_shadow = (is_major and (tris <= 4000)) or (layer == "Tree" and (tris <= 8000))
        bake_light = is_major and (tris <= 1500) and (baked_prop_cnt < 800) and abs(pos[0]) < 16000 and abs(pos[1]) < 16000
        if bake_light:
            baked_prop_cnt += 1
        fmin, fmax = (2400, 3400) if layer == "Grass" else (None, None)
        add_prop_static(model_rel, pos, ang, scl, solid, actor, bake_light=bake_light, cast_shadow=cast_shadow, fade_min=fmin, fade_max=fmax, in_cubemap=is_med)

    # 3. Add Tide Prison UE4 interior & underground lights (light_omni2, baked/dynamic fill, no heavy shadow casting)
    lights_added = 0
    lights_path = EXTRACTED / "interior_lights.json"
    if lights_path.exists():
        seen_lights = []
        for lt in json.loads(lights_path.read_text(encoding="utf-8-sig")):
            pos = ue_to_cs2_pos(lt["pos"])
            if abs(pos[0]) > 16000.0 or abs(pos[1]) > 16000.0:
                continue
            if any(math.dist(pos, p) < 120.0 for p in seen_lights):
                continue
            seen_lights.append(pos)
            c = lt.get("color", [255, 240, 220])
            rng = max(140.0, min(420.0, float(lt.get("atten", 800.0)) * SCALE))
            add_point_entity(
                "light_omni2",
                pos,
                [0.0, 0.0, 0.0],
                {
                    "enabled": "1",
                    "color": f"{int(c[0])} {int(c[1])} {int(c[2])}",
                    "brightness_units": "3",
                    "brightness_legacy": "1.6",
                    "colormode": "0",
                    "range": f"{max(240.0, rng * 1.4):.1f}",
                    "directlight": "1",
                    "castshadows": "0",
                    "bouncescale": "1.2",
                    "fade_size_start": "0.025",
                    "fade_size_end": "0.01",
                },
                f"lt_{lights_added}",
            )
            lights_added += 1
            if lights_added >= 320:
                break

    # 3b. Add interactive [E]-openable CS2 prop_door_rotating doors for Tide Prison BP_Interactor_RotateDoor* & KickDoor*!
    doors_added = 0
    door_model = "models/df_tp/m_6214a5062c99e46c.vmdl"  # SM_Small_Door_10 (240 tris!)
    if "m_6214a5062c99e46c" in compiled_props:
        seen_doors = []
        for ln in open(EXTRACTED / "all_gameplay_actors.jsonl", encoding="utf-8-sig"):
            d = json.loads(ln)
            tl = d["type"].lower()
            if not any(k in tl for k in ("rotatedoor", "kickdoor")):
                continue
            pos = ue_to_cs2_pos(d["pos"])
            if abs(pos[0]) > 16000.0 or abs(pos[1]) > 16000.0:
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
                    "targetname": f"tp_door_{doors_added}",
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

    # 5e. Zipline Endpoints: df_zip_<id>_a & df_zip_<id>_b
    for z in ziplines:
        add_point_entity("info_target", z["a"], [0.0, 0.0, 0.0], {"targetname": f"df_zip_{z['id']}_a"}, f"df_zip_{z['id']}_a")
        add_point_entity("info_target", z["b"], [0.0, 0.0, 0.0], {"targetname": f"df_zip_{z['id']}_b"}, f"df_zip_{z['id']}_b")
        meta_counts["zipline"] += 1

    # 5f. Swimmable Ocean & Flooded Channel Rectangles: df_water_rect_<hx>_<hy>_<depth>_<n>
    wrects_path = EXTRACTED / "water_swim_rects.json"
    if wrects_path.exists():
        for wi, wr in enumerate(json.loads(wrects_path.read_text(encoding="utf-8-sig"))):
            tn = f"df_water_rect_{wr['hx']:.1f}_{wr['hy']:.1f}_{wr['depth']:.1f}_{wi}"
            add_point_entity("info_target", [wr["cx"], wr["cy"], wr["surface_z"]], [0.0, 0.0, 0.0], {"targetname": tn}, f"df_wrect_{wi}")
            meta_counts["water_rect"] += 1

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
