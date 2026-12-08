import os, sys, re, json, math, shutil, hashlib, subprocess, collections
from pathlib import Path
from PIL import Image, ImageDraw
import numpy as np

WORK = Path(r"F:\dfcs\df-red-reexport-20261201")
CONTENT = WORK / "content" / "kat"
GAME = WORK / "game" / "kat"
MAT_OUT = CONTENT / "materials" / "df_items_v1"
TEX_OUT = MAT_OUT / "retex"
MDL_OUT = CONTENT / "models" / "df_items_v1"
LOGS = WORK / "logs"

for d in [CONTENT, GAME, MAT_OUT, TEX_OUT, MDL_OUT, LOGS]:
    d.mkdir(parents=True, exist_ok=True)

CS2_ROOT = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC_EXE = CS2_ROOT / "game" / "bin" / "win64" / "resourcecompiler.exe"
SRC_MODELS = Path(r"F:\dfcs\df-item-v270-assets-20261109\content\kat\models\df_items_v1")
SRC_HMD = Path(r"F:\dfcs\df-item-v270-assets-20261109\historical-material-definitions.json")
RED_MATS_DIR = Path(r"D:\df-red-items\materials")
RED_TEX_DIR = Path(r"D:\df-red-items\textures")

# Write clean gameinfo.gi pointing to kat + csgo + core
(GAME / "gameinfo.gi").write_text(f"""\"GameInfo\"
{{
\tgame "kat"
\ttitle "kat"
\ttype multiplayer_only
\tFileSystem
\t{{
\t\tSearchPaths
\t\t{{
\t\t\tGame\t"{GAME.as_posix()}"
\t\t\tGame\t"{(CS2_ROOT / 'game' / 'csgo').as_posix()}"
\t\t\tGame\t"{(CS2_ROOT / 'game' / 'core').as_posix()}"
\t\t}}
\t}}
}}
""", encoding="utf-8")

# Create tiny default helper textures
def make_solid_png(path: Path, rgba, size=8):
    if not path.exists():
        Image.new("RGBA", (size, size), rgba).save(path)

def make_solid_l(path: Path, val, size=8):
    if not path.exists():
        Image.new("L", (size, size), val).save(path)

DEF_WHITE = TEX_OUT / "_def_white.png"
DEF_BLACK = TEX_OUT / "_def_black.png"
DEF_GRAY  = TEX_OUT / "_def_gray.png"
DEF_NORM  = TEX_OUT / "_def_normal.png"
make_solid_png(DEF_WHITE, (255, 255, 255, 255))
make_solid_png(DEF_BLACK, (0, 0, 0, 255))
make_solid_png(DEF_GRAY,  (128, 128, 128, 255))
make_solid_png(DEF_NORM,  (128, 128, 255, 255))

def rel_mat(p: Path) -> str:
    return p.relative_to(CONTENT).as_posix()

# Index all PNG textures in D:\df-red-items\textures
print("Indexing Red item textures...")
all_pngs: dict[str, Path] = {}
for r, _, files in os.walk(RED_TEX_DIR):
    for fn in files:
        if fn.lower().endswith(".png"):
            all_pngs[Path(fn).stem.lower()] = Path(r) / fn
print(f"  Indexed {len(all_pngs)} PNGs")

# Index all UE material JSONs in D:\df-red-items\materials
red_mats_by_stem: dict[str, tuple[Path, dict]] = {}
tex_to_mat: dict[str, tuple[Path, dict]] = {}
for fp in sorted(RED_MATS_DIR.glob("*.json")):
    d = json.loads(fp.read_text(encoding="utf-8"))
    o = d[0] if isinstance(d, list) else d
    red_mats_by_stem[fp.stem.lower()] = (fp, o)
    for tp in (o.get("Properties") or {}).get("TextureParameterValues", []):
        tv = tp.get("ParameterValue")
        if isinstance(tv, dict) and tv.get("ObjectPath"):
            tstem = Path(tv["ObjectPath"].split(".")[0]).name.lower()
            tex_to_mat[tstem] = (fp, o)

hmd = json.loads(SRC_HMD.read_text(encoding="utf-8"))

# Scan all 197 .vmdl files for (slot -> vmat) and copy/link FBX + VMDL into sandbox
vmat_to_slots: dict[str, set[str]] = collections.defaultdict(set)
vmdls_copied = 0
for vf in sorted(SRC_MODELS.glob("*.vmdl")):
    txt = vf.read_text(encoding="utf-8", errors="ignore")
    for m in re.finditer(r'from\s*=\s*"([^"]+)"\s*to\s*=\s*"(materials/df_items_v1/[^"]+\.vmat)"', txt):
        vmat_to_slots[m.group(2)].add(m.group(1))
    dst_vmdl = MDL_OUT / vf.name
    dst_vmdl.write_text(txt, encoding="utf-8")
    vmdls_copied += 1

# Hardlink or copy all FBXs (same F: drive so os.link is instant and zero extra disk space!)
fbx_linked = 0
for ff in sorted(SRC_MODELS.glob("*.fbx")):
    dst_fbx = MDL_OUT / ff.name
    if not dst_fbx.exists():
        try:
            os.link(ff, dst_fbx)
        except Exception:
            shutil.copy2(ff, dst_fbx)
    fbx_linked += 1
print(f"Prepared {vmdls_copied} VMDLs and {fbx_linked} FBXs, {len(vmat_to_slots)} unique VMATs")

def resolve_tex_path(props: dict, param_name: str) -> Path | None:
    for tp in props.get("TextureParameterValues", []):
        if (tp.get("ParameterInfo") or {}).get("Name") == param_name:
            tv = tp.get("ParameterValue")
            if isinstance(tv, dict) and tv.get("ObjectPath"):
                stem = Path(tv["ObjectPath"].split(".")[0]).name.lower()
                return all_pngs.get(stem)
    return None

def get_scalar(props: dict, name: str, default: float) -> float:
    for sp in props.get("ScalarParameterValues", []):
        if (sp.get("ParameterInfo") or {}).get("Name") == name:
            v = sp.get("ParameterValue")
            if v is not None:
                return float(v)
    return float(default)

def get_vec(props: dict, name: str, default=(1.0, 1.0, 1.0, 1.0)):
    for vp in props.get("VectorParameterValues", []):
        if (vp.get("ParameterInfo") or {}).get("Name") == name:
            v = vp.get("ParameterValue")
            if isinstance(v, dict):
                return (
                    float(v.get("R", default[0])),
                    float(v.get("G", default[1])),
                    float(v.get("B", default[2])),
                    float(v.get("A", default[3])),
                )
    return default

def get_switch(props: dict, name: str, default=False) -> bool:
    sp = props.get("StaticParameters") or {}
    for sw in sp.get("StaticSwitchParameters", []):
        if (sw.get("ParameterInfo") or {}).get("Name") == name:
            return bool(sw.get("Value", default))
    return default

def load_rgba(p: Path | None) -> np.ndarray | None:
    if p is None or not p.exists():
        return None
    return np.asarray(Image.open(p).convert("RGBA"), dtype=np.uint8)

def reconstruct_normal_rgb(rg_arr: np.ndarray, flatten: float = 0.0) -> np.ndarray:
    """Reconstruct Z from RG normal map (DirectX Y-down = Source 2 RG_Gplus convention)."""
    nx = (rg_arr[..., 0].astype(np.float32) / 255.0) * 2.0 - 1.0
    ny = (rg_arr[..., 1].astype(np.float32) / 255.0) * 2.0 - 1.0
    if flatten > 0.0:
        s = max(0.0, 1.0 - flatten)
        nx *= s
        ny *= s
    nz = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0.0, 1.0))
    out = np.empty((rg_arr.shape[0], rg_arr.shape[1], 3), dtype=np.uint8)
    out[..., 0] = np.clip((nx * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    out[..., 1] = np.clip((ny * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    out[..., 2] = np.clip((nz * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    return out

def save_rgb(path: Path, arr: np.ndarray):
    Image.fromarray(arr.astype(np.uint8), mode="RGB").save(path)

def save_gray(path: Path, arr: np.ndarray):
    Image.fromarray(arr.astype(np.uint8), mode="L").save(path)

def resize_to(arr: np.ndarray, h: int, w: int) -> np.ndarray:
    if arr.shape[0] == h and arr.shape[1] == w:
        return arr
    mode = "RGBA" if arr.ndim == 3 and arr.shape[2] == 4 else ("RGB" if arr.ndim == 3 else "L")
    im = Image.fromarray(arr, mode=mode).resize((w, h), Image.Resampling.BILINEAR)
    return np.asarray(im, dtype=np.uint8)

stats = collections.Counter()
mat_report = {}

for vmat_rel, slots in sorted(vmat_to_slots.items()):
    vmat_stem = Path(vmat_rel).stem  # e.g. m_997c061d4c695d58f3f7ba55
    hit = None
    for s in slots:
        if s.lower() in red_mats_by_stem:
            hit = red_mats_by_stem[s.lower()]
            break
    if not hit and vmat_rel in hmd:
        bc = (hmd[vmat_rel].get("baseColor") or {}).get("source", "")
        if bc:
            hit = tex_to_mat.get(Path(bc).stem.lower())
    assert hit is not None, f"Unmatched {vmat_rel}"

    json_fp, mat_obj = hit
    props = mat_obj.get("Properties") or {}
    parent_full = ((props.get("Parent") or {}).get("ObjectName") or "")
    # Extract inner name from Material'Foo'
    mpar = re.search(r"'([^']+)'", parent_full)
    parent = mpar.group(1) if mpar else parent_full
    overrides = props.get("BasePropertyOverrides") or {}
    blend_mode = overrides.get("BlendMode", "")

    # Load all candidate maps
    bc_arr   = load_rgba(resolve_tex_path(props, "BaseColorMap"))
    nrm_arr  = load_rgba(resolve_tex_path(props, "NRMMap"))
    mra_arr  = load_rgba(resolve_tex_path(props, "MRAMap"))
    nce_arr  = load_rgba(resolve_tex_path(props, "NCEMap"))
    norm_arr = load_rgba(resolve_tex_path(props, "NormalMap"))
    nr_arr   = load_rgba(resolve_tex_path(props, "NRMap"))
    mac_arr  = load_rgba(resolve_tex_path(props, "MACMap"))
    em_arr   = load_rgba(resolve_tex_path(props, "EmissiveMap"))
    cem_arr  = load_rgba(resolve_tex_path(props, "CustomEmissiveMap"))
    tr_arr   = load_rgba(resolve_tex_path(props, "TransparentMap"))
    msk_arr  = load_rgba(resolve_tex_path(props, "MaskMap"))
    dia_arr  = load_rgba(resolve_tex_path(props, "Diamond"))
    star_arr = load_rgba(resolve_tex_path(props, "StarrySkyMap"))
    uniq_arr = load_rgba(resolve_tex_path(props, "UniqueMap"))

    # Determine base resolution
    ref_arr = next((a for a in [bc_arr, nrm_arr, mra_arr, nce_arr, norm_arr, dia_arr, cem_arr] if a is not None), None)
    H, W = (ref_arr.shape[0], ref_arr.shape[1]) if ref_arr is not None else (256, 256)

    # ---- Extract unified PBR channels ----
    # 1) Albedo RGB
    if bc_arr is not None:
        albedo = bc_arr[..., :3].astype(np.float32) / 255.0
    elif dia_arr is not None:
        albedo = dia_arr[..., :3].astype(np.float32) / 255.0
    elif parent == "M_Collection_Originiums_HD":
        # Originium: dark crystalline obsidian rock with bright amber/orange glowing veins
        albedo = np.full((H, W, 3), [0.07, 0.06, 0.08], dtype=np.float32)
    else:
        albedo = np.full((H, W, 3), 0.5, dtype=np.float32)

    # Apply TintColor if present and non-white (e.g. Ocean Tears cyan tint)
    tint = get_vec(props, "TintColor", (1.0, 1.0, 1.0, 1.0))
    if any(abs(tint[c] - 1.0) > 0.02 for c in range(3)):
        # Gentle blend for tinted gems/iridescent props so we don't crush albedo
        t_rgb = np.array(tint[:3], dtype=np.float32)
        if parent == "M_Unique_Oceantears_HD":
            albedo = np.clip(albedo * (0.45 + 0.55 * t_rgb), 0.0, 1.0)
        else:
            albedo = np.clip(albedo * t_rgb, 0.0, 1.0)

    # 2) Normal RGB
    norm_src = nrm_arr if nrm_arr is not None else (nce_arr if nce_arr is not None else (norm_arr if norm_arr is not None else nr_arr))
    normal_p = DEF_NORM
    if norm_src is not None:
        n_rgb = reconstruct_normal_rgb(norm_src, flatten=0.0)
        normal_p = TEX_OUT / f"{vmat_stem}_n.png"
        save_rgb(normal_p, n_rgb)

    # 3) Roughness (0..255)
    rough_scale = get_scalar(props, "RoughnessScale", 1.0)
    rough_add   = get_scalar(props, "RoughnessAdd", 0.0)
    if nrm_arr is not None:
        rough = nrm_arr[..., 2].astype(np.float32) / 255.0
    elif mra_arr is not None:
        rough = mra_arr[..., 1].astype(np.float32) / 255.0
    elif nr_arr is not None:
        rough = nr_arr[..., 2].astype(np.float32) / 255.0
    elif parent == "M_Diamond":
        rough = np.full((H, W), get_scalar(props, "Roughness", 0.08), dtype=np.float32)
    else:
        rough = np.full((H, W), 0.45, dtype=np.float32)
    rough = np.clip(rough * rough_scale + rough_add, 0.04, 0.98)

    # 4) Metalness (0..255)
    metal_scale = get_scalar(props, "MetallicScale", 1.0)
    metal_add   = get_scalar(props, "MetallicAdd", 0.0)
    if nrm_arr is not None:
        metal = nrm_arr[..., 3].astype(np.float32) / 255.0
    elif mra_arr is not None:
        metal = mra_arr[..., 0].astype(np.float32) / 255.0
    elif mac_arr is not None:
        metal = mac_arr[..., 0].astype(np.float32) / 255.0
    elif parent == "M_Diamond":
        metal = np.full((H, W), 0.15, dtype=np.float32)
    else:
        metal = np.zeros((H, W), dtype=np.float32)
    metal = np.clip(metal * metal_scale + metal_add, 0.0, 1.0)

    # 5) Ambient Occlusion (0..255)
    ao = None
    if mra_arr is not None:
        ao = mra_arr[..., 2].astype(np.float32) / 255.0
    elif mac_arr is not None:
        ao = mac_arr[..., 2].astype(np.float32) / 255.0
    elif bc_arr is not None and int(bc_arr[..., 3].min()) < 245:
        # In M_Collection_*_HD, BaseColorMap.A stores baked AO!
        ao = np.clip(bc_arr[..., 3].astype(np.float32) / 255.0, 0.25, 1.0)

    # 6) Special shader enrichments
    has_emissive = False
    em_mask_u8 = None
    em_tint = (1.0, 1.0, 1.0)
    em_scale = 1.5

    if parent == "M_Collection_Originiums_HD" and cem_arr is not None:
        # Glowing orange/gold Originium veins!
        cm = resize_to(cem_arr, H, W).astype(np.float32) / 255.0
        vein = np.clip(np.maximum(cm[..., 0], cm[..., 1]), 0.0, 1.0)
        # Bake vivid amber-orange glow color into albedo where veins are active
        glow_col = np.array([1.0, 0.42, 0.08], dtype=np.float32)
        albedo = np.clip(albedo * (1.0 - vein[..., None]) + glow_col * vein[..., None], 0.0, 1.0)
        rough = np.clip(rough * (1.0 - 0.5 * vein) + 0.15 * vein, 0.06, 0.95)
        em_mask_u8 = (np.clip(vein, 0.0, 1.0) * 255.0).astype(np.uint8)
        em_tint = (1.0, 0.45, 0.12)
        em_scale = 3.2
        has_emissive = True
    elif parent == "M_S9_SafeCase_vy_HD" and star_arr is not None:
        # Blend StarrySkyMap into gem/starry mask region
        st = resize_to(star_arr, H, W)[..., :3].astype(np.float32) / 255.0
        if uniq_arr is not None:
            uq = resize_to(uniq_arr, H, W).astype(np.float32) / 255.0
            smask = np.clip(uq[..., 0], 0.0, 1.0)
        else:
            smask = np.full((H, W), 0.35, dtype=np.float32)
        albedo = np.clip(albedo * (1.0 - 0.65 * smask[..., None]) + st * (0.85 * smask[..., None]), 0.0, 1.0)
        em_lum = np.clip(np.max(st, axis=-1) * smask, 0.0, 1.0)
        if float(em_lum.max()) > 0.08:
            em_mask_u8 = (em_lum * 255.0).astype(np.uint8)
            em_tint = (0.75, 0.88, 1.0)
            em_scale = 2.0
            has_emissive = True
    elif em_arr is not None and int(em_arr[..., :3].max()) > 10:
        em_r = resize_to(em_arr, H, W)[..., :3].astype(np.float32) / 255.0
        em_lum = np.max(em_r, axis=-1)
        if float(em_lum.max()) > 0.04:
            # Blend emissive color into albedo where emissive is present so CS2 SelfIllum shows true LED/screen colors!
            eb = get_vec(props, "EmissionColor_Bright", (1.0, 1.0, 1.0, 1.0))
            eb_max = max(eb[0], eb[1], eb[2], 1.0)
            eb_norm = np.array([eb[0]/eb_max, eb[1]/eb_max, eb[2]/eb_max], dtype=np.float32)
            em_col = np.clip(em_r * eb_norm, 0.0, 1.0)
            w_em = np.clip(em_lum * 1.4, 0.0, 1.0)[..., None]
            albedo = np.clip(albedo * (1.0 - 0.7 * w_em) + em_col * w_em, 0.0, 1.0)
            em_mask_u8 = (np.clip(em_lum, 0.0, 1.0) * 255.0).astype(np.uint8)
            em_tint = (float(eb_norm[0]), float(eb_norm[1]), float(eb_norm[2]))
            em_scale = float(np.clip(eb_max * 0.8, 1.2, 3.0))
            has_emissive = True

    # ---- Dispatch by shader family ----
    is_glass = parent in ("M_Collection_Transparent_HD", "M_Weapon_NRMAC_Translucent_Master_HD") or blend_mode == "BLEND_Translucent"
    is_diamond = (parent == "M_Diamond")
    is_masked = (parent in ("M_Collection_DaHong_Mask_HD", "M_Collect_harmonica_1652_HD") or blend_mode == "BLEND_Masked")
    is_irid = parent in ("M_Unique_TastienGold_HD", "M_Unique_Prop_Collect_Soccer_TastienGold_HD", "M_Unique_Oceantears_HD")

    vmat_path = MAT_OUT / f"{vmat_stem}.vmat"

    if is_diamond:
        # Real CS2 refractive diamond (csgo_glass.vfx)!
        col_p = TEX_OUT / f"{vmat_stem}_c.png"
        rgh_p = TEX_OUT / f"{vmat_stem}_r.png"
        # Bright crystal tint
        gc = get_vec(props, "04_GlobalColor", (0.95, 0.97, 1.0, 1.0))
        dia_tint = np.clip(albedo * 0.55 + np.array(gc[:3], dtype=np.float32) * 0.45, 0.55, 1.0)
        save_rgb(col_p, dia_tint * 255.0)
        save_gray(rgh_p, np.full((64, 64), 16, dtype=np.uint8))  # ultra-polished crystal
        vmat_txt = f"""Layer0
{{
\tshader "csgo_glass.vfx"
\tF_OPAQUE_CUBEMAP_REFRACTION 0
\tF_RENDER_BACKFACES 1
\tGlassTintColor "{rel_mat(col_p)}"
\tTextureRoughness "{rel_mat(rgh_p)}"
\tg_flTranslucencyRemap "[0.04 0.12]"
\tGlassMaskColor "{rel_mat(DEF_WHITE)}"
\tGlassMaskTranslucency "{rel_mat(DEF_BLACK)}"
\tGlassMaskTransmission "{rel_mat(DEF_WHITE)}"
\tTextureNormal "{rel_mat(normal_p)}"
}}
"""
        stats["diamond_glass"] += 1

    elif is_glass:
        # Real CS2 transparent glass (watch dome, UAV lens, reactor tube, scope lens)!
        col_p = TEX_OUT / f"{vmat_stem}_c.png"
        rgh_p = TEX_OUT / f"{vmat_stem}_r.png"
        trn_p = TEX_OUT / f"{vmat_stem}_t.png"
        save_rgb(col_p, albedo * 255.0)
        save_gray(rgh_p, np.clip(rough * 0.55, 0.04, 0.45) * 255.0)
        if tr_arr is not None:
            tr_r = resize_to(tr_arr, H, W)[..., 0].astype(np.float32) / 255.0
            # Keep glass visibly glossy/translucent (0.12..0.55 opacity)
            op = np.clip(tr_r * 0.55, 0.08, 0.65)
        else:
            op = np.full((H, W), 0.28, dtype=np.float32)
        save_gray(trn_p, op * 255.0)
        vmat_txt = f"""Layer0
{{
\tshader "csgo_glass.vfx"
\tF_OPAQUE_CUBEMAP_REFRACTION 0
\tF_RENDER_BACKFACES 1
\tGlassTintColor "{rel_mat(col_p)}"
\tTextureRoughness "{rel_mat(rgh_p)}"
\tg_flTranslucencyRemap "[0.06 0.45]"
\tGlassMaskColor "{rel_mat(DEF_WHITE)}"
\tGlassMaskTranslucency "{rel_mat(trn_p)}"
\tGlassMaskTransmission "{rel_mat(DEF_WHITE)}"
\tTextureNormal "{rel_mat(normal_p)}"
}}
"""
        stats["translucent_glass"] += 1

    elif is_irid:
        # Real CS2 GPU Iridescence (csgo_weapon.vfx F_IRIDESCENCE 1) for ALL 10 炫彩 & Ocean Tears items!!
        col_p = TEX_OUT / f"{vmat_stem}_c.png"
        rgh_p = TEX_OUT / f"{vmat_stem}_r.png"
        mtl_p = TEX_OUT / f"{vmat_stem}_m.png"
        ao_p  = TEX_OUT / f"{vmat_stem}_ao.png"
        sfx_p = TEX_OUT / f"{vmat_stem}_sfx.png"

        # Polish metallic/roughness for vibrant chroma/iridescent look
        irid_int = get_scalar(props, "IridescenceIntensity", 0.8)
        irid_pos = get_vec(props, "IridescencePosition", (0.5, 1.0, 0.8, 1.0))
        hue_shift = float(np.clip(irid_pos[0], 0.0, 1.0))
        irid_strength = float(np.clip(irid_int * 0.95, 0.45, 0.95))
        irid_scale = 1.8 if parent == "M_Unique_Oceantears_HD" else 2.2

        save_rgb(col_p, albedo * 255.0)
        save_gray(rgh_p, np.clip(rough, 0.08, 0.55) * 255.0)
        save_gray(mtl_p, np.clip(np.maximum(metal, 0.55), 0.0, 1.0) * 255.0)
        if ao is not None:
            save_gray(ao_p, ao * 255.0)
        else:
            ao_p = DEF_WHITE
        # SFX mask controls where iridescence applies (strongest on metallic/smooth regions)
        sfx_mask = np.clip(0.55 + 0.45 * metal, 0.5, 1.0)
        save_gray(sfx_p, sfx_mask * 255.0)

        vmat_txt = f"""Layer0
{{
\tshader "csgo_weapon.vfx"
\tF_IRIDESCENCE 1
\tF_ENABLE_SFX_MASK 1
\tTextureColor1 "{rel_mat(col_p)}"
\tTextureAmbientOcclusion "{rel_mat(ao_p)}"
\tTextureNormal "{rel_mat(normal_p)}"
\tTextureRoughness1 "{rel_mat(rgh_p)}"
\tTextureMetalness1 "{rel_mat(mtl_p)}"
\tTextureSfxMask1 "{rel_mat(sfx_p)}"
\tg_flIridescentHueShift {hue_shift:.3f}
\tg_flIridescentScale {irid_scale:.2f}
\tg_flIridescentStrength {irid_strength:.3f}
\tg_flPearlescentScale 0.0
\tg_flOpacityScale 1.0
}}
"""
        stats["iridescent_weapon_vfx"] += 1

    else:
        # Full PBR csgo_complex.vfx with REAL Roughness + REAL Metalness + REAL Normal + REAL AO + REAL Emissive + AlphaTest!
        col_p = TEX_OUT / f"{vmat_stem}_c.png"
        rgh_p = TEX_OUT / f"{vmat_stem}_r.png"
        mtl_p = TEX_OUT / f"{vmat_stem}_m.png"
        save_rgb(col_p, albedo * 255.0)
        save_gray(rgh_p, rough * 255.0)

        has_metal = float(metal.max()) > 0.04
        if has_metal:
            save_gray(mtl_p, metal * 255.0)
        else:
            mtl_p = DEF_BLACK

        if ao is not None:
            ao_p = TEX_OUT / f"{vmat_stem}_ao.png"
            save_gray(ao_p, ao * 255.0)
        else:
            ao_p = DEF_WHITE

        lines = [
            "Layer0",
            "{",
            '\tshader "csgo_complex.vfx"',
            "\tF_PAINT_VERTEX_COLORS 0",
            f"\tF_METALNESS_TEXTURE {1 if has_metal else 0}",
            f"\tF_SELF_ILLUM {1 if has_emissive else 0}",
            f"\tF_ALPHA_TEST {1 if is_masked else 0}",
            "\tF_TRANSLUCENT 0",
            "\tg_bFogEnabled 1",
            '\tg_vColorTint "[1 1 1 1]"',
            f'\tTextureColor "{rel_mat(col_p)}"',
            f'\tTextureNormal "{rel_mat(normal_p)}"',
            f'\tTextureRoughness "{rel_mat(rgh_p)}"',
            f'\tTextureAmbientOcclusion "{rel_mat(ao_p)}"',
        ]
        if has_metal:
            lines.append(f'\tTextureMetalness "{rel_mat(mtl_p)}"')
        if has_emissive and em_mask_u8 is not None:
            em_p = TEX_OUT / f"{vmat_stem}_em.png"
            save_gray(em_p, em_mask_u8)
            lines.append(f'\tTextureSelfIllumMask "{rel_mat(em_p)}"')
            lines.append(f'\tg_vSelfIllumTint "[{em_tint[0]:.3f} {em_tint[1]:.3f} {em_tint[2]:.3f} 1]"')
            lines.append(f"\tg_flSelfIllumScale {em_scale:.2f}")
            stats["pbr_with_emissive"] += 1
        if is_masked:
            trn_p = TEX_OUT / f"{vmat_stem}_alpha.png"
            if tr_arr is not None:
                save_gray(trn_p, tr_arr[..., 0])
            elif bc_arr is not None:
                save_gray(trn_p, bc_arr[..., 3])
            else:
                trn_p = DEF_WHITE
            lines.append(f'\tTextureTranslucency "{rel_mat(trn_p)}"')
            lines.append("\tg_flAlphaTestReference 0.333")
            stats["pbr_alpha_masked"] += 1
        lines.append("}")
        vmat_txt = "\n".join(lines) + "\n"
        stats["pbr_complex"] += 1
        if has_metal:
            stats["pbr_with_metal"] += 1

    vmat_path.write_text(vmat_txt, encoding="utf-8")
    mat_report[vmat_rel] = {
        "ue_json": json_fp.name,
        "parent": parent,
        "shader": "diamond" if is_diamond else ("glass" if is_glass else ("iridescent" if is_irid else "complex")),
        "has_emissive": has_emissive,
        "is_masked": is_masked,
    }

print("Generated all 212 VMATs:", dict(stats))
(WORK / "reexport-report.json").write_text(json.dumps({"stats": dict(stats), "materials": mat_report}, indent=2), encoding="utf-8")

# ---- Compile ALL 212 VMATs + ALL 197 VMDLs with CS2 resourcecompiler.exe ----
env = os.environ.copy()
tmp = WORK / "tmp"
tmp.mkdir(exist_ok=True)
for k in ("TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"):
    env[k] = str(tmp)

def run_rc(label: str, pattern: str):
    print(f"Compiling {label} ({pattern})...")
    cmd = [
        str(RC_EXE),
        "-game", str(GAME),
        "-i", pattern,
        "-f", "-r", "-nop4", "-noassert", "-v",
    ]
    res = subprocess.run(cmd, env=env, capture_output=True, text=True)
    log_p = LOGS / f"{label}.log"
    log_p.write_text(res.stdout + "\n=== STDERR ===\n" + res.stderr, encoding="utf-8")
    tail = "\n".join(res.stdout.splitlines()[-10:])
    print(f"  rc={res.returncode} | tail:\n{tail}")
    if res.returncode != 0:
        raise RuntimeError(f"resourcecompiler failed for {label} (see {log_p})")

run_rc("compile_red_vmats", str(MAT_OUT / "*.vmat"))
run_rc("compile_red_vmdls", str(MDL_OUT / "*.vmdl"))

# Verify compiled counts
vmat_c = list((GAME / "materials" / "df_items_v1").glob("*.vmat_c"))
vmdl_c = list((GAME / "models" / "df_items_v1").glob("*.vmdl_c"))
vtex_c = list((GAME / "materials" / "df_items_v1" / "retex").glob("*.vtex_c"))
print(f"VERIFIED COMPILED: {len(vmat_c)} vmat_c, {len(vmdl_c)} vmdl_c, {len(vtex_c)} vtex_c!")
assert len(vmat_c) == 212, f"Expected 212 vmat_c, got {len(vmat_c)}"
assert len(vmdl_c) == 197, f"Expected 197 vmdl_c, got {len(vmdl_c)}"
print("RED_ITEMS_REEXPORT_COMPILED_OK")
