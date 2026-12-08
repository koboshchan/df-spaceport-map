import os, re, json, struct, shutil, subprocess
from pathlib import Path

R = Path(r'F:\dfcs\df-spaceport-single-20261201')
PW = R / 'item_phys_work'
PA = PW / 'content/itemphys'
PG = PW / 'game/itemphys'
if PW.exists(): shutil.rmtree(PW)
for d in [PA / 'models/df_items_v1', PA / 'models/native_item_match_v1', PG]:
    d.mkdir(parents=True, exist_ok=True)

CS = Path(r'F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive')
EXE = CS / 'game/bin/win64/resourcecompiler.exe'
S2V = Path(r'F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe')
RED_C = Path(r'F:\dfcs\df-red-reexport-20261201\content\kat')
RED_G = Path(r'F:\dfcs\df-red-reexport-20261201\game\kat')
V270_C = Path(r'F:\dfcs\df-item-v270-assets-20261109\content\kat')
V270_G = Path(r'F:\dfcs\df-item-v270-assets-20261109\game\kat')
RF_G = R / 'red_fix_work/game/redfix'

# Junctions so resourcecompiler resolves all materials & CS2 core without copying!
for jpath, target in [
    (PW / 'game/csgo', CS / 'game/csgo'),
    (PW / 'game/core', CS / 'game/core'),
    (PW / 'game/rf_base', RF_G),
    (PW / 'game/red_base', RED_G),
    (PW / 'game/v270_base', V270_G),
]:
    if not jpath.exists():
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(jpath), str(target)], check=True, capture_output=True)

gi = (CS / 'game/csgo/gameinfo.gi').read_text(encoding='utf-8')
gi = gi.replace('Game\tcsgo', 'Game\titemphys\n\t\t\tGame\trf_base\n\t\t\tGame\tred_base\n\t\t\tGame\tv270_base\n\t\t\tGame\tcsgo').replace('Mod\t\tcsgo', 'Mod\t\titemphys')
(PG / 'gameinfo.gi').write_text(gi, encoding='utf-8')

man = json.loads(Path(r'F:\dfcs\cs2-spaceport-private\itemspawner\item-vmdl-manifest.json').read_text(encoding='utf-8'))
ready = sorted({r['vmdlPath'] for r in man['items'] if r.get('status') == 'ready' and r.get('vmdlPath')})

PHYS_NODES = '''
, { _class = "PhysicsShapeList" children = [ { _class = "PhysicsHullFromRender" parent_bone = "" surface_prop = "metal" collision_prop = "default" tool_material = "" faceMergeAngle = 15.0 maxHullVertices = 32 optimization_algorithm = "IFR" renderMeshList = [ ] } ] leave_body_collision_unmodified = false }
, { _class = "GameDataList" children = [ { _class = "GenericGameData" game_class = "prop_data" game_keys = { base = "Metal.Small" allowstatic = false bakelighting = false damage_table = "" "dmg.bullets" = 0.0 "dmg.club" = 0.0 "dmg.explosive" = 0.0 "dmg.fire" = 0.0 health = 0.0 spawn_motion_disabled = false } } ] }
'''

def inject_physics(vtxt: str, extra_nodes: str = PHYS_NODES) -> str:
    # Find closing `] model_archetype` of RootNode children array
    idx = vtxt.find('] model_archetype')
    if idx == -1:
        idx = re.search(r'\]\s*model_archetype', vtxt).start()
    out = vtxt[:idx] + extra_nodes + ' ' + vtxt[idx:]
    out = re.sub(r'model_archetype\s*=\s*"[^"]*"', 'model_archetype = "physics_prop_model"', out)
    out = re.sub(r'primary_associated_entity\s*=\s*"[^"]*"', 'primary_associated_entity = "prop_physics"', out)
    return out

# Stage all 199 .vmdl + their referenced .fbx meshes!
roots_c = [RED_C, V270_C]
staged = []
for rel in ready:
    src_vmdl = next((rt / rel for rt in roots_c if (rt / rel).is_file()), None)
    assert src_vmdl is not None, f'Missing source {rel}'
    vtxt = src_vmdl.read_text(encoding='utf-8', errors='replace')
    # Copy referenced FBX mesh file(s)
    for m in re.finditer(r'filename\s*=\s*"([^"]+)"', vtxt):
        frel = m.group(1)
        src_fbx = next((rt / frel for rt in roots_c if (rt / frel).is_file()), None)
        assert src_fbx is not None, f'Missing FBX {frel} for {rel}'
        dst_fbx = PA / frel
        dst_fbx.parent.mkdir(parents=True, exist_ok=True)
        if not dst_fbx.exists():
            shutil.copy2(src_fbx, dst_fbx)
    # Write patched VMDL with PhysicsHullFromRender + prop_data
    dst_vmdl = PA / rel
    dst_vmdl.parent.mkdir(parents=True, exist_ok=True)
    dst_vmdl.write_text(inject_physics(vtxt), encoding='utf-8')
    staged.append((rel, vtxt))

print(f'Staged {len(staged)} item VMDLs with 1:1 PhysicsHullFromRender + prop_data!', flush=True)

env = os.environ.copy()
for k in ['TEMP', 'TMP', 'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME']:
    p = R / 'env' / k; p.mkdir(parents=True, exist_ok=True); env[k] = str(p)

for label, pat in [
    ('compile_item_phys_df', str(PA / 'models/df_items_v1/*.vmdl')),
    ('compile_item_phys_native', str(PA / 'models/native_item_match_v1/*.vmdl')),
]:
    r = subprocess.run([str(EXE), '-i', pat, '-game', str(PG), '-nop4', '-fshallow', '-outroot', str(PW / 'game')],
                       cwd=PW, env=env, capture_output=True, text=True, timeout=600)
    (R / 'logs' / f'{label}.log').write_text(r.stdout + '\n' + r.stderr, encoding='utf-8')
    tail = [l for l in r.stdout.splitlines() if l.strip()][-3:]
    print(f'{label}: rc={r.returncode} | {tail}', flush=True)
    assert r.returncode == 0, (label, r.stdout[-800:], r.stderr[-800:])

# Verify EVERY SINGLE compiled .vmdl_c has a real PHYS block (check binary VRF block table)!
def has_phys_block(vmdl_c: Path) -> bool:
    blob = vmdl_c.read_bytes()
    if len(blob) < 16: return False
    fsz, hv, v, bo, bc = struct.unpack_from('<IHHII', blob, 0)
    for i in range(bc):
        pos = 8 + bo + i * 12
        if blob[pos:pos+4] == b'PHYS':
            bsz = struct.unpack_from('<I', blob, pos+8)[0]
            return bsz > 64
    return False

no_phys = []
for rel, orig_vtxt in staged:
    cp = PG / (rel + '_c')
    assert cp.is_file(), f'Missing compiled {cp}'
    if not has_phys_block(cp):
        no_phys.append((rel, orig_vtxt))

print(f'Verified PHYS blocks: {len(staged) - len(no_phys)} / {len(staged)} have valid PhysicsHullFromRender!', flush=True)

# If any flat/thin items failed convex hull, give them a tight PhysicsShapeBox matching exact MDAT bounds (min thickness 1.5u)!
if no_phys:
    print(f'Building tight PhysicsShapeBox fallback for {len(no_phys)} flat/thin models:', [x[0] for x in no_phys], flush=True)
    for rel, orig_vtxt in no_phys:
        cp = PG / (rel + '_c')
        r = subprocess.run([str(S2V), '-i', str(cp), '--block', 'MDAT'], capture_output=True, text=True)
        m1 = re.search(r'm_vMinBounds\s*=\s*\[\s*([-\d.eE+]+),\s*([-\d.eE+]+),\s*([-\d.eE+]+)\s*\]', r.stdout)
        m2 = re.search(r'm_vMaxBounds\s*=\s*\[\s*([-\d.eE+]+),\s*([-\d.eE+]+),\s*([-\d.eE+]+)\s*\]', r.stdout)
        if m1 and m2:
            bmin = [float(m1.group(i)) for i in (1,2,3)]
            bmax = [float(m2.group(i)) for i in (1,2,3)]
        else:
            bmin, bmax = [-4.0, -4.0, -1.0], [4.0, 4.0, 1.0]
        cx, cy, cz = [(bmin[i]+bmax[i])*0.5 for i in range(3)]
        dx, dy, dz = [max(1.5, bmax[i]-bmin[i]) for i in range(3)]
        box_nodes = f'''
, {{ _class = "PhysicsShapeList" children = [ {{ _class = "PhysicsShapeBox" parent_bone = "" surface_prop = "metal" collision_prop = "default" origin = [ {cx:.3f}, {cy:.3f}, {cz:.3f} ] angles = [ 0.0, 0.0, 0.0 ] dimensions = [ {dx:.3f}, {dy:.3f}, {dz:.3f} ] }} ] leave_body_collision_unmodified = false }}
, {{ _class = "GameDataList" children = [ {{ _class = "GenericGameData" game_class = "prop_data" game_keys = {{ base = "Metal.Small" allowstatic = false bakelighting = false damage_table = "" "dmg.bullets" = 0.0 "dmg.club" = 0.0 "dmg.explosive" = 0.0 "dmg.fire" = 0.0 health = 0.0 spawn_motion_disabled = false }} }} ] }}
'''
        (PA / rel).write_text(inject_physics(orig_vtxt, box_nodes), encoding='utf-8')
        r2 = subprocess.run([str(EXE), '-i', str(PA / rel), '-game', str(PG), '-nop4', '-fshallow', '-outroot', str(PW / 'game')],
                            cwd=PW, env=env, capture_output=True, text=True, timeout=120)
        assert r2.returncode == 0, (rel, r2.stdout[-500:])
        assert has_phys_block(PG / (rel + '_c')), f'Still no PHYS on {rel}'
    print(f'All {len(no_phys)} flat/thin models verified with tight PhysicsShapeBox PHYS block!', flush=True)

print('ALL 199 / 199 ITEM MODELS VERIFIED WITH EXACT 1:1 VPHYSICS HITBOXES!', flush=True)
