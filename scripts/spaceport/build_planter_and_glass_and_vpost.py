import json
import os
import re
import shutil
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

R = Path(r"F:\dfcs\df-spaceport-single-20261201")
C = R / "content" / "single"
G = R / "game" / "single"
KAT_MATS = Path(r"F:\dfcs\df-release27-0-assembly-20261110\content\kat\materials\df_v24")
BASE_VPK = Path(r"F:\dfcs\cs2-spaceport-private\latest-20261104\df_spaceport_release30_0.vpk")
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC_EXE = CS / "game" / "bin" / "win64" / "resourcecompiler.exe"
S2V_CLI = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe")

env = os.environ.copy()
for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
    p = R / "env" / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)

MAT_DIR = C / "materials" / "df_v24"
TEX_DIR = MAT_DIR / "t"
TEX_DIR.mkdir(parents=True, exist_ok=True)


def ensure_tex(name: str) -> Path:
    dst = TEX_DIR / name
    if not dst.is_file():
        src = KAT_MATS / "t" / name
        assert src.is_file(), f"Missing source texture: {src}"
        shutil.copy2(src, dst)
    return dst


def make_box_obj_yxz(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float, uv_scale: float, v_off: int, vn_off: int, vt_off: int, mat_name: str):
    """Build static OBJ box using even cyclic (x,y,z)->(y,z,x) so ModelDoc imports 1:1 with zero bone rotation."""
    faces = [
        ((0, 0, 1), [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)], lambda p: (p[0] * uv_scale, p[1] * uv_scale)),
        ((0, 0, -1), [(x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0)], lambda p: (p[0] * uv_scale, p[1] * uv_scale)),
        ((-1, 0, 0), [(x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)], lambda p: (p[1] * uv_scale, p[2] * uv_scale)),
        ((1, 0, 0), [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)], lambda p: (p[1] * uv_scale, p[2] * uv_scale)),
        ((0, -1, 0), [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)], lambda p: (p[0] * uv_scale, p[2] * uv_scale)),
        ((0, 1, 0), [(x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1)], lambda p: (p[0] * uv_scale, p[2] * uv_scale)),
    ]
    lines = [f"usemtl {mat_name}"]
    vi, vti, vni = v_off, vt_off, vn_off
    for n, quad, uv_fn in faces:
        lines.append(f"vn {n[1]:.4f} {n[2]:.4f} {n[0]:.4f}")
        for p in quad:
            u, v = uv_fn(p)
            lines.append(f"v {p[1]:.4f} {p[2]:.4f} {p[0]:.4f}")
            lines.append(f"vt {u:.4f} {v:.4f}")
        lines.append(f"f {vi}/{vti}/{vni} {vi+1}/{vti+1}/{vni} {vi+2}/{vti+2}/{vni}")
        lines.append(f"f {vi}/{vti}/{vni} {vi+2}/{vti+2}/{vni} {vi+3}/{vti+3}/{vni}")
        vi += 4
        vti += 4
        vni += 1
    return lines, vi, vni, vti


def make_prism_obj_yxz(pts_xy, z0: float, z1: float, uv_scale: float, v_off: int, vn_off: int, vt_off: int, mat_name: str):
    """Build static watertight convex prism OBJ using even cyclic (x,y,z)->(y,z,x) so ModelDoc imports 1:1 with zero bone rotation."""
    import math
    lines = [f"usemtl {mat_name}"]
    vi, vti, vni = v_off, vt_off, vn_off
    n_pts = len(pts_xy)

    # Top face (+Z)
    lines.append("vn 0.0000 1.0000 0.0000")
    for x, y in pts_xy:
        lines.append(f"v {y:.4f} {z1:.4f} {x:.4f}")
        lines.append(f"vt {x * uv_scale:.4f} {y * uv_scale:.4f}")
    for i in range(1, n_pts - 1):
        lines.append(f"f {vi}/{vti}/{vni} {vi+i}/{vti+i}/{vni} {vi+i+1}/{vti+i+1}/{vni}")
    vi += n_pts
    vti += n_pts
    vni += 1

    # Bottom face (-Z)
    lines.append("vn 0.0000 -1.0000 0.0000")
    for x, y in pts_xy:
        lines.append(f"v {y:.4f} {z0:.4f} {x:.4f}")
        lines.append(f"vt {x * uv_scale:.4f} {y * uv_scale:.4f}")
    for i in range(1, n_pts - 1):
        lines.append(f"f {vi}/{vti}/{vni} {vi+i+1}/{vti+i+1}/{vni} {vi+i}/{vti+i}/{vni}")
    vi += n_pts
    vti += n_pts
    vni += 1

    # Side walls (outward normals for CCW pts_xy)
    for i in range(n_pts):
        xa, ya = pts_xy[i]
        xb, yb = pts_xy[(i + 1) % n_pts]
        dx, dy = xb - xa, yb - ya
        seg_len = math.hypot(dx, dy)
        nx, ny = (dy / seg_len, -dx / seg_len) if seg_len > 1e-6 else (0.0, 0.0)
        lines.append(f"vn {ny:.4f} 0.0000 {nx:.4f}")
        quad = [(xa, ya, z0), (xb, yb, z0), (xb, yb, z1), (xa, ya, z1)]
        for s_coord, (x, y, z) in zip([0.0, seg_len, seg_len, 0.0], quad):
            lines.append(f"v {y:.4f} {z:.4f} {x:.4f}")
            lines.append(f"vt {s_coord * uv_scale:.4f} {z * uv_scale:.4f}")
        lines.append(f"f {vi}/{vti}/{vni} {vi+1}/{vti+1}/{vni} {vi+2}/{vti+2}/{vni}")
        lines.append(f"f {vi}/{vti}/{vni} {vi+2}/{vti+2}/{vni} {vi+3}/{vti+3}/{vni}")
        vi += 4
        vti += 4
        vni += 1
    return lines, vi, vni, vti


def build_planter_ground_fix():
    print("=== STEP 1: Build sp_planter_ground_fix.vmdl + sp_planter_sand_solid.vmat (static OBJ, 0-deg) ===", flush=True)
    for tname in ("09f7a7393db6e541c35321a1.png", "0987779725e16628cad6941f.png", "normal.png", "rough.png", "black.png", "white.png"):
        ensure_tex(tname)
    mat_src = KAT_MATS / "mat_c4943c92106aaa6a.vmat"
    mat_dst = MAT_DIR / "mat_c4943c92106aaa6a.vmat"
    if not mat_dst.is_file() and mat_src.is_file():
        shutil.copy2(mat_src, mat_dst)

    # Opaque sand material matching mat_7e216fdcbb468202 (overlay509) albedo 09f7a7393db6e541c35321a1.png
    sand_vmat = MAT_DIR / "sp_planter_sand_solid.vmat"
    sand_vmat.write_text(
        'Layer0\n'
        '{\n'
        '    shader "csgo_complex.vfx"\n'
        '    F_PAINT_VERTEX_COLORS 0\n'
        '    F_ALPHA_TEST 0\n'
        '    F_TRANSLUCENT 0\n'
        '    F_METALNESS_TEXTURE 1\n'
        '    TextureColor "materials/df_v24/t/09f7a7393db6e541c35321a1.png"\n'
        '    TextureNormal "materials/df_v24/t/normal.png"\n'
        '    TextureRoughness "materials/df_v24/t/rough.png"\n'
        '    TextureMetalness "materials/df_v24/t/black.png"\n'
        '    TextureAmbientOcclusion "materials/df_v24/t/white.png"\n'
        '}\n',
        encoding="utf-8",
    )
    rc_mat = subprocess.run(
        [str(RC_EXE), "-i", str(sand_vmat), "-game", str(G), "-nop4", "-fshallow", "-outroot", str(R / "game")],
        cwd=R, env=env, capture_output=True, text=True, timeout=180,
    )
    if rc_mat.returncode != 0:
        print(rc_mat.stdout[-1500:], rc_mat.stderr[-1000:])
        sys.exit(rc_mat.returncode)

    # World origin of df_sp_planter_ground_fix in VMAP is (-2856.0, 3730.0, 0.0).
    ox, oy = -2856.0, 3730.0
    def to_local(pts):
        return [(x - ox, y - oy) for x, y in pts]

    # All slabs sit strictly BELOW wooden deck (Z=6.26) and BELOW overlay509 minima so nothing pokes above deck
    # while 100% sealing transparent overlay509 decal holes + East planter pocket against the canal (-31..-114).
    # Slab A (South planter bed): Y in [3448, 3576], East curb diagonal (-2626,3448)->(-2536,3566), Z in [-16.0, 3.70]
    slab_a_w = [(-2908.0, 3448.0), (-2626.0, 3448.0), (-2536.0, 3566.0), (-2536.0, 3576.0), (-2908.0, 3576.0)]
    # Slab B (East planter pocket south of stairs): X in [-2642, -2584], Y in [3684, 3777], Z in [-48.0, 2.40]
    slab_b_w = [(-2642.0, 3684.0), (-2584.0, 3684.0), (-2584.0, 3777.0), (-2642.0, 3777.0)]
    # Slab C1 (North planter west section): X in [-2925, -2635], Y in [4027, 4123], Z in [-16.0, 2.90]
    slab_c1_w = [(-2925.0, 4027.0), (-2635.0, 4027.0), (-2635.0, 4123.0), (-2925.0, 4123.0)]
    # Slab C2 (North planter east section, clear of stairs at Y=4025): X in [-2635, -2584], Y in [4031, 4123], Z in [-40.0, 2.90]
    slab_c2_w = [(-2635.0, 4031.0), (-2584.0, 4031.0), (-2584.0, 4123.0), (-2635.0, 4123.0)]

    obj_lines = ["# sp_planter_ground_fix static OBJ (opaque sand beneath overlay509 + east pocket)"]
    la, vi, vni, vti = make_prism_obj_yxz(to_local(slab_a_w), -16.0, 3.70, 1.0 / 64.0, 1, 1, 1, "sp_planter_sand_solid")
    lb, vi, vni, vti = make_prism_obj_yxz(to_local(slab_b_w), -48.0, 2.40, 1.0 / 64.0, vi, vni, vti, "sp_planter_sand_solid")
    lc1, vi, vni, vti = make_prism_obj_yxz(to_local(slab_c1_w), -16.0, 2.90, 1.0 / 64.0, vi, vni, vti, "sp_planter_sand_solid")
    lc2, vi, vni, vti = make_prism_obj_yxz(to_local(slab_c2_w), -40.0, 2.90, 1.0 / 64.0, vi, vni, vti, "sp_planter_sand_solid")
    obj_lines.extend(la)
    obj_lines.extend(lb)
    obj_lines.extend(lc1)
    obj_lines.extend(lc2)

    mdl_dir = C / "models" / "df_v24"
    mdl_dir.mkdir(parents=True, exist_ok=True)
    obj_path = mdl_dir / "sp_planter_ground_fix.obj"
    obj_path.write_text("\n".join(obj_lines) + "\n", encoding="utf-8")

    def phys_box(xw0, xw1, yw0, yw1, zw0, zw1):
        cx = 0.5 * (xw0 + xw1) - ox
        cy = 0.5 * (yw0 + yw1) - oy
        cz = 0.5 * (zw0 + zw1)
        return (
            '\t\t\t\t\t{\n'
            '\t\t\t\t\t\t_class = "PhysicsShapeBox"\n'
            '\t\t\t\t\t\tparent_bone = ""\n'
            '\t\t\t\t\t\tsurface_prop = "dirt"\n'
            '\t\t\t\t\t\tcollision_tags = "solid"\n'
            f'\t\t\t\t\t\torigin = [ {cx:.3f}, {cy:.3f}, {cz:.3f} ]\n'
            '\t\t\t\t\t\tangles = [ 0.0, 0.0, 0.0 ]\n'
            f'\t\t\t\t\t\tdimensions = [ {xw1 - xw0:.3f}, {yw1 - yw0:.3f}, {zw1 - zw0:.3f} ]\n'
            '\t\t\t\t\t},\n'
        )

    phys_boxes_kv = "".join([
        phys_box(-2908.0, -2630.0, 3448.0, 3576.0, -16.0, 3.70),
        phys_box(-2630.0, -2582.0, 3514.0, 3576.0, -16.0, 3.70),
        phys_box(-2582.0, -2548.0, 3561.0, 3576.0, -16.0, 3.70),
        phys_box(-2642.0, -2584.0, 3684.0, 3777.0, -48.0, 2.40),
        phys_box(-2925.0, -2635.0, 4027.0, 4123.0, -16.0, 2.90),
        phys_box(-2635.0, -2584.0, 4031.0, 4123.0, -40.0, 2.90),
    ])

    vmdl_path = mdl_dir / "sp_planter_ground_fix.vmdl"
    vmdl_path.write_text(
        '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:modeldoc39:version{1ceecb0d-4093-4729-ab18-b76886c64cde} -->\n'
        '{\n'
        '\trootNode =\n'
        '\t{\n'
        '\t\t_class = "RootNode"\n'
        '\t\tchildren =\n'
        '\t\t[\n'
        '\t\t\t{\n'
        '\t\t\t\t_class = "MaterialGroupList"\n'
        '\t\t\t\tchildren =\n'
        '\t\t\t\t[\n'
        '\t\t\t\t\t{\n'
        '\t\t\t\t\t\t_class = "DefaultMaterialGroup"\n'
        '\t\t\t\t\t\tremaps = [ { from = "sp_planter_sand_solid.vmat" to = "materials/df_v24/sp_planter_sand_solid.vmat" } ]\n'
        '\t\t\t\t\t\tuse_global_default = true\n'
        '\t\t\t\t\t\tglobal_default_material = "materials/df_v24/sp_planter_sand_solid.vmat"\n'
        '\t\t\t\t\t},\n'
        '\t\t\t\t]\n'
        '\t\t\t},\n'
        '\t\t\t{\n'
        '\t\t\t\t_class = "PhysicsShapeList"\n'
        '\t\t\t\tchildren =\n'
        '\t\t\t\t[\n'
        f'{phys_boxes_kv}'
        '\t\t\t\t]\n'
        '\t\t\t},\n'
        '\t\t\t{\n'
        '\t\t\t\t_class = "RenderMeshList"\n'
        '\t\t\t\tchildren =\n'
        '\t\t\t\t[\n'
        '\t\t\t\t\t{\n'
        '\t\t\t\t\t\t_class = "RenderMeshFile"\n'
        '\t\t\t\t\t\tfilename = "models/df_v24/sp_planter_ground_fix.obj"\n'
        '\t\t\t\t\t\timport_scale = 1.0\n'
        '\t\t\t\t\t\timport_rotation = [ 0.0, 0.0, 0.0 ]\n'
        '\t\t\t\t\t\timport_filter = { exclude_by_default = false exception_list = [ ] }\n'
        '\t\t\t\t\t},\n'
        '\t\t\t\t]\n'
        '\t\t\t},\n'
        '\t\t]\n'
        '\t\tmodel_archetype = ""\n'
        '\t\tprimary_associated_entity = ""\n'
        '\t\tanim_graph_name = ""\n'
        '\t}\n'
        '}\n',
        encoding="utf-8",
    )

    rc = subprocess.run(
        [str(RC_EXE), "-i", str(vmdl_path), "-game", str(G), "-nop4", "-fshallow", "-outroot", str(R / "game")],
        cwd=R, env=env, capture_output=True, text=True, timeout=180,
    )
    if rc.returncode != 0:
        print(rc.stdout[-1500:], rc.stderr[-1000:])
        sys.exit(rc.returncode)
    comp = G / "models/df_v24/sp_planter_ground_fix.vmdl_c"
    assert comp.is_file(), f"Missing {comp}"
    print(f"  Compiled {comp.name} ({comp.stat().st_size:,} bytes)", flush=True)
    return comp


def build_glass_materials():
    print("=== STEP 2: Fix & compile non-breakable patterned glass VMATs ===", flush=True)
    for tname in (
        "f5e43b03bde9261e01239b56.png",
        "a19f624d5a6400cb45da3c09.png",
        "87bc6e48f735790ea244f439.png",
        "79e67499a5e694a5da65c4e9.png",
        "fallbackgray.png",
        "normal.png",
        "rough.png",
        "black.png",
        "white.png",
    ):
        ensure_tex(tname)

    # 1. Diamond/checkered pattern alpha (clear cells ~12, pattern borders/dots ~78)
    f5 = np.array(Image.open(TEX_DIR / "f5e43b03bde9261e01239b56.png").convert("L"), dtype=np.float32)
    # In f5e43b03..., darker pixels (~85) are the pattern borders/circles, lighter (~118) are clear diamonds
    t_diam = np.clip((120.0 - f5) / 38.0, 0.0, 1.0)
    alpha_diam = np.clip(12.0 + t_diam * 68.0, 10.0, 88.0).round().astype(np.uint8)
    Image.fromarray(alpha_diam, mode="L").save(TEX_DIR / "glass_alpha_diamond_v29.png")

    # 2. Diagonal lattice pattern alpha (a19f624d...): white diagonal lines (~255) on gray (~120)
    a19 = np.array(Image.open(TEX_DIR / "a19f624d5a6400cb45da3c09.png").convert("L"), dtype=np.float32)
    t_a19 = np.clip((a19 - 135.0) / 100.0, 0.0, 1.0)
    alpha_a19 = np.clip(14.0 + t_a19 * 76.0, 12.0, 96.0).round().astype(np.uint8)
    Image.fromarray(alpha_a19, mode="L").save(TEX_DIR / "glass_alpha_a19f_v29.png")

    # 3. Uniform subtle tinted alpha (~20/255 = 0.078, matching mat_edb34bd41fdf5287 0.088)
    Image.fromarray(np.full((64, 64), 20, dtype=np.uint8), mode="L").save(TEX_DIR / "glass_alpha_tinted_v29.png")

    # 4. Frosted streak alpha from 87bc6e48... (for SM_WindowGlass_384_01)
    g87 = np.array(Image.open(TEX_DIR / "87bc6e48f735790ea244f439.png").convert("L"), dtype=np.float32)
    t_87 = np.clip((153.0 - g87) / 51.0, 0.0, 1.0)
    alpha_87 = np.clip(16.0 + t_87 * 44.0, 14.0, 64.0).round().astype(np.uint8)
    Image.fromarray(alpha_87, mode="L").save(TEX_DIR / "glass_alpha_87bc_v29.png")

    # 5. Clear smooth glass roughness (16/255 = 0.063 for crisp reflections)
    Image.fromarray(np.full((16, 16), 16, dtype=np.uint8), mode="L").save(TEX_DIR / "glass_rough_clear_v29.png")

    # 6. Group B mat_5c162a1cab107fa4 (mixed metal frame + glass pane in 79e67499a5e694a5da65c4e9.png)
    # Inspect DEV_VPK t_c_419f0b57ac406088 alpha if extracted, else detect top metal bar (~rows 0..205) cleanly
    c79 = np.array(Image.open(TEX_DIR / "79e67499a5e694a5da65c4e9.png").convert("RGB"), dtype=np.float32)
    h, w, _ = c79.shape
    alpha_5c = np.full((h, w), 52, dtype=np.uint8)
    rough_5c = np.full((h, w), 24, dtype=np.uint8)
    # Top 38% (rows 0..195) in 79e67499... is the opaque metal frame/mullion/riveted strip; bottom 62% is dirty glass
    # Make rows 0..195 opaque (255) & medium-rough (140), and rows 195..512 translucent glass (44..88 depending on dirt) & shiny (24)
    alpha_5c[:195, :] = 255
    rough_5c[:195, :] = 140
    # Subtle dirt/smudge variation in glass region (rows 195:)
    luma_glass = c79[195:, :, :].mean(axis=2)
    dirt = np.clip((luma_glass - 85.0) / 55.0, 0.0, 1.0)
    alpha_5c[195:, :] = np.clip(44.0 + dirt * 42.0, 42.0, 92.0).round().astype(np.uint8)
    Image.fromarray(alpha_5c, mode="L").save(TEX_DIR / "glass_alpha_5c16_v29.png")
    Image.fromarray(rough_5c, mode="L").save(TEX_DIR / "glass_rough_5c16_v29.png")

    def glass_vmat(mask_color: str, mask_alpha: str, transmission: float = 0.80, remap_lo: float = 0.12) -> str:
        return (
            'Layer0\n'
            '{\n'
            '    shader "csgo_glass.vfx"\n'
            '    F_DO_NOT_CAST_SHADOWS 1\n'
            '    F_RENDER_BACKFACES 1\n'
            '    g_bFogEnabled "1"\n'
            f'    g_flTranslucencyRemap "[{remap_lo:.6f} 1.000000 0.000000 0.000000]"\n'
            f'    GlassMaskTransmission "[{transmission:.6f} {transmission:.6f} {transmission:.6f} 0.000000]"\n'
            '    GlassTintColor "[0.880000 0.940000 0.980000 0.000000]"\n'
            f'    GlassMaskColor "{mask_color}"\n'
            f'    GlassMaskTranslucency "{mask_alpha}"\n'
            '    TextureNormal "materials/df_v24/t/normal.png"\n'
            '    TextureRoughness "materials/df_v24/t/glass_rough_clear_v29.png"\n'
            '    SystemAttributes\n'
            '    {\n'
            '        PhysicsSurfaceProperties "glass"\n'
            '    }\n'
            '}\n'
        )

    vmats = {
        # Group A patterned & clear non-breakable glass
        "mat_3568c3d4868e875d.vmat": glass_vmat("materials/df_v24/t/f5e43b03bde9261e01239b56.png", "materials/df_v24/t/glass_alpha_diamond_v29.png", 0.78, 0.15),
        "mat_d6de8550c60fe949.vmat": glass_vmat("materials/df_v24/t/f5e43b03bde9261e01239b56.png", "materials/df_v24/t/glass_alpha_diamond_v29.png", 0.78, 0.15),
        "mat_9622fee5925d6921.vmat": glass_vmat("materials/df_v24/t/f5e43b03bde9261e01239b56.png", "materials/df_v24/t/glass_alpha_diamond_v29.png", 0.78, 0.15),
        "mat_d3b85114af25b58d.vmat": glass_vmat("materials/df_v24/t/a19f624d5a6400cb45da3c09.png", "materials/df_v24/t/glass_alpha_a19f_v29.png", 0.78, 0.15),
        "mat_c3584f10be320f61.vmat": glass_vmat("materials/df_v24/t/fallbackgray.png", "materials/df_v24/t/glass_alpha_tinted_v29.png", 0.84, 0.0),
        "mat_770e12ecb840cba1.vmat": glass_vmat("materials/df_v24/t/fallbackgray.png", "materials/df_v24/t/glass_alpha_tinted_v29.png", 0.84, 0.0),
        "mat_9bbac425dc26ecfd.vmat": glass_vmat("materials/df_v24/t/fallbackgray.png", "materials/df_v24/t/glass_alpha_tinted_v29.png", 0.84, 0.0),
        "mat_edb34bd41fdf5287.vmat": glass_vmat("materials/df_v24/t/fallbackgray.png", "materials/df_v24/t/glass_alpha_tinted_v29.png", 0.85, 0.0),
        # Group B
        "mat_bec21c195df77729.vmat": glass_vmat("materials/df_v24/t/87bc6e48f735790ea244f439.png", "materials/df_v24/t/glass_alpha_87bc_v29.png", 0.80, 0.10),
        "mat_5c162a1cab107fa4.vmat": (
            'Layer0\n'
            '{\n'
            '    shader "csgo_complex.vfx"\n'
            '    F_PAINT_VERTEX_COLORS 0\n'
            '    F_ALPHA_TEST 0\n'
            '    F_TRANSLUCENT 1\n'
            '    F_DO_NOT_CAST_SHADOWS 1\n'
            '    F_METALNESS_TEXTURE 1\n'
            '    TextureColor "materials/df_v24/t/79e67499a5e694a5da65c4e9.png"\n'
            '    TextureTranslucency "materials/df_v24/t/glass_alpha_5c16_v29.png"\n'
            '    TextureNormal "materials/df_v24/t/normal.png"\n'
            '    TextureRoughness "materials/df_v24/t/glass_rough_5c16_v29.png"\n'
            '    TextureMetalness "materials/df_v24/t/black.png"\n'
            '    TextureAmbientOcclusion "materials/df_v24/t/white.png"\n'
            '    SystemAttributes\n'
            '    {\n'
            '        PhysicsSurfaceProperties "glass"\n'
            '    }\n'
            '}\n'
        ),
    }

    vmat_paths = []
    for name, body in sorted(vmats.items()):
        p = MAT_DIR / name
        p.write_text(body, encoding="utf-8")
        vmat_paths.append(p)

    rc = subprocess.run(
        [str(RC_EXE), "-game", str(G), "-nop4", "-fshallow", "-outroot", str(R / "game"), "-i"] + [str(p) for p in vmat_paths],
        cwd=R, env=env, capture_output=True, text=True, timeout=300,
    )
    if rc.returncode != 0:
        print(rc.stdout[-1500:], rc.stderr[-1000:])
        sys.exit(rc.returncode)
    for p in vmat_paths:
        comp = G / "materials" / "df_v24" / (p.name + "_c")
        assert comp.is_file(), f"Missing compiled glass vmat_c: {comp}"
    print(f"  Compiled {len(vmat_paths)} glass .vmat -> .vmat_c (+ .vtex_c) OK!", flush=True)
    return [p.name + "_c" for p in vmat_paths]


def read_vpk_index(vpk_path: Path):
    def rc(f):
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
            ext = rc(f)
            if not ext:
                break
            while True:
                path = rc(f)
                if not path:
                    break
                while True:
                    name = rc(f)
                    if not name:
                        break
                    crc, psz, aidx, off, elen, term = struct.unpack("<IHHIIH", f.read(18))
                    pl = f.read(psz) if psz else b""
                    full = (f"{path}/{name}.{ext}" if path != " " else f"{name}.{ext}").lower().replace("\\", "/")
                    entries[full] = (aidx, data_start + off, elen, pl)
    return entries


def build_emissive_materials():
    print("=== STEP 2b: Calibrate out-of-bounds df_v24 emissive VMATs ===", flush=True)
    for tname in ("rough.png", "black.png"):
        ensure_tex(tname)
    assert BASE_VPK.is_file(), f"Missing BASE_VPK: {BASE_VPK}"
    entries = read_vpk_index(BASE_VPK)

    tmp_root = R / "env" / "_emissive_extract"
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    tmp_root.mkdir(parents=True)

    cands = []
    with open(BASE_VPK, "rb") as f:
        for k, (_, off, ln, pl) in sorted(entries.items()):
            if k.startswith("materials/df_v24/") and k.endswith(".vmat_c"):
                f.seek(off)
                d = pl + f.read(ln)
                if b"SelfIllum" in d:
                    p = tmp_root / Path(k).name
                    p.write_bytes(d)
                    cands.append((k, p))

    def inspect_vmat(item):
        k, p = item
        r = subprocess.run([str(S2V_CLI), "-i", str(p), "--vpk_decompile", "-b", "DATA"], capture_output=True, text=True)
        txt = r.stdout
        m_si = re.search(r'm_name = "F_SELF_ILLUM"\s*m_nValue = (\d+)', txt)
        if not m_si or int(m_si.group(1)) != 1:
            return None
        m_sc = re.search(r'm_name = "g_flSelfIllumScale"\s*m_flValue = ([0-9.-]+)', txt)
        m_br = re.search(r'm_name = "g_flSelfIllumBrightness"\s*m_flValue = ([0-9.-]+)', txt)
        sc = float(m_sc.group(1)) if m_sc else None
        br = float(m_br.group(1)) if m_br else None
        if not ((sc is not None and abs(sc - 1.0) > 1e-4) or (br is not None and (br < 0.25 or br > 2.80))):
            return None
        m_tint = re.search(r'm_name = "g_vSelfIllumTint"\s*m_value = \[\s*([^\]]+)\]', txt)
        m_ctint = re.search(r'm_name = "g_vColorTint"\s*m_value = \[\s*([^\]]+)\]', txt)
        ints = {m.group(1): int(m.group(2)) for m in re.finditer(r'm_name = "(F_[^"]+|g_b[^"]+)"\s*m_nValue = (\d+)', txt)}
        texs = {m.group(1): m.group(2) for m in re.finditer(r'm_name = "(g_t[^"]+)"\s*m_pValue = resource:"([^"]+)"', txt)}
        return {
            "key": k,
            "scale": sc,
            "brightness": br,
            "tint": m_tint.group(1).strip() if m_tint else "1.0, 1.0, 1.0, 0.0",
            "color_tint": m_ctint.group(1).strip() if m_ctint else "1.0, 1.0, 1.0, 0.0",
            "ints": ints,
            "texs": texs,
        }

    with ThreadPoolExecutor(max_workers=8) as ex:
        bad = [x for x in ex.map(inspect_vmat, cands) if x is not None]
    print(f"  Found {len(bad)} out-of-bounds df_v24 emissive VMATs to calibrate", flush=True)

    # Extract & decompile needed .vtex_c -> .png
    vtex_needed = sorted({tv + "_c" for x in bad for tv in x["texs"].values()})
    vtex_tasks = []
    with open(BASE_VPK, "rb") as f:
        for vc in vtex_needed:
            assert vc in entries, f"Missing vtex in BASE_VPK: {vc}"
            png_rel = re.sub(r"_(png|tga|psd|tif|jpg)_[0-9a-f]{8}\.vtex_c$", ".png", vc)
            if not png_rel.endswith(".png"):
                png_rel = vc[:-len(".vtex_c")] + ".png"
            dst_png = C / png_rel
            if dst_png.is_file():
                continue
            dst_png.parent.mkdir(parents=True, exist_ok=True)
            _, off, ln, pl = entries[vc]
            f.seek(off)
            tmp_vc = tmp_root / Path(vc).name
            tmp_vc.write_bytes(pl + f.read(ln))
            vtex_tasks.append((tmp_vc, dst_png))

    def decompile_vtex(pair):
        src_vc, dst_png = pair
        out_dir = tmp_root / ("out_" + src_vc.stem)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / (src_vc.stem + ".png")
        r = subprocess.run([str(S2V_CLI), "-i", str(src_vc), "--vpk_decompile", "-o", str(out_file)], capture_output=True, text=True)
        dumped = out_file
        assert r.returncode == 0 and dumped.is_file(), f"Failed vtex decompile {src_vc}: {r.stdout} {r.stderr}"
        shutil.move(str(dumped), str(dst_png))

    if vtex_tasks:
        print(f"  Decompiling {len(vtex_tasks)} .vtex_c -> .png...", flush=True)
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(decompile_vtex, vtex_tasks))

    def vtex_to_png_rel(vtex_path: str) -> str:
        s = re.sub(r"_(png|tga|psd|tif|jpg)_[0-9a-f]{8}\.vtex$", ".png", vtex_path)
        return s if s.endswith(".png") else (vtex_path[:-len(".vtex")] + ".png")

    def vec_fmt(s: str) -> str:
        vals = [float(v.strip()) for v in s.split(",")[:3]]
        while len(vals) < 3:
            vals.append(1.0)
        return f"[{vals[0]:.6f} {vals[1]:.6f} {vals[2]:.6f} 0.000000]"

    vmat_paths = []
    for x in bad:
        name = Path(x["key"]).name[:-2]  # *.vmat
        sc = x["scale"] if x["scale"] is not None else 1.0
        br = x["brightness"] if x["brightness"] is not None else 1.0
        if br < 0.25:
            br = max(0.25, sc)
        else:
            br = br * sc
        br_clamped = max(0.25, min(2.80, br))
        met = 1 if x["ints"].get("F_METALNESS_TEXTURE", 0) else 0
        body = (
            'Layer0\n'
            '{\n'
            '    shader "csgo_complex.vfx"\n'
            '    F_PAINT_VERTEX_COLORS 0\n'
            '    F_ALPHA_TEST 0\n'
            '    F_TRANSLUCENT 0\n'
            f'    F_METALNESS_TEXTURE {met}\n'
            '    F_SELF_ILLUM 1\n'
            f'    g_vColorTint "{vec_fmt(x["color_tint"])}"\n'
            f'    g_vSelfIllumTint "{vec_fmt(x["tint"])}"\n'
            '    g_flSelfIllumAlbedoFactor "1.000000"\n'
            '    g_flSelfIllumScale "1.000000"\n'
            f'    g_flSelfIllumBrightness "{br_clamped:.6f}"\n'
            f'    TextureColor "{vtex_to_png_rel(x["texs"]["g_tColor"])}"\n'
            f'    TextureNormal "{vtex_to_png_rel(x["texs"]["g_tNormal"])}"\n'
            '    TextureRoughness "materials/df_v24/t/rough.png"\n'
            '    TextureMetalness "materials/df_v24/t/black.png"\n'
            f'    TextureAmbientOcclusion "{vtex_to_png_rel(x["texs"]["g_tAmbientOcclusion"])}"\n'
            f'    TextureSelfIllumMask "{vtex_to_png_rel(x["texs"]["g_tSelfIllumMask"])}"\n'
            '}\n'
        )
        vp = MAT_DIR / name
        vp.write_text(body, encoding="utf-8")
        vmat_paths.append(vp)

    # Compile in chunks of 40 so command line stays compact
    for i in range(0, len(vmat_paths), 40):
        chunk = vmat_paths[i : i + 40]
        rc = subprocess.run(
            [str(RC_EXE), "-game", str(G), "-nop4", "-fshallow", "-outroot", str(R / "game"), "-i"] + [str(p) for p in chunk],
            cwd=R, env=env, capture_output=True, text=True, timeout=300,
        )
        if rc.returncode != 0:
            print(rc.stdout[-1500:], rc.stderr[-1000:])
            sys.exit(rc.returncode)
    for p in vmat_paths:
        comp = G / "materials" / "df_v24" / (p.name + "_c")
        assert comp.is_file(), f"Missing compiled emissive vmat_c: {comp}"
    shutil.rmtree(tmp_root, ignore_errors=True)
    print(f"  Compiled {len(vmat_paths)} calibrated emissive .vmat -> .vmat_c OK!", flush=True)
    return [p.name + "_c" for p in vmat_paths]


def build_vpost(compile_assets: bool = True):
    print("=== STEP 3: Build & compile spaceport_postprocess.vpost ===", flush=True)
    vpost_src = C / "lighting" / "postprocessing" / "spaceport_postprocess.vpost"
    vpost_src.parent.mkdir(parents=True, exist_ok=True)
    vpost_src.write_text(
        '<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->\n'
        '{\n'
        '\t_class = "CPostProcessData"\n'
        '\tm_layers =\n'
        '\t[\n'
        '\t\t{\n'
        '\t\t\t_class = "CToneMappingLayer"\n'
        '\t\t\tm_name = "Tone Mapping"\n'
        '\t\t\tm_nOpacityPercent = 100\n'
        '\t\t\tm_bVisible = true\n'
        '\t\t\tm_pLayerMask = null\n'
        '\t\t\tm_params =\n'
        '\t\t\t{\n'
        '\t\t\t\tm_flExposureBias = 0.0\n'
        '\t\t\t\tm_flShoulderStrength = 0.15\n'
        '\t\t\t\tm_flLinearStrength = 0.5\n'
        '\t\t\t\tm_flLinearAngle = 0.1\n'
        '\t\t\t\tm_flToeStrength = 0.18\n'
        '\t\t\t\tm_flToeNum = 0.02\n'
        '\t\t\t\tm_flToeDenom = 0.3\n'
        '\t\t\t\tm_flWhitePoint = 3.8\n'
        '\t\t\t\tm_flLuminanceSource = 0.0\n'
        '\t\t\t\tm_flExposureBiasShadows = 0.25\n'
        '\t\t\t\tm_flExposureBiasHighlights = 0.0\n'
        '\t\t\t\tm_flMinShadowLum = 0.0\n'
        '\t\t\t\tm_flMaxShadowLum = 0.5\n'
        '\t\t\t\tm_flMinHighlightLum = 2.0\n'
        '\t\t\t\tm_flMaxHighlightLum = 8.0\n'
        '\t\t\t}\n'
        '\t\t},\n'
        '\t\t{\n'
        '\t\t\t_class = "CBloomLayer"\n'
        '\t\t\tm_name = "Bloom"\n'
        '\t\t\tm_nOpacityPercent = 100\n'
        '\t\t\tm_bVisible = true\n'
        '\t\t\tm_pLayerMask = null\n'
        '\t\t\tm_params =\n'
        '\t\t\t{\n'
        '\t\t\t\tm_blendMode = "BLOOM_BLEND_SCREEN"\n'
        '\t\t\t\tm_flBloomStrength = 0.03\n'
        '\t\t\t\tm_flScreenBloomStrength = 0.03\n'
        '\t\t\t\tm_flBlurBloomStrength = 0.0\n'
        '\t\t\t\tm_flBloomThreshold = 1.15\n'
        '\t\t\t\tm_flBloomThresholdWidth = 1.5\n'
        '\t\t\t\tm_flSkyboxBloomStrength = 0.5\n'
        '\t\t\t\tm_flBloomStartValue = 1.0\n'
        '\t\t\t\tm_flComputeBloomStrength = 0.03\n'
        '\t\t\t\tm_flComputeBloomThreshold = 1.15\n'
        '\t\t\t\tm_flComputeBloomRadius = 0.6\n'
        '\t\t\t\tm_flBlurWeight =\n'
        '\t\t\t\t[\n'
        '\t\t\t\t\t0.2, 0.2, 0.2, 0.2,\n'
        '\t\t\t\t\t0.2,\n'
        '\t\t\t\t]\n'
        '\t\t\t\tm_vBlurTint =\n'
        '\t\t\t\t[\n'
        '\t\t\t\t\t[ 1.0, 1.0, 1.0 ],\n'
        '\t\t\t\t\t[ 1.0, 1.0, 1.0 ],\n'
        '\t\t\t\t\t[ 1.0, 1.0, 1.0 ],\n'
        '\t\t\t\t\t[ 1.0, 1.0, 1.0 ],\n'
        '\t\t\t\t\t[ 1.0, 1.0, 1.0 ],\n'
        '\t\t\t\t]\n'
        '\t\t\t}\n'
        '\t\t},\n'
        '\t]\n'
        '}\n',
        encoding="utf-8",
    )
    if not compile_assets:
        print(f"  Wrote {vpost_src} (--no-compile: skipping resourcecompiler.exe)", flush=True)
        return
    rc = subprocess.run(
        [str(RC_EXE), "-i", str(vpost_src), "-game", str(G), "-nop4", "-fshallow", "-outroot", str(R / "game")],
        cwd=R, env=env, capture_output=True, text=True, timeout=180,
    )
    if rc.returncode != 0:
        print(rc.stdout[-1500:], rc.stderr[-1000:])
        sys.exit(rc.returncode)
    comp = G / "lighting" / "postprocessing" / "spaceport_postprocess.vpost_c"
    assert comp.is_file(), f"Missing {comp}"
    print(f"  Compiled {comp.name} ({comp.stat().st_size:,} bytes)", flush=True)


if __name__ == "__main__":
    no_compile = "--no-compile" in sys.argv
    if no_compile:
        build_vpost(compile_assets=False)
        print("VPOST_SOURCE_WRITTEN_NO_COMPILE_OK", flush=True)
        sys.exit(0)
    build_planter_ground_fix()
    glass_list = build_glass_materials()
    emissive_list = build_emissive_materials()
    fixed_all = sorted(set(glass_list + ["mat_c4943c92106aaa6a.vmat_c", "sp_planter_sand_solid.vmat_c"] + emissive_list))
    manifest_p = R / "light_export" / "fixed_v24_vmats.json"
    manifest_p.write_text(json.dumps(fixed_all, indent=2), encoding="utf-8")
    print(f"  Wrote {manifest_p} ({len(fixed_all)} vmat_c entries)", flush=True)
    build_vpost(compile_assets=True)
    print("ALL_SPACEPORT_ASSETS_BUILT_OK", flush=True)
