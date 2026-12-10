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

ROOT = Path(r"F:\dfcs\df-zerodam-20261208")
G_ZD = ROOT / "game" / "zerodam"
G_SP = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
SP_BASE_VPK = Path(r"F:\dfcs\cs2-spaceport-dev\latest-20261104\kobosh_dfcs_spaceport_dev_0293d40.vpk")
PACK_REPLACE = Path(r"F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll")
S2V_CLI = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe")
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")

MAP_NAME = "kobosh_dfcs_zerodam"
COMPILED_MAP_VPK = G_ZD / "maps" / f"{MAP_NAME}.vpk"
STAGE = ROOT / "stage_pack"
OUT_VPK = ROOT / "out" / f"{MAP_NAME}.vpk"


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
                rid, str_off = struct.unpack_from("<QQ", blob, epos)
                spos = epos + 8 + str_off
                end = blob.find(b"\x00", spos)
                if end != -1:
                    refs.append(blob[spos:end].decode("utf-8", "ignore").lower().replace("\\", "/"))
    return refs


def main():
    assert COMPILED_MAP_VPK.is_file(), f"Missing compiled Zero Dam map VPK: {COMPILED_MAP_VPK}"
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    OUT_VPK.parent.mkdir(parents=True, exist_ok=True)

    # 1. Compute transitive RERL closure of referenced models/df_zd & materials/df_zd from COMPILED_MAP_VPK + dam_event_states.json
    #    (keeps VPK well below 2040 MiB by omitting unplaced Decorations_SQ/SSQ/DamMain_01/Collider assets!)
    zd_idx = read_vpk_index(COMPILED_MAP_VPK)
    zd_seeds = collections.deque()
    with open(COMPILED_MAP_VPK, "rb") as zf:
        for k, (_, off, elen, pl) in zd_idx.items():
            if k.endswith((".vmap_c", ".vwrld_c", ".vwnod_c", ".vents_c", ".vmdl_c")):
                zf.seek(off)
                for ref in parse_rerl(pl + zf.read(elen)):
                    zd_seeds.append(ref)
                    zd_seeds.append(ref + "_c")
    dam_ev_path = ROOT / "gameplay" / "dam_event_states.json"
    if dam_ev_path.is_file():
        for sc_list in json.loads(dam_ev_path.read_text(encoding="utf-8")).values():
            for it in sc_list:
                mrel = it["model"].lower()
                zd_seeds.append(mrel)
                zd_seeds.append(mrel + "_c")
    for sub in ("models/df_zd_terrain", "models/df_zd_ziplines", "models/df_zd_doors"):
        d = G_ZD / sub
        if d.is_dir():
            for p in d.rglob("*.vmdl_c"):
                for ref in parse_rerl(p.read_bytes()):
                    zd_seeds.append(ref)
                    zd_seeds.append(ref + "_c")

    referenced_zd = set()
    while zd_seeds:
        rk = zd_seeds.popleft()
        if rk in referenced_zd:
            continue
        if not rk.startswith(("models/df_zd/", "materials/df_zd/", "models/df_zd_doors/")):
            continue
        p_rk = G_ZD / rk
        if not p_rk.is_file():
            continue
        referenced_zd.add(rk)
        for ref in parse_rerl(p_rk.read_bytes()):
            for cand in (ref, ref + "_c"):
                if cand not in referenced_zd:
                    zd_seeds.append(cand)

    manifest = {}

    # 1b. All referenced Zero Dam materials & prop models, plus terrain chunks, ziplines, post-processing, radar, and map vote thumbnails!
    for sub in (
        "materials/df_zd",
        "models/df_zd",
        "models/df_zd_terrain",
        "models/df_zd_ziplines",
        "models/df_zd_doors",
        "models/df_glass",  # ZD-compiled breakable glass (sp_win_* sizes missing from Spaceport); Spaceport ones come via shared_prefixes
        "materials/default",  # default_tga (river water wave normal placeholder)
        "lighting/postprocessing",
        "panorama/images/overheadmaps",
        "panorama/images/map_icons",
        "resource/overviews",
    ):
        d = G_ZD / sub
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_file() and p.name.endswith((".vmat_c", ".vtex_c", ".vmdl_c", ".vpost_c", ".txt")):
                rel = p.relative_to(G_ZD).as_posix().lower()
                if sub in ("models/df_zd", "materials/df_zd"):
                    if (rel not in referenced_zd) and not rel.startswith(("materials/df_zd/terrain_zero_dam", "materials/df_zd/shared/", "materials/df_zd/mat_zipline_")):
                        continue
                manifest[rel] = str(p)
    cubemap_rel = f"maps/{MAP_NAME}/cubemaps/env_cubemap_array.vtex_c"
    cubemap_file = G_ZD / cubemap_rel
    if cubemap_rel not in zd_idx and cubemap_file.is_file():
        manifest[cubemap_rel] = str(cubemap_file)
    print(f"[1/3] Staged Zero Dam map assets (referenced closure, terrain, ziplines, doors, cubemaps, postprocess, radar): {len(manifest)}", flush=True)

    # 2. Extract shared DFCS gameplay HUDs, weapon SVGs, item/container models from SP_BASE_VPK (so Zero Dam is 100% playable with ItemSpawner!)
    sp_idx = read_vpk_index(SP_BASE_VPK)
    shared_prefixes = (
        "panorama/layout/custom_game/",
        "panorama/styles/custom_game/",
        "panorama/images/custom_game/",
        "models/df_containers/",
        "materials/df_containers/",
        "models/df_glass/",
        "models/df_items_all/",
        "materials/df_items_all/",
        "models/df_items_v1/",
        "materials/df_items_v1/",
        "models/df_ammo/",
        "materials/df_ammo/",
        "models/df_lever/",
        "materials/df_lever/",
    )
    # Transitive deps of shared containers (e.g. dumpster referencing 3 df_v24 materials & their textures)
    extra_sp_queue = collections.deque([
        "materials/df_v24/mat_031750daaf9c4547.vmat_c",
        "materials/df_v24/mat_3744be68d52966dc.vmat_c",
        "materials/df_v24/mat_d172c567ecbb9122.vmat_c",
    ])
    extracted_shared = 0
    with open(SP_BASE_VPK, "rb") as sf:
        for k, (_, off, elen, pl) in sp_idx.items():
            if k.startswith(shared_prefixes):
                dst = STAGE / k
                dst.parent.mkdir(parents=True, exist_ok=True)
                sf.seek(off)
                dst.write_bytes(pl + sf.read(elen))
                manifest[k] = str(dst)
                extracted_shared += 1
        seen_extra = set()
        while extra_sp_queue:
            ek = extra_sp_queue.popleft()
            if ek in seen_extra or ek in manifest:
                continue
            seen_extra.add(ek)
            if ek not in sp_idx:
                continue
            _, off, elen, pl = sp_idx[ek]
            sf.seek(off)
            blob = pl + sf.read(elen)
            dst = STAGE / ek
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(blob)
            manifest[ek] = str(dst)
            extracted_shared += 1
            for ref in parse_rerl(blob):
                for cand in (ref, ref + "_c"):
                    if cand in sp_idx and cand not in manifest:
                        extra_sp_queue.append(cand)
    print(f"[2/3] Staged shared DFCS base gameplay assets from Spaceport VPK: {extracted_shared}", flush=True)

    # 3. Overlay latest compiled containers (BOTH models & materials), items, ammo & Panorama UIs from G_SP
    overlaid = 0
    for sub in (
        "models/df_containers",
        "materials/df_containers",
        "materials/df_items_all",
        "materials/df_ammo",
        "models/df_ammo",
        "panorama/images/custom_game/df_ammo",
    ):
        d = G_SP / sub
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_file() and p.name.endswith((".vmat_c", ".vtex_c", ".vmdl_c")):
                rel = p.relative_to(G_SP).as_posix().lower()
                manifest[rel] = str(p)
                overlaid += 1

    latest_ui = [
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
    for rel in latest_ui:
        p = G_SP / rel
        if p.is_file():
            manifest[rel] = str(p)
            overlaid += 1
    mv_ui_root = Path(r"F:\dfcs\df-containers-20261204\mapvote_ui\compiled")
    for rel in (
        "panorama/layout/custom_game/raid_mapvote.vxml_c",
        "panorama/styles/custom_game/raid_mapvote.vcss_c",
        "panorama/images/custom_game/mv_spaceport.vtex_c",
        "panorama/images/custom_game/mv_zerodam.vtex_c",
        "panorama/images/custom_game/mv_tideprison.vtex_c",
    ):
        p = mv_ui_root / rel
        assert p.is_file(), f"Missing compiled MapVote UI file: {p}"
        manifest[rel] = str(p)
        overlaid += 1
    print(f"[3/3] Overlaid latest alpha-safe containers/items/ammo & Panorama UIs: {overlaid} (total manifest={len(manifest)})", flush=True)

    man_p = STAGE / "manifest.json"
    rem_p = STAGE / "remove.json"
    man_p.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    rem_p.write_text("[]", encoding="utf-8")

    print(f"Running PackReplace.dll -> {OUT_VPK} ...", flush=True)
    rp = subprocess.run(
        ["dotnet", str(PACK_REPLACE), str(COMPILED_MAP_VPK), str(man_p), str(OUT_VPK), str(rem_p)],
        capture_output=True, text=True, timeout=900,
    )
    print(rp.stdout.strip(), flush=True)
    if rp.returncode != 0:
        print("STDERR:", rp.stderr, flush=True)
        sys.exit(rp.returncode)

    print("Running Source2Viewer-CLI --vpk_verify ...", flush=True)
    vr = subprocess.run([str(S2V_CLI), "-i", str(OUT_VPK), "--vpk_verify"], capture_output=True, text=True, timeout=600)
    assert vr.returncode == 0, (vr.stdout, vr.stderr)
    print("Source2Viewer-CLI --vpk_verify: PASS", flush=True)

    # Zero-missing-RERL gate across ALL entries in final_entries.keys()
    final_entries = read_vpk_index(OUT_VPK)
    csgo_keys = set(read_vpk_index(CS / "game/csgo/pak01_dir.vpk").keys())
    core_keys = set(read_vpk_index(CS / "game/core/pak01_dir.vpk").keys())
    available = set(final_entries.keys()) | csgo_keys | core_keys
    missing = collections.defaultdict(list)
    with open(OUT_VPK, "rb") as f:
        for k in final_entries.keys():
            if k.endswith((".vmat_c", ".vmdl_c", ".vmap_c", ".vwrld_c", ".vwnod_c", ".vents_c", ".vpost_c", ".vxml_c", ".vcss_c")):
                _, off, elen, pl = final_entries[k]
                f.seek(off)
                blob = pl + f.read(elen)
                for ref in parse_rerl(blob):
                    ref = ref.strip()
                    if not ref or ref.startswith("_bakeresourcecache/"):
                        continue
                    if (ref not in available) and ((ref + "_c") not in available):
                        missing[ref].append(k)
    print(f"Missing RERL refs across all final_entries in VPK: {len(missing)}", flush=True)
    if missing:
        for r, owners in list(missing.items())[:15]:
            print(f"  MISSING: {r} (from {owners[:2]})", flush=True)
        sys.exit(1)

    sz = OUT_VPK.stat().st_size
    print(f"ALL GATES PASSED! {OUT_VPK} ({sz/1048576:.2f} MiB, {len(final_entries)} entries, sha256={sha256_file(OUT_VPK)[:16]})", flush=True)
    assert sz < 2040 * 1024 * 1024, f"VPK exceeds 2 GiB cap: {sz}"


if __name__ == "__main__":
    main()
