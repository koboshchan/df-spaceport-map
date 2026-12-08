import os, sys, re, json, struct, hashlib, shutil, subprocess, collections
from pathlib import Path

os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
sys.dont_write_bytecode = True

MAP_NAME = sys.argv[1] if len(sys.argv) > 1 else 'df_spaceport_release28_0'
R = Path(r'F:\dfcs\df-spaceport-single-20261201')
G = R / 'game/single'
R27_G = Path(r'F:\dfcs\df-release27-0-assembly-20261110\game\kat')
R27_VPK = Path(r'F:\dfcs\df-layered-spaceport-20261201\out\df_spaceport_release27_0.vpk')
LIVE_VPK = Path(r'F:\dfcs\cs2-spaceport-private\latest-20261104') / f'{MAP_NAME}.vpk'
COMPILED_MAP_VPK = G / f'maps/{MAP_NAME}.vpk'
PACK_REPLACE = Path(r'F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll')
S2V_CLI = Path(r'F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe')
CS = Path(r'F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive')

def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()

def read_vpk_index(vpk_path: Path):
    def read_cstr(f):
        buf = bytearray()
        while True:
            b = f.read(1)
            if not b or b == b'\x00':
                return buf.decode('utf-8', 'replace')
            buf.extend(b)
    entries = {}
    with open(vpk_path, 'rb') as f:
        sig, ver, tree_sz = struct.unpack('<III', f.read(12))
        if ver == 2:
            f.read(16)
        data_start = f.tell() + tree_sz
        while True:
            ext = read_cstr(f)
            if not ext: break
            while True:
                path = read_cstr(f)
                if not path: break
                while True:
                    name = read_cstr(f)
                    if not name: break
                    crc, psz, aidx, off, elen, term = struct.unpack('<IHHIIH', f.read(18))
                    pl = f.read(psz) if psz else b''
                    full = (f'{path}/{name}.{ext}' if path != ' ' else f'{name}.{ext}').lower().replace('\\', '/')
                    entries[full] = (aidx, data_start + off, elen, pl)
    return entries

def parse_rerl(blob: bytes):
    if len(blob) < 16: return []
    file_sz, hdr_ver, ver, block_off, block_cnt = struct.unpack_from('<IHHII', blob, 0)
    if block_cnt > 64 or block_off > len(blob): return []
    blk_table = 8 + block_off
    refs = []
    for i in range(block_cnt):
        pos = blk_table + i * 12
        if pos + 12 > len(blob): break
        btype = blob[pos:pos+4]
        boff, bsz = struct.unpack_from('<II', blob, pos+4)
        if btype == b'RERL':
            rstart = pos + 4 + boff
            if rstart + 8 > len(blob): break
            arr_off, arr_cnt = struct.unpack_from('<II', blob, rstart)
            elem_start = rstart + arr_off
            for j in range(arr_cnt):
                epos = elem_start + j * 16
                if epos + 16 > len(blob): break
                rid, str_off = struct.unpack_from('<QQ', blob, epos)
                spos = epos + 8 + str_off
                end = blob.find(b'\x00', spos)
                if end != -1:
                    refs.append(blob[spos:end].decode('utf-8', 'ignore').lower().replace('\\', '/'))
    return refs

def main():
    assert COMPILED_MAP_VPK.is_file(), f'Missing compiled map VPK: {COMPILED_MAP_VPK}'
    assert LIVE_VPK.is_file(), f'Missing current live VPK: {LIVE_VPK}'
    print(f'Preserving ALL overlays from {LIVE_VPK} ({LIVE_VPK.stat().st_size/1048576:.2f} MiB)', flush=True)

    ext_dir = R / f'extracted_v5_{MAP_NAME}'
    if ext_dir.exists():
        shutil.rmtree(ext_dir)
    ext_dir.mkdir(parents=True)

    # 1. Extract freshly compiled map lumps from game/single/maps/df_spaceport_release28_0.vpk
    map_entries = read_vpk_index(COMPILED_MAP_VPK)
    manifest = {}
    new_blobs = {}
    with open(COMPILED_MAP_VPK, 'rb') as f:
        for rel, (aidx, off, elen, pl) in sorted(map_entries.items()):
            f.seek(off)
            blob = pl + f.read(elen)
            out_p = ext_dir / rel
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(blob)
            manifest[rel] = str(out_p)
            new_blobs[rel] = blob
    print(f'Extracted {len(manifest)} freshly compiled map lumps', flush=True)

    # 2. Add ALL staged door / bifold / fence models from game/single
    added_models = 0
    for dsub in ('models/df_bifold', 'models/df_all_doors', 'models/df_v24'):
        dd = G / dsub
        if not dd.is_dir(): continue
        for p in sorted(dd.rglob('*.vmdl_c')):
            rel = p.relative_to(G).as_posix().lower()
            manifest[rel] = str(p)
            new_blobs[rel] = p.read_bytes()
            added_models += 1
    print(f'Staged {added_models} door/bifold/fence .vmdl_c models', flush=True)

    # 3. Walk RERL closure of all newly added models/lumps and pull any pruned deps from R27_VPK or R27_G!
    live_entries = read_vpk_index(LIVE_VPK)
    r27_entries = read_vpk_index(R27_VPK)
    csgo_keys = set(read_vpk_index(CS / 'game/csgo/pak01_dir.vpk').keys())
    core_keys = set(read_vpk_index(CS / 'game/core/pak01_dir.vpk').keys())
    base_avail = set(live_entries.keys()) | csgo_keys | core_keys

    queue = collections.deque()
    for rel, blob in new_blobs.items():
        for ref in parse_rerl(blob):
            queue.append(ref)
        if rel.endswith('.vents_c'):
            for m in re.finditer(rb'(?:models|materials|particles|soundevents|sounds)/[a-zA-Z0-9_./-]+\.(?:vmdl|vmat|vpcf|vsndevts|vsnd)', blob):
                queue.append(m.group(0).decode('ascii', 'ignore').lower())

    pulled = 0
    seen = set()
    with open(R27_VPK, 'rb') as rf:
        while queue:
            ref = queue.popleft()
            if ref in seen: continue
            seen.add(ref)
            ref_c = ref if ref.endswith('_c') else (ref + '_c')
            if ref in manifest or ref_c in manifest: continue
            if ref in base_avail or ref_c in base_avail: continue
            # Try pulling from G, then R27_VPK, then R27_G
            blob = None
            cand_rel = ref_c
            if (G / ref_c).is_file():
                blob = (G / ref_c).read_bytes()
                manifest[ref_c] = str(G / ref_c)
            elif ref_c in r27_entries:
                aidx, off, elen, pl = r27_entries[ref_c]
                rf.seek(off)
                blob = pl + rf.read(elen)
                out_p = ext_dir / ref_c
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_bytes(blob)
                manifest[ref_c] = str(out_p)
            elif (R27_G / ref_c).is_file():
                blob = (R27_G / ref_c).read_bytes()
                manifest[ref_c] = str(R27_G / ref_c)
            if blob is not None:
                pulled += 1
                for subref in parse_rerl(blob):
                    if subref not in seen:
                        queue.append(subref)
    print(f'Auto-pulled {pulled} previously-pruned dependency assets from release27 baseline', flush=True)

    # 4. Pack into out/df_spaceport_release28_0_v5doors.vpk replacing ONLY maps/df_spaceport_release28_0/* + new models!
    remove_list = [f'maps/{MAP_NAME}/', f'maps/{MAP_NAME}.vmap_c']
    man_p = R / f'pack-v5-{MAP_NAME}-manifest.json'
    rem_p = R / f'pack-v5-{MAP_NAME}-remove.json'
    out_vpk = R / f'out/{MAP_NAME}_v5doors.vpk'
    out_vpk.parent.mkdir(parents=True, exist_ok=True)
    man_p.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    rem_p.write_text(json.dumps(remove_list, indent=2), encoding='utf-8')

    print(f'Running PackReplace.dll ({len(manifest)} entries) -> {out_vpk}...', flush=True)
    rp = subprocess.run(
        ['dotnet', str(PACK_REPLACE), str(LIVE_VPK), str(man_p), str(out_vpk), str(rem_p)],
        capture_output=True, text=True, timeout=900
    )
    print(rp.stdout.strip(), flush=True)
    if rp.returncode != 0:
        print('STDERR:', rp.stderr, flush=True)
        sys.exit(rp.returncode)

    # 5. Source2Viewer-CLI --vpk_verify
    print('Running Source2Viewer-CLI --vpk_verify...', flush=True)
    vr = subprocess.run([str(S2V_CLI), '-i', str(out_vpk), '--vpk_verify'], capture_output=True, text=True, timeout=600)
    assert vr.returncode == 0, (vr.stdout, vr.stderr)
    print('Source2Viewer-CLI --vpk_verify: PASS', flush=True)

    # 6. Post-pack ZERO-missing-custom-RERL check + confirm overlays preserved!
    final_entries = read_vpk_index(out_vpk)
    available = set(final_entries.keys()) | csgo_keys | core_keys
    missing = collections.defaultdict(list)
    with open(out_vpk, 'rb') as f:
        for k, (aidx, off, elen, pl) in final_entries.items():
            if k.endswith(('.vmat_c', '.vmdl_c', '.vwnod_c', '.vwrld_c', '.vmap_c')):
                f.seek(off)
                blob = pl + f.read(elen)
                for ref in parse_rerl(blob):
                    if ref.startswith(('materials/df_', 'models/df_', 'materials/seatear_', 'maps/df_spaceport')):
                        if (ref not in available) and ((ref + '_c') not in available):
                            missing[ref].append(k)
    print(f'Missing custom RERL refs: {len(missing)}', flush=True)
    assert not missing, f'ABORT: {len(missing)} missing custom deps: {list(missing.items())[:10]}'

    # Confirm all critical overlays preserved!
    for must_have in [
        'materials/df_v24/mat_9d9202b5f118b2f9.vmat_c',
        'materials/df_v24/mat_7a8d4a002b9fc83f.vmat_c',
        'materials/df_v24/mat_815b9d6d8da04001.vmat_c',
        'panorama/layout/custom_game/raid_inventory.vxml_c',
        'panorama/layout/custom_game/raid_inv_lite.vxml_c',
        'models/df_bifold/employee_entrance_bifold.vmdl_c',
        'models/df_bifold/hangar_boss07_bifold.vmdl_c',
        'models/df_all_doors/d_5b9af771e8798127.vmdl_c',
        'models/df_all_doors/d_d4e714d5227bbb70.vmdl_c',
    ]:
        assert must_have in final_entries, f'MISSING OVERLAY/MODEL: {must_have}'

    sz = out_vpk.stat().st_size
    assert sz < 2040 * 1024 * 1024, f'VPK exceeds 2 GiB cap: {sz}'
    print(f'ALL GATES PASSED! {out_vpk} ({sz/1048576:.2f} MiB, {len(final_entries)} entries, sha256={sha256_file(out_vpk)[:16]})', flush=True)

if __name__ == '__main__':
    main()
