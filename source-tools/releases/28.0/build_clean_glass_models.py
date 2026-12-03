import os, sys, re, json, math, shutil, subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
sys.dont_write_bytecode = True

R = Path(r'F:\dfcs\df-spaceport-single-20261201')
A = R / 'content/single'
G = R / 'game/single'
CS = Path(r'F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive')
EXE = CS / 'game/bin/win64/resourcecompiler.exe'
VMAP_V3_BAK = A / 'maps/df_spaceport_release27_0.v3.bak.vmap'

env = os.environ.copy()
for k in ['TEMP', 'TMP', 'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME']:
    p = R / 'env' / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)

# 1. Read all 466 old bg_win_* panes from v3 VMAP
vmap = VMAP_V3_BAK.read_text(encoding='utf-8', errors='replace')
eps = {}
for m in re.finditer(r'"EditGameClassProps"\s*\{(.*?)\n\}', vmap, re.S):
    b = m.group(1)
    mid = re.search(r'"id"\s+"elementid"\s+"([^"]+)"', b)
    if mid:
        eps[mid.group(1)] = dict(re.findall(r'"([^"]+)"\s+"string"\s+"([^"]*)"', b))

dims = {
    'models/df_glass/bg_win_384_192.vmdl': (138.24, 69.12),
    'models/df_glass/bg_win_192_192.vmdl': (69.12,  69.12),
    'models/df_glass/bg_win_128_192.vmdl': (46.08,  69.12),
    'models/df_glass/bg_win_64_128.vmdl':  (23.04,  46.08),
}

def rot_mat(p, y, r):
    p, y, r = map(math.radians, (p, y, r))
    cp, sp = math.cos(p), math.sin(p)
    cy, sy = math.cos(y), math.sin(y)
    cr, sr = math.cos(r), math.sin(r)
    return [
        [cy*cp, cy*sp*sr - sy*cr, cy*sp*cr + sy*sr],
        [sy*cp, sy*sp*sr + cy*cr, sy*sp*cr - cy*sr],
        [-sp,   cp*sr,            cp*cr],
    ]

def mv(M, v):
    return (M[0][0]*v[0]+M[0][1]*v[1]+M[0][2]*v[2],
            M[1][0]*v[0]+M[1][1]*v[1]+M[1][2]*v[2],
            M[2][0]*v[0]+M[2][1]*v[1]+M[2][2]*v[2])

panes = []
for m in re.finditer(r'"CMapEntity"\s*\{(.*?)\n\}', vmap, re.S):
    b = m.group(1)
    mep = re.search(r'"entity_properties"\s+"element"\s+"([^"]+)"', b)
    if not mep or mep.group(1) not in eps: continue
    kv = eps[mep.group(1)]
    mdl = kv.get('model', '')
    if mdl not in dims: continue
    eid = re.search(r'"id"\s+"elementid"\s+"([^"]+)"', b).group(1)
    o = [float(x) for x in re.search(r'"origin"\s+"vector3"\s+"([^"]+)"', b).group(1).split()]
    a = [float(x) for x in re.search(r'"angles"\s+"qangle"\s+"([^"]+)"', b).group(1).split()]
    s = [float(x) for x in re.search(r'"scales"\s+"vector3"\s+"([^"]+)"', b).group(1).split()]
    w, h = dims[mdl]
    M = rot_mat(a[0], a[1], a[2])
    dc = mv(M, (0.0, w * 0.5 * s[1], h * 0.5 * s[2]))
    ctr = (o[0]+dc[0], o[1]+dc[1], o[2]+dc[2])
    nrm = mv(M, (1.0, 0.0, 0.0))
    uax = mv(M, (0.0, 1.0, 0.0))
    vax = mv(M, (0.0, 0.0, 1.0))
    if abs(vax[2]) >= abs(uax[2]):
        world_w = w * s[1]
        world_h = h * s[2]
    else:
        world_w = h * s[2]
        world_h = w * s[1]
    panes.append(dict(
        ent_id=eid, ep_id=mep.group(1),
        ctr=ctr, nrm=nrm,
        world_w=world_w, world_h=world_h,
        orig_a=a,
    ))

# 2. Cluster coplanar back-to-back double/quad panes -> 1 clean centered upright pane per window!
used = set()
clusters = []
for i in range(len(panes)):
    if i in used: continue
    grp = [i]; used.add(i)
    for j in range(i+1, len(panes)):
        if j in used: continue
        d = math.dist(panes[i]['ctr'], panes[j]['ctr'])
        ndot = abs(sum(panes[i]['nrm'][k]*panes[j]['nrm'][k] for k in range(3)))
        if d < 24.0 and ndot > 0.95:
            grp.append(j); used.add(j)
    clusters.append(grp)

print(f'Clustered {len(panes)} double/quad bg_win panes -> {len(clusters)} clean single-layer windows', flush=True)

# 3. Compute exact centered placement + upright angles (roll=0 ALWAYS!)
placements = []
unique_sizes = {}
for idx, grp in enumerate(clusters):
    ps = [panes[i] for i in grp]
    cx = sum(p['ctr'][0] for p in ps) / len(ps)
    cy = sum(p['ctr'][1] for p in ps) / len(ps)
    cz = sum(p['ctr'][2] for p in ps) / len(ps)
    # Pick representative normal; ensure consistent sign
    nx, ny, nz = ps[0]['nrm']
    # Make sure normal is unit length
    nlen = math.sqrt(nx*nx + ny*ny + nz*nz) or 1.0
    nx, ny, nz = nx/nlen, ny/nlen, nz/nlen
    # If nearly vertical (|nz| < 0.05), force perfectly vertical (pitch = 0, roll = 0)!
    if abs(nz) < 0.05:
        pitch = 0.0
        yaw = math.degrees(math.atan2(ny, nx)) % 360.0
    else:
        # In Source QAngle: R = Rz(yaw) @ Ry(pitch), so local +X = (cos(y)*cos(p), sin(y)*cos(p), -sin(p))
        # Thus pitch = -asin(nz), yaw = atan2(ny, nx), roll = 0!
        # Ensure normal points upward or horizontal (if nz < 0, flip normal so glass faces outward/up cleanly)
        if nz < 0:
            nx, ny, nz = -nx, -ny, -nz
        pitch = -math.degrees(math.asin(max(-1.0, min(1.0, nz))))
        yaw = math.degrees(math.atan2(ny, nx)) % 360.0
    roll = 0.0

    # Round (W, H) to 0.5" precision for exact fit with zero seams
    rw = round(ps[0]['world_w'] * 2.0) / 2.0
    rh = round(ps[0]['world_h'] * 2.0) / 2.0
    key = f'sp_win_{int(round(rw*10))}x{int(round(rh*10))}'
    unique_sizes[key] = (rw, rh)
    placements.append(dict(
        name=f'sp_glass_{idx:03d}',
        model=f'models/df_glass/{key}.vmdl',
        origin=[round(cx, 3), round(cy, 3), round(cz, 3)],
        angles=[round(pitch, 4), round(yaw, 4), roll],
        w=rw, h=rh,
        merged_count=len(grp),
    ))

print(f'Unique exact centered glass models to compile: {len(unique_sizes)}', flush=True)

# 4. Generate centered Voronoi breakable glass VMDLs (exact proven df_door_glass_test_v5/v6 recipe!)
glass_content_dir = A / 'models/df_glass'
glass_game_dir = G / 'models/df_glass'
glass_content_dir.mkdir(parents=True, exist_ok=True)
glass_game_dir.mkdir(parents=True, exist_ok=True)

def make_centered_glass_vmdl(w: float, h: float, seed: int) -> str:
    # Exact Valve breakable_glass recipe centered at [0,0,0]!
    # Scale Voronoi point count proportionally to pane area (clamped 28..96) for crisp realistic shards
    area = w * h
    num_pts = max(28, min(96, int(round(area / 90.0))))
    sel_w = max(2.0, w - 0.9)
    sel_h = max(2.0, h - 1.4)
    uv_w = w * 1.95
    uv_h = h * 1.33
    uv_off_y = w * 0.5
    uv_off_z = -h * 0.16
    hy_pt = -w * 0.5 - 0.3
    hz_pt = -h * 0.5 - 0.5
    return f'''<!-- kv3 encoding:text:version{{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d}} format:modeldoc36:version{{972dada4-b828-45a4-bb93-7795cf0585da}} -->
{{
\trootNode =
\t{{
\t\t_class = "RootNode"
\t\tchildren =
\t\t[
\t\t\t{{
\t\t\t\t_class = "BreakPieceList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "BreakPieceEmbedded"
\t\t\t\t\t\tchildren =
\t\t\t\t\t\t[
\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t_class = "RenderMeshFile"
\t\t\t\t\t\t\t\tname = "window_broken"
\t\t\t\t\t\t\t\tchildren =
\t\t\t\t\t\t\t\t[
\t\t\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t\t\t_class = "Mesh Operation Stack"
\t\t\t\t\t\t\t\t\t\tchildren =
\t\t\t\t\t\t\t\t\t\t[
\t\t\t\t\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t\t\t\t\t_class = "Voronoi Plane Primitive"
\t\t\t\t\t\t\t\t\t\t\t\tchildren =
\t\t\t\t\t\t\t\t\t\t\t\t[
\t\t\t\t\t\t\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t\t\t\t\t\t\t_class = "Inflate"
\t\t\t\t\t\t\t\t\t\t\t\t\t\tchildren =
\t\t\t\t\t\t\t\t\t\t\t\t\t\t[
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t_class = "Select in Box"
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\tchildren =
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t[
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t_class = "Vertex Sine Wave"
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\tposition = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\twave_length = [ 0.0, 0.4, 0.4 ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\twave_amplitude = [ 0.0, 1.0, 1.0 ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t]
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\tposition = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\tclear_selection = true
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\tselect_vertices = true
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\tselect_edges = false
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\tonly_open_edges = false
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\tbox_dimensions = [ 10.0, {sel_w:.4f}, {sel_h:.4f} ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\tselection_mode = "selection_add"
\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t\t\t\t\t\t\t\t]
\t\t\t\t\t\t\t\t\t\t\t\t\t\tposition = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\tamount = 0.750
\t\t\t\t\t\t\t\t\t\t\t\t\t\tbuild_sides = true
\t\t\t\t\t\t\t\t\t\t\t\t\t\tbuild_backfaces = true
\t\t\t\t\t\t\t\t\t\t\t\t\t\tinvert_normals = false
\t\t\t\t\t\t\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t\t\t\t\t\t]
\t\t\t\t\t\t\t\t\t\t\t\tposition = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\tbox_dimensions = [ 0.0, {w:.3f}, {h:.3f} ]
\t\t\t\t\t\t\t\t\t\t\t\tmaterial_name = "workshop/content_examples/breakable_glass/breakable_glass_01_broken.vmat"
\t\t\t\t\t\t\t\t\t\t\t\tbone_name = ""
\t\t\t\t\t\t\t\t\t\t\t\tselect_primitive = true
\t\t\t\t\t\t\t\t\t\t\t\tnum_points = {num_pts}
\t\t\t\t\t\t\t\t\t\t\t\trnd_seed = {seed}
\t\t\t\t\t\t\t\t\t\t\t\tweld_distance = 0.5
\t\t\t\t\t\t\t\t\t\t\t\tbias_to_center = 0.1
\t\t\t\t\t\t\t\t\t\t\t\tshrink_pieces = 0.0
\t\t\t\t\t\t\t\t\t\t\t\textra_border_points = 1
\t\t\t\t\t\t\t\t\t\t\t\tadd_center_vert = false
\t\t\t\t\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t\t\t\t\t_class = "Select All"
\t\t\t\t\t\t\t\t\t\t\t\tchildren =
\t\t\t\t\t\t\t\t\t\t\t\t[
\t\t\t\t\t\t\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t\t\t\t\t\t\t_class = "UV Map Planar Custom"
\t\t\t\t\t\t\t\t\t\t\t\t\t\tposition = [ -8.7, {uv_off_y:.4f}, {uv_off_z:.4f} ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\tstream_name = "texcoord$0"
\t\t\t\t\t\t\t\t\t\t\t\t\t\tbox_dimensions = [ 0.0, {uv_w:.4f}, {uv_h:.4f} ]
\t\t\t\t\t\t\t\t\t\t\t\t\t\tzero_unselected = false
\t\t\t\t\t\t\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t\t\t\t\t\t]
\t\t\t\t\t\t\t\t\t\t\t\tposition = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\tselect_vertices = true
\t\t\t\t\t\t\t\t\t\t\t\tselect_edges = true
\t\t\t\t\t\t\t\t\t\t\t\tselect_faces = true
\t\t\t\t\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t\t\t\t\t_class = "Assign Vertex Pivot Data"
\t\t\t\t\t\t\t\t\t\t\t\tposition = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\toutput_stream_name = "texcoord$4"
\t\t\t\t\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t\t\t\t]
\t\t\t\t\t\t\t\t\t\tposition = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\tstack_instance_name = ""
\t\t\t\t\t\t\t\t\t\tselect_all = true
\t\t\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t\t]
\t\t\t\t\t\t\t\tfilename = ""
\t\t\t\t\t\t\t\timport_scale = 1.0
\t\t\t\t\t\t\t\timport_filter = {{ exclude_by_default = false exception_list = [  ] }}
\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t_class = "PhysicsHullFromPoints"
\t\t\t\t\t\t\t\tchildren =
\t\t\t\t\t\t\t\t[
\t\t\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t\t\t_class = "PhysicsHullPoint"
\t\t\t\t\t\t\t\t\t\tposition = [ 0.0, {hy_pt:.4f}, {hz_pt:.4f} ]
\t\t\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\tscale_xyz = [ 1.0, 1.0, 1.0 ]
\t\t\t\t\t\t\t\t\t\tpoint_type = "tetra"
\t\t\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t\t]
\t\t\t\t\t\t\t\tparent_bone = ""
\t\t\t\t\t\t\t\tsurface_prop = "glass"
\t\t\t\t\t\t\t\tcollision_prop = "default_player_movement_exclude"
\t\t\t\t\t\t\t\ttool_material = ""
\t\t\t\t\t\t\t\tfaceMergeAngle = 20.0
\t\t\t\t\t\t\t\tmaxHullVertices = 32
\t\t\t\t\t\t\t\toptimization_algorithm = "IFR"
\t\t\t\t\t\t\t}},
\t\t\t\t\t\t]
\t\t\t\t\t\tplacement_mode = "default"
\t\t\t\t\t\tplacement_bone = ""
\t\t\t\t\t\tplacement_attach = ""
\t\t\t\t\t\tsound_event_on_spawn = ""
\t\t\t\t\t\tspawn_entity = "prop_physics"
\t\t\t\t\t\tragdoll_applies_bind_pose_root = false
\t\t\t\t\t\tcollision_group = "debris"
\t\t\t\t\t\toffset = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\toffset_rotation = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\tfadetime = 3.0
\t\t\t\t\t\tfade_min_dist = 0.0
\t\t\t\t\t\tfade_max_dist = 0.0
\t\t\t\t\t\tname_mode = "none"
\t\t\t\t\t\trandom_spawn_chance = 1.0
\t\t\t\t\t\tsuppress_creation_on_death = false
\t\t\t\t\t\tis_essential_piece = true
\t\t\t\t\t\tcan_player_pickup_piece = false
\t\t\t\t\t\tinherit_owner_joints = false
\t\t\t\t\t\trender_color_mode = "inherit_owner"
\t\t\t\t\t\tmaterial_group_mode = "inherit_owner_index"
\t\t\t\t\t\tmanual_mode = false
\t\t\t\t\t\tpiece_motion_disabled = true
\t\t\t\t\t\tpiece_health = 0
\t\t\t\t\t\tsurface_prop_override = ""
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "GameDataList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "GenericGameData"
\t\t\t\t\t\tgame_class = "prop_data"
\t\t\t\t\t\tgame_keys =
\t\t\t\t\t\t{{
\t\t\t\t\t\t\tbase = "Glass.Window"
\t\t\t\t\t\t\tallowstatic = true
\t\t\t\t\t\t\tbakelighting = true
\t\t\t\t\t\t\tdamage_table = ""
\t\t\t\t\t\t\t"dmg.bullets" = -1.0
\t\t\t\t\t\t\t"dmg.club" = -1.0
\t\t\t\t\t\t\t"dmg.explosive" = -1.0
\t\t\t\t\t\t\t"dmg.fire" = -1.0
\t\t\t\t\t\t\thealth = 1.0
\t\t\t\t\t\t\tspawn_motion_disabled = false
\t\t\t\t\t\t}}
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "PhysicsShapeList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "PhysicsHullFromRender"
\t\t\t\t\t\tparent_bone = ""
\t\t\t\t\t\tsurface_prop = "glass"
\t\t\t\t\t\tcollision_prop = "window"
\t\t\t\t\t\ttool_material = ""
\t\t\t\t\t\tfaceMergeAngle = 20.0
\t\t\t\t\t\tmaxHullVertices = 32
\t\t\t\t\t\toptimization_algorithm = "IFR"
\t\t\t\t\t\trenderMeshList = [  ]
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t\tleave_body_collision_unmodified = false
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "RenderMeshList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "RenderMeshFile"
\t\t\t\t\t\tname = "window"
\t\t\t\t\t\tchildren =
\t\t\t\t\t\t[
\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t_class = "Mesh Operation Stack"
\t\t\t\t\t\t\t\tchildren =
\t\t\t\t\t\t\t\t[
\t\t\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t\t\t_class = "Box Primitive"
\t\t\t\t\t\t\t\t\t\tchildren =
\t\t\t\t\t\t\t\t\t\t[
\t\t\t\t\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t\t\t\t\t_class = "UV Map Planar Custom"
\t\t\t\t\t\t\t\t\t\t\t\tposition = [ -14.0, {uv_off_y*0.94:.4f}, {uv_off_z:.4f} ]
\t\t\t\t\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\t\t\tstream_name = "texcoord$0"
\t\t\t\t\t\t\t\t\t\t\t\tbox_dimensions = [ 0.0, {uv_w:.4f}, {uv_h:.4f} ]
\t\t\t\t\t\t\t\t\t\t\t\tzero_unselected = false
\t\t\t\t\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t\t\t\t]
\t\t\t\t\t\t\t\t\t\tposition = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\t\t\tbox_dimensions = [ 0.750, {w:.3f}, {h:.3f} ]
\t\t\t\t\t\t\t\t\t\tmaterial_name = "workshop/content_examples/breakable_glass/breakable_glass_01.vmat"
\t\t\t\t\t\t\t\t\t\tbone_name = ""
\t\t\t\t\t\t\t\t\t\tselect_primitive = true
\t\t\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t\t]
\t\t\t\t\t\t\t\tposition = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\tangle = [ 0.0, 0.0, 0.0 ]
\t\t\t\t\t\t\t\tstack_instance_name = ""
\t\t\t\t\t\t\t\tselect_all = true
\t\t\t\t\t\t\t}},
\t\t\t\t\t\t]
\t\t\t\t\t\tfilename = ""
\t\t\t\t\t\timport_scale = 1.0
\t\t\t\t\t\timport_filter = {{ exclude_by_default = false exception_list = [  ] }}
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t]
\t\tmodel_archetype = ""
\t\tprimary_associated_entity = ""
\t\tanim_graph_name = ""
\t\tdocument_sub_type = "ModelDocSubType_None"
\t}}
}}
'''

vmdl_paths = []
for i, (key, (rw, rh)) in enumerate(sorted(unique_sizes.items())):
    vp = glass_content_dir / f'{key}.vmdl'
    vp.write_text(make_centered_glass_vmdl(rw, rh, seed=11 + i), encoding='utf-8')
    vmdl_paths.append(vp)

print(f'Wrote {len(vmdl_paths)} centered Voronoi glass .vmdl files -> compiling batch...', flush=True)
cmd = [str(EXE), '-game', str(G), '-nop4', '-fshallow', '-outroot', str(R / 'game'), '-i'] + [str(p) for p in vmdl_paths]
rc = subprocess.run(cmd, cwd=R, env=env, capture_output=True, text=True, timeout=300)
if rc.returncode != 0:
    print(rc.stdout[-1500:])
    print(rc.stderr[-1500:])
    sys.exit(rc.returncode)

compiled_cnt = len(list(glass_game_dir.glob('sp_win_*.vmdl_c')))
piece_cnt = len(list(glass_game_dir.glob('sp_win_*/piece.vmdl_c')))
print(f'Compiled {compiled_cnt} centered glass models + {piece_cnt} Voronoi shatter pieces (0 errors)!', flush=True)
assert compiled_cnt == len(unique_sizes) and piece_cnt == len(unique_sizes)

out_json = {
    'remove_ent_ids': [p['ent_id'] for p in panes],
    'remove_ep_ids': [p['ep_id'] for p in panes],
    'placements': placements,
}
(R / 'clean_glass_placements.json').write_text(json.dumps(out_json, indent=2), encoding='utf-8')
print(f'Saved clean_glass_placements.json ({len(panes)} old -> {len(placements)} single-layer centered upright panes)!', flush=True)
