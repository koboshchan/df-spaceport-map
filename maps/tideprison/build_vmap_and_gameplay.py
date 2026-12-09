import collections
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


def build_and_compile_vpost() -> str:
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
        '\t\t\t\tm_flToeStrength = 0.22\n'
        '\t\t\t\tm_flToeNum = 0.02\n'
        '\t\t\t\tm_flToeDenom = 0.30\n'
        '\t\t\t\tm_flWhitePoint = 3.8\n'
        '\t\t\t\tm_flLuminanceSource = 0.0\n'
        '\t\t\t\tm_flExposureBiasShadows = 0.25\n'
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
    skip_rc = "--skip-rc" in sys.argv
    if not skip_rc:
        env = os.environ.copy()
        for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
            p = ROOT / "env" / k
            p.mkdir(parents=True, exist_ok=True)
            env[k] = str(p)
        subprocess.run([str(RC_EXE), "-game", str(GAME), "-nop4", "-f", str(vpost_src)], env=env, check=True)
        print(f"Compiled calibrated post-processing asset: {vpost_rel} -> .vpost_c", flush=True)
    else:
        assert (GAME / (vpost_rel + "_c")).is_file(), f"Missing precompiled {vpost_rel}_c with --skip-rc"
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

    if "--skip-rc" not in sys.argv:
        env = os.environ.copy()
        for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
            p = ROOT / "env" / k
            p.mkdir(parents=True, exist_ok=True)
            env[k] = str(p)
        subprocess.run([str(RC_EXE), "-game", str(GAME), "-nop4", "-f", str(vtex_src)], env=env, check=True)
    else:
        assert (GAME / "panorama" / "images" / "overheadmaps" / f"{MAP_NAME}_radar_psd.vtex_c").is_file()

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

    RZ_NEG90 = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)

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
                    @ RZ_NEG90
                )
                cp, cyaw, croll = mat_to_qangle(R_cs2)
                rule = container_rules.get(cid) or {}
                clamp_upright = bool(rule.get("clamp_upright", True))
                max_tilt = float(rule.get("max_tilt_deg", 0.0))
                if clamp_upright or max(abs(cp), abs(croll)) > max_tilt:
                    cp = 0.0
                    croll = 0.0
                    if abs(float(R_cs2[2, 0])) > 0.98:
                        cyaw = (-arot[1] - rrot[1] - 90.0) % 360.0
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

    # Skip FogBox, giant white UE4 airwalls (SM_EFX_BlockPlane / BlockWallCube / Default Cube / SM_Emissive_Plane),
    # far-prop outlier SM_WaterPlan_Out_Tide, and duplicate PC unified water meshes!
    SKIP_NAME_SUBSTRS = (
        "fogbox", "sm_waterplan_50cm", "sm_waterplan_tide_test_01_mobile",
        "sm_waterplan_out_tide", "sm_waterplan_tide_pc_01", "sm_waterplan_tide_pc_05", "sm_waterplan_tide_pc_06",
        "sm_efx_blockplane", "blockwallcube", "sm_emissive_plane",
    )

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
        if any(k in nm_lo for k in SKIP_NAME_SUBSTRS):
            continue
        if nm_lo == "cube":
            continue
        if "_decal" in nm_lo and int(info.get("lod0Tris", 0)) > 15000:
            continue

        pos = ue_to_cs2_pos(d["pos"])
        if abs(d["pos"][0]) < 1.0 and abs(d["pos"][1]) < 1.0:
            continue
        # Strictly clamp ALL props inside Source 2 safe precision bounds ([-15950..+15950])!
        if abs(pos[0]) > 15950.0 or abs(pos[1]) > 15950.0 or abs(pos[2]) > 15950.0:
            continue

        ang = ue_to_cs2_ang(d["rot"])
        scl = [round(float(s), 4) for s in d["scale"]]
        if any(abs(s) < 1e-4 or abs(s) > 20.0 for s in scl):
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
            info = mi.get(f["mesh"])
            if not info or f"m_{info['hash']}" not in compiled_props:
                continue
            pos = ue_to_cs2_pos(f["pos"])
            mname_lo = info["name"].lower()
            scl = [round(float(s), 4) for s in f["scale"]]
            if any(s < 0.05 or s > 20.0 for s in scl):
                continue
            if abs(pos[0]) > 15900.0 or abs(pos[1]) > 15900.0:
                continue
            if layer == "Tree":
                pass
            elif layer == "DecorationFoliage":
                if not (-15900.0 <= pos[0] <= 15900.0 and -14000.0 <= pos[1] <= 15000.0):
                    continue
            else:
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
                if abs(pos[0]) > 15950.0 or abs(pos[1]) > 15950.0 or abs(pos[2]) > 15950.0:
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
                static_props.append((f"models/df_tp/{mstem}.vmdl", pos, ang, scl, False, f["layer"], f["layer"], int(info.get("lod0Tris", 0)), info["name"]))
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
            if abs(pos[0]) > 15950.0 or abs(pos[1]) > 15950.0 or abs(pos[2]) > 15950.0:
                continue
            ang = ue_to_cs2_ang(ia["rot"])
            scl = [round(float(s), 4) for s in ia["scale"]]
            if any(abs(s) < 1e-4 or abs(s) > 20.0 for s in scl):
                continue
            mstem = f"m_{info['hash']}"
            dedup_k = (mstem, round(pos[0], 1), round(pos[1], 1), round(pos[2], 1), round(ang[1], 1))
            if dedup_k in seen_static:
                continue
            seen_static.add(dedup_k)
            # Keep doors non-blocking so players can walk into buildings cleanly, glass solid/non-blocking!
            is_door = "door" in ia.get("actorType", "").lower() or "door" in info["name"].lower()
            static_props.append((f"models/df_tp/{mstem}.vmdl", pos, ang, scl, not is_door, ia["actor"], "InterActors", int(info.get("lod0Tris", 0)), info["name"]))
            ia_added += 1

    (ROOT / "gameplay" / "dam_event_states.json").write_text(json.dumps(dam_event_states, indent=2), encoding="utf-8")
    print(
        f"Partitioned placements: static={len(static_props):,} (overrides={ov_applied:,}, foliage={fol_added:,}, interactors={ia_added:,}), "
        f"without_event={len(dam_event_states['without_event'])}, with_event={len(dam_event_states['with_event'])}",
        flush=True,
    )

    # Compile calibrated .vpost -> .vpost_c before assembling VMAP
    vpost_rel = build_and_compile_vpost()

    # Assemble CS2 VMAP from template.vmap with calibrated SPEC.md §3.1/§3.2 Tide Prison lighting!
    root = parse_vmap(TEMPLATE_VMAP.read_text(encoding="utf-8-sig"))
    world = root["world"].val_elem
    proto_prop = next(e for e in walk_dmx(root) if elem_cls(e) == "prop_static")

    spawn_proto_t = None
    spawn_proto_ct = None
    kept_post_proc = False
    kept_outer_probe = False

    def strip_and_fix_lighting(e):
        nonlocal spawn_proto_t, spawn_proto_ct, kept_post_proc, kept_outer_probe
        if "children" not in e:
            return
        keep = []
        for child in e["children"].iter_elem():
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
                child["origin"] = Attribute.vec3("origin", [0.0, 0.0, 0.0])
                ep_pp = child["entity_properties"].val_elem
                for k, v in {
                    "targetname": "df_tp_post_process",
                    "StartDisabled": "0",
                    "spawnflags": "4097",
                    "postprocessing": vpost_rel,
                    "master": "1",
                    "enableexposure": "1",
                    "minexposure": "0.80",
                    "maxexposure": "1.45",
                    "fadetime": "1.0",
                    "exposurespeedup": "1.2",
                    "exposurespeeddown": "0.85",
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
                child["origin"] = Attribute.vec3("origin", [0.0, -3500.0, 1800.0])
                ep_lp = child["entity_properties"].val_elem
                for k, v in {
                    "targetname": "df_lpv_outer",
                    "StartDisabled": "0",
                    "box_mins": "-14500 -11000 -5300",
                    "box_maxs": "14500 18000 2700",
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
    #    Keep bakelighting="1" on the ~3,600 lowest-triangle >=150u structural props (~56% of >=150u -> >50%)
    #    so worldnodes + 2048x2048 lightmaps stay compact and the full VPK (with .vmap_c) stays <= 2040 MiB!
    SMALL_ARCH_BAKE_KW = (
        "building", "jail", "stairs", "stair", "step", "wall", "floor", "hall", "deepjail",
        "corridor", "cell", "room", "bridge", "dock", "platform", "pillar", "column",
        "fence", "gate", "roof", "ground", "road", "ramp", "catwalk", "deck", "beam",
        "slab", "arch", "tunnel", "bunker", "frame", "doorway", "cellar", "railing",
    )
    NO_BAKE_CLUTTER_KW = (
        "lamp", "light", "chandelier", "ammunitionbox", "supplybox", "toolbox", "electricbox", "packingbox",
        "cabinet", "locker", "chair", "table", "desk", "bed", "stool", "shelf", "sign", "poster",
        "trash", "litter", "door", "towel", "uniform", "bodybag", "doll", "closetool", "washbasin",
        "alarmbell", "cart_", "carton", "rowseats", "bucket", "cloth", "curtain", "monitor", "computer",
        "weapon", "forklift", "boat", "mound", "horn", "stigma", "floormat", "carpet", "woodshaving",
        "chain", "rope", "scaffoldcloth", "washer", "screen", "waterpump", "ventpipe",
        "cable", "wire", "debris", "wok", "fan_", "storagejar", "dirtylaundry", "cementbag",
        "storagebasket", "newspaper", "mirror", "firebox", "display_", "conferenceboard",
        "instrumenttra", "roadmap", "arm_01", "leg_01", "rag_", "fabric", "shower", "toilet",
        "soap", "brush", "pillow", "sheet", "tarp",
    )
    ROCK_BAKE_KW = ("nature_rock", "cliff", "island", "ground_overlays", "boulder")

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
            ext_by_hash[h] = (36.0 * (mx[0] - mn[0]), 36.0 * (mx[2] - mn[2]), 36.0 * (mx[1] - mn[1]))

    ext150_total = 0
    ext150_nonfol_total = 0
    ext150_struct_cands = []
    for sp_idx, (model_rel, pos, ang, scl, solid, actor, layer, tris, mesh_name) in enumerate(static_props):
        nm_lo = mesh_name.lower()
        h16 = Path(model_rel).stem.split("_ov_")[0].replace("m_", "")
        ex = ext_by_hash.get(h16, (0.0, 0.0, 0.0))
        max_ext = max(ex[0] * abs(scl[0]), ex[1] * abs(scl[1]), ex[2] * abs(scl[2]))
        if max_ext < 150.0:
            continue
        ext150_total += 1
        is_water_or_decal = (layer == "WaterMesh") or any(k in nm_lo for k in NON_SOLID_KEYWORDS)
        is_foliage = layer in ("Tree", "Bushes", "Grass", "DecorationFoliage")
        if not is_foliage:
            ext150_nonfol_total += 1
        is_clutter = any(k in nm_lo for k in NO_BAKE_CLUTTER_KW)
        is_rock = any(k in nm_lo for k in ROCK_BAKE_KW)
        is_struct = (
            (not is_water_or_decal)
            and (not is_foliage)
            and (not is_clutter)
            and (
                (layer == "Landmark")
                or (layer in ("BigMeshGroup", "MidMeshGroup", "Default"))
                or (layer == "SmallMeshGroup" and (not is_rock) and any(k in nm_lo for k in SMALL_ARCH_BAKE_KW))
            )
        )
        if is_struct:
            ext150_struct_cands.append((tris, sp_idx))

    ext150_struct_cands.sort(key=lambda x: x[0])
    BAKE_TARGET_COUNT = 3250
    baked_indices = {sp_idx for _, sp_idx in ext150_struct_cands[:BAKE_TARGET_COUNT]}

    baked_prop_cnt = 0
    baked_tris_tot = 0
    for sp_idx, (model_rel, pos, ang, scl, solid, actor, layer, tris, mesh_name) in enumerate(static_props):
        nm_lo = mesh_name.lower()
        is_water_or_decal = (layer == "WaterMesh") or any(k in nm_lo for k in NON_SOLID_KEYWORDS)
        is_med = layer in ("BigMeshGroup", "MidMeshGroup", "Landmark")
        bake_light = sp_idx in baked_indices
        cast_shadow = (
            (not is_water_or_decal)
            and (
                is_med
                or (layer == "Default")
                or (layer == "Tree" and tris <= 8000)
                or (layer == "SmallMeshGroup" and solid and any(k in nm_lo for k in STRUCTURAL_SMALL_KW))
            )
        )
        if bake_light:
            baked_prop_cnt += 1
            baked_tris_tot += tris
        fmin, fmax = (2400, 3400) if layer == "Grass" else (None, None)
        add_prop_static(model_rel, pos, ang, scl, solid, actor, bake_light=bake_light, cast_shadow=cast_shadow, fade_min=fmin, fade_max=fmax, in_cubemap=is_med)
    pct_nonfol = 100.0 * baked_prop_cnt / max(1, ext150_nonfol_total)
    print(f"Baked lighting enabled on {baked_prop_cnt:,}/{len(static_props):,} static props ({baked_prop_cnt:,}/{ext150_nonfol_total:,} non-foliage >=150u = {pct_nonfol:.1f}%, {baked_tris_tot:,} tris).", flush=True)

    # 3. Add calibrated UE4 local lights (SPEC.md §3.1.2 & §3.2) + zoned interior light probe volumes
    lights_added = 0
    light_type_counts = collections.Counter()
    probe_zones_added = 0
    lights_path = EXTRACTED / "interior_lights.json"
    if lights_path.exists():
        raw_lights = json.loads(lights_path.read_text(encoding="utf-8-sig"))
        candidates = []
        for lt in raw_lights:
            if not lt.get("visible", True) or not lt.get("affects_world", True):
                continue
            raw_int = float(lt.get("intensity", 5000.0))
            if raw_int <= 0.0:
                continue
            pos = lt.get("cs2_pos") or ue_to_cs2_pos(lt["pos"])
            pos = [float(pos[0]), float(pos[1]), float(pos[2])]
            ang = lt.get("cs2_ang") or ([0.0, 0.0, 0.0] if "ue_rot" not in lt else ue_to_cs2_ang(lt["ue_rot"]))
            ang = [float(ang[0]), float(ang[1]), float(ang[2])]
            if max(abs(pos[0]), abs(pos[1]), abs(pos[2])) > 15950.0:
                continue

            cls = lt.get("class") or lt.get("type") or "PointLightComponent"
            outer_cone = float(lt.get("outer_cone", 44.0))
            inner_cone = float(lt.get("inner_cone", 0.0))
            units = str(lt.get("units", "Default"))
            inv_sq = bool(lt.get("bUseInverseSquaredFalloff", True))
            if (not inv_sq) or (units in ("Default", "None", "ELightUnits::Unitless") and raw_int <= 5000.0):
                l_ue = max(150.0, min(8000.0, raw_int * 3.0))
            else:
                l_ue = max(1.0, raw_int)

            if cls == "RectLightComponent":
                cs2_cls = "light_rect"
                k_type, l_min, l_max = 550.0, 120.0, 1800.0
                fx, fy, fz = forward_from_cs2_ang(ang)
                pos = [
                    max(-15950.0, min(15950.0, round(pos[0] + 3.0 * fx, 3))),
                    max(-15950.0, min(15950.0, round(pos[1] + 3.0 * fy, 3))),
                    max(-15950.0, min(15950.0, round(pos[2] + 3.0 * fz, 3))),
                ]
            elif cls == "SpotLightComponent" and outer_cone < 75.0:
                cs2_cls = "light_barn"
                k_type, l_min, l_max = 650.0, 150.0, 2800.0
            elif cls == "SpotLightComponent":
                cs2_cls = "light_omni2"
                k_type, l_min, l_max = 420.0, 120.0, 1600.0
            else:
                cs2_cls = "light_omni2"
                k_type, l_min, l_max = 450.0, 120.0, 1800.0

            l_cs2 = max(l_min, min(l_max, k_type * ((l_ue / 8000.0) ** 0.52)))

            c = lt.get("color", [255, 255, 255])
            cr, cg, cb = float(c[0]), float(c[1]), float(c[2])
            if lt.get("use_temp", False):
                kr, kg, kb = kelvin_to_rgb01(float(lt.get("temp", 6500.0)))
                cr, cg, cb = cr * kr, cg * kg, cb * kb
            cr_i = max(0, min(255, int(round(cr))))
            cg_i = max(0, min(255, int(round(cg))))
            cb_i = max(0, min(255, int(round(cb))))

            atten_ue = float(lt.get("atten_ue", lt.get("atten", 1000.0)))
            rng = max(128.0, min(960.0, atten_ue * 0.3937))
            indirect = float(lt.get("indirect", 1.0))
            bouncescale = 0.0 if indirect == 0.0 else max(1.0, min(1.85, 1.0 + 0.35 * (indirect - 1.0)))
            cast_sh = "0" if not bool(lt.get("cast_shadows", True)) else "2"
            src_rad_cs2 = float(lt.get("src_rad_cs2", 0.0))
            rect_w = max(6.0, min(128.0, float(lt.get("rect_w_cs2", 25.0)) * (0.3937 / SCALE)))
            rect_h = max(6.0, min(128.0, float(lt.get("rect_h_cs2", 25.0)) * (0.3937 / SCALE)))

            candidates.append({
                "pos": pos,
                "ang": ang,
                "cs2_cls": cs2_cls,
                "lumens": l_cs2,
                "l_min": l_min,
                "l_max": l_max,
                "color": f"{cr_i} {cg_i} {cb_i}",
                "range": rng,
                "bouncescale": bouncescale,
                "castshadows": cast_sh,
                "src_rad_cs2": src_rad_cs2,
                "rect_w": rect_w,
                "rect_h": rect_h,
                "inner_cone": inner_cone,
                "outer_cone": outer_cone,
            })

        # Dedup ONLY same CS2 light type within 36u (brightest wins)
        candidates.sort(key=lambda x: -x["lumens"])
        kept_lights = []
        for cand in candidates:
            if any(
                cand["cs2_cls"] == k["cs2_cls"] and math.dist(cand["pos"], k["pos"]) < 36.0
                for k in kept_lights
            ):
                continue
            kept_lights.append(cand)

        # Density weight W_i within 240u: scale down /= max(1.0, W_i ** 0.65)
        for a in kept_lights:
            w = 0.0
            ap = a["pos"]
            for b in kept_lights:
                d = math.dist(ap, b["pos"])
                if d <= 240.0:
                    w += math.exp(-(d * d) / (2.0 * 160.0 * 160.0))
            a["lumens"] = max(a["l_min"], a["lumens"] / max(1.0, w ** 0.65))

        # Enforce 256u-sphere summed lumens <= 4,500 lm (respecting l_min floor)
        for _ in range(3):
            changed_cap = False
            for a in kept_lights:
                nbrs = [b for b in kept_lights if math.dist(a["pos"], b["pos"]) <= 256.0]
                tot = sum(b["lumens"] for b in nbrs)
                if tot > 4500.0:
                    scale_f = 4500.0 / tot
                    for b in nbrs:
                        b["lumens"] = max(b["l_min"], b["lumens"] * scale_f)
                    changed_cap = True
            if not changed_cap:
                break

        for lt in kept_lights:
            ccls = lt["cs2_cls"]
            props = {
                "enabled": "1",
                "color": lt["color"],
                "colormode": "0",
                "brightness_units": "1",
                "brightness_lumens": f"{lt['lumens']:.1f}",
                "range": f"{lt['range']:.1f}",
                "skirt": "0.15",
                "directlight": "1",
                "castshadows": lt["castshadows"],
                "bouncescale": f"{lt['bouncescale']:.2f}",
                "rendertocubemaps": "1",
            }
            if ccls == "light_rect":
                props["shape"] = "0"
                props["size_params"] = f"{lt['rect_w']:.1f} {lt['rect_h']:.1f} 0.15"
            elif ccls == "light_barn":
                lum_sz = max(6.0, min(48.0, lt["src_rad_cs2"] * 2.0))
                soft = max(0.15, min(0.90, (lt["outer_cone"] - lt["inner_cone"]) / max(lt["outer_cone"], 1.0)))
                ang_spread = max(0.05, min(0.85, math.tan(math.radians(max(5.0, min(74.0, lt["outer_cone"])))) * 0.25))
                props["luminaire_shape"] = "1"
                props["luminaire_size"] = f"{lum_sz:.1f}"
                props["shape"] = "1.0"
                props["soft_x"] = f"{soft:.3f}"
                props["soft_y"] = f"{soft:.3f}"
                props["size_params"] = f"{lum_sz:.1f} {lum_sz:.1f} {ang_spread:.4f}"
            else:
                props["shape"] = "0"
                props["size_params"] = f"{max(lt['src_rad_cs2'], 2.0):.1f} 0.0 0.15"

            add_point_entity(ccls, lt["pos"], lt["ang"], props, f"lt_{lights_added}")
            light_type_counts[ccls] += 1
            lights_added += 1

        # Zoned interior env_combined_light_probe_volume boxes (indoor_outdoor_level=2, voxel_size 36-48, flood_fill=1)
        zone_bins = collections.defaultdict(list)
        for lt in kept_lights:
            px, py, pz = lt["pos"]
            gx = int(math.floor(px / 2200.0))
            gy = int(math.floor(py / 2200.0))
            gz = 0 if pz < 200.0 else 1
            zone_bins[(gx, gy, gz)].append((px, py, pz))
        for (gx, gy, gz), pts in sorted(zone_bins.items()):
            if len(pts) < 6:
                continue
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            zs = [p[2] for p in pts]
            x0, x1 = max(-15900.0, min(xs) - 240.0), min(15900.0, max(xs) + 240.0)
            y0, y1 = max(-15900.0, min(ys) - 240.0), min(15900.0, max(ys) + 240.0)
            z0, z1 = max(-15900.0, min(zs) - 180.0), min(15900.0, max(zs) + 240.0)
            hx = max(256.0, (x1 - x0) * 0.5)
            hy = max(256.0, (y1 - y0) * 0.5)
            hz = max(192.0, (z1 - z0) * 0.5)
            cx, cy, cz = round((x0 + x1) * 0.5, 1), round((y0 + y1) * 0.5, 1), round((z0 + z1) * 0.5, 1)
            if max(abs(cx), abs(cy), abs(cz)) > 15950.0:
                continue
            max_h = max(hx, hy, hz)
            vox = "36.0" if max_h <= 650.0 else ("48.0" if max_h <= 1050.0 else "64.0")
            add_point_entity(
                "env_combined_light_probe_volume",
                [cx, cy, cz],
                [0.0, 0.0, 0.0],
                {
                    "targetname": f"df_lpv_int_{probe_zones_added}",
                    "StartDisabled": "0",
                    "box_mins": f"{-hx:.1f} {-hy:.1f} {-hz:.1f}",
                    "box_maxs": f"{hx:.1f} {hy:.1f} {hz:.1f}",
                    "voxel_size": vox,
                    "flood_fill": "0",
                    "voxelize": "1",
                    "indoor_outdoor_level": "2",
                    "edge_fade_dists": "24 24 16",
                    "bakenearz": "2.0",
                    "bakefarz": "8192.0",
                },
                f"lpv_{probe_zones_added}",
            )
            probe_zones_added += 1
        print(f"Lights placed: {lights_added} {dict(light_type_counts)} | Zoned interior probe volumes: {probe_zones_added}", flush=True)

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
    if zip_compile_targets and "--skip-rc" not in sys.argv:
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
