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
    assert COMPILED_MAP_VPK.is_file(), f"Missing compiled map VPK: {COMPILED_MAP_VPK}"

    # Optional CLI arg: --map-name <name> (e.g. kobosh_dfcs_spaceport or kobosh_dfcs_spaceport_dev_<hash>)
    map_name = "df_spaceport_release30_0"
    if "--map-name" in sys.argv:
        idx = sys.argv.index("--map-name")
        if idx + 1 < len(sys.argv):
            map_name = sys.argv[idx + 1].strip()
    out_vpk = R / "out" / f"{map_name}.vpk" if map_name != "df_spaceport_release30_0" else OUT_VPK

    if STAGE_DIR.exists():
        shutil.rmtree(STAGE_DIR)
    STAGE_DIR.mkdir(parents=True)

    manifest = {}

    # 1. Extract updated physics from COMPILED_MAP_VPK, and keep FULL baked vmap_c (700KB, all 6 lightmaps + 1,385 worldnodes) from BASE_VPK!
    base_entries = read_vpk_index(BASE_VPK)
    map_idx = read_vpk_index(COMPILED_MAP_VPK)
    remove_prefixes = []
    with open(BASE_VPK, "rb") as bf:
        _, off, elen, pl = base_entries["maps/df_spaceport_release30_0.vmap_c"]
        bf.seek(off)
        vmap_blob = pl + bf.read(elen)
    wphys_vmdl_blob = None
    wphys_vrman_blob = None
    with open(COMPILED_MAP_VPK, "rb") as f:
        for rel in (
            "maps/df_spaceport_release30_0/world_physics.vmdl_c",
            "maps/df_spaceport_release30_0/world_physics.vrman_c",
        ):
            if rel in map_idx:
                _, off, elen, pl = map_idx[rel]
                f.seek(off)
                blob = pl + f.read(elen)
                if rel == "maps/df_spaceport_release30_0/world_physics.vmdl_c":
                    wphys_vmdl_blob = blob
                elif rel == "maps/df_spaceport_release30_0/world_physics.vrman_c":
                    wphys_vrman_blob = blob
                if map_name == "df_spaceport_release30_0":
                    out_p = STAGE_DIR / rel
                    out_p.parent.mkdir(parents=True, exist_ok=True)
                    out_p.write_bytes(blob)
                    manifest[rel] = str(out_p)
    # Register full map-name alias (maps/<mn>.vmap_c + world.vrman_c/vwrld_c/world_physics.vrman_c/world_physics.vmdl_c/vvis_c)
    # so CS2 loads <mn> natively WITH FULL WORLD PHYSICS & displays <mn> on the loading screen without duplicating 211MB physics!
    if map_name != "df_spaceport_release30_0" and vmap_blob is not None:
        mn = map_name.lower()
        alias_game_dir = G / "maps" / mn
        alias_content_dir = R / "content" / "single" / "maps" / mn
        alias_game_dir.mkdir(parents=True, exist_ok=True)
        alias_content_dir.mkdir(parents=True, exist_ok=True)

        with open(BASE_VPK, "rb") as bf:
            for base_rel, dst_name in (
                ("maps/df_spaceport_release30_0/world.vwrld_c", "world.vwrld_c"),
                ("maps/df_spaceport_release30_0/world_visibility.vvis_c", "world_visibility.vvis_c"),
            ):
                _, off, elen, pl = base_entries[base_rel]
                bf.seek(off)
                (alias_game_dir / dst_name).write_bytes(pl + bf.read(elen))

            # Alias ALL 6 lightmaps & ambient probe atlases under maps/<mn>/lightmaps/ so lighting matches public 1:1!
            lm_dir = STAGE_DIR / f"maps/{mn}/lightmaps"
            lm_dir.mkdir(parents=True, exist_ok=True)
            for lm_rel, (_, off, elen, pl) in base_entries.items():
                if lm_rel.startswith("maps/df_spaceport_release30_0/lightmaps/"):
                    lm_name = lm_rel.split("/")[-1]
                    lm_dst = lm_dir / lm_name
                    bf.seek(off)
                    lm_dst.write_bytes(pl + bf.read(elen))
                    manifest[f"maps/{mn}/lightmaps/{lm_name}"] = str(lm_dst)

            # Alias radar overview txt + overhead map texture under <mn> so CS2 displays the Spaceport radar!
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
        assert wphys_vmdl_blob is not None
        (alias_game_dir / "world_physics.vmdl_c").write_bytes(wphys_vmdl_blob)

        wphys_vrman_src = alias_content_dir / "world_physics.vrman"
        wphys_vrman_src.write_text(
            '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->\n'
            '{\n'
            '\tresourceManifest = \n'
            '\t[\n'
            f'\t\t"maps/{mn}/world_physics.vmdl",\n'
            '\t]\n'
            '}\n',
            encoding="utf-8",
        )
        vrman_src = alias_content_dir / "world.vrman"
        vrman_src.write_text(
            '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->\n'
            '{\n'
            '\tresourceManifest = \n'
            '\t[\n'
            f'\t\t"maps/{mn}/world.vwrld",\n'
            f'\t\t"maps/{mn}/world_physics.vrman",\n'
            f'\t\t"maps/{mn}/world_visibility.vvis",\n'
            '\t]\n'
            '}\n',
            encoding="utf-8",
        )
        rc = CS / "game" / "bin" / "win64" / "resourcecompiler.exe"
        subprocess.run([str(rc), "-game", str(G), "-i", str(wphys_vrman_src)], check=True)
        subprocess.run([str(rc), "-game", str(G), "-i", str(vrman_src)], check=True)
        assert (alias_game_dir / "world_physics.vrman_c").is_file(), "Failed to compile alias world_physics.vrman_c"
        assert (alias_game_dir / "world.vrman_c").is_file(), "Failed to compile alias world.vrman_c"

        alias_vmap = STAGE_DIR / f"maps/{mn}.vmap_c"
        alias_vmap.parent.mkdir(parents=True, exist_ok=True)
        alias_vmap.write_bytes(vmap_blob)
        manifest[f"maps/{mn}.vmap_c"] = str(alias_vmap)
        for fn in ("world.vrman_c", "world.vwrld_c", "world_physics.vrman_c", "world_physics.vmdl_c", "world_visibility.vvis_c"):
            manifest[f"maps/{mn}/{fn}"] = str(alias_game_dir / fn)
        # Remove only old unaliased 211MB world_physics.vmdl_c & top-level vmap_c so VPK size stays ~1.80 GiB!
        remove_prefixes.extend([
            "maps/df_spaceport_release30_0.vmap_c",
            "maps/df_spaceport_release30_0/world_physics.vmdl_c",
        ])
    print(f"[1/4] Map physics/vmap lumps staged (map_name={map_name}): {len(manifest)}", flush=True)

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
    print(f"[2/4] Rebuilt df_v24 physics models replacing base entries: {n_phys_models}", flush=True)

    # 3. Add rebuilt container, dropped-item & real DF ammo models/materials/textures + 3 swapped-slot item models
    n_mats = 0
    for sub in ("materials/df_containers", "materials/df_items_all", "materials/df_ammo", "models/df_ammo", "panorama/images/custom_game/df_ammo"):
        d = G / sub
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_file() and p.name.endswith((".vmat_c", ".vtex_c", ".vmdl_c")):
                rel = p.relative_to(G).as_posix().lower()
                manifest[rel] = str(p)
                n_mats += 1
    for swapped in ("m_843b24a61a6c23ae", "m_b3e20118e7d24b8a", "m_e995509be38cdc3e"):
        mp = G / "models" / "df_items_all" / f"{swapped}.vmdl_c"
        if mp.is_file():
            manifest[f"models/df_items_all/{swapped}.vmdl_c"] = str(mp)
    print(f"[3/4] Container, dropped-item & real DF ammo assets staged: {n_mats}", flush=True)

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
    print(f"[4/4] Panorama UI files staged: {len(ui_rels)} (total manifest={len(manifest)})", flush=True)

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

    # Zero-missing-RERL gate on all new/replaced assets
    final_entries = read_vpk_index(out_vpk)
    csgo_keys = set(read_vpk_index(CS / "game/csgo/pak01_dir.vpk").keys())
    core_keys = set(read_vpk_index(CS / "game/core/pak01_dir.vpk").keys())
    available = set(final_entries.keys()) | csgo_keys | core_keys
    missing = collections.defaultdict(list)
    with open(out_vpk, "rb") as f:
        for k in manifest.keys():
            if k not in final_entries:
                missing[k].append("NOT_IN_FINAL_VPK")
                continue
            if k.endswith((".vmat_c", ".vmdl_c", ".vmap_c", ".vxml_c", ".vcss_c")):
                _, off, elen, pl = final_entries[k]
                f.seek(off)
                blob = pl + f.read(elen)
                for ref in parse_rerl(blob):
                    if ref.startswith(("materials/df_", "models/df_", "panorama/images/custom_game/", "panorama/styles/custom_game/")):
                        if (ref not in available) and ((ref + "_c") not in available):
                            missing[ref].append(k)
    print(f"Missing custom RERL refs in new/replaced entries: {len(missing)}", flush=True)
    assert not missing, f"ABORT: missing refs: {list(missing.items())[:10]}"

    sz = out_vpk.stat().st_size
    assert sz < 2040 * 1024 * 1024, f"VPK exceeds 2 GiB cap: {sz}"
    print(f"ALL GATES PASSED! {out_vpk} ({sz/1048576:.2f} MiB, {len(final_entries)} entries, sha256={sha256_file(out_vpk)[:16]})", flush=True)

if __name__ == "__main__":
    main()
