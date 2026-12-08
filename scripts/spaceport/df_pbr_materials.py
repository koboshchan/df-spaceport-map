import json
import math
import shutil
from pathlib import Path
import numpy as np
from PIL import Image

ROOT = Path(r"F:\dfcs\df-containers-20261204")
UE_META_PATH = ROOT / "ue_material_metadata.json"
APPROVED_DUMPSTER_DIR = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single\materials\df_v24\t")

_UE_META_CACHE = None


def get_ue_meta() -> dict:
    global _UE_META_CACHE
    if _UE_META_CACHE is None:
        if UE_META_PATH.exists():
            _UE_META_CACHE = json.loads(UE_META_PATH.read_text(encoding="utf-8"))
        else:
            _UE_META_CACHE = {}
    return _UE_META_CACHE


def build_shared_neutral_textures(tdir: Path):
    tdir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (4, 4), (140, 140, 140)).save(tdir / "rough_med.png")
    Image.new("RGB", (4, 4), (48, 48, 48)).save(tdir / "metal_low.png")
    Image.new("RGB", (4, 4), (255, 255, 255)).save(tdir / "white.png")
    Image.new("RGB", (4, 4), (128, 128, 255)).save(tdir / "normal_flat.png")
    Image.new("RGB", (4, 4), (0, 0, 0)).save(tdir / "black.png")


def _resize_pil(im: Image.Image, max_dim: int, resample) -> Image.Image:
    w, h = im.size
    if max(w, h) <= max_dim:
        return im
    scale = max_dim / float(max(w, h))
    nw = max(4, int(round(w * scale)))
    nh = max(4, int(round(h * scale)))
    if im.mode in ("RGBA", "LA"):
        # Resize each channel independently so PIL's premultiplied-alpha resize does NOT zero RGB (normals/roughness) where A (metallic/AO) == 0!
        bands = [ch.resize((nw, nh), resample) for ch in im.split()]
        return Image.merge(im.mode, bands)
    return im.resize((nw, nh), resample)


def _linear_to_srgb_rgb(rgb: np.ndarray) -> np.ndarray:
    c = np.clip(rgb, 0.0, 1.0)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * np.power(np.maximum(c, 1e-8), 1.0 / 2.4) - 0.055)


def _unpack_xy_normal_to_opengl(r_u8: np.ndarray, g_u8: np.ndarray) -> np.ndarray:
    nx = (r_u8.astype(np.float32) / 255.0) * 2.0 - 1.0
    # UE4 is DirectX (-Y); Source 2 csgo_complex.vfx expects OpenGL (+Y)
    ny = ((255.0 - g_u8.astype(np.float32)) / 255.0) * 2.0 - 1.0
    nz = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0.0, 1.0))
    ln = np.maximum(np.sqrt(nx * nx + ny * ny + nz * nz), 1e-6)
    nx /= ln
    ny /= ln
    nz /= ln
    out = np.empty((r_u8.shape[0], r_u8.shape[1], 3), dtype=np.uint8)
    out[..., 0] = np.clip(np.rint((nx * 0.5 + 0.5) * 255.0), 0, 255).astype(np.uint8)
    out[..., 1] = np.clip(np.rint((ny * 0.5 + 0.5) * 255.0), 0, 255).astype(np.uint8)
    out[..., 2] = np.clip(np.rint((nz * 0.5 + 0.5) * 255.0), 128, 255).astype(np.uint8)
    return out


def _save_gray_or_shared(arr_u8: np.ndarray, dst_path: Path, dst_rel: str, shared_rel: str) -> str:
    if int(arr_u8.max()) <= 2:
        return f"{shared_rel}/black.png"
    if int(arr_u8.min()) >= 253:
        return f"{shared_rel}/white.png"
    Image.fromarray(arr_u8, mode="L").save(dst_path, optimize=True)
    return dst_rel


def _remap_u8(arr_u8: np.ndarray, lo: float, hi: float) -> np.ndarray:
    f = arr_u8.astype(np.float32) / 255.0
    out = np.clip(lo + (hi - lo) * f, 0.0, 1.0)
    return np.rint(out * 255.0).astype(np.uint8)


def resolve_gltf_mat_to_vmat(j: dict, mats: list, slot_vmats: list) -> dict:
    """
    CUE4Parse GltfMeshFormat emits j['materials'] in primitive first-seen order (deduplicated),
    which can differ from UE4 StaticMaterials[] / SkeletalMaterials[] slot order.
    Map each glTF material index -> matching vmat filename cleanly.
    """
    asset_to_vmat = {}
    slotname_to_vmat = {}
    for m, vn in zip(mats, slot_vmats):
        mpath = m.get("material") or ""
        if mpath:
            asset_name = mpath.split(".")[-1].strip()
            if asset_name and asset_name.lower() not in asset_to_vmat:
                asset_to_vmat[asset_name.lower()] = vn
        sname = (m.get("name") or "").strip()
        if sname and sname.lower() not in slotname_to_vmat:
            slotname_to_vmat[sname.lower()] = vn

    gltf_mats = j.get("materials") or []
    mapping = {}
    for gi, gm in enumerate(gltf_mats):
        gname = (gm.get("name") or "").strip().lower()
        if gname in asset_to_vmat:
            mapping[gi] = asset_to_vmat[gname]
        elif gname in slotname_to_vmat:
            mapping[gi] = slotname_to_vmat[gname]
        else:
            mapping[gi] = slot_vmats[gi] if gi < len(slot_vmats) else slot_vmats[0]
    return mapping


def _build_approved_dumpster_slot(slot: int, tex_dir: Path, raw_tex_dir: Path, mat_rel_base: str, shared_rel: str, texs: dict, max_dim: int):
    """Wire already-approved 512px Spaceport df_v24 dumpster slot 0..4 maps."""
    c_src = APPROVED_DUMPSTER_DIR / f"approved_dumpster_slot{slot}_color.png"
    n_src = APPROVED_DUMPSTER_DIR / f"approved_dumpster_slot{slot}_normal.png"
    r_src = APPROVED_DUMPSTER_DIR / f"approved_dumpster_slot{slot}_rough.png"
    m_src = APPROVED_DUMPSTER_DIR / f"approved_dumpster_slot{slot}_metal.png"
    a_src = APPROVED_DUMPSTER_DIR / f"approved_dumpster_slot{slot}_alpha.png"

    def copy_capped(src: Path, dst_name: str, resample) -> str:
        dst = tex_dir / dst_name
        with Image.open(src) as im:
            im2 = _resize_pil(im, max_dim, resample)
            im2.save(dst, optimize=True)
        return f"{mat_rel_base}/t/{dst_name}"

    c_rel = copy_capped(c_src, f"s{slot}_color.png", Image.LANCZOS) if c_src.exists() else f"{shared_rel}/rough_med.png"
    n_rel = copy_capped(n_src, f"s{slot}_normal.png", Image.BILINEAR) if n_src.exists() else f"{shared_rel}/normal_flat.png"

    if r_src.exists():
        r_rel = copy_capped(r_src, f"s{slot}_rough.png", Image.BILINEAR)
    elif slot == 2 and texs.get("MRAMap") and (raw_tex_dir / texs["MRAMap"]).exists():
        with Image.open(raw_tex_dir / texs["MRAMap"]) as im:
            mra = np.asarray(_resize_pil(im.convert("RGBA"), max_dim, Image.BILINEAR))
        r_rel = _save_gray_or_shared(mra[..., 1], tex_dir / f"s{slot}_rough.png", f"{mat_rel_base}/t/s{slot}_rough.png", shared_rel)
    else:
        r_rel = f"{shared_rel}/rough_med.png"

    if m_src.exists():
        with Image.open(m_src) as im:
            ma = np.asarray(_resize_pil(im.convert("L"), max_dim, Image.BILINEAR))
        m_rel = _save_gray_or_shared(ma, tex_dir / f"s{slot}_metal.png", f"{mat_rel_base}/t/s{slot}_metal.png", shared_rel)
    else:
        m_rel = f"{shared_rel}/black.png"

    ao_rel = f"{shared_rel}/white.png"
    extra_lines = []
    if slot == 2 and a_src.exists():
        a_rel = copy_capped(a_src, f"s{slot}_alpha.png", Image.BILINEAR)
        extra_lines.append("\tF_ALPHA_TEST 1")
        extra_lines.append('\tg_flAlphaTestReference "0.333"')
        extra_lines.append("\tF_TRANSLUCENT 0")
        extra_lines.append(f'\tTextureTranslucency "{a_rel}"')
    elif slot in (3, 4) and a_src.exists():
        a_rel = copy_capped(a_src, f"s{slot}_alpha.png", Image.BILINEAR)
        extra_lines.append("\tF_ALPHA_TEST 0")
        extra_lines.append("\tF_TRANSLUCENT 1")
        extra_lines.append('\tg_flOpacityScale "1.0"')
        extra_lines.append(f'\tTextureTranslucency "{a_rel}"')
    else:
        extra_lines.append("\tF_ALPHA_TEST 0")
        extra_lines.append("\tF_TRANSLUCENT 0")

    return (
        "Layer0\n{\n"
        '\tshader "csgo_complex.vfx"\n'
        "\tF_METALNESS_TEXTURE 1\n"
        "\tF_SELF_ILLUM 0\n"
        + "\n".join(extra_lines) + "\n"
        f'\tTextureColor "{c_rel}"\n'
        f'\tTextureNormal "{n_rel}"\n'
        f'\tTextureRoughness "{r_rel}"\n'
        f'\tTextureMetalness "{m_rel}"\n'
        f'\tTextureAmbientOcclusion "{ao_rel}"\n'
        "}\n"
    )


def build_vmat_and_textures(
    *,
    asset_id: str,
    slot: int,
    mat_entry: dict,
    raw_tex_dir: Path,
    tex_dir: Path,
    mat_rel_base: str,
    shared_rel: str,
    max_dim: int,
    is_dumpster: bool = False,
) -> tuple[str, dict]:
    """
    Build clean unpacked PBR textures + csgo_complex.vfx VMAT text for one material slot.
    Returns (vmat_text, stats_dict).
    """
    texs = mat_entry.get("textures") or {}
    mpath = mat_entry.get("material") or ""
    ue = get_ue_meta().get(mpath) or {}
    blend_mode = ue.get("blendMode") or "BLEND_Opaque"
    two_sided = bool(ue.get("twoSided"))
    clip_val = float(ue.get("opacityMaskClipValue") or 0.3333)
    parent_chain = ue.get("parentChain") or []
    scalars = ue.get("scalars") or {}
    vectors = ue.get("vectors") or {}
    switches = ue.get("switches") or {}

    if is_dumpster and slot in (0, 1, 2, 3, 4) and (APPROVED_DUMPSTER_DIR / f"approved_dumpster_slot{slot}_color.png").exists():
        vmat_txt = _build_approved_dumpster_slot(slot, tex_dir, raw_tex_dir, mat_rel_base, shared_rel, texs, max_dim)
        return vmat_txt, {"mode": "approved_dumpster", "blend": blend_mode, "emissive": False, "two_sided": two_sided}

    # Locate raw source maps
    c_fn = texs.get("BaseColorMap") or texs.get("BaseColor") or texs.get("Diffuse")
    nrm_fn = texs.get("NRMMap")
    nr_fn = texs.get("NRMap")
    mac_fn = texs.get("MACMap")
    nce_fn = texs.get("NCEMap")
    mra_fn = texs.get("MRAMap")
    norm_fn = texs.get("NormalMap") or texs.get("Normal")
    em_fn = texs.get("EmissiveMap") or texs.get("Emissive")
    trans_fn = texs.get("TransparentMap")

    c_path = (raw_tex_dir / c_fn) if c_fn and (raw_tex_dir / c_fn).exists() else None
    nrm_path = (raw_tex_dir / nrm_fn) if nrm_fn and (raw_tex_dir / nrm_fn).exists() else None
    nr_path = (raw_tex_dir / nr_fn) if nr_fn and (raw_tex_dir / nr_fn).exists() else None
    mac_path = (raw_tex_dir / mac_fn) if mac_fn and (raw_tex_dir / mac_fn).exists() else None
    nce_path = (raw_tex_dir / nce_fn) if nce_fn and (raw_tex_dir / nce_fn).exists() else None
    mra_path = (raw_tex_dir / mra_fn) if mra_fn and (raw_tex_dir / mra_fn).exists() else None
    norm_path = (raw_tex_dir / norm_fn) if norm_fn and (raw_tex_dir / norm_fn).exists() else None
    em_path = (raw_tex_dir / em_fn) if em_fn and (raw_tex_dir / em_fn).exists() else None
    trans_path = (raw_tex_dir / trans_fn) if trans_fn and (raw_tex_dir / trans_fn).exists() else None

    is_translucent = (blend_mode == "BLEND_Translucent")
    is_masked = (blend_mode == "BLEND_Masked")

    # 1. Load BaseColor RGBA (for RGB color + optional _CA Ambient Occlusion in A)
    bc_rgba = None
    if c_path is not None:
        with Image.open(c_path) as im:
            bc_rgba = np.asarray(_resize_pil(im.convert("RGBA"), max_dim, Image.LANCZOS))

    # 2. Check EmissiveMap with strict UE4 UseEmissiveMap + non-solid gating
    has_emissive = False
    em_mask_rel = f"{shared_rel}/black.png"
    em_scale = 1.5
    if em_path is not None:
        with Image.open(em_path) as im_raw:
            em_raw_rgb = np.asarray(im_raw.convert("RGB"))
            is_solid = (
                (int(em_raw_rgb[..., 0].max()) - int(em_raw_rgb[..., 0].min()) <= 2)
                and (int(em_raw_rgb[..., 1].max()) - int(em_raw_rgb[..., 1].min()) <= 2)
                and (int(em_raw_rgb[..., 2].max()) - int(em_raw_rgb[..., 2].min()) <= 2)
            )
            max_em = int(em_raw_rgb.max())
            sw_em = switches.get("UseEmissiveMap")
            parent_emissive = any("emission" in p.lower() for p in parent_chain)
            has_em_vec = ("EmissionColor_Bright" in vectors) or ("EmissiveColor" in vectors)
            should_emit = (
                (not is_solid)
                and (max_em > 16)
                and (sw_em is not False)
                and (sw_em is True or parent_emissive or has_em_vec)
            )
            if should_emit:
                em_resized = np.asarray(_resize_pil(im_raw.convert("RGB"), max_dim, Image.BILINEAR), dtype=np.float32) / 255.0
                em_vec = vectors.get("EmissionColor_Bright") or vectors.get("EmissiveColor") or {"R": 1.0, "G": 1.0, "B": 1.0, "A": 1.5}
                tint_lin = np.array([
                    float(em_vec.get("R", 1.0)),
                    float(em_vec.get("G", 1.0)),
                    float(em_vec.get("B", 1.0)),
                ], dtype=np.float32)
                tint_srgb = _linear_to_srgb_rgb(tint_lin)
                em_colored = np.clip(em_resized * tint_srgb[None, None, :], 0.0, 1.0)
                em_mask_f = em_colored.max(axis=-1)  # 0..1
                em_mask_u8 = np.clip(np.rint(em_mask_f * 255.0), 0, 255).astype(np.uint8)
                if int(em_mask_u8.max()) > 16:
                    # Composite emissive hue into TextureColor where em_mask > 0 so csgo_complex.vfx emits accurate LED/screen colors even over dark albedo
                    if bc_rgba is not None:
                        bc_f = bc_rgba[..., :3].astype(np.float32) / 255.0
                        if em_colored.shape[:2] != bc_f.shape[:2]:
                            em_c_im = Image.fromarray(np.clip(np.rint(em_colored * 255.0), 0, 255).astype(np.uint8), mode="RGB").resize((bc_f.shape[1], bc_f.shape[0]), Image.BILINEAR)
                            em_c_bc = np.asarray(em_c_im, dtype=np.float32) / 255.0
                            em_m_bc = em_c_bc.max(axis=-1, keepdims=True)
                        else:
                            em_c_bc = em_colored
                            em_m_bc = em_mask_f[..., None]
                        em_hue = em_c_bc / np.maximum(em_m_bc, 1e-4)
                        bc_comp = np.where(em_m_bc > 0.04, bc_f * (1.0 - em_m_bc) + em_hue * em_m_bc, bc_f)
                        bc_rgba = bc_rgba.copy()
                        bc_rgba[..., :3] = np.clip(np.rint(bc_comp * 255.0), 0, 255).astype(np.uint8)
                    em_dst = tex_dir / f"s{slot}_emissive.png"
                    Image.fromarray(em_mask_u8, mode="L").save(em_dst, optimize=True)
                    em_mask_rel = f"{mat_rel_base}/t/s{slot}_emissive.png"
                    em_scale = max(1.0, min(2.5, float(em_vec.get("A", 1.5))))
                    has_emissive = True

    # 3. Save BaseColor RGB
    c_rel = f"{shared_rel}/rough_med.png"
    if bc_rgba is not None:
        c_dst = tex_dir / f"s{slot}_color.png"
        Image.fromarray(bc_rgba[..., :3], mode="RGB").save(c_dst, optimize=True)
        c_rel = f"{mat_rel_base}/t/s{slot}_color.png"

    # 4. Unpack Normal + Roughness + Metalness + AO
    n_rel = f"{shared_rel}/normal_flat.png"
    r_rel = f"{shared_rel}/rough_med.png"
    m_rel = f"{shared_rel}/black.png" if (nrm_path or nr_path or mac_path or mra_path) else f"{shared_rel}/metal_low.png"
    ao_rel = f"{shared_rel}/white.png"
    mac_rgba = None
    mra_rgba = None

    if mac_path is not None:
        with Image.open(mac_path) as im:
            mac_rgba = np.asarray(_resize_pil(im.convert("RGBA"), max_dim, Image.BILINEAR))
    if mra_path is not None:
        with Image.open(mra_path) as im:
            mra_rgba = np.asarray(_resize_pil(im.convert("RGBA"), max_dim, Image.BILINEAR))

    packed_src = nrm_path or nr_path
    if packed_src is not None:
        with Image.open(packed_src) as im:
            pk = np.asarray(_resize_pil(im.convert("RGBA"), max_dim, Image.BILINEAR))
        # Normal: R=Nx, 255-G=Ny, reconstructed Nz
        n_rgb = _unpack_xy_normal_to_opengl(pk[..., 0], pk[..., 1])
        n_dst = tex_dir / f"s{slot}_normal.png"
        Image.fromarray(n_rgb, mode="RGB").save(n_dst, optimize=True)
        n_rel = f"{mat_rel_base}/t/s{slot}_normal.png"

        # Roughness: B channel (with optional RoughnessLow..RoughnessHigh remap)
        r_u8 = pk[..., 2]
        if "RoughnessLow" in scalars or "RoughnessHigh" in scalars:
            r_lo = float(scalars.get("RoughnessLow", 0.0))
            r_hi = float(scalars.get("RoughnessHigh", 1.0))
            r_u8 = _remap_u8(r_u8, r_lo, r_hi)
        r_rel = _save_gray_or_shared(r_u8, tex_dir / f"s{slot}_rough.png", f"{mat_rel_base}/t/s{slot}_rough.png", shared_rel)

        # Metalness: from MACMap.R (if MACMap present) else from packed A channel!
        if mac_rgba is not None:
            if is_translucent:
                # Translucent glass (M_SW_NRMAC_Translucent / M_Weapon_NRMAC_Translucent): avoid metallic mirror glass in CS2
                m_rel = f"{shared_rel}/black.png"
            else:
                m_u8 = mac_rgba[..., 0]
                if "MetallicIndensityLow" in scalars or "MetallicIndensityHeigh" in scalars:
                    m_lo = float(scalars.get("MetallicIndensityLow", 0.0))
                    m_hi = float(scalars.get("MetallicIndensityHeigh", 1.0))
                    m_u8 = _remap_u8(m_u8, m_lo, m_hi)
                m_rel = _save_gray_or_shared(m_u8, tex_dir / f"s{slot}_metal.png", f"{mat_rel_base}/t/s{slot}_metal.png", shared_rel)
        else:
            m_u8 = pk[..., 3]
            m_rel = _save_gray_or_shared(m_u8, tex_dir / f"s{slot}_metal.png", f"{mat_rel_base}/t/s{slot}_metal.png", shared_rel)
    elif nce_path is not None:
        # M_Weapon_NRMAC_Master_HD / VMGen layout: NCEMap RG = DX Normal, MRAMap R=Metallic G=Roughness B=AO
        with Image.open(nce_path) as im:
            nce = np.asarray(_resize_pil(im.convert("RGBA"), max_dim, Image.BILINEAR))
        n_rgb = _unpack_xy_normal_to_opengl(nce[..., 0], nce[..., 1])
        n_dst = tex_dir / f"s{slot}_normal.png"
        Image.fromarray(n_rgb, mode="RGB").save(n_dst, optimize=True)
        n_rel = f"{mat_rel_base}/t/s{slot}_normal.png"
        if mra_rgba is not None:
            m_u8 = mra_rgba[..., 0]
            r_u8 = mra_rgba[..., 1]
            m_rel = _save_gray_or_shared(m_u8, tex_dir / f"s{slot}_metal.png", f"{mat_rel_base}/t/s{slot}_metal.png", shared_rel)
            r_rel = _save_gray_or_shared(r_u8, tex_dir / f"s{slot}_rough.png", f"{mat_rel_base}/t/s{slot}_rough.png", shared_rel)
    elif norm_path is not None:
        with Image.open(norm_path) as im:
            na = np.asarray(_resize_pil(im.convert("RGB"), max_dim, Image.BILINEAR))
        # Handle swizzled BC5 normal if R~254, G~128, B~128
        if float(na[..., 0].mean()) > 200.0 and abs(float(na[..., 2].mean()) - 128.0) < 25.0:
            n_rgb = _unpack_xy_normal_to_opengl(na[..., 2], na[..., 1])
        else:
            n_rgb = _unpack_xy_normal_to_opengl(na[..., 0], na[..., 1])
        n_dst = tex_dir / f"s{slot}_normal.png"
        Image.fromarray(n_rgb, mode="RGB").save(n_dst, optimize=True)
        n_rel = f"{mat_rel_base}/t/s{slot}_normal.png"
        if mra_rgba is not None:
            m_rel = _save_gray_or_shared(mra_rgba[..., 0], tex_dir / f"s{slot}_metal.png", f"{mat_rel_base}/t/s{slot}_metal.png", shared_rel)
            r_rel = _save_gray_or_shared(mra_rgba[..., 1], tex_dir / f"s{slot}_rough.png", f"{mat_rel_base}/t/s{slot}_rough.png", shared_rel)

    # Ambient Occlusion: MACMap.G or MRAMap.B if present, else BaseColorMap.A (_CA) when not a masked cutout alpha
    if mac_rgba is not None:
        ao_rel = _save_gray_or_shared(mac_rgba[..., 1], tex_dir / f"s{slot}_ao.png", f"{mat_rel_base}/t/s{slot}_ao.png", shared_rel)
    elif mra_rgba is not None:
        ao_rel = _save_gray_or_shared(mra_rgba[..., 2], tex_dir / f"s{slot}_ao.png", f"{mat_rel_base}/t/s{slot}_ao.png", shared_rel)
    elif bc_rgba is not None and not (is_masked and trans_path is None):
        if int(bc_rgba[..., 3].min()) < 250:
            ao_rel = _save_gray_or_shared(bc_rgba[..., 3], tex_dir / f"s{slot}_ao.png", f"{mat_rel_base}/t/s{slot}_ao.png", shared_rel)

    # 5. Transparency / OpacityMask
    alpha_lines = []
    if is_masked:
        mask_u8 = None
        if trans_path is not None:
            with Image.open(trans_path) as im:
                mask_u8 = np.asarray(_resize_pil(im.convert("RGB"), max_dim, Image.BILINEAR))[..., 0]
        elif mac_rgba is not None:
            mask_u8 = mac_rgba[..., 2]
        elif bc_rgba is not None:
            mask_u8 = bc_rgba[..., 3]
        if mask_u8 is not None:
            a_dst = tex_dir / f"s{slot}_alpha.png"
            Image.fromarray(mask_u8, mode="L").save(a_dst, optimize=True)
            a_rel = f"{mat_rel_base}/t/s{slot}_alpha.png"
            alpha_lines.append("\tF_ALPHA_TEST 1")
            alpha_lines.append(f'\tg_flAlphaTestReference "{clip_val:.3f}"')
            alpha_lines.append("\tF_TRANSLUCENT 0")
            alpha_lines.append(f'\tTextureTranslucency "{a_rel}"')
        else:
            alpha_lines.append("\tF_ALPHA_TEST 0")
            alpha_lines.append("\tF_TRANSLUCENT 0")
    elif is_translucent:
        op_u8 = None
        if trans_path is not None:
            with Image.open(trans_path) as im:
                t_u8 = np.asarray(_resize_pil(im.convert("RGB"), max_dim, Image.BILINEAR))[..., 0]
            op_scalar = max(0.0, min(1.0, float(scalars.get("Opacity", 0.0))))
            t_f = t_u8.astype(np.float32) / 255.0
            # Verified on M_Collection_Transparent_HD: Opacity=0 -> TransparentMap.R; TransparentMap=0 -> Opacity
            op_f = np.clip(t_f + (1.0 - t_f) * op_scalar, 0.0, 1.0)
            op_u8 = np.rint(op_f * 255.0).astype(np.uint8)
        elif mac_rgba is not None:
            op_u8 = mac_rgba[..., 2]
            if "OpacityMaskMin" in scalars or "OpacityMaskMax" in scalars:
                o_lo = float(scalars.get("OpacityMaskMin", 0.0))
                o_hi = float(scalars.get("OpacityMaskMax", 1.0))
                op_u8 = _remap_u8(op_u8, o_lo, o_hi)
        if op_u8 is not None:
            a_dst = tex_dir / f"s{slot}_alpha.png"
            Image.fromarray(op_u8, mode="L").save(a_dst, optimize=True)
            a_rel = f"{mat_rel_base}/t/s{slot}_alpha.png"
            alpha_lines.append("\tF_ALPHA_TEST 0")
            alpha_lines.append("\tF_TRANSLUCENT 1")
            alpha_lines.append('\tg_flOpacityScale "1.0"')
            alpha_lines.append(f'\tTextureTranslucency "{a_rel}"')
        else:
            alpha_lines.append("\tF_ALPHA_TEST 0")
            alpha_lines.append("\tF_TRANSLUCENT 0")
    else:
        alpha_lines.append("\tF_ALPHA_TEST 0")
        alpha_lines.append("\tF_TRANSLUCENT 0")

    if two_sided:
        alpha_lines.append("\tF_RENDER_BACKFACES 1")

    em_block = (
        f'\tF_SELF_ILLUM 1\n\tg_flSelfIllumScale "{em_scale:.2f}"\n\tg_vSelfIllumTint "[1.0 1.0 1.0 1.0]"\n\tTextureSelfIllumMask "{em_mask_rel}"\n'
        if has_emissive else "\tF_SELF_ILLUM 0\n"
    )

    vmat_txt = (
        "Layer0\n{\n"
        '\tshader "csgo_complex.vfx"\n'
        "\tF_METALNESS_TEXTURE 1\n"
        f"{em_block}"
        + "\n".join(alpha_lines) + "\n"
        f'\tTextureColor "{c_rel}"\n'
        f'\tTextureNormal "{n_rel}"\n'
        f'\tTextureRoughness "{r_rel}"\n'
        f'\tTextureMetalness "{m_rel}"\n'
        f'\tTextureAmbientOcclusion "{ao_rel}"\n'
        "}\n"
    )
    return vmat_txt, {
        "mode": "pbr_unpacked",
        "blend": blend_mode,
        "emissive": has_emissive,
        "two_sided": two_sided,
        "has_ao": ao_rel != f"{shared_rel}/white.png",
    }
