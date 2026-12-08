import os, sys, re, json, math, copy, uuid, io, shutil
from pathlib import Path

os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
sys.dont_write_bytecode = True

sys.path.insert(0, r'F:\dfcs\spaceport-kat-rebuild-20261105')
from generate_vmap import parse, walk, cls
from srctools.dmx import Attribute, ValueType, Element, Vec3, Color

R = Path(r'F:\dfcs\df-spaceport-single-20261201')
DOOR_TEST = Path(r'F:\dfcs\df-door-glass-test-20261201')
R27 = Path(r'F:\dfcs\df-release27-0-assembly-20261110')
OLD = Path(r'F:\dfcs\spaceport-kat-rebuild-20261105')

MAP_NAME = sys.argv[1] if len(sys.argv) > 1 else 'df_spaceport_release28_0'
VMAP = R / f'content/single/maps/{MAP_NAME}.vmap'
VMAP_V3_BAK = R / 'content/single/maps/df_spaceport_release27_0.v3.bak.vmap'
TOKEN = f'spaceport-v6-bpdoors-{MAP_NAME}-20261202'

# Exact verified UE -> CS2 transform for Spaceport (verified 0.000"-0.014" against 95/95 frames!)
UE_OX, UE_OY, UE_OZ = 669400.0, -457800.0, -22369.0
UE_SCALE = 0.36

def ue_local_to_cs2(root_ue, root_yaw_ue, local_ue=(0.0, 0.0, 0.0)):
    yr = math.radians(root_yaw_ue)
    c, s = math.cos(yr), math.sin(yr)
    lx, ly, lz = local_ue
    wx = root_ue[0] + (c * lx - s * ly)
    wy = root_ue[1] + (s * lx + c * ly)
    wz = root_ue[2] + lz
    return [(wx - UE_OX) * UE_SCALE, -(wy - UE_OY) * UE_SCALE, (wz - UE_OZ) * UE_SCALE]

def ue_yaw_to_cs2(root_yaw_ue, local_yaw_ue=0.0):
    return (-(root_yaw_ue + local_yaw_ue)) % 360.0

# =============================================================================
# 0. STAGE ALL NEEDED COMPILED + CONTENT DOOR / BIFOLD / FENCE / ELEVATOR MODELS
# =============================================================================
def stage_all_door_assets():
    # 0a. Bifolds (north_gate_bifold_1048, employee_entrance_bifold, hangar_boss07_bifold)
    for bname in ('north_gate_bifold_1048', 'employee_entrance_bifold', 'hangar_boss07_bifold'):
        for sub in ('content', 'game'):
            src = DOOR_TEST / sub / 'proof/models/df_bifold'
            dst = R / sub / 'single/models/df_bifold'
            dst.mkdir(parents=True, exist_ok=True)
            for f in src.glob(f'{bname}*'):
                shutil.copy2(f, dst / f.name)

    # 0b. Convex swing + slider models from df_all_doors
    all_door_hashes = [
        '680b50ddc4651861',  # DoubleDoor_08_L
        'c75441fdd2766b10',  # DoubleDoor_08_R
        'ef43da264f535112',  # SM_H_Small_Door_15
        'c133e962dd434357',  # SM_H_Small_Door_11
        '5b9af771e8798127',  # SM_Small_Door_15 (RotateDoorBase_13)
        'd4e714d5227bbb70',  # SM_H_Small_Door_11a (DoubleSlideDoor_7 & SlideDoor_7)
        'aa0504b75fa4d8ca',  # HBoss_03E_Door_L (Elevator 1f/Inner)
        'a6575bcdfdba461f',  # HBoss_03E_Door_R
        '9eb1fd03fd1b69d6',  # HBoss_03D_Door_L (Elevator 2f)
        '0762fc0531de4df5',  # HBoss_03D_Door_R
    ]
    for sub in ('content', 'game'):
        src = DOOR_TEST / sub / 'proof/models/df_all_doors'
        dst = R / sub / 'single/models/df_all_doors'
        dst.mkdir(parents=True, exist_ok=True)
        for h in all_door_hashes:
            for f in src.glob(f'd_{h}*'):
                shutil.copy2(f, dst / f.name)

    # 0c. Fence models (m_8123fc178ce8ae51, m_28e3b084aeabe194) + m_23afe3a549c89597 compiled into game/single/models/df_v24
    v24_dst_g = R / 'game/single/models/df_v24'
    v24_dst_g.mkdir(parents=True, exist_ok=True)
    for h in ('8123fc178ce8ae51', '28e3b084aeabe194', '23afe3a549c89597'):
        src_g = R27 / f'game/kat/models/df_v24/m_{h}.vmdl_c'
        assert src_g.exists(), f'Missing compiled model: {src_g}'
        shutil.copy2(src_g, v24_dst_g / src_g.name)

    print('Staged 3 bifold gates + 10 df_all_doors models + 3 df_v24 fence/slider models into single/', flush=True)

stage_all_door_assets()
assert VMAP_V3_BAK.exists(), f'Missing pristine v3 backup: {VMAP_V3_BAK}'

# Load bounds & existing static-door tables
all_doors = {d['stem']: d for d in json.loads((DOOR_TEST / 'all_df_doors_bounds.json').read_text(encoding='utf-8'))}
extra_bounds = {d['stem']: d for d in json.loads((DOOR_TEST / 'extra_assemblies_bounds.json').read_text(encoding='utf-8'))}
all_bounds = {**extra_bounds, **all_doors}
by_stem = json.loads((DOOR_TEST / 'spaceport_all_target_doors.json').read_text(encoding='utf-8'))
bp_actors = json.loads((R / 'all_spaceport_bp_doors.json').read_text(encoding='utf-8'))

# Identify exact entity IDs + ep_ids to REMOVE from v3 VMAP (same proven v4 set!)
remove_ids = set()
def mark_remove(rec):
    if rec['ent_id']: remove_ids.add(rec['ent_id'])
    if rec['ep_id']:  remove_ids.add(rec['ep_id'])

# 1. Bridge (4 props)
b11a = by_stem['SM_I_RoadFacility_Ground_A_11A'][0]
b11b = by_stem['SM_I_RoadFacility_Ground_A_11B'][0]
bbb2c = by_stem['SM_BatchH0_BB2C781B2EC0EC31992DED95C6CEBBA9'][0]
b9ed8 = by_stem['SM_BatchH0_9ED83AF4A77F6F0748280208F6CADF5F'][0]
for r in (b11a, b11b, bbb2c, b9ed8):
    mark_remove(r)

# 2. North Gate (closed BigDoor_03C + BigDoor_03B pair at yaw=270, roll=0)
ng_upper = next(r for r in by_stem['SM_H_Building_FutureTech_BigDoor_03C'] if abs(r['angles'][2]) < 1.0 and abs(r['angles'][0]) < 1.0)
ng_lower = next(r for r in by_stem['SM_H_Building_FutureTech_BigDoor_03B'] if abs(r['angles'][2]) < 1.0 and abs(r['angles'][0]) < 1.0 and math.hypot(r['origin'][0]-ng_upper['origin'][0], r['origin'][1]-ng_upper['origin'][1]) < 10.0)
mark_remove(ng_upper)
mark_remove(ng_lower)

# 3. Static DoubleDoor_08 L/R (4 pairs = 8 leaves)
dd8_l = by_stem['SM_H_Medium_DoubleDoor_08_L']
dd8_r = by_stem['SM_H_Medium_DoubleDoor_08_R']
dd8_pairs = []
used_r = set()
for l in dd8_l:
    mark_remove(l)
    best_j, best_d = None, 9999.0
    for j, r in enumerate(dd8_r):
        if j in used_r or abs(l['origin'][2] - r['origin'][2]) > 5.0: continue
        d = math.dist(l['origin'], r['origin'])
        if d < 140.0 and d < best_d:
            best_d = d; best_j = j
    assert best_j is not None
    used_r.add(best_j)
    mark_remove(dd8_r[best_j])
    dd8_pairs.append((l, dd8_r[best_j]))

# 4. Static SM_H_Small_Door_15 (23 leaves)
s15_list = [r for r in by_stem['SM_H_Small_Door_15'] if abs(r['angles'][0]) < 5.0 and abs(r['angles'][2]) < 5.0]
for r in s15_list:
    mark_remove(r)

# 5. Static SM_H_Small_Door_11 (29 upright leaves -> dedupe -> pair)
s11_raw = [r for r in by_stem['SM_H_Small_Door_11'] if abs(r['angles'][0]) < 5.0 and abs(r['angles'][2]) < 5.0]
s11_dedup = []
for r in s11_raw:
    mark_remove(r)
    if any(math.dist(r['origin'], k['origin']) < 8.0 for k in s11_dedup):
        continue
    s11_dedup.append(r)

used_11 = set()
s11_pairs, s11_singles = [], []
for i, a in enumerate(s11_dedup):
    if i in used_11: continue
    best_j, best_d = None, 9999.0
    ya = math.radians(a['angles'][1])
    va = (math.cos(ya), math.sin(ya))
    for j, b in enumerate(s11_dedup):
        if j <= i or j in used_11: continue
        if abs(a['origin'][2] - b['origin'][2]) > 5.0: continue
        if abs((a['angles'][1] - b['angles'][1]) % 360.0 - 180.0) > 5.0: continue
        d = math.dist(a['origin'], b['origin'])
        dx, dy = b['origin'][0] - a['origin'][0], b['origin'][1] - a['origin'][1]
        dot = va[0]*dx + va[1]*dy
        perp = abs(-va[1]*dx + va[0]*dy)
        if 85.0 <= d <= 115.0 and dot > 80.0 and perp < 12.0 and d < best_d:
            best_d = d; best_j = j
    if best_j is not None:
        used_11.add(i); used_11.add(best_j)
        s11_pairs.append((a, s11_dedup[best_j]))
    else:
        used_11.add(i)
        s11_singles.append(a)

# 6. Static SM_H_Medium_Door_02 (51 leaves -> 23 double pairs + 5 singles)
m2_raw = [r for r in by_stem['SM_H_Medium_Door_02'] if abs(r['angles'][0]) < 5.0 and abs(r['angles'][2]) < 5.0]
for r in m2_raw:
    mark_remove(r)
used_m2 = set()
m2_pairs, m2_singles = [], []
for i, a in enumerate(m2_raw):
    if i in used_m2: continue
    best_j, best_d = None, 9999.0
    for j, b in enumerate(m2_raw):
        if j <= i or j in used_m2: continue
        if abs(a['origin'][2] - b['origin'][2]) > 5.0: continue
        if abs((a['angles'][1] - b['angles'][1]) % 360.0 - 180.0) > 5.0: continue
        d = math.dist(a['origin'], b['origin'])
        if d < 190.0 and d < best_d:
            best_d = d; best_j = j
    if best_j is not None:
        used_m2.add(i); used_m2.add(best_j)
        m2_pairs.append((a, m2_raw[best_j], best_d))
    else:
        used_m2.add(i)
        m2_singles.append(a)

# 7. Clean single-layer centered upright glass panes (225 panes)
clean_glass = json.loads((R / 'clean_glass_placements.json').read_text(encoding='utf-8'))
for eid in clean_glass['remove_ent_ids']:
    remove_ids.add(eid)
for epid in clean_glass['remove_ep_ids']:
    remove_ids.add(epid)

# Build ALL new interactive entities inside a fresh miniature srctools DMX container
tpl_root = parse((OLD / 'template.vmap').read_text(encoding='utf-8'))
tpl_children = list(tpl_root['world'].val_elem['children'].iter_elem())
proto = copy.deepcopy(next(e for e in tpl_children if cls(e) == 'prop_static'))
brush_proto = copy.deepcopy(next(e for e in tpl_children if cls(e) == 'func_buyzone'))

holder = Element('holder', 'CMapRootElement')
new_ents = []
node_id_base = 900000

def add_conns(e, conn_list):
    conns = []
    for idx, (out_name, tgt, inp, param, delay) in enumerate(conn_list):
        c = Element(f'c_{idx}_{tgt}_{inp}', 'DmeConnectionData')
        c.uuid = uuid.uuid5(uuid.NAMESPACE_URL, f'{TOKEN}/conn/{e["nodeID"].val_int}/{idx}/{tgt}/{inp}')
        c['outputName'] = out_name
        c['targetType'] = 7
        c['targetName'] = tgt
        c['inputName'] = inp
        c['overrideParam'] = param
        c['delay'] = float(delay)
        c['timesToFire'] = -1
        conns.append(c)
    e['connectionsData'] = Attribute.array('connectionsData', ValueType.ELEMENT, conns)

def make_ent(name, classname, model, origin, angles=[0, 0, 0], scales=[1, 1, 1], **kv):
    e = copy.deepcopy(proto)
    for j, n in enumerate(walk(e)):
        n.uuid = uuid.uuid5(uuid.NAMESPACE_URL, f'{TOKEN}/{name}/{j}')
    e['nodeID'] = node_id_base + len(new_ents)
    e['children'] = Attribute.array('children', ValueType.ELEMENT, [])
    e['origin'] = Attribute.vec3('origin', origin)
    e['angles'] = Attribute.angle('angles', angles)
    e['scales'] = Attribute.vec3('scales', scales)
    ep = e['entity_properties'].val_elem
    for k in list(ep):
        del ep[k]
    props = dict(classname=classname, targetname=name, **{k: str(v) for k, v in kv.items()})
    if model:
        props['model'] = model
    for k, v in props.items():
        ep[k] = str(v)
    if 'connectionsData' in e:
        e['connectionsData'] = Attribute.array('connectionsData', ValueType.ELEMENT, [])
    new_ents.append(e)
    return e

def make_brush_box(name, classname, pivot_origin, x0, x1, y0, y1, z0, z1, material, ent_angles=[0, 0, 0], mesh_angles=None, tint=None, **kv):
    if mesh_angles is None:
        mesh_angles = ent_angles
    e = copy.deepcopy(brush_proto)
    for j, n in enumerate(walk(e)):
        n.uuid = uuid.uuid5(uuid.NAMESPACE_URL, f'{TOKEN}/{name}/{j}')
    e['nodeID'] = node_id_base + len(new_ents)
    e['origin'] = Attribute.vec3('origin', pivot_origin)
    e['angles'] = Attribute.angle('angles', ent_angles)
    e['scales'] = Attribute.vec3('scales', [1, 1, 1])
    ep = e['entity_properties'].val_elem
    for k in list(ep):
        del ep[k]
    props = dict(classname=classname, targetname=name, **{k: str(v) for k, v in kv.items()})
    for k, v in props.items():
        ep[k] = v
    if 'connectionsData' in e:
        e['connectionsData'] = Attribute.array('connectionsData', ValueType.ELEMENT, [])

    cmesh = list(e['children'].iter_elem())[0]
    cmesh['origin'] = Attribute.vec3('origin', pivot_origin)
    cmesh['angles'] = Attribute.angle('angles', mesh_angles)
    cmesh['scales'] = Attribute.vec3('scales', [1.0, 1.0, 1.0])
    cmesh['physicsType'] = 'default'
    if tint is not None and 'tintColor' in cmesh:
        cmesh['tintColor'] = Attribute.color('tintColor', Color(*tint))
    md = cmesh['meshData'].val_elem
    md['materials'] = Attribute.array('materials', ValueType.STRING, [material])
    signs = [
        (-1, -1,  1), ( 1, -1,  1), (-1,  1,  1), ( 1,  1, -1),
        (-1,  1, -1), ( 1,  1,  1), ( 1, -1, -1), (-1, -1, -1),
    ]
    new_verts = [Vec3(x1 if sx > 0 else x0, y1 if sy > 0 else y0, z1 if sz > 0 else z0) for sx, sy, sz in signs]
    for s in md['vertexData'].val_elem['streams'].iter_elem():
        if s['name'].val_str == 'position:0':
            s['data'] = Attribute.array('data', ValueType.VEC3, new_verts)
    new_ents.append(e)
    return e

def make_slider(nm, model_vmdl, bounds_mn, bounds_mx, origin, yaw, scales, slide_yaw, spawnpos=0, speed=110, lip=4, spawnflags=288):
    sx, sy, sz = scales
    x0, x1 = bounds_mn[0] * sx, bounds_mx[0] * sx
    y0, y1 = bounds_mn[1] * sy, bounds_mx[1] * sy
    z0, z1 = bounds_mn[2] * sz, bounds_mx[2] * sz
    # Ensure non-degenerate brush thickness (>= 4")
    if (y1 - y0) < 4.0:
        cy = 0.5 * (y0 + y1); y0, y1 = cy - 2.0, cy + 2.0
    fd = make_brush_box(
        nm, 'func_door', origin,
        x0, x1, y0, y1, z0, z1,
        'materials/tools/toolsnodraw.vmat',
        ent_angles=[0.0, 0.0, 0.0], mesh_angles=[0.0, yaw, 0.0],
        movedir=f'0 {slide_yaw:.2f} 0', speed=speed, lip=lip, wait=-1,
        spawnpos=spawnpos, spawnflags=spawnflags, forceclosed=0, dmg=0
    )
    make_ent(
        nm + '_mesh', 'prop_dynamic', model_vmdl,
        origin, angles=[0.0, yaw, 0.0], scales=[sx, sy, sz],
        parentname=nm, solid=0, disableshadows=0
    )
    return fd

swing_names = []

# =============================================================================
# A. SPACEPORT DRAWBRIDGE (BP_Interactor_BridgeDoor @ yaw=315.0)
# =============================================================================
br_yaw = 315.0
make_brush_box(
    'sp_bridge_leaf_1', 'func_door_rotating', b11a['origin'],
    -485.0, +485.0, -352.0, +678.0, 148.0, 176.0,
    'materials/tools/toolsnodraw.vmat',
    ent_angles=[0.0, br_yaw, 0.0], mesh_angles=[0.0, br_yaw, 0.0],
    distance=70, speed=10, wait=-1, spawnpos=1, spawnflags=112, forceclosed=1, dmg=0, solidbsp=0
)
make_ent('sp_bridge_leaf_1_mesh',  'prop_dynamic', b11a['model'],  b11a['origin'],  angles=[0.0, br_yaw, 0.0], parentname='sp_bridge_leaf_1', solid=0)
make_ent('sp_bridge_leaf_1_decal', 'prop_dynamic', bbb2c['model'], bbb2c['origin'], angles=[0.0, br_yaw, 0.0], parentname='sp_bridge_leaf_1', solid=0)

make_brush_box(
    'sp_bridge_leaf_2', 'func_door_rotating', b11b['origin'],
    -485.0, +485.0, -679.0, +352.0, 148.0, 176.0,
    'materials/tools/toolsnodraw.vmat',
    ent_angles=[0.0, br_yaw, 0.0], mesh_angles=[0.0, br_yaw, 0.0],
    distance=70, speed=10, wait=-1, spawnpos=1, spawnflags=114, forceclosed=1, dmg=0, solidbsp=0
)
make_ent('sp_bridge_leaf_2_mesh',  'prop_dynamic', b11b['model'],  b11b['origin'],  angles=[0.0, br_yaw, 0.0], parentname='sp_bridge_leaf_2', solid=0)
make_ent('sp_bridge_leaf_2_decal', 'prop_dynamic', b9ed8['model'], b9ed8['origin'], angles=[0.0, br_yaw, 0.0], parentname='sp_bridge_leaf_2', solid=0)

bridge_conns = [('OnPressed', 'sp_bridge_leaf_1', 'Toggle', '', 0.0), ('OnPressed', 'sp_bridge_leaf_2', 'Toggle', '', 0.0)]
for idx, (bx, by, bz) in enumerate([(4291.047, -4315.606, 248.596), (5715.582, -2720.040, 267.892)]):
    btn = make_brush_box(
        f'sp_bridge_btn_{idx}', 'func_button', [bx, by, bz + 34.0],
        -22.0, +22.0, -22.0, +22.0, -26.0, +26.0,
        'materials/tools/toolsnodraw.vmat',
        spawnflags=1025, wait=1.5, speed=5, movedir='0 90 0'
    )
    add_conns(btn, bridge_conns)

# =============================================================================
# B. NORTH GATE (BP_Interactor_RollingDoorBase2 @ [-5398.25, -111.32, 8.14], yaw=270.0)
# =============================================================================
ng_x, ng_y, ng_z, ng_yaw = -5398.25, -111.32, 8.14, 270.0
make_ent(
    'sp_north_gate_prop', 'prop_dynamic', 'models/df_bifold/north_gate_bifold_1048.vmdl',
    [ng_x, ng_y, ng_z], angles=[0.0, ng_yaw, 0.0],
    solid=0, disableshadows=0, IdleAnim='idle_closed', IdleAnimationLoopMode='ANIM_LOOP_MODE_NOT_LOOPING',
)
make_brush_box(
    'sp_north_gate_clip', 'func_door', [ng_x, ng_y, ng_z],
    -291.0, +291.0, -10.0, +10.0, 0.0, 326.0,
    'materials/tools/toolsnodraw.vmat',
    ent_angles=[0.0, 0.0, 0.0], mesh_angles=[0.0, ng_yaw, 0.0],
    movedir='-90 0 0', speed=72.5, lip=0, wait=-1, spawnpos=0, spawnflags=32, forceclosed=1, dmg=0
)
ng_br = make_ent('sp_north_gate_branch', 'logic_branch', None, [ng_x, ng_y, ng_z + 64.0], InitialValue=0)
add_conns(ng_br, [
    ('OnTrue',  'sp_north_gate_prop', 'SetIdleAnimationNotLooping', 'idle_open',   0.0),
    ('OnTrue',  'sp_north_gate_prop', 'SetAnimationNotLooping',     'open',        0.0),
    ('OnTrue',  'sp_north_gate_clip', 'Open',                       '',            0.0),
    ('OnFalse', 'sp_north_gate_prop', 'SetIdleAnimationNotLooping', 'idle_closed', 0.0),
    ('OnFalse', 'sp_north_gate_prop', 'SetAnimationNotLooping',     'close',       0.0),
    ('OnFalse', 'sp_north_gate_clip', 'Close',                      '',            0.0),
])
for idx, (cx, cy, cz) in enumerate([(-5538.309, -515.700, 8.164), (-5302.104, -498.937, 8.112)]):
    btn = make_brush_box(
        f'sp_ng_btn_{idx}', 'func_button', [cx, cy, cz + 36.0],
        -26.0, +26.0, -26.0, +26.0, -28.0, +30.0,
        'materials/tools/toolsnodraw.vmat',
        spawnflags=1025, wait=1.5, speed=5, movedir='0 90 0'
    )
    add_conns(btn, [('OnPressed', 'sp_north_gate_branch', 'ToggleTest', '', 0.0)])

# =============================================================================
# C-F. ALL EXISTING V4 STATIC-CONVERTED DOORS (115 leaves)
# =============================================================================
m_dd8_l = 'models/df_all_doors/d_680b50ddc4651861.vmdl'
m_dd8_r = 'models/df_all_doors/d_c75441fdd2766b10.vmdl'
m_s15   = 'models/df_all_doors/d_ef43da264f535112.vmdl'
m_s15b  = 'models/df_all_doors/d_5b9af771e8798127.vmdl'
m_s11   = 'models/df_all_doors/d_c133e962dd434357.vmdl'
m_s11a  = 'models/df_all_doors/d_d4e714d5227bbb70.vmdl'
m_m2    = 'models/df_v24/m_23afe3a549c89597.vmdl'
d_m2    = all_bounds['SM_H_Medium_Door_02']
d_s11a  = all_bounds['SM_H_Small_Door_11a']

for idx, (l, r) in enumerate(dd8_pairs):
    nm_l, nm_r = f'sp_dd8_{idx}_l', f'sp_dd8_{idx}_r'
    make_ent(nm_l, 'prop_door_rotating', m_dd8_l, l['origin'], angles=l['angles'], scales=l['scales'],
             spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=1, hardware=0, slavename=nm_r)
    make_ent(nm_r, 'prop_door_rotating', m_dd8_r, r['origin'], angles=r['angles'], scales=r['scales'],
             spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=2, hardware=0, slavename=nm_l)
    swing_names += [nm_l, nm_r]

for idx, r in enumerate(s15_list):
    nm = f'sp_s15_{idx}'
    make_ent(nm, 'prop_door_rotating', m_s15, r['origin'], angles=r['angles'], scales=r['scales'],
             spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=0, hardware=0)
    swing_names.append(nm)

for idx, (a, b) in enumerate(s11_pairs):
    nm_a, nm_b = f'sp_s11_dbl_{idx}_a', f'sp_s11_dbl_{idx}_b'
    make_ent(nm_a, 'prop_door_rotating', m_s11, a['origin'], angles=a['angles'], scales=a['scales'],
             spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=1, hardware=0, slavename=nm_b)
    make_ent(nm_b, 'prop_door_rotating', m_s11, b['origin'], angles=b['angles'], scales=b['scales'],
             spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=2, hardware=0, slavename=nm_a)
    swing_names += [nm_a, nm_b]

for idx, r in enumerate(s11_singles):
    nm = f'sp_s11_sgl_{idx}'
    make_ent(nm, 'prop_door_rotating', m_s11, r['origin'], angles=r['angles'], scales=r['scales'],
             spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=0, hardware=0)
    swing_names.append(nm)

def add_m2_slider(nm, rec, spawnpos=0, shift_along_x=0.0):
    ox, oy, oz = rec['origin']
    yaw = rec['angles'][1] % 360.0
    yr = math.radians(yaw)
    ox_c = ox + math.cos(yr) * shift_along_x
    oy_c = oy + math.sin(yr) * shift_along_x
    return make_slider(nm, m_m2, d_m2['min'], d_m2['max'], [ox_c, oy_c, oz], yaw, rec['scales'], (yaw + 180.0) % 360.0, spawnpos=spawnpos)

for idx, (a, b, dist) in enumerate(m2_pairs):
    nm_a, nm_b = f'sp_m2_dbl_{idx}_a', f'sp_m2_dbl_{idx}_b'
    if dist > 125.0:
        shift = (dist - 98.0) * 0.5
        fa = add_m2_slider(nm_a, a, spawnpos=1, shift_along_x=shift)
        fb = add_m2_slider(nm_b, b, spawnpos=1, shift_along_x=shift)
    else:
        fa = add_m2_slider(nm_a, a, spawnpos=0, shift_along_x=0.0)
        fb = add_m2_slider(nm_b, b, spawnpos=0, shift_along_x=0.0)
    add_conns(fa, [('OnOpen', nm_b, 'Open', '', 0.0), ('OnClose', nm_b, 'Close', '', 0.0)])
    add_conns(fb, [('OnOpen', nm_a, 'Open', '', 0.0), ('OnClose', nm_a, 'Close', '', 0.0)])

for idx, r in enumerate(m2_singles):
    add_m2_slider(f'sp_m2_sgl_{idx}', r, spawnpos=0, shift_along_x=0.0)

# =============================================================================
# I. ALL 109 MISSING UE GAMEPLAY BLUEPRINT DOORS / GATES! (EXACT 0.000"-0.014" CALIBRATED!)
# =============================================================================
bp_counts = {}
def bump(k):
    bp_counts[k] = bp_counts.get(k, 0) + 1

# I-1. Double Sliding Doors (51 pairs = 102 leaves!)
#   - 35x DoubleSlideDoorBase_WithNoLock_2_C + 5x DoubleSlideDoorBase_2_C
#   - 8x  DoubleSlideDoorBase_WithNoLock_3_C
#   - 3x  DoubleSlideDoorBase_WithNoLock_7_C (SM_H_Small_Door_11a)
bp_dbl_slide_idx = 0
for a in bp_actors:
    tp = a['type']
    root_ue = a['ue_loc']
    ry = a['ue_rot'][1]
    if tp in ('BP_Interactor_DoubleSlideDoorBase_WithNoLock_2_C', 'BP_Interactor_DoubleSlideDoorBase_2_C'):
        p1 = ue_local_to_cs2(root_ue, ry, (4.0, 0.0, 0.0))
        p2 = ue_local_to_cs2(root_ue, ry, (276.0, 0.0, 0.0))
        y1 = ue_yaw_to_cs2(ry, 0.0)
        y2 = ue_yaw_to_cs2(ry, 180.0)
        scl = [1.0, 0.625, 1.0]
        nm1, nm2 = f'bp_dsld_{bp_dbl_slide_idx}_a', f'bp_dsld_{bp_dbl_slide_idx}_b'
        f1 = make_slider(nm1, m_m2, d_m2['min'], d_m2['max'], p1, y1, scl, (y1 + 180.0) % 360.0)
        f2 = make_slider(nm2, m_m2, d_m2['min'], d_m2['max'], p2, y2, scl, (y2 + 180.0) % 360.0)
        add_conns(f1, [('OnOpen', nm2, 'Open', '', 0.0), ('OnClose', nm2, 'Close', '', 0.0)])
        add_conns(f2, [('OnOpen', nm1, 'Open', '', 0.0), ('OnClose', nm1, 'Close', '', 0.0)])
        bp_dbl_slide_idx += 1
        bump('bp_double_slide_m2')
    elif tp == 'BP_Interactor_DoubleSlideDoorBase_WithNoLock_3_C':
        p1 = ue_local_to_cs2(root_ue, ry, (4.451935, 1.409008, 1.816742))
        p2 = ue_local_to_cs2(root_ue, ry, (276.45193, 1.4090071, 1.816742))
        y1 = ue_yaw_to_cs2(ry, 0.0)
        y2 = ue_yaw_to_cs2(ry, 180.0)
        scl = [1.0, 0.625, 1.0]
        nm1, nm2 = f'bp_dsld_{bp_dbl_slide_idx}_a', f'bp_dsld_{bp_dbl_slide_idx}_b'
        f1 = make_slider(nm1, m_m2, d_m2['min'], d_m2['max'], p1, y1, scl, (y1 + 180.0) % 360.0)
        f2 = make_slider(nm2, m_m2, d_m2['min'], d_m2['max'], p2, y2, scl, (y2 + 180.0) % 360.0)
        add_conns(f1, [('OnOpen', nm2, 'Open', '', 0.0), ('OnClose', nm2, 'Close', '', 0.0)])
        add_conns(f2, [('OnOpen', nm1, 'Open', '', 0.0), ('OnClose', nm1, 'Close', '', 0.0)])
        bp_dbl_slide_idx += 1
        bump('bp_double_slide_m2_v3')
    elif tp == 'BP_Interactor_DoubleSlideDoorBase_WithNoLock_7_C':
        p1 = ue_local_to_cs2(root_ue, ry, (-4.0, 0.0, 0.0))
        p2 = ue_local_to_cs2(root_ue, ry, (284.0, 0.0, 0.0))
        y1 = ue_yaw_to_cs2(ry, 0.0)
        y2 = ue_yaw_to_cs2(ry, 180.0)
        scl = [1.0, 1.0, 1.0]
        nm1, nm2 = f'bp_dsld_{bp_dbl_slide_idx}_a', f'bp_dsld_{bp_dbl_slide_idx}_b'
        f1 = make_slider(nm1, m_s11a, d_s11a['min'], d_s11a['max'], p1, y1, scl, (y1 + 180.0) % 360.0)
        f2 = make_slider(nm2, m_s11a, d_s11a['min'], d_s11a['max'], p2, y2, scl, (y2 + 180.0) % 360.0)
        add_conns(f1, [('OnOpen', nm2, 'Open', '', 0.0), ('OnClose', nm2, 'Close', '', 0.0)])
        add_conns(f2, [('OnOpen', nm1, 'Open', '', 0.0), ('OnClose', nm1, 'Close', '', 0.0)])
        bp_dbl_slide_idx += 1
        bump('bp_double_slide_11a')

# I-2. Single Sliding Doors (26 leaves!)
bp_sgl_slide_idx = 0
for a in bp_actors:
    tp = a['type']
    root_ue = a['ue_loc']
    ry = a['ue_rot'][1]
    if tp in ('BP_Interactor_SlideDoorBase_WithNoLock_2_C', 'BP_Interactor_SlideDoorBase_2_C'):
        p = ue_local_to_cs2(root_ue, ry, (-0.9712986, 0.0, -0.9854971))
        y = ue_yaw_to_cs2(ry, 0.0)
        make_slider(f'bp_ssld_{bp_sgl_slide_idx}', m_m2, d_m2['min'], d_m2['max'], p, y, [1.1, 0.625, 1.0], (y + 180.0) % 360.0)
        bp_sgl_slide_idx += 1
        bump('bp_single_slide_m2')
    elif tp in ('BP_Interactor_SlideDoorBase_WithNoLock_3_C', 'BP_Interactor_SlideDoorBase_3_C'):
        p = ue_local_to_cs2(root_ue, ry, (0.0, 0.0, 0.0))
        y = ue_yaw_to_cs2(ry, 0.0)
        make_slider(f'bp_ssld_{bp_sgl_slide_idx}', m_m2, d_m2['min'], d_m2['max'], p, y, [1.1, 0.625, 1.0], (y + 180.0) % 360.0)
        bp_sgl_slide_idx += 1
        bump('bp_single_slide_m2_v3')
    elif tp == 'BP_Interactor_SlideDoorBase_WithNoLock_7_C':
        p = ue_local_to_cs2(root_ue, ry, (-11.184341, 0.0, -0.9854971))
        y = ue_yaw_to_cs2(ry, 0.0)
        make_slider(f'bp_ssld_{bp_sgl_slide_idx}', m_s11a, d_s11a['min'], d_s11a['max'], p, y, [1.0, 1.0, 1.0], (y + 180.0) % 360.0)
        bp_sgl_slide_idx += 1
        bump('bp_single_slide_11a')

# I-3. Paired Double Swing Doors: RotateDoorBase_12_C (5) + RotateDoorBase_11_C (5)
rot12 = [a for a in bp_actors if a['type'] == 'BP_Interactor_RotateDoorBase_12_C']
rot11 = [a for a in bp_actors if a['type'] == 'BP_Interactor_RotateDoorBase_11_C']
used_r11 = set()
for idx, a12 in enumerate(rot12):
    p12 = ue_local_to_cs2(a12['ue_loc'], a12['ue_rot'][1], (0.0, 0.0, 0.0))
    y12 = ue_yaw_to_cs2(a12['ue_rot'][1], 180.0)
    best_j, best_d = None, 9999.0
    for j, a11 in enumerate(rot11):
        if j in used_r11: continue
        p11 = ue_local_to_cs2(a11['ue_loc'], a11['ue_rot'][1], (0.0, 0.0, 0.0))
        d = math.dist(p12, p11)
        if d < 120.0 and d < best_d:
            best_d = d; best_j = j
    nm12 = f'bp_rot12_{idx}'
    if best_j is not None:
        used_r11.add(best_j)
        a11 = rot11[best_j]
        p11 = ue_local_to_cs2(a11['ue_loc'], a11['ue_rot'][1], (0.0, 0.0, 0.0))
        y11 = ue_yaw_to_cs2(a11['ue_rot'][1], 180.0)
        nm11 = f'bp_rot11_{idx}'
        make_ent(nm12, 'prop_door_rotating', m_dd8_r, p12, angles=[0.0, y12, 0.0], scales=[1.0, 1.0, 1.0],
                 spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=1, hardware=0, slavename=nm11)
        make_ent(nm11, 'prop_door_rotating', m_dd8_r, p11, angles=[0.0, y11, 0.0], scales=[1.0, 1.0, 1.0],
                 spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=2, hardware=0, slavename=nm12)
        swing_names += [nm12, nm11]
        bump('bp_rot11_12_paired')
    else:
        make_ent(nm12, 'prop_door_rotating', m_dd8_r, p12, angles=[0.0, y12, 0.0], scales=[1.0, 1.0, 1.0],
                 spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=0, hardware=0)
        swing_names.append(nm12)
        bump('bp_rot12_unpaired')

for j, a11 in enumerate(rot11):
    if j in used_r11: continue
    p11 = ue_local_to_cs2(a11['ue_loc'], a11['ue_rot'][1], (0.0, 0.0, 0.0))
    y11 = ue_yaw_to_cs2(a11['ue_rot'][1], 180.0)
    nm11 = f'bp_rot11_sgl_{j}'
    make_ent(nm11, 'prop_door_rotating', m_dd8_r, p11, angles=[0.0, y11, 0.0], scales=[1.0, 1.0, 1.0],
             spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=0, hardware=0)
    swing_names.append(nm11)
    bump('bp_rot11_unpaired')

# I-4. Single Swing Doors: RotateDoorBase_13_C (12 leaves -> SM_Small_Door_15 convex!)
for idx, a in enumerate([x for x in bp_actors if x['type'] == 'BP_Interactor_RotateDoorBase_13_C']):
    p = ue_local_to_cs2(a['ue_loc'], a['ue_rot'][1], (0.3342514, -2.9483912e-05, -0.67290974))
    y = ue_yaw_to_cs2(a['ue_rot'][1], 180.0)
    nm = f'bp_rot13_{idx}'
    make_ent(nm, 'prop_door_rotating', m_s15b, p, angles=[0.0, y, 0.0], scales=[1.02, 1.0, 1.004],
             spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=0, hardware=0)
    swing_names.append(nm)
    bump('bp_rot13_single')

# I-5. RotateDoorBase_15_C (1 paired double swing door in Executive Office!)
for idx, a in enumerate([x for x in bp_actors if x['type'] == 'BP_Interactor_RotateDoorBase_15_C']):
    ry = a['ue_rot'][1]
    p_r = ue_local_to_cs2(a['ue_loc'], ry, (7.534607 + 0.47285128, 5.837768 - 0.24793673, 2.000023))
    p_l = ue_local_to_cs2(a['ue_loc'], ry, (279.99832, 5.5328536, 1.9783113))
    y = ue_yaw_to_cs2(ry, 180.0)
    nm_r, nm_l = f'bp_rot15_{idx}_r', f'bp_rot15_{idx}_l'
    make_ent(nm_r, 'prop_door_rotating', m_dd8_r, p_r, angles=[0.0, y, 0.0], scales=[1.0, 1.0, 1.0],
             spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=1, hardware=0, slavename=nm_l)
    make_ent(nm_l, 'prop_door_rotating', m_dd8_l, p_l, angles=[0.0, y, 0.0], scales=[1.0, 1.0, 1.0],
             spawnflags=8192, health=0, distance=90, speed=100, spawnpos=0, opendir=2, hardware=0, slavename=nm_r)
    swing_names += [nm_r, nm_l]
    bump('bp_rot15_double')

# I-6. 3x Employee Entrance Bi-Fold Rolling Gates (BP_Interactor_RollingDoor_WithLockBase_C)
for idx, a in enumerate([x for x in bp_actors if x['type'] == 'BP_Interactor_RollingDoor_WithLockBase_C']):
    ry = a['ue_rot'][1]
    pos = ue_local_to_cs2(a['ue_loc'], ry, (555.31836, 24.462097, 0.0))
    yaw = ue_yaw_to_cs2(ry, 0.0)
    pref = f'bp_emp_gate_{idx}'
    make_ent(
        f'{pref}_prop', 'prop_dynamic', 'models/df_bifold/employee_entrance_bifold.vmdl',
        pos, angles=[0.0, yaw, 0.0], solid=0, disableshadows=0,
        IdleAnim='idle_closed', IdleAnimationLoopMode='ANIM_LOOP_MODE_NOT_LOOPING',
    )
    make_brush_box(
        f'{pref}_clip', 'func_door', pos,
        -122.0, +122.0, -10.0, +10.0, 0.0, 270.0,
        'materials/tools/toolsnodraw.vmat',
        ent_angles=[0.0, 0.0, 0.0], mesh_angles=[0.0, yaw, 0.0],
        movedir='-90 0 0', speed=67.5, lip=0, wait=-1, spawnpos=0, spawnflags=32, forceclosed=1, dmg=0
    )
    br = make_ent(f'{pref}_branch', 'logic_branch', None, [pos[0], pos[1], pos[2] + 64.0], InitialValue=0)
    add_conns(br, [
        ('OnTrue',  f'{pref}_prop', 'SetIdleAnimationNotLooping', 'idle_open',   0.0),
        ('OnTrue',  f'{pref}_prop', 'SetAnimationNotLooping',     'open',        0.0),
        ('OnTrue',  f'{pref}_clip', 'Open',                       '',            0.0),
        ('OnFalse', f'{pref}_prop', 'SetIdleAnimationNotLooping', 'idle_closed', 0.0),
        ('OnFalse', f'{pref}_prop', 'SetAnimationNotLooping',     'close',       0.0),
        ('OnFalse', f'{pref}_clip', 'Close',                      '',            0.0),
    ])
    # Invisible [E] buttons on BOTH sides of the doorway jamb (easy to press from either side!)
    for bidx, (lx, ly, lz) in enumerate([
        (206.0, -45.0, 120.0),  # BackwardLock side
        (206.0, +65.0, 120.0),  # ForwardLock side
        (555.0, -25.0, 120.0),  # Gate center face A (direct [E] on gate!)
        (555.0, +75.0, 120.0),  # Gate center face B
    ]):
        bpos = ue_local_to_cs2(a['ue_loc'], ry, (lx, ly, lz))
        btn = make_brush_box(
            f'{pref}_btn_{bidx}', 'func_button', bpos,
            -28.0, +28.0, -28.0, +28.0, -32.0, +32.0,
            'materials/tools/toolsnodraw.vmat',
            spawnflags=1025, wait=1.5, speed=5, movedir='0 90 0'
        )
        add_conns(btn, [('OnPressed', f'{pref}_branch', 'ToggleTest', '', 0.0)])
    bump('bp_employee_bifold')

# I-7. 1x Boss07 / Hangar Bi-Fold Gate (BOSS07_InteractFoldDoor_C + _2_C)
boss07 = [x for x in bp_actors if x['type'] == 'BOSS07_InteractFoldDoor_C']
for idx, a in enumerate(boss07):
    # Top of UpperDoor (FoldDoor_01A) is at a['cs2_pos'][2] = 45.0; hangar_boss07_bifold height = 311.07" -> z_bottom = 45.0 - 311.07 = -266.07!
    # Original FoldDoor_01A width along Y was rotated +90 CCW to X in hangar_boss07_bifold -> restore world orientation with yaw - 90 = 225.0!
    pos = [a['cs2_pos'][0], a['cs2_pos'][1], a['cs2_pos'][2] - 311.07]
    yaw = (a['cs2_yaw'] - 90.0) % 360.0
    pref = f'bp_boss07_gate_{idx}'
    make_ent(
        f'{pref}_prop', 'prop_dynamic', 'models/df_bifold/hangar_boss07_bifold.vmdl',
        pos, angles=[0.0, yaw, 0.0], solid=0, disableshadows=0,
        IdleAnim='idle_closed', IdleAnimationLoopMode='ANIM_LOOP_MODE_NOT_LOOPING',
    )
    make_brush_box(
        f'{pref}_clip', 'func_door', pos,
        -315.0, +315.0, -18.0, +18.0, 0.0, 311.0,
        'materials/tools/toolsnodraw.vmat',
        ent_angles=[0.0, 0.0, 0.0], mesh_angles=[0.0, yaw, 0.0],
        movedir='-90 0 0', speed=62.2, lip=0, wait=-1, spawnpos=0, spawnflags=32, forceclosed=1, dmg=0
    )
    br = make_ent(f'{pref}_branch', 'logic_branch', None, [pos[0], pos[1], pos[2] + 64.0], InitialValue=0)
    add_conns(br, [
        ('OnTrue',  f'{pref}_prop', 'SetIdleAnimationNotLooping', 'idle_open',   0.0),
        ('OnTrue',  f'{pref}_prop', 'SetAnimationNotLooping',     'open',        0.0),
        ('OnTrue',  f'{pref}_clip', 'Open',                       '',            0.0),
        ('OnFalse', f'{pref}_prop', 'SetIdleAnimationNotLooping', 'idle_closed', 0.0),
        ('OnFalse', f'{pref}_prop', 'SetAnimationNotLooping',     'close',       0.0),
        ('OnFalse', f'{pref}_clip', 'Close',                      '',            0.0),
    ])
    # Invisible [E] buttons on BOTH sides of the Boss07 hangar gate
    yr = math.radians(yaw)
    nx, ny = -math.sin(yr), math.cos(yr)
    for bidx, sign in enumerate((-1.0, +1.0)):
        btn = make_brush_box(
            f'{pref}_btn_{bidx}', 'func_button', [pos[0] + nx * 36.0 * sign, pos[1] + ny * 36.0 * sign, pos[2] + 52.0],
            -48.0, +48.0, -48.0, +48.0, -40.0, +40.0,
            'materials/tools/toolsnodraw.vmat',
            spawnflags=1025, wait=1.5, speed=5, movedir='0 90 0'
        )
        add_conns(btn, [('OnPressed', f'{pref}_branch', 'ToggleTest', '', 0.0)])
    bump('bp_boss07_bifold')

# I-8. 1x Sinking Security Fence Gate (BP_Interactor_SlideDoor_7_C)
m_f01  = 'models/df_v24/m_8123fc178ce8ae51.vmdl'
m_f01f = 'models/df_v24/m_28e3b084aeabe194.vmdl'
d_f01  = all_bounds['SM_H_Fence_Metal_1024x768_01']
for idx, a in enumerate([x for x in bp_actors if x['type'] == 'BP_Interactor_SlideDoor_7_C']):
    ry = a['ue_rot'][1]
    yaw = ue_yaw_to_cs2(ry, 0.0)
    # Fence starts raised (bottom at root_z, cap at root_z + 375.5") and sinks DOWN into ground (movedir='90 0 0')!
    p_fence = ue_local_to_cs2(a['ue_loc'], ry, (0.0, 0.0, 0.0))
    p_cap   = ue_local_to_cs2(a['ue_loc'], ry, (-9.0, -128.0, 1054.0))  # 375.5" + 3.96" = 379.5" = 1054 cm
    nm = f'bp_sink_fence_{idx}'
    fd = make_brush_box(
        nm, 'func_door', p_fence,
        d_f01['min'][0], d_f01['max'][0], d_f01['min'][1], d_f01['max'][1], d_f01['min'][2], d_f01['max'][2],
        'materials/tools/toolsnodraw.vmat',
        ent_angles=[0.0, 0.0, 0.0], mesh_angles=[0.0, yaw, 0.0],
        movedir='90 0 0', speed=65, lip=12, wait=-1, spawnpos=0, spawnflags=288, forceclosed=0, dmg=0
    )
    make_ent(f'{nm}_mesh', 'prop_dynamic', m_f01, p_fence, angles=[0.0, yaw, 0.0], parentname=nm, solid=0, disableshadows=0)
    make_ent(f'{nm}_cap',  'prop_dynamic', m_f01f, p_cap,  angles=[0.0, yaw, 0.0], parentname=nm, solid=0, disableshadows=0)
    for bidx, (lx, ly, lz) in enumerate([(-72.4, 129.8, 177.3), (-56.9, -3.4, 177.3)]):
        bpos = ue_local_to_cs2(a['ue_loc'], ry, (lx, ly, lz))
        btn = make_brush_box(
            f'{nm}_btn_{bidx}', 'func_button', bpos,
            -26.0, +26.0, -26.0, +26.0, -32.0, +32.0,
            'materials/tools/toolsnodraw.vmat',
            spawnflags=1025, wait=1.5, speed=5, movedir='0 90 0'
        )
        add_conns(btn, [('OnPressed', nm, 'Toggle', '', 0.0)])
    bump('bp_sink_fence')

# I-9. 3x Boss Elevator Double Sliding Doors (Elevator_C x2 + Elevator_2f_C x1)
m_e3el, m_e3er = 'models/df_all_doors/d_aa0504b75fa4d8ca.vmdl', 'models/df_all_doors/d_a6575bcdfdba461f.vmdl'
m_e3dl, m_e3dr = 'models/df_all_doors/d_9eb1fd03fd1b69d6.vmdl', 'models/df_all_doors/d_0762fc0531de4df5.vmdl'
d_e3el = all_bounds['SM_H_Building_FutureTech_HBoss_01_InterWall_03E_Door_L']
d_e3er = all_bounds['SM_H_Building_FutureTech_HBoss_01_InterWall_03E_Door_R']
d_e3dl = all_bounds['SM_H_Building_FutureTech_HBoss_01_InterWall_03D_Door_L']
d_e3dr = all_bounds['SM_H_Building_FutureTech_HBoss_01_InterWall_03D_Door_R']

elev_idx = 0
for a in bp_actors:
    tp = a['type']
    if tp not in ('BP_Interactor_DoubleSlideDoor_Elevator_C', 'BP_Interactor_DoubleSlideDoor_Elevator_2f_C'):
        continue
    ry = a['ue_rot'][1]
    y = ue_yaw_to_cs2(ry, 0.0)
    if tp == 'BP_Interactor_DoubleSlideDoor_Elevator_C':
        p1 = ue_local_to_cs2(a['ue_loc'], ry, (267.0, 0.0, 0.0))
        p2 = ue_local_to_cs2(a['ue_loc'], ry, (10.0, 0.0, 0.0))
        ml, mr, dl, dr = m_e3el, m_e3er, d_e3el, d_e3er
    else:
        p1 = ue_local_to_cs2(a['ue_loc'], ry, (262.0, 0.0, 0.0))
        p2 = ue_local_to_cs2(a['ue_loc'], ry, (15.5, 0.0, 0.0))
        ml, mr, dl, dr = m_e3dl, m_e3dr, d_e3dl, d_e3dr
    nm1, nm2 = f'bp_elev_{elev_idx}_a', f'bp_elev_{elev_idx}_b'
    # Door1 (_L, extends [-46.4, 0]) sits on right at +267cm -> slides +X (y)
    # Door2 (_R, extends [0, +46.4]) sits on left at +10cm -> slides -X (y + 180)
    f1 = make_slider(nm1, ml, dl['min'], dl['max'], p1, y, [1.0, 1.0, 1.0], y, speed=105, lip=4)
    f2 = make_slider(nm2, mr, dr['min'], dr['max'], p2, y, [1.0, 1.0, 1.0], (y + 180.0) % 360.0, speed=105, lip=4)
    add_conns(f1, [('OnOpen', nm2, 'Open', '', 0.0), ('OnClose', nm2, 'Close', '', 0.0)])
    add_conns(f2, [('OnOpen', nm1, 'Open', '', 0.0), ('OnClose', nm1, 'Close', '', 0.0)])
    elev_idx += 1
    bump('bp_elevator_double_slide')

# =============================================================================
# G. CLEAN SINGLE-LAYER CENTERED UPRIGHT VORONOI BREAKABLE GLASS (225 panes!)
# =============================================================================
for gp in clean_glass['placements']:
    make_ent(
        gp['name'], 'prop_physics', gp['model'],
        gp['origin'], angles=gp['angles'], scales=[1.0, 1.0, 1.0],
        disableshadows=0, spawnflags=1032, health=1, minhealthdmg=0, nodamageforces=1
    )

# =============================================================================
# H. logic_auto -> SetUnbreakable on ALL prop_door_rotating swing doors!
# =============================================================================
auto = make_ent('sp_doors_init', 'logic_auto', None, [0.0, 0.0, 256.0], spawnflags=1)
add_conns(auto, [('OnMapSpawn', dn, 'SetUnbreakable', '', 0.0) for dn in swing_names])

print('=== UE GAMEPLAY BLUEPRINT DOORS ADDED ===')
for k, v in sorted(bp_counts.items()):
    print(f'  {k:28s}: {v}')
print(f'Total SetUnbreakable swing leaves: {len(swing_names)} (v4 static + v5 BP)')

# Export ONLY our new entities to flat KV2 blocks!
holder['children'] = Attribute.array('children', ValueType.ELEMENT, new_ents)
buf = io.BytesIO()
holder.export_kv2(buf, fmt_name='vmap', fmt_ver=40, unicode='silent', flat=True)
new_kv2 = re.sub(r'"string"\s+"__U64__([^"]+)"', r'"uint64" "\1"', buf.getvalue().decode('utf-8'))

def parse_top_blocks(s):
    m_hdr = re.match(r'\s*<!--.*?-->\s*', s, re.S)
    pos = m_hdr.end() if m_hdr else 0
    hdr = s[:pos]
    blocks = []
    n = len(s)
    while pos < n:
        while pos < n and s[pos] in ' \t\r\n': pos += 1
        if pos >= n: break
        q2 = s.find('"', pos + 1)
        c = s[pos+1:q2]
        bopen = s.find('{', q2 + 1)
        depth = 0; in_str = False; i = bopen
        while i < n:
            ch = s[i]
            if ch == '"': in_str = not in_str
            elif not in_str:
                if ch == '{': depth += 1
                elif ch == '}':
                    depth -= 1
                    if depth == 0: i += 1; break
            i += 1
        btxt = s[pos:i]
        mid = re.search(r'"id"\s+"elementid"\s+"([0-9a-f-]+)"', btxt)
        blocks.append((c, mid.group(1) if mid else '', btxt))
        pos = i
    return hdr, blocks

_, new_blocks = parse_top_blocks(new_kv2)
append_blocks = [btxt for c, eid, btxt in new_blocks if c != 'CMapRootElement']
new_ent_ids = [str(e.uuid) for e in new_ents]
print(f'Generated {len(new_ents)} total interactive entities ({len(append_blocks)} KV2 blocks)', flush=True)

print(f'Reading {VMAP_V3_BAK}...', flush=True)
base_txt = VMAP_V3_BAK.read_text(encoding='utf-8', errors='replace')
hdr, blocks = parse_top_blocks(base_txt)

out_parts = [hdr]
removed_cnt = 0
for c, eid, btxt in blocks:
    if eid in remove_ids:
        removed_cnt += 1
        continue
    if c == 'CMapWorld':
        def _splice(m):
            cids = re.findall(r'"element"\s+"([0-9a-f-]+)"', m.group(2))
            kept = [x for x in cids if x not in remove_ids] + new_ent_ids
            arr = ',\n'.join(f'\t\t"element" "{x}"' for x in kept)
            return f'{m.group(1)}\n{arr}\n\t{m.group(3)}'
        btxt = re.sub(r'("children"\s+"element_array"\s*\[)(.*?)(\])', _splice, btxt, count=1, flags=re.S)
    out_parts.append(btxt)

out_parts.extend(append_blocks)
VMAP.write_text('\n\n'.join(out_parts) + '\n', encoding='utf-8')
print(f'Removed {removed_cnt} static blocks, appended {len(append_blocks)} interactive blocks -> {VMAP} ({VMAP.stat().st_size/1e6:.2f} MB)', flush=True)
