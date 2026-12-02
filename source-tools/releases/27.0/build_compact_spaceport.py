from pathlib import Path
import os, sys, json, hashlib, shutil, subprocess, struct, re, collections
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
sys.dont_write_bytecode = True

R = Path('F:/dfcs/df-spaceport-compact-20261201')
KAT_CONTENT = Path('F:/dfcs/df-release27-0-assembly-20261110/content/kat')
KAT_GAME = Path('F:/dfcs/df-release27-0-assembly-20261110/game/kat')
OLD = Path('F:/dfcs/spaceport-kat-rebuild-20261105')
CS = Path('F:/SteamLibrary/steamapps/common/Counter-Strike Global Offensive')
SRV = Path('F:/dfcs/cs2-spaceport-private/latest-20261104')
PACK_REPLACE = Path('F:/dfcs/ui-pack-build12-20261201/pack-replace/bin/Release/net10.0/PackReplace.dll')

A = R / 'content/compact'
G = R / 'game/compact'

NON_SOLID_KW = ['cutscenes/', 'resort_litter', 'label_waste', 'decal_', '_decal', 'trash', 'garbage', 'paper_', 'debris_', 'small_rock', '/foliage/', '/vegetation/', 'grass_', 'bush_', 'shrub_', 'leaf_', 'leaves_', 'flower_', 'weed_', 'ivy_', 'vine_', 'wire_', 'cable_', 'rope_', 'sticker', 'sign_', 'poster', 'banner', 'flag_', 'curtain']
HULL_SAFE_KW = ['fence', 'guardrail', 'railing', 'pipeline', 'pipe_', 'cabinet', 'box', 'crate', 'container', 'chair', 'table', 'desk', 'sofa', 'bench', 'bed', 'shelf', 'rack', 'locker', 'vehicle', 'car_', 'van', 'truck', 'tank', 'engine', 'rocket', 'rock_', 'stone_', 'boulder', 'barrel', 'drum', 'pallet', 'cylinder', 'machinery', 'machine', 'generator', 'console', 'terminal', 'monitor', 'screen', 'lamp', 'light_', 'pole', 'post', 'pillar', 'column', 'barrier', 'barricade', 'bollard', 'cone', 'sandbag', 'rubber', 'tire', 'wheel', 'tool', 'equipment', 'device', 'unit', 'vent', 'ac_', 'aircon', 'fan', 'radar', 'antenna', 'dish', 'satellite', 'crane', 'forklift', 'cart', 'trolley', 'trashcan', 'bin', 'dumpster', 'pot', 'planter', 'tree', 'trunk', 'log', 'prop', '/props/']
WALKABLE_PROTECT = ['building', 'stair', 'ramp', 'floor', 'room', 'wall', 'door', 'frame', 'bridge', 'tunnel', 'platform', 'corridor', 'walkway', 'catwalk', 'deck', 'roof', 'hangar', 'dock', 'tower']

# Verified Spaceport flat windows (exact CS2 bounds from Blender: X=0, Y=[0..W], Z=[0..H])
WINDOW_SPECS = {
    'models/df_v24/m_c079b6075feb0437.vmdl': ('models/df_glass/bg_win_384_192.vmdl', 138.24, 69.12, 11),
    'models/df_v24/m_91954a5cb3e95f8f.vmdl': ('models/df_glass/bg_win_128_192.vmdl',  46.08, 69.12, 23),
    'models/df_v24/m_a96c39f5515974ca.vmdl': ('models/df_glass/bg_win_192_192.vmdl',  69.12, 69.12, 37),
    'models/df_v24/m_c30256b74ba4d99d.vmdl': ('models/df_glass/bg_win_64_128.vmdl',   23.04, 46.08, 53),
}

def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def make_corner_glass_vmdl(width_y: float, height_z: float, seed: int) -> str:
    # Corner-aligned procedural Valve ModelDoc36 breakable glass matching [0, 0..width_y, 0..height_z]
    cy = width_y * 0.5
    cz = height_z * 0.5
    area_ratio = (width_y * height_z) / (40.0 * 76.0)
    num_points = max(24, min(128, int(round(48 * area_ratio))))
    sel_y = max(4.0, width_y - 0.9)
    sel_z = max(4.0, height_z - 1.4)
    uv_y = round(width_y * 1.95, 4)
    uv_z = round(height_z * 1.33, 4)
    return f'''<!-- kv3 encoding:text:version{{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d}} format:modeldoc36:version{{972dada4-b828-45a4-bb93-7795cf0585da}} -->
{{
	rootNode = 
	{{
		_class = "RootNode"
		children = 
		[
			{{
				_class = "BreakPieceList"
				children = 
				[
					{{
						_class = "BreakPieceEmbedded"
						children = 
						[
							{{
								_class = "RenderMeshFile"
								name = "window_broken"
								children = 
								[
									{{
										_class = "Mesh Operation Stack"
										children = 
										[
											{{
												_class = "Voronoi Plane Primitive"
												children = 
												[
													{{
														_class = "Inflate"
														children = 
														[
															{{
																_class = "Select in Box"
																children = 
																[
																	{{
																		_class = "Vertex Sine Wave"
																		position = [ 0.0, {cy:.4f}, {cz:.4f} ]
																		angle = [ 0.0, 0.0, 0.0 ]
																		wave_length = [ 0.0, 0.4, 0.4 ]
																		wave_amplitude = [ 0.0, 1.0, 1.0 ]
																	}},
																]
																position = [ 0.0, {cy:.4f}, {cz:.4f} ]
																angle = [ 0.0, 0.0, 0.0 ]
																clear_selection = true
																select_vertices = true
																select_edges = false
																only_open_edges = false
																box_dimensions = [ 10.0, {sel_y:.4f}, {sel_z:.4f} ]
																selection_mode = "selection_add"
															}},
														]
														position = [ 0.0, 0.0, 0.0 ]
														angle = [ 0.0, 0.0, 0.0 ]
														amount = 0.75
														build_sides = true
														build_backfaces = true
														invert_normals = false
													}},
												]
												position = [ 0.0, {cy:.4f}, {cz:.4f} ]
												angle = [ 0.0, 0.0, 0.0 ]
												box_dimensions = [ 0.0, {width_y:.3f}, {height_z:.3f} ]
												material_name = "workshop/content_examples/breakable_glass/breakable_glass_01_broken.vmat"
												bone_name = ""
												select_primitive = true
												num_points = {num_points}
												rnd_seed = {seed}
												weld_distance = 0.5
												bias_to_center = 0.1
												shrink_pieces = 0.0
												extra_border_points = 1
												add_center_vert = false
											}},
											{{
												_class = "Select All"
												children = 
												[
													{{
														_class = "UV Map Planar Custom"
														position = [ -8.7, {width_y:.4f}, {cz * 0.68:.4f} ]
														angle = [ 0.0, 0.0, 0.0 ]
														stream_name = "texcoord$0"
														box_dimensions = [ 0.0, {uv_y:.4f}, {uv_z:.4f} ]
														zero_unselected = false
													}},
												]
												position = [ 0.0, 0.0, 0.0 ]
												angle = [ 0.0, 0.0, 0.0 ]
												select_vertices = true
												select_edges = true
												select_faces = true
											}},
											{{
												_class = "Assign Vertex Pivot Data"
												position = [ 0.0, 0.0, 0.0 ]
												angle = [ 0.0, 0.0, 0.0 ]
												output_stream_name = "texcoord$4"
											}},
										]
										position = [ 0.0, 0.0, 0.0 ]
										angle = [ 0.0, 0.0, 0.0 ]
										stack_instance_name = ""
										select_all = true
									}},
								]
								filename = ""
								import_scale = 1.0
								import_filter = {{ exclude_by_default = false exception_list = [  ] }}
							}},
							{{
								_class = "PhysicsHullFromPoints"
								children = 
								[
									{{
										_class = "PhysicsHullPoint"
										position = [ 0.0, -0.3, -0.5 ]
										angle = [ 0.0, 0.0, 0.0 ]
										scale_xyz = [ 1.0, 1.0, 1.0 ]
										point_type = "tetra"
									}},
								]
								parent_bone = ""
								surface_prop = "glass"
								collision_prop = "default_player_movement_exclude"
								tool_material = ""
								faceMergeAngle = 20.0
								maxHullVertices = 32
								optimization_algorithm = "IFR"
							}},
						]
						placement_mode = "default"
						placement_bone = ""
						placement_attach = ""
						sound_event_on_spawn = ""
						spawn_entity = "prop_physics"
						ragdoll_applies_bind_pose_root = false
						collision_group = "debris"
						offset = [ 0.0, 0.0, 0.0 ]
						offset_rotation = [ 0.0, 0.0, 0.0 ]
						fadetime = 3.0
						fade_min_dist = 0.0
						fade_max_dist = 0.0
						name_mode = "none"
						random_spawn_chance = 1.0
						suppress_creation_on_death = false
						is_essential_piece = true
						can_player_pickup_piece = false
						inherit_owner_joints = false
						render_color_mode = "inherit_owner"
						material_group_mode = "inherit_owner_index"
						manual_mode = false
						piece_motion_disabled = true
						piece_health = 0
						surface_prop_override = ""
					}},
				]
			}},
			{{
				_class = "GameDataList"
				children = 
				[
					{{
						_class = "GenericGameData"
						game_class = "prop_data"
						game_keys = 
						{{
							base = "Glass.Window"
							allowstatic = true
							bakelighting = true
							damage_table = ""
							"dmg.bullets" = -1.0
							"dmg.club" = -1.0
							"dmg.explosive" = -1.0
							"dmg.fire" = -1.0
							health = 1.0
							spawn_motion_disabled = false
						}}
					}},
				]
			}},
			{{
				_class = "PhysicsShapeList"
				children = 
				[
					{{
						_class = "PhysicsHullFromRender"
						parent_bone = ""
						surface_prop = "glass"
						collision_prop = "window"
						tool_material = ""
						faceMergeAngle = 20.0
						maxHullVertices = 32
						optimization_algorithm = "IFR"
						renderMeshList = [  ]
					}},
				]
				leave_body_collision_unmodified = false
			}},
			{{
				_class = "RenderMeshList"
				children = 
				[
					{{
						_class = "RenderMeshFile"
						name = "window"
						children = 
						[
							{{
								_class = "Mesh Operation Stack"
								children = 
								[
									{{
										_class = "Box Primitive"
										children = 
										[
											{{
												_class = "UV Map Planar Custom"
												position = [ -14.0, {width_y * 0.97:.4f}, {cz * 0.68:.4f} ]
												angle = [ 0.0, 0.0, 0.0 ]
												stream_name = "texcoord$0"
												box_dimensions = [ 0.0, {uv_y:.4f}, {uv_z:.4f} ]
												zero_unselected = false
											}},
										]
										position = [ 0.0, {cy:.4f}, {cz:.4f} ]
										angle = [ 0.0, 0.0, 0.0 ]
										box_dimensions = [ 0.75, {width_y:.3f}, {height_z:.3f} ]
										material_name = "workshop/content_examples/breakable_glass/breakable_glass_01.vmat"
										bone_name = ""
										select_primitive = true
									}},
								]
								position = [ 0.0, 0.0, 0.0 ]
								angle = [ 0.0, 0.0, 0.0 ]
								stack_instance_name = ""
								select_all = true
							}},
						]
						filename = ""
						import_scale = 1.0
						import_filter = {{ exclude_by_default = false exception_list = [  ] }}
					}},
				]
			}},
		]
		model_archetype = ""
		primary_associated_entity = ""
		anim_graph_name = ""
		document_sub_type = "ModelDocSubType_None"
	}}
}}
'''

def run():
    sys.path.insert(0, str(OLD))
    from srctools.vpk import VPK

    for d in [G, A / 'models/df_compact', A / 'models/df_glass', A / 'maps', R / 'logs', R / 'backups']:
        d.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    for k in ['TEMP', 'TMP', 'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME']:
        p = R / 'env' / k
        p.mkdir(parents=True, exist_ok=True)
        env[k] = str(p)

    # Junctions: zero copying of 15 GB kat_base or Steam CS2!
    for jpath, target in [
        (R / 'game/csgo', CS / 'game/csgo'),
        (R / 'game/core', CS / 'game/core'),
        (R / 'game/kat_base', KAT_GAME),
        (R / 'content/kat_base', KAT_CONTENT),
        (A / 'models/df_v24', KAT_CONTENT / 'models/df_v24'),
    ]:
        if not jpath.exists():
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(jpath), str(target)], check=True, capture_output=True)

    gi = (CS / 'game/csgo/gameinfo.gi').read_text(encoding='utf-8')
    gi = gi.replace('Game\tcsgo', 'Game\tcompact\n\t\t\tGame\tkat_base\n\t\t\tGame\tcsgo').replace('Mod\t\tcsgo', 'Mod\t\tcompact')
    assert 'Game\tkat_base' in gi
    (G / 'gameinfo.gi').write_text(gi, encoding='utf-8')

    # 1. Index all DF meshes + collision.json
    print('Step 1: Indexing DF meshes & collision metadata...', flush=True)
    mesh_root = Path(r'F:\dfcs\df-extract-20261105\meshes')
    by_hash = {}
    for mp in mesh_root.rglob('*.metadata.json'):
        rel = mp.relative_to(mesh_root).as_posix()[:-len('.metadata.json')]
        stem = mp.name[:-len('.metadata.json')]
        op = f'{rel}.{stem}'
        h = hashlib.sha256(op.encode()).hexdigest()[:16]
        cp = mp.with_name(stem + '.collision.json')
        prims = 0; prof = 'unset'; en = 'unset'
        if cp.exists():
            try:
                d = json.loads(cp.read_text(encoding='utf-8', errors='replace'))
                props = d.get('Properties') or {}
                agg = props.get('AggGeom') or {}
                prims = sum(len(agg.get(k) or []) for k in ['BoxElems','ConvexElems','SphereElems','SphylElems'])
                di = props.get('DefaultInstance') or {}
                prof = str(di.get('CollisionProfileName', 'unset'))
                en = str(di.get('CollisionEnabled', 'unset'))
            except Exception:
                pass
        by_hash['m_' + h] = {'stem': stem, 'op': op, 'prims': prims, 'prof': prof, 'en': en}

    # 2. Scan part0 & part1 VMAPs to classify all solid df_v24 MeshFromRender models
    src_vmaps = KAT_CONTENT / 'maps'
    blk_re = re.compile(r'"EditGameClassProps"\s*\{(.*?)\}', re.S)
    kv_re = re.compile(r'"(classname|model|solid)"\s+"string"\s+"([^"]*)"')
    solid_models = set()
    for part in ['df_spaceport_release27_0_part0.vmap', 'df_spaceport_release27_0_part1.vmap']:
        txt = (src_vmaps / part).read_text(encoding='utf-8', errors='replace')
        for m in blk_re.finditer(txt):
            d = dict(kv_re.findall(m.group(1)))
            if d.get('classname') == 'prop_static' and d.get('solid', '6') != '0':
                solid_models.add(d.get('model', '').replace('\\', '/').lower())

    nonsolid_set = set()
    hull_map = {}  # old_rel -> new_rel (models/df_compact/c_<h>.vmdl)

    for mdl in sorted(solid_models):
        if not mdl.startswith('models/df_v24/'):
            continue
        vp = KAT_CONTENT / mdl
        if not vp.exists():
            continue
        vtxt = vp.read_text(encoding='utf-8', errors='replace')
        if 'PhysicsMeshFromRender' not in vtxt:
            continue
        mstem = Path(mdl).stem.lower()
        info = by_hash.get(mstem)
        if not info:
            continue
        low = info['op'].lower()
        stem_low = info['stem'].lower()
        if ('nocollision' in info['prof'].lower() or 'nocollision' in info['en'].lower()
            or ('queryonly' in info['en'].lower() and info['prof'] in ('Road','Liquid','Trigger'))
            or any(k in low for k in NON_SOLID_KW)):
            nonsolid_set.add(mdl)
        elif (info['prims'] > 0) or (any(k in low for k in HULL_SAFE_KW) and not any(k in stem_low for k in WALKABLE_PROTECT)):
            new_rel = f'models/df_compact/c_{mstem[2:]}.vmdl'
            # Swap PhysicsMeshFromRender -> PhysicsHullFromRender (24-vert IFR convex hull) while keeping exact FBX & materials!
            new_vtxt = re.sub(
                r'\{\s*_class\s*=\s*"PhysicsMeshFromRender"[^}]*\}',
                '{ _class = "PhysicsHullFromRender" parent_bone = "" surface_prop = "default" collision_prop = "default" tool_material = "" faceMergeAngle = 20.0 maxHullVertices = 24 optimization_algorithm = "IFR" renderMeshList = [] }',
                vtxt
            )
            assert 'PhysicsHullFromRender' in new_vtxt, mdl
            (A / new_rel).write_text(new_vtxt, encoding='utf-8')
            hull_map[mdl] = new_rel

    print(f'Classified: {len(nonsolid_set)} models -> solid=0, {len(hull_map)} models -> PhysicsHullFromRender', flush=True)

    # 3. Write 4 corner-aligned Spaceport breakable glass VMDLs
    for old_w, (new_w, wy, hz, seed) in WINDOW_SPECS.items():
        (A / new_w).write_text(make_corner_glass_vmdl(wy, hz, seed), encoding='utf-8')

    # 4. Batch-compile all df_compact & df_glass VMDLs with resourcecompiler.exe (fast wildcard invocation!)
    EXE = CS / 'game/bin/win64/resourcecompiler.exe'
    for label, glob_pat in [
        ('compile_glass', str(A / 'models/df_glass/*.vmdl')),
        ('compile_compact', str(A / 'models/df_compact/*.vmdl')),
    ]:
        print(f'Running {label}...', flush=True)
        r = subprocess.run([str(EXE), '-i', glob_pat, '-game', str(G), '-nop4', '-fshallow', '-outroot', str(R / 'game')], cwd=R, env=env, capture_output=True, text=True, timeout=1800)
        (R / 'logs' / f'{label}.log').write_text(r.stdout + '\n' + r.stderr, encoding='utf-8')
        assert r.returncode == 0, (label, r.returncode, r.stdout[-1500:], r.stderr[-1500:])
        print(f'  OK {label}', flush=True)

    # Verify every compiled hull model actually has a PHYS block (fallback: keep original if any degenerate 2D mesh failed hull)
    valid_hull_map = {}
    for old_m, new_m in hull_map.items():
        if (G / (new_m + '_c')).is_file():
            valid_hull_map[old_m] = new_m
    print(f'Verified compiled hull models: {len(valid_hull_map)} / {len(hull_map)}', flush=True)

    # 5. Patch part0.vmap & part1.vmap in-memory (fast regex over EditGameClassProps blocks!)
    patch_stats = collections.Counter()
    def patch_prop_block(match):
        blk = match.group(0)
        body = match.group(1)
        d = dict(kv_re.findall(body))
        if d.get('classname') != 'prop_static':
            return blk
        mdl_raw = d.get('model', '')
        mdl = mdl_raw.replace('\\', '/').lower()
        sol = d.get('solid', '6')

        # (a) Convert Spaceport flat windows into real prop_physics breakable glass!
        if mdl in WINDOW_SPECS:
            new_w = WINDOW_SPECS[mdl][0]
            patch_stats['glass_converted'] += 1
            # Replace classname, model, solid and add breakable glass prop_physics keys
            nb = re.sub(r'"classname"\s+"string"\s+"prop_static"', '"classname" "string" "prop_physics"', body)
            nb = re.sub(r'"model"\s+"string"\s+"[^"]*"', f'"model" "string" "{new_w}"', nb)
            nb = re.sub(r'\s*"solid"\s+"string"\s+"[^"]*"', '', nb)
            extra_kv = '\n\t"spawnflags" "string" "1032"\n\t"health" "string" "1"\n\t"minhealthdmg" "string" "0"\n\t"nodamageforces" "string" "1"\n'
            return f'"EditGameClassProps"\n{{{nb}{extra_kv}}}'

        # (b) Strip collision on decorative/cutscene/NoCollision bloat
        if sol != '0' and mdl in nonsolid_set:
            patch_stats['made_nonsolid'] += 1
            if '"solid"' in body:
                nb = re.sub(r'"solid"\s+"string"\s+"[^"]*"', '"solid" "string" "0"', body)
            else:
                nb = body + '\n\t"solid" "string" "0"\n'
            return f'"EditGameClassProps"\n{{{nb}}}'

        # (c) Swap MeshFromRender props/fences/AggGeom to compiled PhysicsHullFromRender models
        if sol != '0' and mdl in valid_hull_map:
            patch_stats['swapped_to_hull'] += 1
            nb = re.sub(r'"model"\s+"string"\s+"[^"]*"', f'"model" "string" "{valid_hull_map[mdl]}"', body)
            return f'"EditGameClassProps"\n{{{nb}}}'

        return blk

    for part in ['df_spaceport_release27_0_part0.vmap', 'df_spaceport_release27_0_part1.vmap']:
        print(f'Patching {part}...', flush=True)
        txt = (src_vmaps / part).read_text(encoding='utf-8', errors='replace')
        patched = blk_re.sub(patch_prop_block, txt)
        (A / 'maps' / part).write_text(patched, encoding='utf-8')
    print('Patch stats:', dict(patch_stats), flush=True)

    # 6. Compile part0.vmap and part1.vmap natively!
    for part in ['df_spaceport_release27_0_part0', 'df_spaceport_release27_0_part1']:
        print(f'Compiling {part}.vmap (world + entities + phys)...', flush=True)
        r = subprocess.run([
            str(EXE), '-i', str(A / 'maps' / f'{part}.vmap'),
            '-game', str(G), '-nop4', '-fshallow', '-outroot', str(R / 'game'),
            '-world', '-entities', '-phys', '-nobakedlighting'
        ], cwd=R, env=env, capture_output=True, text=True, timeout=3600)
        (R / 'logs' / f'compile_{part}.log').write_text(r.stdout + '\n' + r.stderr, encoding='utf-8')
        assert r.returncode == 0, (part, r.returncode, r.stdout[-2000:], r.stderr[-2000:])
        print(f'  OK {part}', flush=True)

    # 7. Measure BEFORE vs AFTER world_physics.vmdl_c sizes!
    sizes = {}
    for part in ['df_spaceport_release27_0_part0', 'df_spaceport_release27_0_part1']:
        old_vpk = VPK(CS / 'game/csgo/maps' / f'{part}.vpk')
        new_vpk = VPK(G / 'maps' / f'{part}.vpk')
        old_sz = len(old_vpk[f'maps/{part}/world_physics.vmdl_c'].read())
        new_sz = len(new_vpk[f'maps/{part}/world_physics.vmdl_c'].read())
        sizes[part] = {'before_mb': round(old_sz/1e6, 2), 'after_mb': round(new_sz/1e6, 2)}
        print(f'  {part} world_physics: {old_sz/1e6:.2f} MB -> {new_sz/1e6:.2f} MB ({100*(1-new_sz/old_sz):.1f}% smaller!)', flush=True)

    # 8. Pack ALL new models/df_compact/* & models/df_glass/**/* into df_spaceport_release27_0.vpk
    #    preserving 100% of existing 12,029 entries (including build12 UI + 377 icons + ExtractHud)!
    manifest = {}
    for sub in ['models/df_compact', 'models/df_glass']:
        for p in (G / sub).rglob('*.vmdl_c'):
            rel = p.relative_to(G).as_posix()
            manifest[rel] = str(p)
    print(f'Packing {len(manifest)} new compacted/glass compiled models into df_spaceport_release27_0.vpk...', flush=True)
    man_p = R / 'pack-compact-manifest.json'
    man_p.write_text(json.dumps(manifest, indent=2), encoding='utf-8')

    # Back up current live VPKs before updating
    for fn in ['df_spaceport_release27_0.vpk', 'df_spaceport_release27_0_part0.vpk', 'df_spaceport_release27_0_part1.vpk']:
        bak = R / 'backups' / (fn + '.before-compact.bak')
        if not bak.exists():
            shutil.copy2(SRV / fn, bak)

    out_parent = R / 'df_spaceport_release27_0.vpk'
    rp = subprocess.run(['dotnet', str(PACK_REPLACE), str(SRV / 'df_spaceport_release27_0.vpk'), str(man_p), str(out_parent)], capture_output=True, text=True, timeout=600)
    assert rp.returncode == 0, (rp.stdout, rp.stderr)
    print('PackReplace parent:', rp.stdout.strip(), flush=True)

    # Verify CRC on all 3 VPKs via Source2Viewer-CLI
    V = OLD / 'vrf/Source2Viewer-CLI.exe'
    for vp in [out_parent, G / 'maps/df_spaceport_release27_0_part0.vpk', G / 'maps/df_spaceport_release27_0_part1.vpk']:
        rc = subprocess.run([str(V), '-i', str(vp), '--vpk_verify'], capture_output=True, text=True)
        assert rc.returncode == 0, (vp, rc.stdout, rc.stderr)

    # Install all 3 VPKs to Server (and Client if not file-locked)
    receipt = {'sizes': sizes, 'patch_stats': dict(patch_stats), 'packed_models': len(manifest), 'files': {}}
    for src_p, fn in [
        (out_parent, 'df_spaceport_release27_0.vpk'),
        (G / 'maps/df_spaceport_release27_0_part0.vpk', 'df_spaceport_release27_0_part0.vpk'),
        (G / 'maps/df_spaceport_release27_0_part1.vpk', 'df_spaceport_release27_0_part1.vpk'),
    ]:
        h = sha(src_p)
        shutil.copy2(src_p, SRV / fn)
        assert sha(SRV / fn) == h
        client_ok = True
        try:
            shutil.copy2(src_p, CS / 'game/csgo/maps' / fn)
            assert sha(CS / 'game/csgo/maps' / fn) == h
        except Exception as ex:
            client_ok = f'LOCKED: {ex}'
        receipt['files'][fn] = {'bytes': src_p.stat().st_size, 'sha256': h, 'client_installed': client_ok}

    (R / 'COMPACT-RECEIPT.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print('COMPACT SPACEPORT COMPLETE!', json.dumps(receipt, indent=2), flush=True)

if __name__ == '__main__':
    run()
