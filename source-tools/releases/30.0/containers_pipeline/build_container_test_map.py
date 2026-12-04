#!/usr/bin/env python3
"""
Build, compile, and pack the CS2 Delta Force Grand Container & All-Tier Item Exhibition Map
(df_container_test.vpk) featuring:
  - ALL 47 animated Delta Force containers (North/South facing rows with open/close anims & Search UI)
  - ALL 550 unique compiled White (Q1) -> Red (Q6) 3D item models on labeled rarity-grouped pedestals
  - Center interactive loose-loot showcase table (12 pickupable/droppable items, 2 per tier)
AND patch df_spaceport_release30_0.vpk with all 47 animated containers + 351 White-Gold items + 352 icons.
"""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import copy, hashlib, io, json, os, re, shutil, struct, subprocess, sys, uuid

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

WORK = Path(r"F:\dfcs\df-containers-20261204")
OLD = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105")
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
SRV = Path(r"F:\dfcs\cs2-spaceport-private\latest-20261104")
ATTEMPT6 = Path(r"F:\dfcs\df-door-glass-box-proof-20261110\attempt6")
DOOR_DIR = Path(r"F:\dfcs\df-door-glass-test-20261201")
SINGLE_G = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
ITEM_PHYS_G = Path(r"F:\dfcs\df-spaceport-single-20261201\item_phys_work\game\itemphys")
RF_G = Path(r"F:\dfcs\df-spaceport-single-20261201\red_fix_work\game\redfix")
RED_G = Path(r"F:\dfcs\df-red-reexport-20261201\game\kat")
V270_G = Path(r"F:\dfcs\df-item-v270-assets-20261109\game\kat")
SP30_VPK = Path(r"F:\dfcs\df-spaceport-single-20261201\out\df_spaceport_release30_0.vpk")
CAT_DIR = Path(r"F:\dfcs\cs2-spaceport-private\itemspawner")

R = WORK / "map_build"
A = R / "content/ctest"
G = R / "game/ctest"
NAME = "df_container_test"
TOKEN = "df-container-test-20261204-v2-all550-47cnt"
EXE = CS / "game/bin/win64/resourcecompiler.exe"
S2V = OLD / "vrf/Source2Viewer-CLI.exe"
PACK_REPLACE = Path(r"F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll")

def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def extract_rerl_refs(b: bytes) -> list[str]:
    if len(b) < 20:
        return []
    _, _, _, off, n = struct.unpack_from("<IHHII", b)
    out = []
    for i in range(n):
        q = 8 + off + 12 * i
        if q + 12 > len(b) or b[q:q+4] != b"RERL":
            continue
        start = q + 4 + struct.unpack_from("<I", b, q+4)[0]
        size = struct.unpack_from("<I", b, q+8)[0]
        bb = b[start:start+size]
        o, c = struct.unpack_from("<II", bb)
        for j in range(c):
            x = o + 16 * j
            pos = x + 8 + struct.unpack_from("<q", bb, x+8)[0]
            out.append(bb[pos:bb.index(b"\0", pos)].decode("utf-8", errors="ignore"))
    return out

def write_cs2_box_obj(path: Path, x0, x1, y0, y1, z0, z1):
    import numpy as np, trimesh
    ext = [max(1.0, x1 - x0), max(1.0, y1 - y0), max(1.0, z1 - z0)]
    ctr = [(x0 + x1) * 0.5, (y0 + y1) * 0.5, (z0 + z1) * 0.5]
    mesh = trimesh.creation.box(extents=ext)
    mesh.apply_translation(ctr)
    mesh.vertices = np.asarray(mesh.vertices)[:, [1, 2, 0]]
    mesh.export(path)

def make_box_vmdl(vmdl_path: Path, render_rel: str, phys_rel: str):
    tpl = (DOOR_DIR / "content/proof/models/floor.vmdl").read_text(encoding="utf-8")
    tpl = tpl.replace("models/floor-render.obj", render_rel).replace("models/floor-box.obj", phys_rel)
    vmdl_path.write_text(tpl, encoding="utf-8")

def fmt_val(v: int) -> str:
    if v >= 1_000_000: return f"${v/1_000_000:.2f}M"
    if v >= 1_000: return f"${v/1_000:.1f}K"
    return f"${v}"

def load_all_unique_items():
    manifest = {r["id"]: r for r in json.loads((CAT_DIR / "manifest.json").read_text(encoding="utf-8"))}
    vmdl_man = json.loads((CAT_DIR / "item-vmdl-manifest.json").read_text(encoding="utf-8"))["items"]
    enriched = {r["id"]: r for r in json.loads((CAT_DIR / "items-catalog.json").read_text(encoding="utf-8"))}
    receipt = set(json.loads((CAT_DIR / "verified-pack-receipt.json").read_text(encoding="utf-8"))["models"])

    by_vmdl = {}
    for vr in vmdl_man:
        if vr.get("status") != "ready": continue
        vp = vr.get("vmdlPath")
        if not vp or vp not in receipt: continue
        iid = vr["itemId"]
        mrow = manifest.get(iid, {})
        erow = enriched.get(iid, {})
        q = int(mrow.get("quality", erow.get("quality", 1)))
        if q < 1: q = 1
        if q > 6: q = 6
        nm = (erow.get("name_en") or mrow.get("name_localized") or vr.get("name") or iid).strip()
        gw = int(erow.get("gridW", 1))
        gh = int(erow.get("gridH", 1))
        price = int(erow.get("price", 0))
        is_key = iid.startswith("1505") or mrow.get("section") == "keycards"
        cand = {"id": iid, "name": nm, "quality": q, "vmdl": vp, "gw": gw, "gh": gh, "price": price, "is_key": is_key}
        # Prefer non-keycard / higher price / English-named representative per unique VMDL
        if vp not in by_vmdl:
            by_vmdl[vp] = cand
        else:
            prev = by_vmdl[vp]
            if (prev["is_key"] and not is_key) or (prev["price"] < price and prev["is_key"] == is_key):
                by_vmdl[vp] = cand
    items = list(by_vmdl.values())
    items.sort(key=lambda x: (x["quality"], x["is_key"], -x["price"], x["name"]))
    return items

def run():
    sys.path.insert(0, str(OLD))

    for d in [G, A / "models", A / "maps", R / "logs", WORK / "out", R / "extracted_deps"]:
        d.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
        p = R / "env" / k
        p.mkdir(parents=True, exist_ok=True)
        env[k] = str(p)

    # Junctions for fast zero-copy compile (including existing Red item models!)
    for jpath, target in [
        (R / "game/csgo", CS / "game/csgo"),
        (R / "game/core", CS / "game/core"),
        (R / "game/single_base", SINGLE_G),
        (R / "game/itemphys_base", ITEM_PHYS_G),
        (R / "game/rf_base", RF_G),
        (R / "game/red_base", RED_G),
        (R / "game/v270_base", V270_G),
    ]:
        if not jpath.exists() and target.exists():
            subprocess.run(["cmd", "/c", "mklink", "/J", str(jpath), str(target)], check=True, capture_output=True)

    gi = (CS / "game/csgo/gameinfo.gi").read_text(encoding="utf-8")
    gi = gi.replace(
        "Game\tcsgo",
        "Game\tctest\n\t\t\tGame\tsingle_base\n\t\t\tGame\titemphys_base\n\t\t\tGame\trf_base\n\t\t\tGame\tred_base\n\t\t\tGame\tv270_base\n\t\t\tGame\tcsgo",
    ).replace("Mod\t\tcsgo", "Mod\t\tctest")
    (G / "gameinfo.gi").write_text(gi, encoding="utf-8")

    pack_only = "--pack-only" in sys.argv
    specs = json.loads((WORK / "containers_spec.json").read_text(encoding="utf-8"))
    bounds = json.loads((WORK / "compiled_containers_bounds.json").read_text(encoding="utf-8"))
    ordered = sorted(specs, key=lambda d: (d["tier"], d["name"]))

    if not pack_only:
        _compile_map(env, ordered, bounds)
    _pack_all(ordered)

def _compile_map(env, ordered, bounds):
    from generate_vmap import parse, walk, cls
    from srctools.dmx import Attribute, ValueType
    from srctools.vpk import VPK

    items = load_all_unique_items()
    print(f"Showcasing ALL {len(ordered)} animated containers + ALL {len(items)} unique White->Red 3D item models!", flush=True)

    # Pre-resolve any Spaceport-only compiled item models to G so resourcecompiler finds all 550!
    sp_vpk = VPK(SP30_VPK)
    search_dirs = [SINGLE_G, ITEM_PHYS_G, RF_G, RED_G, V270_G]

    def find_vmdl_c(vmdl_rel: str) -> Path:
        k = vmdl_rel.lower().replace("\\", "/") + "_c"
        for d in search_dirs:
            p = d / k
            if p.is_file():
                return p
        outp = G / k
        if not outp.is_file() and k in sp_vpk:
            outp.parent.mkdir(parents=True, exist_ok=True)
            outp.write_bytes(sp_vpk[k].read())
        return outp

    def measure_z(vmdl_rel: str):
        cp = find_vmdl_c(vmdl_rel)
        if not cp.is_file():
            return (vmdl_rel, 0.0, 12.0)
        r = subprocess.run([str(S2V), "-i", str(cp), "--block", "MDAT"], capture_output=True, text=True)
        m1 = re.search(r"m_vMinBounds\s*=\s*\[\s*([-\d.eE+]+),\s*([-\d.eE+]+),\s*([-\d.eE+]+)\s*\]", r.stdout)
        m2 = re.search(r"m_vMaxBounds\s*=\s*\[\s*([-\d.eE+]+),\s*([-\d.eE+]+),\s*([-\d.eE+]+)\s*\]", r.stdout)
        if m1 and m2:
            return (vmdl_rel, float(m1.group(3)), float(m2.group(3)))
        return (vmdl_rel, 0.0, 12.0)

    print("Measuring exact MDAT Z bounds for all 550 item models...", flush=True)
    with ThreadPoolExecutor(max_workers=12) as ex:
        z_bounds = {rel: (zmin, zmax) for rel, zmin, zmax in ex.map(measure_z, [it["vmdl"] for it in items])}

    # Group items by rarity Q1..Q6 and compute exact museum row layout!
    # Museum starts behind North container row at Y = 500, rows go toward +Y
    cols_per_row = 28
    dx_item = 112.0
    dy_row = 128.0
    start_x_item = -((cols_per_row - 1) * dx_item * 0.5)  # -1512 .. +1512

    rarity_meta = {
        1: ("WHITE // COMMON (Q1)",     "210 215 225 255"),
        2: ("GREEN // UNCOMMON (Q2)",   "56 217 124 255"),
        3: ("BLUE // RARE (Q3)",        "69 166 255 255"),
        4: ("PURPLE // EPIC (Q4)",      "192 107 255 255"),
        5: ("GOLD // LEGENDARY (Q5)",   "245 184 46 255"),
        6: ("RED // MYTHIC (Q6)",       "255 84 80 255"),
    }

    museum_placements = []  # (item, x, y, z_item, z_lbl, color)
    wing_banners = []       # (y, title, color)
    pedestal_rows_y = []    # y centers for continuous display tables

    cur_y = 520.0
    for q in [1, 2, 3, 4, 5, 6]:
        grp = [it for it in items if it["quality"] == q]
        if not grp: continue
        rtitle, rcolor = rarity_meta[q]
        wing_banners.append((cur_y - 36.0, f"{rtitle}  —  {len(grp)} UNIQUE 3D MODELS", rcolor))
        nrows = (len(grp) + cols_per_row - 1) // cols_per_row
        for r_idx in range(nrows):
            ry = cur_y + r_idx * dy_row
            pedestal_rows_y.append(ry)
            row_items = grp[r_idx * cols_per_row : (r_idx + 1) * cols_per_row]
            for c_idx, it in enumerate(row_items):
                x = round(start_x_item + c_idx * dx_item, 1)
                zmin, zmax = z_bounds.get(it["vmdl"], (0.0, 12.0))
                # Pedestal top is Z = 32 -> item sits flush at Z = 32 - zmin
                item_z = round(32.0 - zmin, 2)
                lbl_z = round(max(48.0, item_z + zmax + 12.0), 1)
                museum_placements.append((it, x, ry, item_z, lbl_z, rcolor))
        cur_y += nrows * dy_row + 84.0

    max_y_floor = max(1200.0, cur_y + 180.0)
    print(f"Museum layout: {len(pedestal_rows_y)} display rows across 6 rarity wings (Y=520..{cur_y:.0f})", flush=True)

    # 1. Build floor, center interactive table, and single reusable museum pedestal strip model!
    print("Compiling gallery geometry (floor + showcase table + museum shelf)...", flush=True)
    make_box_vmdl(A / "models/floor.vmdl", "models/floor-render.obj", "models/floor-box.obj")
    write_cs2_box_obj(A / "models/floor-render.obj", -1850, 1850, -560, max_y_floor, -32, 0)
    write_cs2_box_obj(A / "models/floor-box.obj",    -1850, 1850, -560, max_y_floor, -32, 0)

    make_box_vmdl(A / "models/showcase_table.vmdl", "models/table-render.obj", "models/table-box.obj")
    write_cs2_box_obj(A / "models/table-render.obj", -380, 380, -30, 30, 0, 32)
    write_cs2_box_obj(A / "models/table-box.obj",    -380, 380, -30, 30, 0, 32)

    make_box_vmdl(A / "models/museum_shelf.vmdl", "models/shelf-render.obj", "models/shelf-box.obj")
    write_cs2_box_obj(A / "models/shelf-render.obj", -1560, 1560, -24, 24, 0, 32)
    write_cs2_box_obj(A / "models/shelf-box.obj",    -1560, 1560, -24, 24, 0, 32)

    for mname in ["floor.vmdl", "showcase_table.vmdl", "museum_shelf.vmdl"]:
        rc = subprocess.run(
            [str(EXE), "-i", str(A / "models" / mname), "-game", str(G), "-nop4", "-fshallow", "-outroot", str(R / "game")],
            cwd=R, env=env, capture_output=True, text=True,
        )
        assert rc.returncode == 0, (mname, rc.stdout[-800:], rc.stderr[-800:])

    # 2. Build VMAP from proven template
    tpl_root = parse((OLD / "template.vmap").read_text(encoding="utf-8"))
    tpl_children = list(tpl_root["world"].val_elem["children"].iter_elem())
    proto = copy.deepcopy(next(e for e in tpl_children if cls(e) == "prop_static"))
    sky_ent = copy.deepcopy(next(e for e in tpl_children if cls(e) == "env_sky"))
    sun_ent = copy.deepcopy(next(e for e in tpl_children if cls(e) == "light_environment"))

    root = parse((ATTEMPT6 / "content/proof/maps/df_door_glass_box_proof_20261110.vmap").read_text(encoding="utf-8"))
    root["world"].val_elem["children"] = Attribute.array("children", ValueType.ELEMENT, [])

    for idx, env_e in enumerate([sky_ent, sun_ent]):
        for j, n in enumerate(walk(env_e)):
            n.uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"{TOKEN}/env_{idx}/{j}")
        env_e["nodeID"] = 50 + idx
        root["world"].val_elem["children"].append(env_e)

    ent_count = 0
    def ent(name, classname, model, origin, angles=[0, 0, 0], scales=[1, 1, 1], **kv):
        nonlocal ent_count
        e = copy.deepcopy(proto)
        for j, n in enumerate(walk(e)):
            n.uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"{TOKEN}/{name}/{j}")
        e["nodeID"] = 100 + ent_count
        ent_count += 1
        e["children"] = Attribute.array("children", ValueType.ELEMENT, [])
        e["origin"] = Attribute.vec3("origin", origin)
        e["angles"] = Attribute.angle("angles", angles)
        e["scales"] = Attribute.vec3("scales", scales)
        ep = e["entity_properties"].val_elem
        for k in list(ep):
            del ep[k]
        props = dict(classname=classname, targetname=name, **{k: str(v) for k, v in kv.items()})
        if model:
            props["model"] = model
        for k, v in props.items():
            ep[k] = str(v)
        if "connectionsData" in e:
            e["connectionsData"] = Attribute.array("connectionsData", ValueType.ELEMENT, [])
        root["world"].val_elem["children"].append(e)

    # Floor & Center Loose-Loot Showcase Table
    ent("gallery_floor", "prop_static", "models/floor.vmdl", [0, 0, 0], solid=6)
    ent("showcase_table", "prop_static", "models/showcase_table.vmdl", [0, 0, 0], solid=6)

    # Overhead worldtext banners
    ent(
        "banner_north", "point_worldtext", None, [0, 260, 155],
        angles=[0, 0, 90],
        message=f"ALL {len(ordered)} DELTA FORCE ANIMATED CONTAINERS | Press [E] to Open & Search | !cclose all | !crefill | !cstats",
        enabled=1, fullbright=1, color="15 247 150 255",
        world_units_per_pixel=0.18, font_size=30, font_name="Arial", justify_horizontal=1, reorient_mode=0,
    )
    ent(
        "banner_table", "point_worldtext", None, [0, 0, 76],
        angles=[0, 0, 90],
        message=f"PICKABLE LOOSE ITEMS (WHITE->RED) | [E] Pick Up | [B] Bag | WALK NORTH -> ALL {len(items)} 3D ITEM MODELS MUSEUM",
        enabled=1, fullbright=1, color="245 184 46 255",
        world_units_per_pixel=0.14, font_size=24, font_name="Arial", justify_horizontal=1, reorient_mode=0,
    )

    # Exact 47 container labels matching ContainerSystem.SpawnContainerTestGallery()!
    half = (len(ordered) + 1) // 2
    spacing = 128.0
    start_x = -((half - 1) * spacing * 0.5)
    for i, cdef in enumerate(ordered):
        north = i < half
        col = i if north else (i - half)
        x = round(start_x + col * spacing, 1)
        y = 220.0 if north else -220.0
        b = bounds.get(cdef["id"], {})
        zoff = float(cdef.get("zOffset", 0.0))
        max_z = float(b.get("max", [0, 0, 48])[2]) + zoff
        lbl_z = round(max(44.0, max_z + 18.0), 1)
        lbl_ang = [0, 0, 90] if north else [0, 180, 90]
        tier = cdef["tier"]
        color = {
            "T0": "255 84 80 255",
            "T1": "245 184 46 255",
            "T2": "192 107 255 255",
            "T3": "69 166 255 255",
        }.get(tier, "220 230 235 255")
        lbl = f"{cdef['name']} | {cdef['gridW']}x{cdef['gridH']} | {tier}"
        ent(
            f"clbl_{i:02d}_{cdef['id']}", "point_worldtext", None, [x, y, lbl_z],
            angles=lbl_ang, message=lbl, enabled=1, fullbright=1,
            color=color, world_units_per_pixel=0.10,
            font_size=20, font_name="Arial", justify_horizontal=1, reorient_mode=0,
        )

    # Grand Item Museum: Pedestal strips + Rarity Wing Banners + ALL 550 unique 3D items (prop_static) + labels!
    for r_idx, ry in enumerate(pedestal_rows_y):
        ent(f"shelf_{r_idx:02d}", "prop_static", "models/museum_shelf.vmdl", [0, ry, 0], solid=6)

    for w_idx, (by, btitle, bcol) in enumerate(wing_banners):
        ent(
            f"wing_{w_idx}", "point_worldtext", None, [0, by, 96],
            angles=[0, 0, 90], message=btitle, enabled=1, fullbright=1,
            color=bcol, world_units_per_pixel=0.22,
            font_size=34, font_name="Arial", justify_horizontal=1, reorient_mode=0,
        )

    for idx, (it, x, y, item_z, lbl_z, rcolor) in enumerate(museum_placements):
        ent(f"itm_{idx:03d}_{it['id']}", "prop_static", it["vmdl"], [x, y, item_z], angles=[0, 270, 0], solid=6)
        safe_nm = "".join(ch for ch in it["name"] if 32 <= ord(ch) < 127)[:22].strip() or it["id"]
        lbl = f"{safe_nm} | {it['gw']}x{it['gh']} | {fmt_val(it['price'])}"
        ent(
            f"ilbl_{idx:03d}", "point_worldtext", None, [x, y, lbl_z],
            angles=[0, 0, 90], message=lbl, enabled=1, fullbright=1,
            color=rcolor, world_units_per_pixel=0.09,
            font_size=18, font_name="Arial", justify_horizontal=1, reorient_mode=0,
        )

    # 8 CT + 8 T spawns along the spacious center aisle facing North/South container rows
    for i, sx in enumerate([-520, -370, -220, -70, 70, 220, 370, 520]):
        ent(f"spawn_ct_{i}", "info_player_counterterrorist", None, [sx, -110, 8], angles=[0, 90, 0])
        ent(f"spawn_t_{i}",  "info_player_terrorist",        None, [sx,  110, 8], angles=[0, 270, 0])

    # Export VMAP & compile
    buf = io.BytesIO()
    root.export_kv2(buf, fmt_name="vmap", fmt_ver=40, unicode="silent", flat=True)
    text = re.sub(r'"string"\s+"__U64__([^"]+)"', r'"uint64" "\1"', buf.getvalue().decode("utf-8"))
    text = text.replace("encoding keyvalues2 1", "encoding keyvalues2 4")
    mp = A / "maps" / f"{NAME}.vmap"
    mp.write_text(text, encoding="utf-8")
    print(f"Wrote {mp} ({mp.stat().st_size/1024:.1f} KB, {ent_count} entities), compiling world...", flush=True)

    rc = subprocess.run(
        [str(EXE), "-i", str(mp), "-game", str(G), "-nop4", "-fshallow",
         "-outroot", str(R / "game"), "-world", "-entities", "-phys", "-nobakedlighting"],
        cwd=R, env=env, capture_output=True, text=True, timeout=600,
    )
    (R / "logs/compile_world.log").write_text(rc.stdout + "\n" + rc.stderr, encoding="utf-8")
    assert rc.returncode == 0, ("world compile failed", rc.stdout[-1200:], rc.stderr[-1200:])
    print("World compile OK!", flush=True)

def _pack_all(ordered):
    from srctools.vpk import VPK

    base_vpk_path = G / "maps" / f"{NAME}.vpk"
    base_vpk = VPK(base_vpk_path)
    stock_vpk = VPK(CS / "game/csgo/pak01_dir.vpk")
    core_vpk = VPK(CS / "game/core/pak01_dir.vpk")
    sp_vpk = VPK(SP30_VPK)
    ext_cache = R / "extracted_deps"

    def resolve_dep(k: str):
        for d in (G, SINGLE_G, ITEM_PHYS_G, RF_G, RED_G, V270_G):
            p = d / k
            if p.is_file():
                return str(p)
        if k in sp_vpk:
            outp = ext_cache / k
            if not outp.is_file():
                outp.parent.mkdir(parents=True, exist_ok=True)
                outp.write_bytes(sp_vpk[k].read())
            return str(outp)
        return None

    # A) New assets packed into BOTH df_container_test.vpk AND df_spaceport_release30_0.vpk
    new_pack: dict[str, str] = {}

    # ALL 47 animated containers
    for cdef in ordered:
        vmdl_rel = cdef.get("vmdl") or f"models/df_containers/{cdef['id']}/{cdef['id']}.vmdl"
        k = vmdl_rel.lower().replace("\\", "/") + "_c"
        p = resolve_dep(k)
        assert p, f"Missing container vmdl_c: {k}"
        new_pack[k] = p

    # All 351 compiled White-Gold item models
    compiled_keys = json.loads((WORK / "compiled_item_keys.json").read_text(encoding="utf-8"))
    for key in compiled_keys:
        k = f"models/df_items_all/{key}.vmdl_c"
        p = SINGLE_G / k
        assert p.is_file(), f"Missing item vmdl_c: {p}"
        new_pack[k] = str(p)

    # All 352 newly compiled 2D icons
    for ic in sorted((SINGLE_G / "panorama/images/custom_game/df_items_all").glob("ic_*.vtex_c")):
        k = f"panorama/images/custom_game/df_items_all/{ic.name}"
        new_pack[k] = str(ic)

    # Newly compiled Panorama Container Search UI & updated Inventory UI
    for rel in [
        "panorama/layout/custom_game/raid_container_search.vxml_c",
        "panorama/styles/custom_game/raid_container_search.vcss_c",
        "panorama/layout/custom_game/raid_inventory.vxml_c",
        "panorama/styles/custom_game/raid_inventory.vcss_c",
    ]:
        p = SINGLE_G / rel
        assert p.is_file(), f"Missing Panorama file: {p}"
        new_pack[rel] = str(p)

    # Resolve recursive RERL deps for new_pack
    pending = list(new_pack.keys())
    seen = set()
    missing = []
    while pending:
        key = pending.pop()
        if key in seen: continue
        seen.add(key)
        bdata = Path(new_pack[key]).read_bytes()
        if not key.endswith("_c"): continue
        for ref in extract_rerl_refs(bdata):
            k = ref.lower().replace("\\", "/") + "_c"
            if k in new_pack: continue
            p = resolve_dep(k)
            if p is not None:
                new_pack[k] = p
                pending.append(k)
            elif k in stock_vpk or k in core_vpk or k.endswith("/world_visibility.vvis_c"):
                pass
            else:
                missing.append((key, k))
    assert not missing, f"Missing new_pack dependencies ({len(missing)}): {missing[:10]}"
    print(f"New assets dependency closure PASSED: {len(new_pack)} files (0 missing!)", flush=True)

    # B) Full pack for df_container_test.vpk = new_pack + all 199 existing Red/Keycard models + existing Panorama UI/icons
    ctest_extra = dict(new_pack)
    receipt = json.loads((CAT_DIR / "verified-pack-receipt.json").read_text(encoding="utf-8"))
    for vmdl in receipt["models"]:
        k = vmdl.lower().replace("\\", "/") + "_c"
        if k not in ctest_extra:
            p = resolve_dep(k)
            assert p, f"Missing receipt item model: {k}"
            ctest_extra[k] = p

    for fname in sp_vpk.filenames():
        fl = fname.lower().replace("\\", "/")
        if fl.startswith("panorama/") and fl not in ctest_extra:
            p = resolve_dep(fl)
            if p:
                ctest_extra[fl] = p

    pending = list(base_vpk.filenames()) + list(ctest_extra.keys())
    seen = set()
    missing = []
    while pending:
        key = pending.pop()
        if key in seen: continue
        seen.add(key)
        bdata = Path(ctest_extra[key]).read_bytes() if key in ctest_extra else base_vpk[key].read()
        if not key.endswith("_c"): continue
        for ref in extract_rerl_refs(bdata):
            k = ref.lower().replace("\\", "/") + "_c"
            if k in base_vpk:
                pending.append(k)
            elif k in ctest_extra:
                continue
            elif (p := resolve_dep(k)) is not None:
                ctest_extra[k] = p
                pending.append(k)
            elif k in stock_vpk or k in core_vpk or k.endswith("/world_visibility.vvis_c"):
                pass
            else:
                missing.append((key, k))
    assert not missing, f"Missing ctest dependencies ({len(missing)}): {missing[:10]}"
    print(f"df_container_test dependency closure PASSED: {len(ctest_extra)} custom files (0 missing!)", flush=True)

    # 5. Pack df_container_test.vpk & verify
    ctest_man = R / "CTEST-PACK-MANIFEST.json"
    ctest_man.write_text(json.dumps(ctest_extra, indent=2), encoding="utf-8")
    out_ctest = WORK / "out" / f"{NAME}.vpk"
    rp = subprocess.run(["dotnet", str(PACK_REPLACE), str(base_vpk_path), str(ctest_man), str(out_ctest)], capture_output=True, text=True)
    assert rp.returncode == 0, (rp.stdout, rp.stderr)
    print(rp.stdout.strip(), flush=True)

    rv = subprocess.run([str(S2V), "-i", str(out_ctest), "--vpk_verify"], capture_output=True, text=True)
    assert rv.returncode == 0, (rv.stdout, rv.stderr)
    h_ctest = sha256_file(out_ctest)
    print(f"VERIFIED df_container_test.vpk: {out_ctest.stat().st_size/1048576:.2f} MiB, sha256={h_ctest[:16]}", flush=True)

    # 6. Patch df_spaceport_release30_0.vpk with new_pack & verify
    sp_man = R / "SP30-PATCH-MANIFEST.json"
    sp_man.write_text(json.dumps(new_pack, indent=2), encoding="utf-8")
    out_sp30 = WORK / "out" / "df_spaceport_release30_0.vpk"
    print(f"Patching {SP30_VPK.name} with {len(new_pack)} new container/item/UI files...", flush=True)
    rp2 = subprocess.run(["dotnet", str(PACK_REPLACE), str(SP30_VPK), str(sp_man), str(out_sp30)], capture_output=True, text=True)
    assert rp2.returncode == 0, (rp2.stdout, rp2.stderr)
    print(rp2.stdout.strip(), flush=True)

    rv2 = subprocess.run([str(S2V), "-i", str(out_sp30), "--vpk_verify"], capture_output=True, text=True)
    assert rv2.returncode == 0, (rv2.stdout, rv2.stderr)
    h_sp30 = sha256_file(out_sp30)
    print(f"VERIFIED patched df_spaceport_release30_0.vpk: {out_sp30.stat().st_size/1048576:.2f} MiB, sha256={h_sp30[:16]}", flush=True)

if __name__ == "__main__":
    run()
