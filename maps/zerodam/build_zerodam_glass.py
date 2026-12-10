"""Zero Dam breakable building glass: snap pane sizes to a small model set and emit SOURCE vmdls (no compile).

Same recipe as Spaceport (build_clean_glass_models.py::make_centered_glass_vmdl): Voronoi BreakPieceList (prop_physics debris),
prop_data base=Glass.Window health=1, PhysicsHullFromRender surface_prop=glass, CS2 core
workshop/content_examples/breakable_glass/breakable_glass_01(.vmat|_broken.vmat) materials (no custom materials).

Inputs : extracted/breakable_glass.json  (from extract_breakable_glass_json.py)
Outputs: content/zerodam/models/df_glass/sp_win_<W*10>x<H*10>.vmdl   (only sizes missing from Spaceport)
         extracted/breakable_glass.json   (rows get "model" = sp_win_* key, "snap_err" = [dw, dh] relative)
         gameplay/glass_compile_list.txt  (absolute source paths for resourcecompiler)  + printed command
Does NOT run resourcecompiler.exe.
"""
import json
import os
import sys
from collections import Counter
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT = Path(r"F:\dfcs\df-zerodam-20261208")
sys.path.insert(0, str(ROOT))
import zd_glass_common as GC  # noqa: E402

CONTENT_GLASS = ROOT / "content" / "zerodam" / "models" / "df_glass"
GAME_ZD = ROOT / "game" / "zerodam"
SP_GAME_GLASS = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single\models\df_glass")
SP_BASE_VPK = Path(r"F:\dfcs\cs2-spaceport-private\latest-20261104\df_spaceport_release30_0.vpk")
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC = CS / "game" / "bin" / "win64" / "resourcecompiler.exe"
GLASS_JSON = ROOT / "extracted" / "breakable_glass.json"


# ---- verbatim copy of df-spaceport-single-20261201/build_clean_glass_models.py::make_centered_glass_vmdl ----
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
# ---- end of copied function ----


def existing_models():
    ex = set()
    if SP_GAME_GLASS.is_dir():
        ex |= {p.name[: -len(".vmdl_c")] for p in SP_GAME_GLASS.glob("sp_win_*.vmdl_c")}
    try:
        import pack_zerodam_vpk as P
        for k in P.read_vpk_index(SP_BASE_VPK):
            if k.startswith("models/df_glass/sp_win_") and k.endswith(".vmdl_c") and k.count("/") == 2:
                ex.add(k.split("/")[-1][: -len(".vmdl_c")])
    except Exception as e:  # VPK optional
        print(f"[warn] could not read Spaceport VPK index: {e}")
    return ex


def main():
    rows = json.loads(GLASS_JSON.read_text(encoding="utf-8"))
    ex = existing_models()
    print(f"Spaceport models already available: {len(ex)}")
    panes = [(r["w_cs2"], r["h_cs2"]) for r in rows]
    assign, chosen = GC.snap_sizes(panes, ex)
    worst = 0.0
    for r, k in zip(rows, assign):
        mw, mh = GC.parse_key(k)
        dw, dh = (mw - r["w_cs2"]) / r["w_cs2"], (mh - r["h_cs2"]) / r["h_cs2"]
        r["model"] = k
        r["snap_err"] = [round(dw, 4), round(dh, 4)]
        worst = max(worst, abs(dw), abs(dh))
    GLASS_JSON.write_text(json.dumps(rows, indent=1), encoding="utf-8")

    used = Counter(assign)
    new_keys = sorted(k for k in used if k not in ex)
    CONTENT_GLASS.mkdir(parents=True, exist_ok=True)
    for stale in CONTENT_GLASS.glob("sp_win_*.vmdl"):  # drop sources from earlier snapping runs
        if stale.stem not in new_keys:
            stale.unlink()
    srcs = []
    for i, k in enumerate(new_keys):
        w, h = GC.parse_key(k)
        vp = CONTENT_GLASS / f"{k}.vmdl"
        vp.write_text(make_centered_glass_vmdl(w, h, seed=211 + i), encoding="utf-8")
        srcs.append(vp)
    lst = ROOT / "gameplay" / "glass_compile_list.txt"
    lst.parent.mkdir(parents=True, exist_ok=True)
    lst.write_text("\n".join(str(p) for p in srcs) + "\n", encoding="utf-8")

    print(f"panes={len(rows)} distinct models used={len(used)} (reused from Spaceport={len(used) - len(new_keys)}, new={len(new_keys)})")
    print(f"max snap error = {worst * 100:.2f}% (limit {GC.SNAP_TOL * 100:.0f}%)")
    for k, n in sorted(used.items(), key=lambda t: -t[1]):
        print(f"  {k:<20} x{n:<4} {'NEW' if k in new_keys else 'reuse'}")
    print(f"Wrote {len(srcs)} source vmdls -> {CONTENT_GLASS}")
    print(f"Compile list -> {lst}")
    print("\nCOMPILE (run by hand, NOT run here):")
    print(f'  & "{RC}" -game "{GAME_ZD}" -nop4 -fshallow -i ' + " ".join(f'"{p}"' for p in srcs))
    print("  (same list, one path per line: gameplay/glass_compile_list.txt)")
    assert worst < GC.SNAP_TOL + 1e-9


if __name__ == "__main__":
    main()
