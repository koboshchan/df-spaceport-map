import collections
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

R = Path(r"F:\dfcs\df-spaceport-single-20261201")
G = R / "game" / "single"
BASE_VPK = Path(r"F:\dfcs\cs2-spaceport-private\latest-20261104\df_spaceport_release30_0.vpk")
COMPILED_MAP_VPK = G / "maps" / "df_spaceport_release30_0.vpk"
PHYS_MODELS_DIR = Path(r"F:\dfcs\df-physics-audit-20261206\rebuild\game\single\models\df_v24")
PACK_REPLACE = Path(r"F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll")
S2V_CLI = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe")
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
OUT_VPK = R / "out" / "df_spaceport_release30_0_dev.vpk"
STAGE_DIR = R / "stage_r30_dev"

def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def read_vpk_index(vpk_path: Path):
    def read_cstr(f):
        buf = bytearray()
        while True:
            b = f.read(1)
            if not b or b == b"\x00":
                return buf.decode("utf-8", "replace")
            buf.extend(b)
    entries = {}
    with open(vpk_path, "rb") as f:
        sig, ver, tree_sz = struct.unpack("<III", f.read(12))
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

def parse_rerl(blob: bytes):
    if len(blob) < 16:
        return []
    file_sz, hdr_ver, ver, block_off, block_cnt = struct.unpack_from("<IHHII", blob, 0)
    if block_cnt > 64 or block_off > len(blob):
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
                rid, str_off = struct.unpack_from("<QQ", blob, epos)
                spos = epos + 8 + str_off
                end = blob.find(b"\x00", spos)
                if end != -1:
                    refs.append(blob[spos:end].decode("utf-8", "ignore").lower().replace("\\", "/"))
    return refs

def main():
    assert BASE_VPK.is_file(), f"Missing base VPK: {BASE_VPK}"
    # Optional CLI arg: --map-name <name> (e.g. kobosh_dfcs_spaceport or kobosh_dfcs_spaceport_dev_<hash>)
    map_name = "df_spaceport_release30_0"
    if "--map-name" in sys.argv:
        idx = sys.argv.index("--map-name")
        if idx + 1 < len(sys.argv):
            map_name = sys.argv[idx + 1].strip()
    mn = map_name.lower()
    compiled_vpk = G / "maps" / f"{mn}.vpk"
    if not compiled_vpk.is_file():
        compiled_vpk = COMPILED_MAP_VPK
    assert compiled_vpk.is_file(), f"Missing compiled map VPK: {compiled_vpk}"
    out_vpk = R / "out" / f"{map_name}.vpk" if map_name != "df_spaceport_release30_0" else OUT_VPK

    if STAGE_DIR.exists():
        shutil.rmtree(STAGE_DIR)
    STAGE_DIR.mkdir(parents=True)

    manifest = {}

    # 1. Option A: Extract ALL compiled map lumps (vmap_c, world.vwrld_c, world.vrman_c, world_visibility.vvis_c,
    #    world_physics.*, worldnodes/*, entities/*, lightmaps/*, cubemaps/*) from fresh compiled_vpk!
    base_entries = read_vpk_index(BASE_VPK)
    map_idx = read_vpk_index(compiled_vpk)
    remove_prefixes = []

    map_lumps_extracted = 0
    with open(compiled_vpk, "rb") as f:
        for rel, (_, off, elen, pl) in sorted(map_idx.items()):
            if rel == f"maps/{mn}.vmap_c" or rel.startswith(f"maps/{mn}/"):
                f.seek(off)
                blob = pl + f.read(elen)
                out_p = STAGE_DIR / rel
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_bytes(blob)
                manifest[rel] = str(out_p)
                map_lumps_extracted += 1
    assert f"maps/{mn}.vmap_c" in manifest, f"Missing maps/{mn}.vmap_c in {compiled_vpk}"
    assert f"maps/{mn}/world_physics.vmdl_c" in manifest, f"Missing maps/{mn}/world_physics.vmdl_c in {compiled_vpk}"

    # If compiled_vpk omitted world_visibility.vvis_c (e.g. partial compile without vis build), carry over BASE_VPK vvis_c so world.vrman_c resolves 100%!
    vvis_rel = f"maps/{mn}/world_visibility.vvis_c"
    if vvis_rel not in manifest and "maps/df_spaceport_release30_0/world_visibility.vvis_c" in base_entries:
        with open(BASE_VPK, "rb") as bf:
            _, off, elen, pl = base_entries["maps/df_spaceport_release30_0/world_visibility.vvis_c"]
            bf.seek(off)
            vvis_dst = STAGE_DIR / vvis_rel
            vvis_dst.parent.mkdir(parents=True, exist_ok=True)
            vvis_dst.write_bytes(pl + bf.read(elen))
            manifest[vvis_rel] = str(vvis_dst)
            map_lumps_extracted += 1

    # Alias radar overview txt + overhead map texture under <mn> and strip stale df_spaceport_release30_0 map lumps!
    if mn != "df_spaceport_release30_0":
        with open(BASE_VPK, "rb") as bf:
            ov_key = "resource/overviews/df_spaceport_release30_0.txt"
            if ov_key in base_entries:
                _, off, elen, pl = base_entries[ov_key]
                bf.seek(off)
                ov_txt = (pl + bf.read(elen)).decode("utf-8", "replace").replace("df_spaceport_release30_0", mn)
                ov_dst = STAGE_DIR / f"resource/overviews/{mn}.txt"
                ov_dst.parent.mkdir(parents=True, exist_ok=True)
                ov_dst.write_text(ov_txt, encoding="utf-8")
                manifest[f"resource/overviews/{mn}.txt"] = str(ov_dst)
            rd_key = "panorama/images/overheadmaps/df_spaceport_release30_0_radar_psd.vtex_c"
            if rd_key in base_entries:
                _, off, elen, pl = base_entries[rd_key]
                bf.seek(off)
                rd_dst = STAGE_DIR / f"panorama/images/overheadmaps/{mn}_radar_psd.vtex_c"
                rd_dst.parent.mkdir(parents=True, exist_ok=True)
                rd_dst.write_bytes(pl + bf.read(elen))
                manifest[f"panorama/images/overheadmaps/{mn}_radar_psd.vtex_c"] = str(rd_dst)
        remove_prefixes.extend([
            "maps/df_spaceport_release30_0.vmap_c",
            "maps/df_spaceport_release30_0/",
        ])
    print(f"[1/4] Compiled map lumps staged from {compiled_vpk.name} (map_name={map_name}): {map_lumps_extracted}", flush=True)

    # 2. Replace ONLY rebuilt df_v24 physics models that already exist in BASE_VPK (static props are already baked into world_physics.vmdl_c!)
    n_phys_models = 0
    for p in sorted(PHYS_MODELS_DIR.glob("*.vmdl_c")):
        rel = f"models/df_v24/{p.name}".lower()
        if rel in base_entries:
            manifest[rel] = str(p)
            n_phys_models += 1
    interwall = G / "models" / "df_v24" / "m_7e858303c1082f97.vmdl_c"
    if interwall.is_file():
        manifest["models/df_v24/m_7e858303c1082f97.vmdl_c"] = str(interwall)
        n_phys_models += 1
    planter_mdl = G / "models" / "df_v24" / "sp_planter_ground_fix.vmdl_c"
    assert planter_mdl.is_file(), f"Missing compiled planter model: {planter_mdl}"
    manifest["models/df_v24/sp_planter_ground_fix.vmdl_c"] = str(planter_mdl)
    n_phys_models += 1
    print(f"[2/4] Rebuilt df_v24 models replacing/adding base entries: {n_phys_models}", flush=True)

    # 3. Add rebuilt container models+materials, dropped-item, DF ammo, glass overrides + RERL textures, .vpost_c, and map_icons
    n_mats = 0
    for sub in ("models/df_containers", "materials/df_containers", "materials/df_items_all", "materials/df_ammo", "models/df_ammo", "panorama/images/custom_game/df_ammo"):
        d = G / sub
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_file() and p.name.endswith((".vmat_c", ".vtex_c", ".vmdl_c", ".vmesh_c", ".vrman_c")):
                rel = p.relative_to(G).as_posix().lower()
                manifest[rel] = str(p)
                n_mats += 1
    # Spaceport non-breakable patterned glass overrides + planter material + calibrated emissives + their RERL textures
    fixed_v24_json = R / "light_export" / "fixed_v24_vmats.json"
    if fixed_v24_json.is_file():
        fixed_v24_vmats = json.loads(fixed_v24_json.read_text(encoding="utf-8"))
    else:
        fixed_v24_vmats = [
            "mat_3568c3d4868e875d.vmat_c", "mat_d6de8550c60fe949.vmat_c",
            "mat_9622fee5925d6921.vmat_c", "mat_d3b85114af25b58d.vmat_c",
            "mat_c3584f10be320f61.vmat_c", "mat_770e12ecb840cba1.vmat_c",
            "mat_9bbac425dc26ecfd.vmat_c", "mat_edb34bd41fdf5287.vmat_c",
            "mat_bec21c195df77729.vmat_c", "mat_5c162a1cab107fa4.vmat_c",
            "mat_c4943c92106aaa6a.vmat_c",
        ]
    for vn in fixed_v24_vmats:
        vp = G / "materials" / "df_v24" / vn
        if not vp.is_file():
            continue
        manifest[f"materials/df_v24/{vn}"] = str(vp)
        n_mats += 1
        for ref in parse_rerl(vp.read_bytes()):
            ref_c = ref if ref.endswith("_c") else (ref + "_c")
            tp = G / ref_c
            if tp.is_file():
                manifest[ref_c] = str(tp)
                n_mats += 1
    vpost_p = G / "lighting" / "postprocessing" / "spaceport_postprocess.vpost_c"
    assert vpost_p.is_file(), f"Missing compiled postprocessing: {vpost_p}"
    manifest["lighting/postprocessing/spaceport_postprocess.vpost_c"] = str(vpost_p)
    n_mats += 1

    # Non-oily Spaceport canal/ocean water material (g_flDebrisOilyness=0, g_flDebrisMax=0)
    water_vmat_c = G / "materials" / "df_v263_water" / "anubis_canal_no_offset.vmat_c"
    if water_vmat_c.is_file():
        manifest["materials/df_v263_water/anubis_canal_no_offset.vmat_c"] = str(water_vmat_c)
        n_mats += 1
        for ref in parse_rerl(water_vmat_c.read_bytes()):
            ref_c = ref if ref.endswith("_c") else (ref + "_c")
            tp = G / ref_c
            if tp.is_file():
                manifest[ref_c] = str(tp)
                n_mats += 1

    zerodam_game = Path(r"F:\dfcs\df-zerodam-20261208\game\zerodam")
    map_icons_dir = zerodam_game / "panorama" / "images" / "map_icons"
    if map_icons_dir.is_dir():
        for p in sorted(map_icons_dir.rglob("*.vtex_c")):
            rel = p.relative_to(zerodam_game).as_posix().lower()
            manifest[rel] = str(p)
            n_mats += 1

    for swapped in ("m_843b24a61a6c23ae", "m_b3e20118e7d24b8a", "m_e995509be38cdc3e"):
        mp = G / "models" / "df_items_all" / f"{swapped}.vmdl_c"
        if mp.is_file():
            manifest[f"models/df_items_all/{swapped}.vmdl_c"] = str(mp)
    print(f"[3/4] Container, dropped-item, ammo, glass, vpost & map_icons staged: {n_mats}", flush=True)

    # 4. Add new 3-segment Hold-[R] Ammo Wheel + updated Armory/Inventory/Container Panorama UI
    ui_rels = [
        "panorama/layout/custom_game/raid_ammo_wheel.vxml_c",
        "panorama/styles/custom_game/raid_ammo_wheel.vcss_c",
        "panorama/images/custom_game/aw_lv3_idle.vtex_c",
        "panorama/images/custom_game/aw_lv3_active.vtex_c",
        "panorama/images/custom_game/aw_lv4_idle.vtex_c",
        "panorama/images/custom_game/aw_lv4_active.vtex_c",
        "panorama/images/custom_game/aw_lv5_idle.vtex_c",
        "panorama/images/custom_game/aw_lv5_active.vtex_c",
        "panorama/images/custom_game/aw_center_ring.vtex_c",
        "panorama/images/custom_game/aw_full_awp.vtex_c",
        "panorama/layout/custom_game/raid_shop.vxml_c",
        "panorama/styles/custom_game/raid_shop.vcss_c",
        "panorama/layout/custom_game/raid_inventory.vxml_c",
        "panorama/styles/custom_game/raid_inventory.vcss_c",
        "panorama/styles/custom_game/raid_container_search.vcss_c",
    ]
    for rel in ui_rels:
        p = G / rel
        assert p.is_file(), f"Missing compiled UI file: {p}"
        manifest[rel] = str(p)
    mv_ui_root = Path(r"F:\dfcs\df-containers-20261204\mapvote_ui\compiled")
    mv_rels = [
        "panorama/layout/custom_game/raid_mapvote.vxml_c",
        "panorama/styles/custom_game/raid_mapvote.vcss_c",
        "panorama/images/custom_game/mv_spaceport.vtex_c",
        "panorama/images/custom_game/mv_zerodam.vtex_c",
        "panorama/images/custom_game/mv_tideprison.vtex_c",
    ]
    for rel in mv_rels:
        p = mv_ui_root / rel
        assert p.is_file(), f"Missing compiled MapVote UI file: {p}"
        manifest[rel] = str(p)
    print(f"[4/4] Panorama UI files staged: {len(ui_rels) + len(mv_rels)} (total manifest={len(manifest)})", flush=True)

    man_p = STAGE_DIR / "manifest.json"
    rem_p = STAGE_DIR / "remove.json"
    man_p.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    rem_p.write_text(json.dumps(remove_prefixes, indent=2), encoding="utf-8")
    out_vpk.parent.mkdir(parents=True, exist_ok=True)

    print(f"Running PackReplace.dll -> {out_vpk} ...", flush=True)
    rp = subprocess.run(
        ["dotnet", str(PACK_REPLACE), str(BASE_VPK), str(man_p), str(out_vpk), str(rem_p)],
        capture_output=True, text=True, timeout=900,
    )
    print(rp.stdout.strip(), flush=True)
    if rp.returncode != 0:
        print("STDERR:", rp.stderr, flush=True)
        sys.exit(rp.returncode)

    print("Running Source2Viewer-CLI --vpk_verify ...", flush=True)
    vr = subprocess.run([str(S2V_CLI), "-i", str(out_vpk), "--vpk_verify"], capture_output=True, text=True, timeout=600)
    assert vr.returncode == 0, (vr.stdout, vr.stderr)
    print("Source2Viewer-CLI --vpk_verify: PASS", flush=True)

    # Full-VPK zero-missing-RERL gate across ALL entries in final_entries.keys()
    final_entries = read_vpk_index(out_vpk)
    csgo_keys = set(read_vpk_index(CS / "game/csgo/pak01_dir.vpk").keys())
    core_keys = set(read_vpk_index(CS / "game/core/pak01_dir.vpk").keys())
    available = set(final_entries.keys()) | csgo_keys | core_keys
    missing = collections.defaultdict(list)
    check_exts = (".vmat_c", ".vmdl_c", ".vmap_c", ".vwrld_c", ".vwnod_c", ".vents_c", ".vpost_c", ".vrman_c", ".vxml_c", ".vcss_c")
    ref_prefixes = ("materials/", "models/", "lighting/", "maps/", "panorama/")
    ref_exts = (".vmat", ".vmat_c", ".vmdl", ".vmdl_c", ".vtex", ".vtex_c", ".vpost", ".vpost_c", ".vmesh", ".vmesh_c", ".vrman", ".vrman_c", ".vwrld", ".vwrld_c", ".vwnod", ".vwnod_c", ".vents", ".vents_c", ".vvis", ".vvis_c", ".vxml", ".vxml_c", ".vcss", ".vcss_c")
    with open(out_vpk, "rb") as f:
        for k in manifest.keys():
            if k not in final_entries:
                missing[k].append("NOT_IN_FINAL_VPK")
        for k, (_, off, elen, pl) in final_entries.items():
            if k.endswith(check_exts):
                f.seek(off)
                blob = pl + f.read(elen)
                for ref in parse_rerl(blob):
                    if ref.startswith(ref_prefixes) and ref.endswith(ref_exts):
                        if (ref not in available) and ((ref + "_c") not in available):
                            missing[ref].append(k)
    print(f"Missing RERL refs across ALL {len(final_entries)} VPK entries: {len(missing)}", flush=True)
    assert not missing, f"ABORT: missing refs: {list(missing.items())[:10]}"

    sz = out_vpk.stat().st_size
    assert sz < 2040 * 1024 * 1024, f"VPK exceeds 2 GiB cap: {sz}"
    print(f"ALL GATES PASSED! {out_vpk} ({sz/1048576:.2f} MiB, {len(final_entries)} entries, sha256={sha256_file(out_vpk)[:16]})", flush=True)

if __name__ == "__main__":
    main()
