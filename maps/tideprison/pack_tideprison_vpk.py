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

ROOT = Path(r"F:\dfcs\df-tideprison-20261208")
G_TP = ROOT / "game" / "tideprison"
G_SP = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
SP_BASE_VPK = Path(r"F:\dfcs\cs2-spaceport-private\latest-20261104\df_spaceport_release30_0.vpk")
PACK_REPLACE = Path(r"F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll")
S2V_CLI = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe")
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")

MAP_NAME = "kobosh_dfcs_tideprison"
COMPILED_MAP_VPK = G_TP / "maps" / f"{MAP_NAME}.vpk"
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
    assert COMPILED_MAP_VPK.is_file(), f"Missing compiled Tide Prison map VPK: {COMPILED_MAP_VPK}"
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    OUT_VPK.parent.mkdir(parents=True, exist_ok=True)

    manifest = {}

    # Collect exact referenced models/df_tp & materials/df_tp from compiled map VPK so unused assets aren't bloated into VPK!
    map_idx = read_vpk_index(COMPILED_MAP_VPK)
    used_tp_models = set()
    direct_tp_mats = set()
    with open(COMPILED_MAP_VPK, "rb") as mf:
        for k, (_, off, elen, pl) in map_idx.items():
            if k.endswith((".vwnod_c", ".vents_c", ".vwrld_c", ".vmdl_c", ".vrman_c", ".vmap_c")):
                mf.seek(off)
                blob = pl + mf.read(elen)
                for ref in parse_rerl(blob):
                    rc = ref if ref.endswith("_c") else ref + "_c"
                    if rc.startswith("models/df_tp/"):
                        used_tp_models.add(rc)
                    elif rc.startswith("materials/df_tp/"):
                        direct_tp_mats.add(rc)

    mat_q = collections.deque(direct_tp_mats)
    for sub in ("models/df_tp_terrain", "models/df_tp_ziplines"):
        d = G_TP / sub
        if d.is_dir():
            for p in d.rglob("*.vmdl_c"):
                for ref in parse_rerl(p.read_bytes()):
                    rc = ref if ref.endswith("_c") else ref + "_c"
                    if rc.startswith("materials/df_tp/"):
                        mat_q.append(rc)
    for rel in used_tp_models:
        p = G_TP / rel
        if p.is_file():
            for ref in parse_rerl(p.read_bytes()):
                rc = ref if ref.endswith("_c") else ref + "_c"
                if rc.startswith("materials/df_tp/"):
                    mat_q.append(rc)

    used_tp_mats = set()
    while mat_q:
        cur = mat_q.popleft()
        if cur in used_tp_mats:
            continue
        p = G_TP / cur
        if not p.is_file():
            continue
        used_tp_mats.add(cur)
        for ref in parse_rerl(p.read_bytes()):
            rc = ref if ref.endswith("_c") else ref + "_c"
            if rc.startswith("materials/df_tp/") and rc not in used_tp_mats:
                mat_q.append(rc)
    print(f"Referenced in compiled map VPK: models/df_tp={len(used_tp_models)}, materials/df_tp={len(used_tp_mats)}", flush=True)

    # 1. All Tide Prison compiled materials, referenced prop models, terrain chunks, ziplines, postprocessing, radar, and map vote thumbnails!
    for sub in ("materials/df_tp", "materials/default", "models/df_tp", "models/df_tp_terrain", "models/df_tp_ziplines", "lighting/postprocessing", "panorama/images/overheadmaps", "panorama/images/map_icons", "resource/overviews"):
        d = G_TP / sub
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_file() and p.name.endswith((".vmat_c", ".vtex_c", ".vmdl_c", ".vpost_c", ".txt")):
                rel = p.relative_to(G_TP).as_posix().lower()
                if sub == "models/df_tp" and used_tp_models and rel not in used_tp_models:
                    continue
                if sub == "materials/df_tp" and used_tp_mats and rel not in used_tp_mats:
                    continue
                manifest[rel] = str(p)
    print(f"[1/3] Staged Tide Prison map assets (materials, models, terrain, radar): {len(manifest)}", flush=True)

    # 2. Extract shared DFCS gameplay HUDs, weapon SVGs, item/container models from SP_BASE_VPK (so Tide Prison is 100% playable with ItemSpawner!)
    sp_idx = read_vpk_index(SP_BASE_VPK)
    shared_prefixes = (
        "panorama/layout/custom_game/",
        "panorama/styles/custom_game/",
        "panorama/images/custom_game/",
        "models/df_containers/",
        "materials/df_containers/",
        "models/df_items_all/",
        "materials/df_items_all/",
        "models/df_items_v1/",
        "materials/df_items_v1/",
        "models/df_ammo/",
        "materials/df_ammo/",
        "models/df_lever/",
        "materials/df_lever/",
    )
    # Transitive deps of shared containers (dumpster -> df_v24)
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

    # 3. Overlay latest compiled containers (models + materials), items, ammo & Panorama UIs from G_SP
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
            if p.is_file() and p.name.endswith((".vmat_c", ".vtex_c", ".vmdl_c", ".vmesh_c", ".vanim_c")):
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
    # Overlay compiled map_icons (vote screenshots for Spaceport, Zero Dam, Tide Prison) from Zero Dam build!
    zd_icons = Path(r"F:\dfcs\df-zerodam-20261208\game\zerodam\panorama\images\map_icons")
    if zd_icons.is_dir():
        for p in sorted(zd_icons.rglob("*.vtex_c")):
            rel = p.relative_to(Path(r"F:\dfcs\df-zerodam-20261208\game\zerodam")).as_posix().lower()
            manifest[rel] = str(p)
            overlaid += 1

    # Verify all 12 required map vote icons + .vpost_c are staged
    required_icons = [
        f"panorama/images/map_icons/screenshots/{res}/{m}_png.vtex_c"
        for res in ("360p", "720p", "1080p")
        for m in ("kobosh_dfcs_spaceport", "kobosh_dfcs_spaceport_dev_0293d40", "kobosh_dfcs_zerodam", "kobosh_dfcs_tideprison")
    ]
    missing_icons = [ic for ic in required_icons if ic not in manifest]
    assert not missing_icons, f"Missing required map_icons in manifest: {missing_icons}"
    assert "lighting/postprocessing/tideprison_post.vpost_c" in manifest, "Missing compiled tideprison_post.vpost_c in manifest"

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

    # Full-VPK zero-missing-RERL gate across ALL compiled resource entries
    final_entries = read_vpk_index(OUT_VPK)
    csgo_keys = set(read_vpk_index(CS / "game/csgo/pak01_dir.vpk").keys())
    core_keys = set(read_vpk_index(CS / "game/core/pak01_dir.vpk").keys())
    available = set(final_entries.keys()) | csgo_keys | core_keys
    missing = collections.defaultdict(list)
    with open(OUT_VPK, "rb") as f:
        for k in final_entries.keys():
            if k.endswith((".vmat_c", ".vmdl_c", ".vmap_c", ".vwrld_c", ".vwnod_c", ".vents_c", ".vrman_c", ".vpost_c", ".vxml_c", ".vcss_c")):
                _, off, elen, pl = final_entries[k]
                f.seek(off)
                blob = pl + f.read(elen)
                for ref in parse_rerl(blob):
                    if ref.startswith(("materials/", "models/", "lighting/", "panorama/")) and not ref.endswith(".vmap"):
                        if (ref not in available) and ((ref + "_c") not in available):
                            missing[ref].append(k)
    print(f"Missing RERL refs across all {len(final_entries)} VPK entries: {len(missing)}", flush=True)
    if missing:
        for r, owners in list(missing.items())[:15]:
            print(f"  MISSING: {r} (from {owners[:2]})", flush=True)
        sys.exit(1)

    sz = OUT_VPK.stat().st_size
    print(f"ALL GATES PASSED! {OUT_VPK} ({sz/1048576:.2f} MiB, {len(final_entries)} entries, sha256={sha256_file(OUT_VPK)[:16]})", flush=True)
    assert sz < 2040 * 1024 * 1024, f"VPK exceeds 2 GiB cap: {sz}"


if __name__ == "__main__":
    main()
