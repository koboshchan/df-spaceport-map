import os, sys, re, json, struct, hashlib, shutil, subprocess, collections
from pathlib import Path

os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
sys.dont_write_bytecode = True

MAP_NAME = sys.argv[1] if len(sys.argv) > 1 else 'df_spaceport_release28_0'

R = Path(r'F:\dfcs\df-spaceport-single-20261201')
G = R / 'game/single'
CLEAN_BASE_VPK = Path(r'F:\dfcs\df-layered-spaceport-20261201\out\df_spaceport_release27_0.vpk')
COMPILED_MAP_VPK = G / f'maps/{MAP_NAME}.vpk'
PACK_REPLACE = Path(r'F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll')
S2V_CLI = Path(r'F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe')
CS = Path(r'F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive')
SRV = Path(r'F:\dfcs\cs2-spaceport-private\latest-20261104')
CLI_MAPS = CS / 'game/csgo/maps'
ITEM_MANIFEST = Path(r'F:\dfcs\cs2-spaceport-private\addons-safe7\counterstrikesharp\configs\plugins\ItemSpawner\item-vmdl-manifest.json')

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
                    crc, psz, aidx, off, elen, term = struct.unpack('<IHHIIH', f.read(18))
                    pl = f.read(psz) if psz else b''
                    full = (f'{path}/{name}.{ext}' if path != ' ' else f'{name}.{ext}').lower().replace('\\', '/')
                    entries[full] = (aidx, data_start + off, elen, pl)
    return entries

def parse_rerl(blob: bytes):
    if len(blob) < 16:
        return []
    file_sz, hdr_ver, ver, block_off, block_cnt = struct.unpack_from('<IHHII', blob, 0)
    if block_cnt > 64 or block_off > len(blob):
        return []
    blk_table = 8 + block_off
    refs = []
    for i in range(block_cnt):
        pos = blk_table + i * 12
        if pos + 12 > len(blob):
            break
        btype = blob[pos:pos+4]
        boff, bsz = struct.unpack_from('<II', blob, pos+4)
        if btype == b'RERL':
            rstart = pos + 4 + boff
            if rstart + 8 > len(blob):
                break
            arr_off, arr_cnt = struct.unpack_from('<II', blob, rstart)
            elem_start = rstart + arr_off
            for j in range(arr_cnt):
                epos = elem_start + j * 16
                if epos + 16 > len(blob):
                    break
                rid, str_off = struct.unpack_from('<QQ', blob, epos)
                spos = epos + 8 + str_off
                end = blob.find(b'\x00', spos)
                if end != -1:
                    refs.append(blob[spos:end].decode('utf-8', 'ignore').lower().replace('\\', '/'))
    return refs

def main():
    assert COMPILED_MAP_VPK.is_file(), f'Missing compiled map VPK: {COMPILED_MAP_VPK}'
    print(f'Packing release map: {MAP_NAME} | Compiled VPK: {COMPILED_MAP_VPK.stat().st_size/1048576:.2f} MiB', flush=True)

    # 1. Extract all lumps from compiled single map VPK
    ext_dir = R / f'extracted_{MAP_NAME}'
    if ext_dir.exists():
        shutil.rmtree(ext_dir)
    ext_dir.mkdir(parents=True)

    map_entries = read_vpk_index(COMPILED_MAP_VPK)
    manifest = {}
    override_rerl = {}
    new_roots = set()

    with open(COMPILED_MAP_VPK, 'rb') as f:
        for rel, (aidx, off, elen, pl) in sorted(map_entries.items()):
            assert aidx == 0x7fff, f'Unexpected archive index {aidx} for {rel}'
            f.seek(off)
            blob = pl + f.read(elen)
            out_p = ext_dir / rel
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(blob)
            manifest[rel] = str(out_p)
            if rel.endswith('_c'):
                refs = parse_rerl(blob)
                override_rerl[rel] = refs
                for ref in refs:
                    new_roots.add(ref)
                    new_roots.add(ref + '_c')
                if rel.endswith('.vents_c'):
                    for m in re.finditer(rb'(?:models|materials|particles|soundevents|sounds)/[a-zA-Z0-9_./-]+\.(?:vmdl|vmat|vpcf|vsndevts|vsnd)', blob):
                        s = m.group(0).decode('ascii', 'ignore').lower()
                        new_roots.add(s)
                        new_roots.add(s + '_c')

    wp_sz = (ext_dir / f'maps/{MAP_NAME}/world_physics.vmdl_c').stat().st_size
    print(f'Extracted {len(manifest)} compiled map lumps | world_physics.vmdl_c = {wp_sz/1048576:.2f} MiB', flush=True)

    # 2. Add kept c2_*.vmdl_c + interactive door/bifold models + 1:1 Rubikon item physics + foliage512 + df_v24_512 + redfix
    c2_cnt = 0
    for p in sorted((G / 'models/df_compact').glob('c2_*.vmdl_c')):
        rel = p.relative_to(G).as_posix().lower()
        if rel in new_roots or rel[:-2] in new_roots:
            manifest[rel] = str(p)
            c2_cnt += 1
            refs = parse_rerl(p.read_bytes())
            override_rerl[rel] = refs
            for ref in refs:
                new_roots.add(ref)
                new_roots.add(ref + '_c')
    print(f'Added {c2_cnt} referenced c2_*.vmdl_c extra hull models', flush=True)

    door_cnt = 0
    for dsub in ('models/df_bifold', 'models/df_all_doors', 'models/df_glass'):
        dd = G / dsub
        if dd.is_dir():
            for p in sorted(dd.rglob('*.vmdl_c')):
                rel = p.relative_to(G).as_posix().lower()
                if dsub == 'models/df_glass' and not rel.startswith('models/df_glass/sp_win_'):
                    continue
                manifest[rel] = str(p)
                door_cnt += 1
                refs = parse_rerl(p.read_bytes())
                override_rerl[rel] = refs
                new_roots.add(rel)
                for ref in refs:
                    new_roots.add(ref)
                    new_roots.add(ref + '_c')
    print(f'Added {door_cnt} compiled interactive door/bifold/glass models', flush=True)

    for label, sub in [('foliage512', 'materials/df_v269_foliage'), ('df_v24_512', 'materials/df_v24')]:
        d = G / sub
        cnt = 0
        if d.is_dir():
            for p in sorted(d.rglob('*_c')):
                if p.is_file():
                    rel = p.relative_to(G).as_posix().lower()
                    manifest[rel] = str(p)
                    cnt += 1
                    refs = parse_rerl(p.read_bytes())
                    override_rerl[rel] = refs
        print(f'Added {cnt} compiled resources from {label} ({sub})', flush=True)

    # IMPORTANT: Stage red_fix_work BEFORE item_phys_work so ALL 199 1:1 Rubikon PHYS models win over any un-phys red_fix_work .vmdl_c!
    rf_g = R / 'red_fix_work/game/redfix'
    rf_cnt = 0
    if rf_g.is_dir():
        for p in sorted(rf_g.rglob('*_c')):
            if p.is_file():
                rel = p.relative_to(rf_g).as_posix().lower()
                manifest[rel] = str(p)
                rf_cnt += 1
                refs = parse_rerl(p.read_bytes())
                override_rerl[rel] = refs
                if rel.startswith(('models/', 'panorama/')):
                    new_roots.add(rel)
                    for ref in refs:
                        new_roots.add(ref)
                        new_roots.add(ref + '_c')
    print(f'Added {rf_cnt} compiled Red-item/Originium/UI fixes from red_fix_work', flush=True)

    ip_g = R / 'item_phys_work/game/itemphys'
    ip_cnt = 0
    if ip_g.is_dir():
        for p in sorted(ip_g.rglob('*.vmdl_c')):
            rel = p.relative_to(ip_g).as_posix().lower()
            manifest[rel] = str(p)
            ip_cnt += 1
            refs = parse_rerl(p.read_bytes())
            override_rerl[rel] = refs
            new_roots.add(rel)
            for ref in refs:
                new_roots.add(ref)
                new_roots.add(ref + '_c')
    print(f'Added {ip_cnt} compiled 1:1 Rubikon item physics models (post-redfix so 199/199 keep PHYS!)', flush=True)

    # 3. Audit effective reachability across base VPK + overrides
    base_entries = read_vpk_index(CLEAN_BASE_VPK)
    rerl_graph = {}
    with open(CLEAN_BASE_VPK, 'rb') as f:
        for k, (aidx, off, elen, pl) in base_entries.items():
            if k.endswith('_c') and not k.startswith('maps/'):
                if k in override_rerl:
                    rerl_graph[k] = override_rerl[k]
                else:
                    f.seek(off)
                    blob = pl + f.read(elen)
                    rerl_graph[k] = parse_rerl(blob)
    for k, refs in override_rerl.items():
        rerl_graph[k] = refs

    keep_prefixes = (
        'panorama/', 'models/df_items_v1/', 'models/native_item_match_v1/',
        'materials/df_items_v1/', 'materials/seatear_normalshader_v3/',
        'scripts/', 'soundevents/', 'sounds/', 'particles/',
        'resource/', 'cfg/'
    )
    all_keys = set(base_entries.keys()) | set(manifest.keys())
    roots = set(new_roots)
    for k in all_keys:
        if k.startswith(keep_prefixes):
            roots.add(k)
    if ITEM_MANIFEST.is_file():
        mtxt = ITEM_MANIFEST.read_text(encoding='utf-8', errors='ignore')
        for m in re.finditer(r'"((?:models|materials)/[^"]+)"', mtxt):
            s = m.group(1).lower().replace('\\', '/')
            roots.add(s)
            roots.add(s + '_c')

    visited = set()
    queue = collections.deque(r for r in roots if r in all_keys)
    while queue:
        cur = queue.popleft()
        if cur in visited:
            continue
        visited.add(cur)
        for ref in rerl_graph.get(cur, ()):
            for cand in (ref, ref + '_c'):
                if cand in all_keys and cand not in visited:
                    queue.append(cand)

    manifest = {k: v for k, v in manifest.items() if k.startswith('maps/') or k in visited}

    # Remove old maps/df_spaceport_release27_0/* and unreachable orphans from base VPK
    remove_list = ['maps/df_spaceport_release27_0/', 'maps/df_spaceport_release27_0.vmap_c']
    removed_bytes = 0
    kept_base_bytes = 0
    kept_base_cnt = 0
    for k, (aidx, off, elen, pl) in sorted(base_entries.items()):
        sz = elen + len(pl)
        if k.startswith('maps/'):
            removed_bytes += sz
            continue
        if k in manifest:
            removed_bytes += sz
            continue
        if k not in visited:
            remove_list.append(k)
            removed_bytes += sz
        else:
            kept_base_bytes += sz
            kept_base_cnt += 1

    new_lumps_bytes = sum(Path(v).stat().st_size for v in manifest.values())
    est_total_mib = (kept_base_bytes + new_lumps_bytes) / 1048576.0
    print(f'Estimated final {MAP_NAME}.vpk size: {est_total_mib:.2f} MiB (limit 2048.00 MiB)', flush=True)
    assert est_total_mib < 2040.0, f'Estimated size {est_total_mib:.2f} MiB exceeds safe 2 GiB cap!'

    man_p = R / f'pack-{MAP_NAME}-manifest.json'
    rem_p = R / f'pack-{MAP_NAME}-remove.json'
    out_vpk = R / f'out/{MAP_NAME}.vpk'
    man_p.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    rem_p.write_text(json.dumps(remove_list, indent=2), encoding='utf-8')

    print(f'Running PackReplace.dll -> {out_vpk}...', flush=True)
    rp = subprocess.run(
        ['dotnet', str(PACK_REPLACE), str(CLEAN_BASE_VPK), str(man_p), str(out_vpk), str(rem_p)],
        capture_output=True, text=True, timeout=900
    )
    print(rp.stdout.strip(), flush=True)
    if rp.returncode != 0:
        print('STDERR:', rp.stderr, flush=True)
        sys.exit(rp.returncode)

    print('Running Source2Viewer-CLI --vpk_verify...', flush=True)
    rc = subprocess.run([str(S2V_CLI), '-i', str(out_vpk), '--vpk_verify'], capture_output=True, text=True, timeout=600)
    assert rc.returncode == 0, (rc.stdout, rc.stderr)
    print('Source2Viewer-CLI --vpk_verify: PASS', flush=True)

    print('Running post-pack ZERO-missing-dependency RERL check...', flush=True)
    final_entries = read_vpk_index(out_vpk)
    csgo_pak_entries = set(read_vpk_index(CS / 'game/csgo/pak01_dir.vpk').keys())
    core_pak_entries = set(read_vpk_index(CS / 'game/core/pak01_dir.vpk').keys())
    available = set(final_entries.keys()) | csgo_pak_entries | core_pak_entries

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
    assert not missing, f'ABORTING DEPLOY: {len(missing)} missing custom dependencies: {list(missing.items())[:10]}'

    final_sha = sha256_file(out_vpk)
    final_bytes = out_vpk.stat().st_size
    print(f'ALL GATES PASSED! Deploying {MAP_NAME}.vpk ({final_bytes/1048576:.2f} MiB, sha256={final_sha[:16]})...', flush=True)

    shutil.copy2(out_vpk, SRV / f'{MAP_NAME}.vpk')
    assert sha256_file(SRV / f'{MAP_NAME}.vpk') == final_sha

    client_status = 'ok'
    try:
        shutil.copy2(out_vpk, CLI_MAPS / f'{MAP_NAME}.vpk')
        assert sha256_file(CLI_MAPS / f'{MAP_NAME}.vpk') == final_sha
    except Exception as ex:
        client_status = f'LOCKED: {ex}'

    vpr_p = Path(r'F:\dfcs\cs2-spaceport-private\itemspawner\verified-pack-receipt.json')
    if vpr_p.is_file():
        vpr = json.loads(vpr_p.read_text(encoding='utf-8'))
        vpr['map'] = MAP_NAME
        vpr['vpkSha256'] = final_sha
        vpr_p.write_text(json.dumps(vpr, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(f'Updated verified-pack-receipt.json -> map={MAP_NAME}', flush=True)

    receipt = {
        'single_map': f'{MAP_NAME}.vpk',
        'map_name': MAP_NAME,
        'version': 'release28_0-real-df-doors-bridge-northgate',
        'bytes': final_bytes,
        'mib': round(final_bytes / 1048576.0, 2),
        'world_physics_mib': round(wp_sz / 1048576.0, 2),
        'total_entries': len(final_entries),
        'pruned_orphans': len(remove_list) - 2,
        'missing_custom_refs': 0,
        'sha256': final_sha,
        'client_status': client_status,
    }
    (R / f'{MAP_NAME}-RECEIPT.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print(f'DEPLOY COMPLETE for {MAP_NAME}!', json.dumps(receipt, indent=2), flush=True)

if __name__ == '__main__':
    main()
