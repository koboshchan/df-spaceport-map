import json
import math
import os
import shutil
import struct
import subprocess
from pathlib import Path
import numpy as np
from PIL import Image

GLB_PATH = Path(r"F:\dfcs\df-spaceport-single-20261201\lever_export\out\props_collect_dagger_941_3P.glb")
TEX_SRC = Path(r"F:\dfcs\df-spaceport-single-20261201\lever_export\out")
ADDON_NAME = "lever_build"
CONTENT_ROOT = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\content\csgo_addons") / ADDON_NAME
GAME_ROOT = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\csgo_addons") / ADDON_NAME
RC_EXE = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourcecompiler.exe")
WORK_OUT = Path(r"F:\dfcs\df-spaceport-single-20261201\lever_compiled")

SCALE = 36.0  # 1.0 glTF meter = 100 UE cm * 0.36 UE_SCALE = 36.0 CS2 units


def read_glb(path: Path):
    with open(path, "rb") as f:
        magic, ver, total_len = struct.unpack("<III", f.read(12))
        assert magic == 0x46546C67
        clen, ctype = struct.unpack("<II", f.read(8))
        j = json.loads(f.read(clen).decode("utf-8"))
        blen, btype = struct.unpack("<II", f.read(8))
        buf = f.read(blen)
    return j, buf


def read_accessor(j, buf, idx):
    acc = j["accessors"][idx]
    bv = j["bufferViews"][acc["bufferView"]]
    off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    cnt = acc["count"]
    dt_map = {
        5120: np.int8,
        5121: np.uint8,
        5122: np.int16,
        5123: np.uint16,
        5125: np.uint32,
        5126: np.float32,
    }
    comp_map = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
    dt = dt_map[acc["componentType"]]
    c = comp_map[acc["type"]]
    item_sz = np.dtype(dt).itemsize * c
    stride = bv.get("byteStride", item_sz)
    raw = np.frombuffer(buf[off : off + stride * cnt], dtype=np.uint8).reshape(cnt, stride)
    arr = np.frombuffer(raw[:, :item_sz].tobytes(), dtype=dt)
    return arr.reshape(cnt, c) if c > 1 else arr


def gltf_to_cs2_vec(v):
    # Pure rotation (det = +1): glTF (X=right, Y=up, Z=front) -> CS2 (X=front, Y=right/box-left, Z=up)
    return np.array([v[2], v[0], v[1]], dtype=np.float64)


def mat3_to_euler_xyz(R):
    # SMD uses extrinsic XYZ = intrinsic ZYX: R = Rz(rz) @ Ry(ry) @ Rx(rx)
    sy = -R[2, 0]
    sy = max(-1.0, min(1.0, sy))
    ry = math.asin(sy)
    if abs(abs(sy) - 1.0) < 1e-6:
        rx = math.atan2(-R[1, 2], R[1, 1])
        rz = 0.0
    else:
        rx = math.atan2(R[2, 1], R[2, 2])
        rz = math.atan2(R[1, 0], R[0, 0])
    return (rx, ry, rz)


def rot_axis(axis, angle):
    axis = np.asarray(axis, dtype=np.float64)
    axis = axis / np.linalg.norm(axis)
    c, s = math.cos(angle), math.sin(angle)
    t = 1.0 - c
    x, y, z = axis
    return np.array([
        [t*x*x + c,   t*x*y - s*z, t*x*z + s*y],
        [t*x*y + s*z, t*y*y + c,   t*y*z - s*x],
        [t*x*z - s*y, t*y*z + s*x, t*z*z + c  ],
    ], dtype=np.float64)


def smoothstep(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def build_materials_and_textures():
    mat_dir = CONTENT_ROOT / "materials" / "models" / "props" / "df_extract_lever"
    tex_dir = mat_dir / "t"
    tex_dir.mkdir(parents=True, exist_ok=True)

    # Neutral helper textures
    Image.new("RGB", (4, 4), (128, 128, 128)).save(tex_dir / "rough_med.png")
    Image.new("RGB", (4, 4), (40, 40, 40)).save(tex_dir / "rough_glass.png")
    Image.new("RGB", (4, 4), (110, 110, 110)).save(tex_dir / "metal_med.png")
    Image.new("RGB", (4, 4), (20, 20, 20)).save(tex_dir / "metal_low.png")
    Image.new("RGB", (4, 4), (255, 255, 255)).save(tex_dir / "white.png")
    Image.new("RGB", (4, 4), (128, 128, 255)).save(tex_dir / "normal_flat.png")

    def copy_tex(src_name, dst_name, flip_green=False):
        img = Image.open(TEX_SRC / src_name).convert("RGBA")
        if flip_green:
            arr = np.array(img)
            arr[:, :, 1] = 255 - arr[:, :, 1]
            img = Image.fromarray(arr)
        img.convert("RGB").save(tex_dir / dst_name)
        return img

    # Slot 0: props_collect_dagger_941_01 (main breaker box body, switches, red/green LEDs)
    copy_tex("T_VMGen_BaseColorMap_5cac7f0945e814dfed64b25968acf6f9.png", "m01_color.png")
    copy_tex("T_VMGen_NRMMap_43490956785466951b88b311c97e0810.png", "m01_normal.png")
    copy_tex("T_VMGen_EmissiveMap_16e8f23e95d916f949c024dde77eb972.png", "m01_emissive.png")

    # Slot 1: props_collect_dagger_941_02 (cabinet frame + door frame)
    copy_tex("T_VMGen_BaseColorMap_f34f23d66002b016baaf76aad3dea1cc.png", "m02_color.png")
    copy_tex("T_VMGen_NRMMap_7692be4111327c04a673e15cbf7ea614.png", "m02_normal.png")

    # Slot 2: props_collect_dagger_941_04 (top illuminated screen/readout)
    copy_tex("props_collect_dagger_941_03_E.png", "m04_color.png")
    copy_tex("props_collect_dagger_941_03_E.png", "m04_emissive.png")

    # Slot 3: props_collect_dagger_941_G (cabinet door glass pane)
    g_rgba = copy_tex("T_VMGen_BaseColorMap_f82c8e54c2a53cef9b12c4ca5e94453c.png", "mg_color.png")
    copy_tex("T_VMGen_NRMMap_720926586738e51cedad30b22151ffbd.png", "mg_normal.png")
    # Glass alpha: semi-transparent tinted pane (alpha ~ 90/255)
    g_arr = np.array(g_rgba)
    alpha_ch = g_arr[:, :, 3]
    if alpha_ch.min() > 240:
        alpha_img = Image.new("L", g_rgba.size, 88)
    else:
        alpha_img = Image.fromarray(np.clip(alpha_ch, 50, 140).astype(np.uint8))
    alpha_img.save(tex_dir / "mg_alpha.png")

    base_rel = "materials/models/props/df_extract_lever/t"

    (mat_dir / "props_collect_dagger_941_01.vmat").write_text(f"""Layer0
{{
    shader "csgo_complex.vfx"
    F_PAINT_VERTEX_COLORS 0
    F_ALPHA_TEST 0
    F_TRANSLUCENT 0
    F_METALNESS_TEXTURE 1
    F_SELF_ILLUM 1
    g_flSelfIllumScale "2.2"
    g_vSelfIllumTint "[1.0 1.0 1.0 1.0]"
    TextureColor "{base_rel}/m01_color.png"
    TextureNormal "{base_rel}/m01_normal.png"
    TextureRoughness "{base_rel}/rough_med.png"
    TextureMetalness "{base_rel}/metal_med.png"
    TextureAmbientOcclusion "{base_rel}/white.png"
    TextureSelfIllumMask "{base_rel}/m01_emissive.png"
}}
""", encoding="utf-8")

    (mat_dir / "props_collect_dagger_941_02.vmat").write_text(f"""Layer0
{{
    shader "csgo_complex.vfx"
    F_PAINT_VERTEX_COLORS 0
    F_ALPHA_TEST 0
    F_TRANSLUCENT 0
    F_METALNESS_TEXTURE 1
    TextureColor "{base_rel}/m02_color.png"
    TextureNormal "{base_rel}/m02_normal.png"
    TextureRoughness "{base_rel}/rough_med.png"
    TextureMetalness "{base_rel}/metal_med.png"
    TextureAmbientOcclusion "{base_rel}/white.png"
}}
""", encoding="utf-8")

    (mat_dir / "props_collect_dagger_941_04.vmat").write_text(f"""Layer0
{{
    shader "csgo_complex.vfx"
    F_PAINT_VERTEX_COLORS 0
    F_ALPHA_TEST 0
    F_TRANSLUCENT 0
    F_METALNESS_TEXTURE 0
    F_SELF_ILLUM 1
    g_flSelfIllumScale "3.0"
    g_vSelfIllumTint "[1.0 1.0 1.0 1.0]"
    TextureColor "{base_rel}/m04_color.png"
    TextureNormal "{base_rel}/normal_flat.png"
    TextureRoughness "{base_rel}/rough_glass.png"
    TextureAmbientOcclusion "{base_rel}/white.png"
    TextureSelfIllumMask "{base_rel}/m04_emissive.png"
}}
""", encoding="utf-8")

    (mat_dir / "props_collect_dagger_941_G.vmat").write_text(f"""Layer0
{{
    shader "csgo_complex.vfx"
    F_PAINT_VERTEX_COLORS 0
    F_ALPHA_TEST 0
    F_TRANSLUCENT 1
    F_RENDER_BACKFACES 1
    F_METALNESS_TEXTURE 1
    TextureColor "{base_rel}/mg_color.png"
    TextureNormal "{base_rel}/mg_normal.png"
    TextureRoughness "{base_rel}/rough_glass.png"
    TextureMetalness "{base_rel}/metal_low.png"
    TextureAmbientOcclusion "{base_rel}/white.png"
    TextureTranslucency "{base_rel}/mg_alpha.png"
}}
""", encoding="utf-8")


def build_smd_and_vmdl():
    j, buf = read_glb(GLB_PATH)
    model_dir = CONTENT_ROOT / "models" / "props"
    model_dir.mkdir(parents=True, exist_ok=True)

    skin = j["skins"][0]
    joint_node_ids = skin["joints"]
    bone_names = [j["nodes"][nid]["name"] for nid in joint_node_ids]
    # Root is index 0; all other 10 bones are direct children of Root (index 0)
    bone_parents = [-1] + [0] * (len(bone_names) - 1)

    # Extract rest bone origins in CS2 space directly from glTF node translations!
    # In our glTF, Root is at (0,0,0) and all child bones sit directly under Root.
    # Let's keep every child bone's rest orientation as IDENTITY in CS2 space so animations
    # are crystal-clear pure rotations around CS2 axes (Y axis = horizontal hinge across breaker box)!
    # Wait: in SMD, mesh vertices are in world/bind space! When a bone's rest rotation is identity
    # and its rest position is the hinge pivot P, rotating the bone by angle theta around Y rotates
    # all vertices weighted to that bone by theta around P! That's 100% exact and avoids any quaternion mismatch.
    rest_pos = []
    for idx, nid in enumerate(joint_node_ids):
        t = j["nodes"][nid].get("translation", [0.0, 0.0, 0.0])
        if idx == 0:
            p = np.array([0.0, 0.0, 0.0], dtype=np.float64)
        else:
            p = gltf_to_cs2_vec(t) * SCALE
        rest_pos.append(p)

    # Write reference SMD
    ref_lines = ["version 1", "nodes"]
    for i, name in enumerate(bone_names):
        ref_lines.append(f'{i} "{name}" {bone_parents[i]}')
    ref_lines.append("end")
    ref_lines.append("skeleton")
    ref_lines.append("time 0")
    for i, p in enumerate(rest_pos):
        ref_lines.append(f"{i} {p[0]:.6f} {p[1]:.6f} {p[2]:.6f} 0.000000 0.000000 0.000000")
    ref_lines.append("end")
    ref_lines.append("triangles")

    mats = [m["name"] for m in j["materials"]]
    tri_count = 0
    for pr in j["meshes"][0]["primitives"]:
        mat_name = mats[pr["material"]]
        pos = read_accessor(j, buf, pr["attributes"]["POSITION"])
        nrm = read_accessor(j, buf, pr["attributes"]["NORMAL"])
        uv = read_accessor(j, buf, pr["attributes"]["TEXCOORD_0"])
        j0 = read_accessor(j, buf, pr["attributes"]["JOINTS_0"])
        w0 = read_accessor(j, buf, pr["attributes"]["WEIGHTS_0"])
        indices = read_accessor(j, buf, pr["indices"]).astype(np.int64)

        for t_i in range(0, len(indices), 3):
            ref_lines.append(mat_name)
            for k in range(3):
                vi = int(indices[t_i + k])
                p_cs2 = gltf_to_cs2_vec(pos[vi]) * SCALE
                n_cs2 = gltf_to_cs2_vec(nrm[vi])
                n_len = np.linalg.norm(n_cs2)
                if n_len > 1e-8:
                    n_cs2 = n_cs2 / n_len
                u = float(uv[vi][0])
                v = 1.0 - float(uv[vi][1])  # SMD UV v-origin is bottom-left
                # Collect non-zero weights
                links = []
                for bi in range(4):
                    w = float(w0[vi][bi])
                    if w > 1e-5:
                        links.append((int(j0[vi][bi]), w))
                if not links:
                    links = [(0, 1.0)]
                wsum = sum(w for _, w in links)
                links = [(b, w / wsum) for b, w in links]
                parent_b = links[0][0]
                link_str = " ".join(f"{b} {w:.6f}" for b, w in links)
                ref_lines.append(
                    f"{parent_b} {p_cs2[0]:.6f} {p_cs2[1]:.6f} {p_cs2[2]:.6f} "
                    f"{n_cs2[0]:.6f} {n_cs2[1]:.6f} {n_cs2[2]:.6f} "
                    f"{u:.6f} {v:.6f} {len(links)} {link_str}"
                )
            tri_count += 1

    ref_lines.append("end")
    (model_dir / "df_extract_lever_ref.smd").write_text("\n".join(ref_lines) + "\n", encoding="utf-8")
    print(f"Wrote df_extract_lever_ref.smd ({tri_count} triangles, {len(bone_names)} bones)")

    # Helper to write animation SMD
    # Bone indices:
    # 0=Root, 1=Bone003 (sw1), 2=Bone005 (sw2), 3=Bone007 (sw3), 4=Bone009 (main lever)
    # 5=Bone013 (led1 front), 6=Bone014 (led2 front), 7=Bone015 (led3 front)
    # 8=Bone016 (led1 back),  9=Bone017 (led2 back),  10=Bone018 (led3 back)
    led_dx = rest_pos[5][0] - rest_pos[8][0]  # ~ +6.6 CS2 units along +X (front - back)

    def frame_pose(s1, s2, s3, main_t):
        # Rotating around +Y by positive angle in right-handed CS2 (X=front, Y=right, Z=up):
        # Vector (dx>0, 0, dz>0) rotated +theta around +Y moves (+Z toward +X) and (+X toward -Z), i.e., PULLS DOWNWARD!
        # Verify: Ry(+theta) * [1, 0, 0]^T = [cos t, 0, -sin t]^T (front tip goes DOWN!).
        # Ry(+theta) * [0, 0, 1]^T = [sin t, 0, cos t]^T (top goes FORWARD!).
        # YES! Positive rotation around +Y pulls a handle/switch from UP/FRONT straight DOWN!
        poses = []
        for i in range(len(bone_names)):
            p = rest_pos[i].copy()
            rx, ry, rz = 0.0, 0.0, 0.0
            if i == 1:
                ry = math.radians(105.0) * s1
            elif i == 2:
                ry = math.radians(105.0) * s2
            elif i == 3:
                ry = math.radians(105.0) * s3
            elif i == 4:
                # Main heavy breaker handle at top-left pulls down 115 deg
                ry = math.radians(115.0) * main_t
            elif i == 5 and s1 > 0.5:
                p[0] -= led_dx  # hide front OFF LED inside box
            elif i == 8 and s1 > 0.5:
                p[0] += led_dx  # show back ON LED at front
            elif i == 6 and s2 > 0.5:
                p[0] -= led_dx
            elif i == 9 and s2 > 0.5:
                p[0] += led_dx
            elif i == 7 and s3 > 0.5:
                p[0] -= led_dx
            elif i == 10 and s3 > 0.5:
                p[0] += led_dx
            poses.append((p, (rx, ry, rz)))
        return poses

    def write_anim(filename, frames_list):
        lines = ["version 1", "nodes"]
        for i, name in enumerate(bone_names):
            lines.append(f'{i} "{name}" {bone_parents[i]}')
        lines.append("end")
        lines.append("skeleton")
        for fi, poses in enumerate(frames_list):
            lines.append(f"time {fi}")
            for bi, (p, (rx, ry, rz)) in enumerate(poses):
                lines.append(f"{bi} {p[0]:.6f} {p[1]:.6f} {p[2]:.6f} {rx:.6f} {ry:.6f} {rz:.6f}")
        lines.append("end")
        (model_dir / filename).write_text("\n".join(lines) + "\n", encoding="utf-8")

    write_anim("df_extract_lever_idle_up.smd", [frame_pose(0.0, 0.0, 0.0, 0.0), frame_pose(0.0, 0.0, 0.0, 0.0)])
    write_anim("df_extract_lever_idle_down.smd", [frame_pose(1.0, 1.0, 1.0, 1.0), frame_pose(1.0, 1.0, 1.0, 1.0)])

    # 96-frame (30fps = 3.17s) pull_down matching Delta Force props_collect_dagger_941_Close
    pull_frames = []
    for f in range(96):
        s1 = smoothstep((f - 8) / 14.0)
        s2 = smoothstep((f - 24) / 14.0)
        s3 = smoothstep((f - 40) / 14.0)
        mt = smoothstep((f - 58) / 28.0)
        pull_frames.append(frame_pose(s1, s2, s3, mt))
    write_anim("df_extract_lever_pull_down.smd", pull_frames)
    print("Wrote idle_up, pull_down (96f @ 30fps), and idle_down SMDs")

    # Write VMDL
    mat_base = "materials/models/props/df_extract_lever"
    vmdl_text = f'''<!-- kv3 encoding:text:version{{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d}} format:modeldoc36:version{{972dada4-b828-45a4-bb93-7795cf0585da}} -->
{{
	rootNode =
	{{
		_class = "RootNode"
		children =
		[
			{{
				_class = "MaterialGroupList"
				children =
				[
					{{
						_class = "DefaultMaterialGroup"
						remaps =
						[
							{{
								from = "props_collect_dagger_941_01.vmat"
								to = "{mat_base}/props_collect_dagger_941_01.vmat"
							}},
							{{
								from = "props_collect_dagger_941_02.vmat"
								to = "{mat_base}/props_collect_dagger_941_02.vmat"
							}},
							{{
								from = "props_collect_dagger_941_04.vmat"
								to = "{mat_base}/props_collect_dagger_941_04.vmat"
							}},
							{{
								from = "props_collect_dagger_941_G.vmat"
								to = "{mat_base}/props_collect_dagger_941_G.vmat"
							}},
						]
						use_global_default = false
						global_default_material = ""
					}},
				]
			}},
			{{
				_class = "RenderMeshList"
				children =
				[
					{{
						_class = "RenderMeshFile"
						name = "df_extract_lever"
						filename = "models/props/df_extract_lever_ref.smd"
						import_scale = 1.0
						import_filter =
						{{
							exclude_by_default = false
							exception_list = [  ]
						}}
					}},
				]
			}},
			{{
				_class = "PhysicsShapeList"
				children =
				[
					{{
						_class = "PhysicsShapeBox"
						parent_bone = "Root"
						surface_prop = "metal"
						collision_prop = "default"
						origin = [ -4.0, 0.0, 18.0 ]
						angles = [ 0.0, 0.0, 0.0 ]
						dimensions = [ 12.0, 22.0, 36.0 ]
					}},
				]
				leave_body_collision_unmodified = false
			}},
			{{
				_class = "AnimationList"
				children =
				[
					{{
						_class = "AnimFile"
						name = "idle_up"
						activity_name = "ACT_IDLE"
						activity_weight = 1
						weight_list_name = ""
						fade_in_time = 0.0
						fade_out_time = 0.0
						looping = true
						delta = false
						worldSpace = false
						hidden = false
						anim_markup_ordered = false
						disable_compression = false
						source_filename = "models/props/df_extract_lever_idle_up.smd"
						start_frame = -1
						end_frame = -1
						framerate = 30.0
						reverse = false
					}},
					{{
						_class = "AnimFile"
						name = "pull_down"
						activity_name = ""
						activity_weight = 1
						weight_list_name = ""
						fade_in_time = 0.1
						fade_out_time = 0.1
						looping = false
						delta = false
						worldSpace = false
						hidden = false
						anim_markup_ordered = false
						disable_compression = false
						source_filename = "models/props/df_extract_lever_pull_down.smd"
						start_frame = -1
						end_frame = -1
						framerate = 30.0
						reverse = false
					}},
					{{
						_class = "AnimFile"
						name = "idle_down"
						activity_name = ""
						activity_weight = 1
						weight_list_name = ""
						fade_in_time = 0.0
						fade_out_time = 0.0
						looping = true
						delta = false
						worldSpace = false
						hidden = false
						anim_markup_ordered = false
						disable_compression = false
						source_filename = "models/props/df_extract_lever_idle_down.smd"
						start_frame = -1
						end_frame = -1
						framerate = 30.0
						reverse = false
					}},
				]
				default_root_bone_name = ""
			}},
		]
		model_archetype = "animated_model"
		primary_associated_entity = "prop_dynamic"
		anim_graph_name = ""
		document_sub_type = "ModelDocSubType_None"
	}}
}}
'''
    (model_dir / "df_extract_lever.vmdl").write_text(vmdl_text, encoding="utf-8")


def compile_assets():
    if GAME_ROOT.exists():
        shutil.rmtree(GAME_ROOT)
    GAME_ROOT.mkdir(parents=True, exist_ok=True)
    # Compile materials first, then model
    vmat_glob = str(CONTENT_ROOT / "materials" / "models" / "props" / "df_extract_lever" / "*.vmat")
    vmdl_path = str(CONTENT_ROOT / "models" / "props" / "df_extract_lever.vmdl")
    for target in [vmat_glob, vmdl_path]:
        cmd = [str(RC_EXE), "-f", "-i", target]
        print("Running:", " ".join(cmd))
        res = subprocess.run(cmd, capture_output=True, text=True)
        print(res.stdout[-1500:])
        if res.stderr:
            print("STDERR:", res.stderr[-1000:])
        if res.returncode != 0:
            raise RuntimeError(f"resourcecompiler failed ({res.returncode}) on {target}")

    if WORK_OUT.exists():
        shutil.rmtree(WORK_OUT)
    WORK_OUT.mkdir(parents=True, exist_ok=True)
    compiled = []
    for p in GAME_ROOT.rglob("*"):
        if p.is_file() and p.suffix.endswith("_c"):
            rel = p.relative_to(GAME_ROOT)
            dst = WORK_OUT / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)
            compiled.append((str(rel).replace("\\", "/"), p.stat().st_size))
    print("\nCompiled Source 2 lever assets:")
    for rel, sz in sorted(compiled):
        print(f"  {rel} ({sz:,} bytes)")


if __name__ == "__main__":
    if CONTENT_ROOT.exists():
        shutil.rmtree(CONTENT_ROOT)
    CONTENT_ROOT.mkdir(parents=True, exist_ok=True)
    build_materials_and_textures()
    build_smd_and_vmdl()
    compile_assets()
