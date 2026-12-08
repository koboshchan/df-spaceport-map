import os, sys, re, json, hashlib, shutil, subprocess, collections
from pathlib import Path

os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
sys.dont_write_bytecode = True

R = Path(r'F:\dfcs\df-spaceport-single-20261201')
KAT_CONTENT = Path(r'F:\dfcs\df-release27-0-assembly-20261110\content\kat')
KAT_GAME = Path(r'F:\dfcs\df-release27-0-assembly-20261110\game\kat')
COMPACT_CONTENT = Path(r'F:\dfcs\df-spaceport-compact-20261201\content\compact')
COMPACT_GAME = Path(r'F:\dfcs\df-spaceport-compact-20261201\game\compact')
CS = Path(r'F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive')

A = R / 'content/single'
G = R / 'game/single'
for d in [G, A / 'models/df_compact', A / 'maps', R / 'logs', R / 'out', R / 'backups']:
    d.mkdir(parents=True, exist_ok=True)

env = os.environ.copy()
for k in ['TEMP', 'TMP', 'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME']:
    p = R / 'env' / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)

# Junctions (zero copying of 15+ GB assets!)
for jpath, target in [
    (R / 'game/csgo', CS / 'game/csgo'),
    (R / 'game/core', CS / 'game/core'),
    (R / 'game/compact_base', COMPACT_GAME),
    (R / 'content/compact_base', COMPACT_CONTENT),
    (R / 'game/kat_base', KAT_GAME),
    (R / 'content/kat_base', KAT_CONTENT),
    (A / 'models/df_v24', KAT_CONTENT / 'models/df_v24'),
    (A / 'models/df_glass', COMPACT_CONTENT / 'models/df_glass'),
]:
    if not jpath.exists():
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(jpath), str(target)], check=True, capture_output=True)

# Copy already-compiled models/df_compact/*.vmdl (content) junction or use search path:
# Wait: put compact_base ahead of kat_base in gameinfo.gi so all existing models/df_compact/* and models/df_glass/* resolve automatically!
gi = (CS / 'game/csgo/gameinfo.gi').read_text(encoding='utf-8')
gi = gi.replace('Game\tcsgo', 'Game\tsingle\n\t\t\tGame\tcompact_base\n\t\t\tGame\tkat_base\n\t\t\tGame\tcsgo').replace('Mod\t\tcsgo', 'Mod\t\tsingle')
assert 'Game\tcompact_base' in gi
(G / 'gameinfo.gi').write_text(gi, encoding='utf-8')

# ----------------------------------------------------------------------
# STAGE 1: Extra strictly-safe convex hull compaction for false-positive
#          blocked non-walkable props (railings, wall lamps, rocks, pillars,
#          soundproof fence panels, safes, deckchairs, aerial lifts)
# ----------------------------------------------------------------------
print('Stage 1: Scanning extra safe hull candidates...', flush=True)
mesh_root = Path(r'F:\dfcs\df-extract-20261105\meshes')
by_hash = {}
for mp in mesh_root.rglob('*.metadata.json'):
    rel = mp.relative_to(mesh_root).as_posix()[:-len('.metadata.json')]
    stem = mp.name[:-len('.metadata.json')]
    op = f'{rel}.{stem}'
    h = hashlib.sha256(op.encode()).hexdigest()[:16]
    by_hash['m_' + h] = (stem, op)

# Strictly safe extra patterns (never match floors, stairs, ramps, rooms, doors, bridges, tunnels, buildings)
EXTRA_SAFE_STEM_KW = [
    'railing', 'walllamp', 'spotlight', 'streetlamp', 'ceilinglamp', 'desklight',
    '_rock_', 'boulder', 'soundproofwall', 'deckchair', 'aerialworkplatform',
    '_pillar_', '_safe_', '_locker_', '_cabinet_', '_bench_', '_chair_', '_table_',
    '_crate_', '_barrel_', '_drum_', '_pallet_', '_bollard_', '_barrier_',
    '_barricade_', '_generator_', '_console_', '_terminal_', '_monitor_',
    '_forklift_', '_crane_', '_trolley_', '_cart_', '_trashcan_', '_dumpster_',
    '_planter_', '_antenna_', '_radar_', '_dish_', '_ac_', '_aircon_',
    '_guardrail_', '_handrail_', '_pipe_', '_pipeline_', '_cylinder_',
]
STRICT_BLOCK_STEM_KW = [
    'stair', 'ramp', 'floor', 'room', 'door', 'frame', 'farme', 'bridge', 'tunnel',
    'corridor', 'catwalk', 'roof', 'hangar', 'dock', 'tower', 'dormitory',
    'exterwall', 'interwall', 'terrace', 'fixedstructure', 'interior', 'hall',
    'lobby', 'elevator', 'escalator', 'walkwayfloor', 'ground', 'terrain', 'road',
]

blk_re = re.compile(r'"EditGameClassProps"\s*\{(.*?)\}', re.S)
kv_re = re.compile(r'"(classname|model|solid)"\s+"string"\s+"([^"]*)"')

inst_cnt = collections.Counter()
for vp in [
    COMPACT_CONTENT / 'maps/df_spaceport_release27_0_part0.vmap',
    COMPACT_CONTENT / 'maps/df_spaceport_release27_0_part1.vmap',
]:
    txt = vp.read_text(encoding='utf-8', errors='replace')
    for m in blk_re.finditer(txt):
        d = dict(kv_re.findall(m.group(1)))
        if d.get('classname') == 'prop_static' and d.get('solid', '6') != '0':
            mdl = d.get('model', '').replace('\\', '/').lower()
            if mdl.startswith('models/df_v24/'):
                inst_cnt[mdl] += 1

extra_hull_map = {}
for mdl, cnt in sorted(inst_cnt.items()):
    mstem = Path(mdl).stem.lower()
    info = by_hash.get(mstem)
    if not info:
        continue
    stem_low = info[0].lower()
    if any(bk in stem_low for bk in STRICT_BLOCK_STEM_KW):
        continue
    if not any(sk in stem_low for sk in EXTRA_SAFE_STEM_KW):
        continue
    vp = KAT_CONTENT / mdl
    if not vp.exists():
        continue
    vtxt = vp.read_text(encoding='utf-8', errors='replace')
    if 'PhysicsMeshFromRender' not in vtxt:
        continue
    new_rel = f'models/df_compact/c2_{mstem[2:]}.vmdl'
    new_vtxt = re.sub(
        r'\{\s*_class\s*=\s*"PhysicsMeshFromRender"[^}]*\}',
        '{ _class = "PhysicsHullFromRender" parent_bone = "" surface_prop = "default" collision_prop = "default" tool_material = "" faceMergeAngle = 20.0 maxHullVertices = 24 optimization_algorithm = "IFR" renderMeshList = [] }',
        vtxt
    )
    if 'PhysicsHullFromRender' in new_vtxt:
        (A / new_rel).write_text(new_vtxt, encoding='utf-8')
        extra_hull_map[mdl] = new_rel

print(f'Stage 1: Generated {len(extra_hull_map)} extra safe hull VMDLs ({sum(inst_cnt[m] for m in extra_hull_map)} instances)', flush=True)

valid_extra_hull = {}
if extra_hull_map:
    EXE = CS / 'game/bin/win64/resourcecompiler.exe'
    print('Compiling extra safe hull VMDLs...', flush=True)
    r = subprocess.run(
        [str(EXE), '-i', str(A / 'models/df_compact/c2_*.vmdl'), '-game', str(G), '-nop4', '-fshallow', '-outroot', str(R / 'game')],
        cwd=R, env=env, capture_output=True, text=True, timeout=1800
    )
    (R / 'logs/compile_extra_hulls.log').write_text(r.stdout + '\n' + r.stderr, encoding='utf-8')
    assert r.returncode == 0, (r.returncode, r.stdout[-1500:], r.stderr[-1500:])
    for old_m, new_m in extra_hull_map.items():
        if (G / (new_m + '_c')).is_file():
            valid_extra_hull[old_m] = new_m
    print(f'Verified {len(valid_extra_hull)} / {len(extra_hull_map)} extra compiled hull models', flush=True)

# ----------------------------------------------------------------------
# STAGE 2: Merge BASE + PART0 + PART1 into ONE df_spaceport_release27_0.vmap
# ----------------------------------------------------------------------
print('Stage 2: Parsing top-level DMX blocks of BASE, PART0, PART1...', flush=True)

def parse_top_blocks(txt):
    """Parse DMX KV2 text into (header_comment, list of (cls_name, elem_id, full_block_text))."""
    m_hdr = re.match(r'\s*<!--.*?-->\s*', txt, re.S)
    pos = m_hdr.end() if m_hdr else 0
    hdr = txt[:pos]
    blocks = []
    n = len(txt)
    while pos < n:
        while pos < n and txt[pos] in ' \t\r\n':
            pos += 1
        if pos >= n:
            break
        assert txt[pos] == '"', f'Expected quote at {pos}: {txt[pos:pos+60]!r}'
        q2 = txt.find('"', pos + 1)
        cls = txt[pos + 1:q2]
        bopen = txt.find('{', q2 + 1)
        depth = 0
        in_str = False
        i = bopen
        while i < n:
            ch = txt[i]
            if ch == '"':
                in_str = not in_str
            elif not in_str:
                if ch == '{':
                    depth += 1
                elif ch == '}':
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
            i += 1
        blk_txt = txt[pos:i]
        m_id = re.search(r'"id"\s+"elementid"\s+"([0-9a-f-]+)"', blk_txt)
        eid = m_id.group(1) if m_id else ''
        blocks.append((cls, eid, blk_txt))
        pos = i
    return hdr, blocks

def extract_world_children(blocks):
    for cls, eid, btxt in blocks:
        if cls == 'CMapWorld':
            m = re.search(r'"children"\s+"element_array"\s*\[(.*?)\]', btxt, re.S)
            assert m, 'CMapWorld missing children array'
            return re.findall(r'"element"\s+"([0-9a-f-]+)"', m.group(1))
    raise RuntimeError('No CMapWorld found')

base_hdr, base_blocks = parse_top_blocks((KAT_CONTENT / 'maps/df_spaceport_release27_0.vmap').read_text(encoding='utf-8', errors='replace'))
p0_hdr, p0_blocks = parse_top_blocks((COMPACT_CONTENT / 'maps/df_spaceport_release27_0_part0.vmap').read_text(encoding='utf-8', errors='replace'))
p1_hdr, p1_blocks = parse_top_blocks((COMPACT_CONTENT / 'maps/df_spaceport_release27_0_part1.vmap').read_text(encoding='utf-8', errors='replace'))

print(f'Parsed blocks: BASE={len(base_blocks)}, PART0={len(p0_blocks)}, PART1={len(p1_blocks)}', flush=True)

# Identify the 9 shared boilerplate IDs (from CMapRootElement, CMapWorld, etc.)
base_ids = {eid for _, eid, _ in base_blocks}
p0_ids = {eid for _, eid, _ in p0_blocks}
p1_ids = {eid for _, eid, _ in p1_blocks}
shared_ids = base_ids & p0_ids & p1_ids
assert len(shared_ids) == 9, f'Unexpected shared_ids count: {len(shared_ids)}'
assert len((p0_ids - shared_ids) & (p1_ids - shared_ids)) == 0, 'PART0 & PART1 overlap!'
assert len((base_ids - shared_ids) & (p0_ids - shared_ids)) == 0, 'BASE & PART0 overlap!'
assert len((base_ids - shared_ids) & (p1_ids - shared_ids)) == 0, 'BASE & PART1 overlap!'

# Find spawngroup glue blocks to REMOVE from BASE:
# info_spawngroup_load_unload, info_spawngroup_landmark, and logic_auto (df_v269_twopart_load_children)
remove_prop_ids = set()
for cls, eid, btxt in base_blocks:
    if cls == 'EditGameClassProps':
        m_cn = re.search(r'"classname"\s+"string"\s+"([^"]+)"', btxt)
        m_tn = re.search(r'"targetname"\s+"string"\s+"([^"]+)"', btxt)
        cn = m_cn.group(1) if m_cn else ''
        tn = m_tn.group(1) if m_tn else ''
        if cn in ('info_spawngroup_load_unload', 'info_spawngroup_landmark') or tn == 'df_v269_twopart_load_children':
            remove_prop_ids.add(eid)

remove_entity_ids = set()
remove_conn_ids = set()
for cls, eid, btxt in base_blocks:
    if cls == 'CMapEntity':
        m_ep = re.search(r'"entity_properties"\s+"element"\s+"([0-9a-f-]+)"', btxt)
        if m_ep and m_ep.group(1) in remove_prop_ids:
            remove_entity_ids.add(eid)
            for cid in re.findall(r'"element"\s+"([0-9a-f-]+)"', btxt):
                if cid != m_ep.group(1):
                    remove_conn_ids.add(cid)

remove_all_ids = remove_prop_ids | remove_entity_ids | remove_conn_ids
print(f'Removing spawngroup glue from BASE: {len(remove_entity_ids)} entities, {len(remove_prop_ids)} props, {len(remove_conn_ids)} connections', flush=True)

base_world_children = [cid for cid in extract_world_children(base_blocks) if cid not in remove_all_ids]
p0_world_children = extract_world_children(p0_blocks)
p1_world_children = extract_world_children(p1_blocks)
merged_world_children = base_world_children + p0_world_children + p1_world_children
print(f'Merged CMapWorld children: {len(base_world_children)} + {len(p0_world_children)} + {len(p1_world_children)} = {len(merged_world_children)}', flush=True)

# Patch EditGameClassProps helper: apply Stage 1 extra safe hulls + disableshadows=1 on solid=0 clutter/foliage
stats = collections.Counter()
def patch_props_block(btxt):
    m_cn = re.search(r'"classname"\s+"string"\s+"([^"]+)"', btxt)
    if not m_cn or m_cn.group(1) != 'prop_static':
        return btxt
    m_mdl = re.search(r'"model"\s+"string"\s+"([^"]*)"', btxt)
    m_sol = re.search(r'"solid"\s+"string"\s+"([^"]*)"', btxt)
    mdl = m_mdl.group(1).replace('\\', '/').lower() if m_mdl else ''
    sol = m_sol.group(1) if m_sol else '6'
    out = btxt
    if sol != '0' and mdl in valid_extra_hull:
        out = re.sub(r'"model"\s+"string"\s+"[^"]*"', f'"model" "string" "{valid_extra_hull[mdl]}"', out, count=1)
        stats['extra_hull_swapped'] += 1
    # Disable real-time sun shadows on non-solid clutter & foliage (massive GPU shadow pass relief!)
    if sol == '0' and (mdl.startswith('models/df_v269_foliage/') or mdl.startswith('models/df_v24/')):
        if '"disableshadows"' in out:
            out = re.sub(r'"disableshadows"\s+"string"\s+"0"', '"disableshadows" "string" "1"', out, count=1)
        else:
            out = out[:-1] + '\t"disableshadows" "string" "1"\n}'
        stats['nonsolid_shadows_disabled'] += 1
    return out

# Renumber nodeIDs in PART0 and PART1 cleanly (no collision with BASE 0..9,475,369!)
nid_re = re.compile(r'("nodeID"\s+"int"\s+")(\d+)(")')
next_nid = [10_000_000]
def remap_nodeid(btxt):
    def _sub(m):
        val = next_nid[0]
        next_nid[0] += 1
        return f'{m.group(1)}{val}{m.group(3)}'
    return nid_re.sub(_sub, btxt)

# Assemble merged blocks
out_parts = [base_hdr]
children_array_str = ',\n'.join(f'\t\t"element" "{cid}"' for cid in merged_world_children)
final_ids = set()

for cls, eid, btxt in base_blocks:
    if eid in remove_all_ids:
        continue
    if cls == 'CMapWorld':
        # Replace children element_array with merged_world_children
        btxt = re.sub(
            r'("children"\s+"element_array"\s*\[)(.*?)(\])',
            lambda m: f'{m.group(1)}\n{children_array_str}\n\t{m.group(3)}',
            btxt, count=1, flags=re.S
        )
    elif cls == 'EditGameClassProps':
        btxt = patch_props_block(btxt)
    final_ids.add(eid)
    out_parts.append(btxt)

for label, blks in [('PART0', p0_blocks), ('PART1', p1_blocks)]:
    for cls, eid, btxt in blks:
        if eid in shared_ids:
            continue
        if cls == 'EditGameClassProps':
            btxt = patch_props_block(btxt)
        else:
            btxt = remap_nodeid(btxt)
        assert eid not in final_ids, f'Duplicate elementid {eid} in {label}'
        final_ids.add(eid)
        out_parts.append(btxt)

# Verify every CMapWorld child exists in final_ids
missing_children = [cid for cid in merged_world_children if cid not in final_ids]
assert not missing_children, f'Missing children: {len(missing_children)}'

out_vmap = A / 'maps/df_spaceport_release27_0.vmap'
merged_txt = '\n\n'.join(out_parts) + '\n'
out_vmap.write_text(merged_txt, encoding='utf-8')

# Sanity-check zero spawngroups & counts in written file
cn_counts = collections.Counter(re.findall(r'"classname"\s+"string"\s+"([^"]+)"', merged_txt))
print(f'\nWrote SINGLE merged VMAP: {out_vmap} ({out_vmap.stat().st_size/1e6:.2f} MB)')
print('Patch stats:', dict(stats))
print('Merged entity counts:')
for k, v in cn_counts.most_common():
    print(f'  {k}: {v}')
assert 'info_spawngroup_load_unload' not in cn_counts
assert 'info_spawngroup_landmark' not in cn_counts
assert 'logic_auto' not in cn_counts
print('MERGE VALIDATION PASSED 100%!', flush=True)
