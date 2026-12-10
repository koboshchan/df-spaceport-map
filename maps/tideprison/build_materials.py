import collections
import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from PIL import Image

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT = Path(r"F:\dfcs\df-tideprison-20261208")
ASSETS = ROOT / "assets"
RAW_TEX = ASSETS / "textures"
CONTENT = ROOT / "content" / "tideprison"
GAME = ROOT / "game" / "tideprison"
MAT_OUT = CONTENT / "materials" / "df_tp"
TEX_OUT = MAT_OUT / "t2"
SHARED_OUT = MAT_OUT / "shared"
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC_EXE = CS / "game" / "bin" / "win64" / "resourcecompiler.exe"

CONST_THRESH = 0.02

# Never sample UE4 Chinese error / debug / checkerboard placeholder textures!
BAD_TEX_SUBSTRINGS = (
    "t_default_badtips",
    "badtips",
    "defaulttexture",
    "defaultdiffuse",
    "t_default_white_error",
    "checker",
    "worldgridmaterial",
)


def is_bad_tex_path(tp: str | None) -> bool:
    if not tp:
        return True
    lo = tp.lower()
    return any(b in lo for b in BAD_TEX_SUBSTRINGS)


def ensure_junction(link: Path, target: Path):
    if link.exists():
        return
    link.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def setup_sandbox():
    MAT_OUT.mkdir(parents=True, exist_ok=True)
    TEX_OUT.mkdir(parents=True, exist_ok=True)
    SHARED_OUT.mkdir(parents=True, exist_ok=True)
    (CONTENT / "models" / "df_tp").mkdir(parents=True, exist_ok=True)
    (CONTENT / "models" / "df_tp_terrain").mkdir(parents=True, exist_ok=True)
    (CONTENT / "maps").mkdir(parents=True, exist_ok=True)
    GAME.mkdir(parents=True, exist_ok=True)

    ensure_junction(ROOT / "game" / "csgo", CS / "game" / "csgo")
    ensure_junction(ROOT / "game" / "core", CS / "game" / "core")
    ensure_junction(ROOT / "game" / "single_ro", Path(r"F:\dfcs\df-spaceport-single-20261201\game\single"))

    gi = (CS / "game" / "csgo" / "gameinfo.gi").read_text(encoding="utf-8")
    gi = gi.replace("Game\tcsgo", "Game\ttideprison\n\t\t\tGame\tsingle_ro\n\t\t\tGame\tcsgo", 1)
    gi = gi.replace("Mod\t\tcsgo", "Mod\t\ttideprison", 1)
    (GAME / "gameinfo.gi").write_text(gi, encoding="utf-8")

    Image.new("RGB", (4, 4), (160, 160, 160)).save(SHARED_OUT / "rough_med.png")
    Image.new("RGB", (4, 4), (128, 128, 128)).save(SHARED_OUT / "grey_mid.png")
    Image.new("RGB", (4, 4), (255, 255, 255)).save(SHARED_OUT / "white.png")
    Image.new("RGB", (4, 4), (128, 128, 255)).save(SHARED_OUT / "normal_flat.png")
    Image.new("RGB", (4, 4), (0, 0, 0)).save(SHARED_OUT / "black.png")
    Image.new("RGB", (4, 4), (40, 90, 115)).save(SHARED_OUT / "water_color.png")


def srgb_to_lin(x: np.ndarray) -> np.ndarray:
    c = np.clip(x, 0.0, 1.0)
    return np.where(c <= 0.04045, c / 12.92, np.power((c + 0.055) / 1.055, 2.4))


def lin_to_srgb(x: np.ndarray) -> np.ndarray:
    c = np.clip(x, 0.0, 1.0)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * np.power(np.maximum(c, 1e-8), 1.0 / 2.4) - 0.055)


def to_u8_srgb(lin_rgb: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(lin_to_srgb(lin_rgb) * 255.0), 0, 255).astype(np.uint8)


def to_u8_lin(x: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(np.clip(x, 0.0, 1.0) * 255.0), 0, 255).astype(np.uint8)


def target_dims(w: int, h: int, cap: int) -> tuple[int, int]:
    mx = max(w, h)
    if mx <= cap:
        return (w, h)
    scale = cap / float(mx)
    nw = max(4, int(round(w * scale)))
    nh = max(4, int(round(h * scale)))

    def snap_p2(v: int) -> int:
        p = 4
        while p * 2 <= v:
            p *= 2
        return p * 2 if (p * 2 - v < v - p and p * 2 <= cap) else p

    if (w & (w - 1) == 0) and (h & (h - 1) == 0):
        return (snap_p2(nw), snap_p2(nh))
    return (nw, nh)


def resize_img_alpha_safe(im: Image.Image, td: tuple[int, int], resample) -> np.ndarray:
    # CRITICAL: Split bands before resizing so PIL never premultiplies RGB by Alpha!
    bands = [b.resize(td, resample) for b in im.split()]
    return np.stack([np.asarray(b, dtype=np.float32) / 255.0 for b in bands], axis=-1)


def load_tex_f32(
    tp: str | None,
    tex_index: dict,
    tex_meta: dict,
    cap: int = 512,
    dims: tuple[int, int] | None = None,
    resample=Image.Resampling.BILINEAR,
    force_linear: bool | None = None,
) -> tuple[np.ndarray, dict] | None:
    if is_bad_tex_path(tp):
        return None
    fn = tex_index.get(tp)
    if not fn:
        return None
    p = RAW_TEX / fn
    if not p.exists():
        return None
    meta = tex_meta.get(tp) or {"srgb": True, "format": "PF_DXT5"}
    try:
        with Image.open(p) as im:
            im_rgba = im.convert("RGBA")
            w, h = im_rgba.size
            td = None
            if dims is not None and (w, h) != dims:
                td = dims
            elif dims is None:
                cand = target_dims(w, h, cap)
                if cand != (w, h):
                    td = cand
            if td is not None:
                arr = resize_img_alpha_safe(im_rgba, td, resample)
            else:
                arr = np.asarray(im_rgba, dtype=np.float32) / 255.0
    except Exception:
        return None
    is_srgb = bool(meta.get("srgb", True)) if force_linear is None else (not force_linear)
    if is_srgb:
        arr = arr.copy()
        arr[..., :3] = srgb_to_lin(arr[..., :3])
    return arr, meta


def load_tiled_f32(
    tp: str | None,
    tex_index: dict,
    tex_meta: dict,
    tile_x: float,
    tile_y: float | None,
    out_hw: tuple[int, int],
    force_linear: bool | None = None,
) -> tuple[np.ndarray, dict] | None:
    if is_bad_tex_path(tp):
        return None
    fn = tex_index.get(tp)
    if not fn:
        return None
    p = RAW_TEX / fn
    if not p.exists():
        return None
    meta = tex_meta.get(tp) or {"srgb": True, "format": "PF_DXT5"}
    if tile_y is None:
        tile_y = tile_x
    try:
        with Image.open(p) as im:
            arr = np.asarray(im.convert("RGBA"), dtype=np.float32) / 255.0
    except Exception:
        return None
    h, w, _ = arr.shape
    th, tw = out_hw
    ys = (np.linspace(0.0, float(tile_y), th, endpoint=False) % 1.0) * h
    xs = (np.linspace(0.0, float(tile_x), tw, endpoint=False) % 1.0) * w
    y0 = np.floor(ys).astype(np.int32) % h
    x0 = np.floor(xs).astype(np.int32) % w
    y1 = (y0 + 1) % h
    x1 = (x0 + 1) % w
    fy = (ys - np.floor(ys))[:, None, None].astype(np.float32)
    fx = (xs - np.floor(xs))[None, :, None].astype(np.float32)
    c00 = arr[y0[:, None], x0[None, :]]
    c10 = arr[y0[:, None], x1[None, :]]
    c01 = arr[y1[:, None], x0[None, :]]
    c11 = arr[y1[:, None], x1[None, :]]
    out = (c00 * (1.0 - fx) + c10 * fx) * (1.0 - fy) + (c01 * (1.0 - fx) + c11 * fx) * fy
    is_srgb = bool(meta.get("srgb", True)) if force_linear is None else (not force_linear)
    if is_srgb:
        out[..., :3] = srgb_to_lin(out[..., :3])
    return out, meta


def resize_f32_hw(arr: np.ndarray, target_hw: tuple[int, int]) -> np.ndarray:
    if arr.shape[:2] == target_hw:
        return arr
    th, tw = target_hw
    if arr.ndim == 2:
        im = Image.fromarray(to_u8_lin(arr), mode="L").resize((tw, th), Image.Resampling.BILINEAR)
        return np.asarray(im, dtype=np.float32) / 255.0
    chans = [
        np.asarray(Image.fromarray(to_u8_lin(arr[..., c]), mode="L").resize((tw, th), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
        for c in range(arr.shape[2])
    ]
    return np.stack(chans, axis=-1)


def get_sca(scas: dict, name: str, default: float) -> float:
    if name in scas and scas[name] is not None:
        return float(scas[name])
    ns = name.strip().lower()
    for k, v in scas.items():
        if k.strip().lower() == ns and v is not None:
            return float(v)
    return float(default)


def get_vec(vecs: dict, *names, default=(1.0, 1.0, 1.0, 1.0)) -> np.ndarray:
    for name in names:
        v = vecs.get(name)
        if v is None:
            ns = name.strip().lower()
            for k, val in vecs.items():
                if k.strip().lower() == ns:
                    v = val
                    break
        if isinstance(v, dict):
            return np.array([
                float(v.get("R", default[0])),
                float(v.get("G", default[1])),
                float(v.get("B", default[2])),
                float(v.get("A", default[3])),
            ], dtype=np.float32)
    return np.array(default, dtype=np.float32)


def get_sw(sws: dict, *names, default: bool = False) -> bool:
    for name in names:
        if name in sws:
            return bool(sws[name])
        ns = name.strip().lower()
        for k, val in sws.items():
            if k.strip().lower() == ns:
                return bool(val)
    return default


def unpack_normal(rgba: np.ndarray) -> np.ndarray:
    """Exact Spaceport DXBC normal unpack: DirectX (-Y) preserved directly for CS2 csgo_complex.vfx!"""
    nx = rgba[..., 0] * 2.0 - 1.0
    ny = rgba[..., 1] * 2.0 - 1.0
    nz = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0.0, 1.0))
    N = np.stack([nx, ny, nz], axis=-1)
    return N / np.maximum(np.linalg.norm(N, axis=-1, keepdims=True), 1e-5)


def normalize_n(N: np.ndarray) -> np.ndarray:
    return N / np.maximum(np.linalg.norm(N, axis=-1, keepdims=True), 1e-5)


def pack_normal_u8(N: np.ndarray) -> np.ndarray:
    N = normalize_n(N)
    out = np.empty((N.shape[0], N.shape[1], 3), dtype=np.uint8)
    out[..., 0] = np.clip(np.rint((N[..., 0] * 0.5 + 0.5) * 255.0), 0, 255).astype(np.uint8)
    out[..., 1] = np.clip(np.rint((N[..., 1] * 0.5 + 0.5) * 255.0), 0, 255).astype(np.uint8)
    out[..., 2] = np.clip(np.rint((N[..., 2] * 0.5 + 0.5) * 255.0), 0, 255).astype(np.uint8)
    return out


def rnm_blend(n_a: np.ndarray, n_b: np.ndarray, detail_scale: float = 1.0) -> np.ndarray:
    if detail_scale < 0.999:
        flat = np.array([0.0, 0.0, 1.0], dtype=np.float32)
        n_b = n_b + (1.0 - float(np.clip(detail_scale, 0.0, 1.0))) * (flat - n_b)
    t = np.stack([n_a[..., 0], n_a[..., 1], n_a[..., 2] + 1.0], axis=-1)
    u = np.stack([-n_b[..., 0], -n_b[..., 1], n_b[..., 2]], axis=-1)
    dot = np.sum(t * u, axis=-1, keepdims=True)
    return normalize_n(t * dot - t[..., 2:3] * u)


def save_dedup_png(arr_u8: np.ndarray, mode: str, kind: str) -> str:
    h = hashlib.sha256()
    h.update(f"{kind}:{mode}:{arr_u8.shape}:".encode("ascii"))
    h.update(np.ascontiguousarray(arr_u8).tobytes())
    digest = h.hexdigest()[:16]
    fname = f"t_{kind}_{digest}.png"
    dst = TEX_OUT / fname
    if not dst.exists():
        tmp = TEX_OUT / f".tmp_{os.getpid()}_{fname}"
        Image.fromarray(arr_u8, mode=mode).save(tmp, format="PNG", optimize=False, compress_level=6)
        try:
            os.replace(tmp, dst)
        except OSError:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
    return f"materials/df_tp/t2/{fname}"


def emit_color(lin_rgb: np.ndarray) -> str:
    u8 = to_u8_srgb(lin_rgb)
    if np.max(np.ptp(u8.reshape(-1, 3), axis=0)) <= 4:
        mc = np.mean(u8.reshape(-1, 3), axis=0) / 255.0
        return f"[{mc[0]:.6f} {mc[1]:.6f} {mc[2]:.6f} 0.000000]"
    return save_dedup_png(u8, "RGB", "c")


def emit_normal(N: np.ndarray | None) -> str:
    if N is None:
        return "[0.500000 0.500000 1.000000 0.000000]"
    if float(np.abs(N[..., 0]).max()) <= 0.015 and float(np.abs(N[..., 1]).max()) <= 0.015:
        return "[0.500000 0.500000 1.000000 0.000000]"
    return save_dedup_png(pack_normal_u8(N), "RGB", "n")


def emit_scalar_tex(arr: np.ndarray | None, default_val: float, kind: str) -> str:
    if arr is None:
        return f"[{default_val:.6f} {default_val:.6f} {default_val:.6f} 0.000000]"
    mn, mx = float(arr.min()), float(arr.max())
    if mx - mn < CONST_THRESH:
        v = float(np.clip(arr.mean(), 0.0, 1.0))
        return f"[{v:.6f} {v:.6f} {v:.6f} 0.000000]"
    return save_dedup_png(to_u8_lin(arr), "L", kind)


def emit_metal(arr: np.ndarray | None) -> tuple[bool, float, str | None]:
    if arr is None:
        return False, 0.0, None
    mn, mx = float(arr.min()), float(arr.max())
    if (mx - mn) < CONST_THRESH or mx <= 0.05:
        v = float(np.clip(arr.mean(), 0.0, 1.0))
        return False, (0.0 if v < 0.02 or mx <= 0.05 else v), None
    return True, 0.0, save_dedup_png(to_u8_lin(arr), "L", "m")


def apply_uv1_overlay(base_lin: np.ndarray, rough: np.ndarray | None, ov_tp: str | None, tex_index: dict, tex_meta: dict, scas: dict, use_full_spatial: bool = False):
    if is_bad_tex_path(ov_tp):
        return base_lin, rough
    cap = base_lin.shape[0] if use_full_spatial else 128
    loaded = load_tex_f32(ov_tp, tex_index, tex_meta, cap=cap)
    if loaded is None:
        return base_lin, rough
    ov_raw, _ = loaded
    if use_full_spatial:
        ov = resize_f32_hw(ov_raw, base_lin.shape[:2])
    else:
        mean_ov = np.mean(ov_raw, axis=(0, 1), dtype=np.float32)
        ov = mean_ov[None, None, :]
    op = get_sca(scas, "Overlay_Opcaity", 0.0)
    swb = get_sca(scas, "SwitchBlend", 0.0)
    if swb > 1e-5:
        base_lin = base_lin + ov[..., 3:4] * (ov[..., :3] - base_lin)
    else:
        ov_adj = ov[..., :3] + op * (0.5 - ov[..., :3])
        base_lin = 2.0 * base_lin * ov_adj
    ov_use_r = get_sca(scas, "OverlayUseRoughness", 0.0)
    if rough is not None and abs(ov_use_r) > 1e-5:
        a = ov[..., 3] if use_full_spatial else float(ov[0, 0, 3])
        if use_full_spatial and a.shape[:2] != rough.shape[:2]:
            a = resize_f32_hw(a, rough.shape[:2])
        ps_ov = np.where(a >= 0.5, 1.0 - 2.0 * (1.0 - a) * (1.0 - rough), 2.0 * a * rough)
        rough = np.clip(rough + ov_use_r * (ps_ov - rough), 0.04, 1.0)
    return np.clip(base_lin, 0.0, 1.0), rough


def process_one_material(args):
    mpath, info, tex_index, tex_meta, decal_flags = args
    is_decal_only, needs_decal_clone = decal_flags
    h16 = info["hash"]
    name = info.get("name", h16)
    blend_mode = info.get("blendMode", "BLEND_Opaque")
    two_sided = bool(info.get("twoSided", False))
    clip_val = float(info.get("opacityClip", 0.3333))
    parent_chain = info.get("parentChain") or []
    root = parent_chain[-1] if parent_chain else ""
    root_lo = root.lower()
    scalars = info.get("scalars") or {}
    vectors = info.get("vectors") or {}
    switches = info.get("switches") or {}
    texs = info.get("textures") or {}

    def pick_tp(*pnames) -> str | None:
        for pn in pnames:
            for k in (pn, pn + "_SVT"):
                tp = texs.get(k)
                if tp and not is_bad_tex_path(tp) and tp in tex_index:
                    return tp
        return None

    vmat_p = MAT_OUT / f"mat_{h16}.vmat"
    if root_lo in ("fogbox_exclude", "m_fogbox_exclude") or "fogbox" in root_lo or "warningmesh" in root_lo:
        # Invisible helper/fog-exclude volumes must NEVER render as opaque grey boxes!
        vmat_p.write_text(
            'Layer0\n{\n\tshader "csgo_complex.vfx"\n\tF_METALNESS_TEXTURE 0\n\tg_flMetalness "0.000000"\n'
            '\tF_SELF_ILLUM 0\n\tF_ALPHA_TEST 0\n\tF_TRANSLUCENT 1\n\tg_flOpacityScale "0.00"\n'
            '\tTextureColor "[0.500000 0.500000 0.500000 0.000000]"\n\tTextureNormal "[0.500000 0.500000 1.000000 0.000000]"\n'
            '\tTextureRoughness "[0.800000 0.800000 0.800000 0.000000]"\n'
            '\tTextureAmbientOcclusion "[1.000000 1.000000 1.000000 0.000000]"\n'
            '\tTextureTranslucency "materials/df_tp/shared/black.png"\n}\n',
            encoding="utf-8",
        )
        return [(str(vmat_p), "invisible_helper")]

    is_water = "water" in name.lower() or "water" in root_lo or "river" in name.lower()
    is_glass = root == "M_VariousGlassMaster" or ("glass" in name.lower() and blend_mode == "BLEND_Translucent") or ("window" in name.lower() and blend_mode == "BLEND_Translucent")
    is_matblend = root_lo.startswith("m_matblend_")
    is_rock = root in ("M_HD_AdvancedRockPro", "M_General_Rock") or "advancedrock" in root_lo
    is_decal = "decal" in root_lo
    is_foliage = (not is_rock and not is_matblend and not is_decal and not is_glass) and (
        "speedtree" in root_lo or "foliage" in root_lo or "vegetation" in mpath.lower() or "BaseColorOpacity" in texs
    )

    # Native UVScale_Offset (used by BasePBR / TwoLayerDiffuse / etc.)
    uv_so = get_vec(vectors, "UVScale_Offset", default=(1.0, 1.0, 0.0, 0.0))
    uv_sx = float(uv_so[0]) if abs(float(uv_so[0])) > 1e-4 else 1.0
    uv_sy = float(uv_so[1]) if abs(float(uv_so[1])) > 1e-4 else 1.0
    uv_ox, uv_oy = float(uv_so[2]), float(uv_so[3])

    # ======================== 1. WATER ========================
    if is_water and not pick_tp("BaseColorMap", "01_R_Base"):
        vmat_p.write_text(
            'Layer0\n{\n'
            '\tshader "csgo_complex.vfx"\n'
            '\tF_METALNESS_TEXTURE 0\n'
            '\tg_flMetalness "0.000000"\n'
            '\tF_SELF_ILLUM 0\n'
            '\tF_ALPHA_TEST 0\n'
            '\tF_TRANSLUCENT 1\n'
            '\tg_flOpacityScale "0.78"\n'
            '\tTextureColor "materials/df_tp/shared/water_color.png"\n'
            '\tTextureNormal "[0.500000 0.500000 1.000000 0.000000]"\n'
            '\tTextureRoughness "[0.080000 0.080000 0.080000 0.000000]"\n'
            '\tTextureAmbientOcclusion "[1.000000 1.000000 1.000000 0.000000]"\n'
            '\tTextureTranslucency "materials/df_tp/shared/white.png"\n'
            '}\n',
            encoding="utf-8",
        )
        return [(str(vmat_p), "water")]

    # ======================== 2. GLASS (non-blooming matte-tinted translucent CS2 glass) ========================
    if is_glass:
        bcs = get_vec(vectors, "BaseColorScaler", "BaseColorTint", "TintColor", "BaseColor", default=(0.06, 0.09, 0.11, 1.0))[:3]
        tint_srgb = np.clip(lin_to_srgb(np.clip(bcs, 0.02, 0.12)), 0.08, 0.35)
        opac = float(np.clip(get_sca(scalars, "OpacityMaskMax", 0.26), 0.22, 0.32))
        lines = [
            "Layer0", "{",
            '\tshader "csgo_complex.vfx"',
            "\tF_METALNESS_TEXTURE 0",
            "\tF_SELF_ILLUM 0",
            "\tF_ALPHA_TEST 0",
            "\tF_TRANSLUCENT 1",
            "\tF_DO_NOT_CAST_SHADOWS 1",
            "\tF_RENDER_BACKFACES 1",
            '\tg_flMetalness "0.000000"',
            f'\tg_flOpacityScale "{opac:.4f}"',
            f'\tTextureColor "[{tint_srgb[0]:.6f} {tint_srgb[1]:.6f} {tint_srgb[2]:.6f} 0.000000]"',
            '\tTextureNormal "[0.500000 0.500000 1.000000 0.000000]"',
            '\tTextureRoughness "[0.280000 0.280000 0.280000 0.000000]"',
            '\tTextureAmbientOcclusion "[1.000000 1.000000 1.000000 0.000000]"',
            '\tTextureTranslucency "[1.000000 1.000000 1.000000 0.000000]"',
            '\tSystemAttributes\n\t{\n\t\tPhysicsSurfaceProperties "glass"\n\t}',
            "}",
        ]
        vmat_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return [(str(vmat_p), "glass")]

    # ======================== 3. MATBLEND (Exact Spaceport DXBC bake_matblend_550.py) ========================
    if is_matblend and pick_tp("01_R_Base", "02_G_Base"):
        SZ = 512
        SZ_AUX = 256
        is_props = root == "M_MatBlend_Props_Master"
        is_ground = root == "M_MatBlend_Ground_Master"
        is_three_ground = root == "M_MatBlend_ThreeGround_Master"
        props_uv0_mask = is_props and (get_sw(switches, "use UV?", default=True) is not False)
        use_overlay = get_sw(switches, "UseOverlay", default=False)
        ground_water_level = is_ground and get_sw(switches, "WaterLevel", default=False)

        t1 = get_sca(scalars, "Texcoord_01_R", 1.0)
        t2 = get_sca(scalars, "Texcoord_02_G", 1.0)
        t3 = get_sca(scalars, "Texcoord_03_B", 1.0)
        if abs(t1) < 1e-3: t1 = 1.0
        if abs(t2) < 1e-3: t2 = 1.0
        if abs(t3) < 1e-3: t3 = 1.0

        c1_r = load_tiled_f32(pick_tp("01_R_Base"), tex_index, tex_meta, t1, t1, (SZ, SZ))
        c2_r = load_tiled_f32(pick_tp("02_G_Base"), tex_index, tex_meta, t2, t2, (SZ, SZ))
        c3_r = load_tiled_f32(pick_tp("03_B_Base"), tex_index, tex_meta, t3, t3, (SZ, SZ))
        c1 = c1_r[0] if c1_r else (c2_r[0].copy() if c2_r else np.full((SZ, SZ, 4), 0.35, dtype=np.float32))
        c2 = c2_r[0] if c2_r else c1.copy()
        c3 = c3_r[0] if c3_r else None

        # BlendMask: UV0 for Props (use UV?=True), spatial mean for UV3 (Structures/Ground/ThreeGround)!
        bm_r = load_tex_f32(pick_tp("BlendMask"), tex_index, tex_meta, cap=SZ if props_uv0_mask else 128, dims=(SZ, SZ) if props_uv0_mask else None, force_linear=True)
        if bm_r is None:
            mask = np.zeros((SZ, SZ, 4), dtype=np.float32)
            mask[..., 0] = 1.0
        elif props_uv0_mask:
            mask = bm_r[0]
        else:
            mean_m = np.mean(bm_r[0], axis=(0, 1), dtype=np.float32)
            mask = np.broadcast_to(mean_m[None, None, :], (SZ, SZ, 4)).copy()

        m1_r = load_tiled_f32(pick_tp("01_R_MRA"), tex_index, tex_meta, t1, t1, (SZ, SZ), force_linear=True)
        m2_r = load_tiled_f32(pick_tp("02_G_MRA"), tex_index, tex_meta, t2, t2, (SZ, SZ), force_linear=True)
        m3_r = load_tiled_f32(pick_tp("03_B_MRA"), tex_index, tex_meta, t3, t3, (SZ, SZ), force_linear=True)
        mra1 = m1_r[0] if m1_r else np.stack([np.zeros((SZ, SZ)), np.full((SZ, SZ), 0.65), np.ones((SZ, SZ))], axis=-1).astype(np.float32)
        mra2 = m2_r[0] if m2_r else mra1.copy()
        mra3 = m3_r[0] if m3_r else None

        cover_scale = get_sca(scalars, "Heightblend Cover Scale", 1.0)
        base_scale = get_sca(scalars, "Heightblend Base Scale", 1.0)
        hb_offset = get_sca(scalars, "Heightblend Offset", 0.0)
        hb_hardness = get_sca(scalars, "Heightblend Hardness", 5.0)
        hb_origin = get_sca(scalars, "HeightBlend Origin", 1.0)
        hb_origin_tint = get_sca(scalars, "HeightBlend Origin_TintColor", 1.0)

        dh = c1[..., 3] * cover_scale - c2[..., 3] * base_scale
        hb_bias = ((base_scale - cover_scale) - 1.0) * 0.5 + hb_offset
        s1 = get_vec(vectors, "BaseColorScaler_01_R", default=(1, 1, 1, 1))[:3]
        s2 = get_vec(vectors, "BaseColorScaler_02_G", default=(1, 1, 1, 1))[:3]
        s3 = get_vec(vectors, "BaseColorScaler_03_B", default=(1, 1, 1, 1))[:3]

        w_l3 = None
        if is_three_ground:
            orig4 = np.array([
                get_sca(scalars, "HeightBlend Origin R", 1.0),
                get_sca(scalars, "HeightBlend Origin G", 1.0),
                get_sca(scalars, "HeightBlend Origin Water", 1.0),
                get_sca(scalars, "HeightBlend Origin_LayerB", 1.0),
            ], dtype=np.float32)
            m4 = np.stack([mask[..., 0], mask[..., 1], mask[..., 3], mask[..., 2]], axis=-1)
            hb = (m4 + hb_bias + dh[..., None]) * hb_hardness
            w = np.clip(orig4 * (m4 - hb) + hb, 0.0, 1.0)
            w_12 = 1.0 - w[..., 0]
            w_l3 = w[..., 1]
            w_B = w[..., 3]
            base = c1[..., :3] * s1 + w_12[..., None] * (c2[..., :3] * s2 - c1[..., :3] * s1)
            metal = mra1[..., 0] + w_12 * (mra2[..., 0] - mra1[..., 0])
            rough = mra1[..., 1] + w_12 * (mra2[..., 1] - mra1[..., 1])
            ao = mra1[..., 2] + w_12 * (mra2[..., 2] - mra1[..., 2])
            if c3 is not None:
                base = base + w_l3[..., None] * (c3[..., :3] * s3 - base)
                if mra3 is not None:
                    metal = metal + w_l3 * (mra3[..., 0] - metal)
                    rough = rough + w_l3 * (mra3[..., 1] - rough)
                    ao = ao + w_l3 * (mra3[..., 2] - ao)
            tint_b = get_vec(vectors, "Layer B", default=(0.93, 0.93, 0.93, 0.0))
            base = base + (w_B * tint_b[3])[..., None] * (tint_b[:3] - base)
        else:
            m4 = np.stack([mask[..., 0], mask[..., 3], mask[..., 1], mask[..., 2]], axis=-1)
            orig4 = np.array([hb_origin, hb_origin, hb_origin_tint, hb_origin_tint], dtype=np.float32)
            hb = (m4 + hb_bias + dh[..., None]) * hb_hardness
            w = np.clip(orig4 * (m4 - hb) + hb, 0.0, 1.0)
            w_R, w_A, w_G, w_B = w[..., 0], w[..., 1], w[..., 2], w[..., 3]
            w_12 = 1.0 - w_R
            base = c1[..., :3] * s1 + w_12[..., None] * (c2[..., :3] * s2 - c1[..., :3] * s1)
            metal = mra1[..., 0] + w_12 * (mra2[..., 0] - mra1[..., 0])
            rough = mra1[..., 1] + w_12 * (mra2[..., 1] - mra1[..., 1])
            ao = mra1[..., 2] + w_12 * (mra2[..., 2] - mra1[..., 2])

            is_three = ((is_props and get_sw(switches, "Three Layers?", default=False)) or (is_ground and not ground_water_level)) and (c3 is not None)
            if is_three:
                w_l3 = w_A
                base = base + w_l3[..., None] * (c3[..., :3] * s3 - base)
                if mra3 is not None:
                    metal = metal + w_l3 * (mra3[..., 0] - metal)
                    rough = rough + w_l3 * (mra3[..., 1] - rough)
                    ao = ao + w_l3 * (mra3[..., 2] - ao)

            t01 = get_vec(vectors, "Layer01Tint", default=(0.93, 0.93, 0.93, 0.0))
            t02 = get_vec(vectors, "Layer02Tint", default=(0.93, 0.93, 0.93, 0.0))
            base = base + (w_G * t01[3])[..., None] * (t01[:3] - base)
            base = base + (w_B * t02[3])[..., None] * (t02[:3] - base)
            if is_ground:
                metal = np.clip(metal + w_G * (get_sca(scalars, "Layer01Metal", 1.0) - metal), 0.0, 1.0)
                metal = np.clip(metal + w_B * (get_sca(scalars, "Layer02Metal", 1.0) - metal), 0.0, 1.0)
                rough = rough + w_G * (get_sca(scalars, "Layer01Roughness", 1.0) * mra1[..., 1] - rough)
                rough = rough + w_B * (get_sca(scalars, "Layer02Roughness", 1.0) * mra2[..., 1] - rough)
            else:
                metal = np.clip(metal + w_G * (get_sca(scalars, "Layer01Metal", 0.0) - metal), 0.0, 1.0)
                metal = np.clip(metal + w_B * (get_sca(scalars, "Layer02Metal", 0.0) - metal), 0.0, 1.0)
                rough = rough + w_G * (get_sca(scalars, "Layer01Roughness", 1.0) - rough)
                rough = rough + w_B * (get_sca(scalars, "Layer02Roughness", 1.0) - rough)

        if use_overlay and pick_tp("Overlay_ColorMap"):
            base, rough = apply_uv1_overlay(base, rough, pick_tp("Overlay_ColorMap"), tex_index, tex_meta, scalars, use_full_spatial=props_uv0_mask)

        base = np.clip(base, 0.0, 1.0)
        rough = np.clip(resize_f32_hw(rough, (SZ_AUX, SZ_AUX)), 0.04, 1.0)
        metal = np.clip(resize_f32_hw(metal, (SZ_AUX, SZ_AUX)), 0.0, 1.0)
        ao = np.clip(resize_f32_hw(ao, (SZ_AUX, SZ_AUX)), 0.0, 1.0)

        # Blend micro normals + Props macro NormalMap RNM!
        n1_r = load_tiled_f32(pick_tp("01_R_Normal"), tex_index, tex_meta, t1, t1, (SZ_AUX, SZ_AUX), force_linear=True)
        n2_r = load_tiled_f32(pick_tp("02_G_Normal"), tex_index, tex_meta, t2, t2, (SZ_AUX, SZ_AUX), force_linear=True)
        n3_r = load_tiled_f32(pick_tp("03_B_Normal"), tex_index, tex_meta, t3, t3, (SZ_AUX, SZ_AUX), force_linear=True) if w_l3 is not None else None
        w12_aux = resize_f32_hw(w_12, (SZ_AUX, SZ_AUX))
        N_cur = None
        if n1_r is not None:
            N1 = unpack_normal(n1_r[0])
            if n2_r is not None:
                N2 = unpack_normal(n2_r[0])
                N_cur = normalize_n(N1 + w12_aux[..., None] * (N2 - N1))
            else:
                N_cur = N1
            if n3_r is not None and w_l3 is not None:
                N3 = unpack_normal(n3_r[0])
                N_cur = normalize_n(N_cur + resize_f32_hw(w_l3, (SZ_AUX, SZ_AUX))[..., None] * (N3 - N_cur))
        if is_props and pick_tp("NormalMap"):
            nm_r = load_tex_f32(pick_tp("NormalMap"), tex_index, tex_meta, dims=(SZ_AUX, SZ_AUX), force_linear=True)
            if nm_r is not None:
                N_macro = unpack_normal(nm_r[0])
                N_cur = rnm_blend(N_macro, N_cur) if N_cur is not None else N_macro

        has_mt, mt_s, mt_rel = emit_metal(metal)
        col_v = emit_color(base)
        nrm_v = emit_normal(N_cur)
        rgh_v = emit_scalar_tex(rough, 0.65, "r")
        ao_v = emit_scalar_tex(ao, 1.0, "ao")
        lines = [
            "Layer0", "{",
            '\tshader "csgo_complex.vfx"',
            f"\tF_METALNESS_TEXTURE {1 if has_mt else 0}",
            "\tF_SELF_ILLUM 0",
            "\tF_ALPHA_TEST 0",
            "\tF_TRANSLUCENT 0",
        ]
        if two_sided:
            lines.append("\tF_RENDER_BACKFACES 1")
        if not has_mt:
            lines.append(f'\tg_flMetalness "{mt_s:.6f}"')
        lines.extend([
            f'\tTextureColor "{col_v}"',
            f'\tTextureNormal "{nrm_v}"',
            f'\tTextureRoughness "{rgh_v}"',
            f'\tTextureAmbientOcclusion "{ao_v}"',
        ])
        if has_mt and mt_rel:
            lines.append(f'\tTextureMetalness "{mt_rel}"')
        lines.append("}")
        vmat_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return [(str(vmat_p), "matblend")]

    # ======================== 4. ROCKS (Exact bake_rocks_approx.py NAR layout!) ========================
    if is_rock and pick_tp("BaseLayer_BaseColor_Height", "R_BaseColor_Height", "BaseColorMap"):
        SZ = 512
        SZ_AUX = 256
        bch_r = load_tiled_f32(pick_tp("BaseLayer_BaseColor_Height", "R_BaseColor_Height", "BaseColorMap"), tex_index, tex_meta, uv_sx, uv_sy, (SZ, SZ))
        if bch_r is not None:
            bch = bch_r[0]
            color = bch[..., :3] * get_vec(vectors, "BaseLayerTint", "BaseColorTint", default=(1, 1, 1, 1))[:3]
            h_base = bch[..., 3]
            mk_r = load_tex_f32(pick_tp("MaskMap"), tex_index, tex_meta, dims=(SZ, SZ), force_linear=True)
            mask_tex = mk_r[0] if mk_r else np.zeros((SZ, SZ, 4), dtype=np.float32)

            nar_r = load_tex_f32(pick_tp("BaseLayer_NAR", "R_NAR", "NormalMap"), tex_index, tex_meta, dims=(SZ, SZ), force_linear=True)
            if nar_r is not None:
                N_base = unpack_normal(nar_r[0])
                ao = nar_r[0][..., 2].copy()
                rough = nar_r[0][..., 3].copy()  # CRITICAL: NAR.B=AO, NAR.A=Roughness!
            else:
                N_base = np.zeros((SZ, SZ, 3), dtype=np.float32)
                N_base[..., 2] = 1.0
                ao = np.ones((SZ, SZ), dtype=np.float32)
                rough = np.full((SZ, SZ), 0.78, dtype=np.float32)
            N = N_base.copy()

            if get_sw(switches, "Use Layer R", default=False) and pick_tp("R_BaseColor_Height"):
                rt = get_sca(scalars, "R_Tiling", 4.0)
                r_ch_r = load_tiled_f32(pick_tp("R_BaseColor_Height"), tex_index, tex_meta, rt, rt, (SZ, SZ))
                if r_ch_r is not None:
                    r_ch = r_ch_r[0]
                    ctrlR = get_vec(vectors, "Layer R Mask Control", default=(1.0, 1.0, 0.3, 0.0))
                    mR = h_base + np.clip(ctrlR[3], 0.0, 1.0) * (mask_tex[..., 0] - h_base)
                    tR = 2.0 * (np.power(np.maximum(mR, 1e-6), ctrlR[0]) + ctrlR[2]) - r_ch[..., 3]
                    wR = np.clip(tR * (2.0 * ctrlR[1] + 1.0) - ctrlR[1], 0.0, 1.0)
                    color = color + wR[..., None] * (r_ch[..., :3] * get_vec(vectors, "Layer1Tint", default=(1, 1, 1, 1))[:3] - color)
                    r_nar_r = load_tiled_f32(pick_tp("R_NAR"), tex_index, tex_meta, rt, rt, (SZ, SZ), force_linear=True)
                    if r_nar_r is not None:
                        Nr = unpack_normal(r_nar_r[0])
                        N = normalize_n(N + wR[..., None] * (rnm_blend(N_base, Nr) - N))
                        ao = ao + wR * (np.minimum(r_nar_r[0][..., 2], ao) - ao)
                        rough = rough + wR * (np.clip(r_nar_r[0][..., 3] * get_sca(scalars, "LayerR Roughness Scalar", 1.0), 0.06, 0.98) - rough)

            if get_sw(switches, "Use Layer G", default=False) and pick_tp("G_BaseColor_Height"):
                gt = get_sca(scalars, "G_Tiling", 4.0)
                g_ch_r = load_tiled_f32(pick_tp("G_BaseColor_Height"), tex_index, tex_meta, gt, gt, (SZ, SZ))
                if g_ch_r is not None:
                    g_ch = g_ch_r[0]
                    ctrlG = get_vec(vectors, "Layer G Mask Control", default=(1.0, 1.0, 0.3, 0.0))
                    mG = h_base + np.clip(ctrlG[3], 0.0, 1.0) * (mask_tex[..., 1] - h_base)
                    tG = 2.0 * (np.power(np.maximum(mG, 1e-6), ctrlG[0]) + ctrlG[2]) - g_ch[..., 3]
                    wG = np.clip(tG * (2.0 * ctrlG[1] + 1.0) - ctrlG[1], 0.0, 1.0)
                    color = color + wG[..., None] * (g_ch[..., :3] * get_vec(vectors, "Layer2Tint", default=(1, 1, 1, 1))[:3] - color)
                    g_nar_r = load_tiled_f32(pick_tp("G_NAR"), tex_index, tex_meta, gt, gt, (SZ, SZ), force_linear=True)
                    if g_nar_r is not None:
                        Ng = unpack_normal(g_nar_r[0])
                        N = normalize_n(N + wG[..., None] * (rnm_blend(N_base, Ng) - N))
                        ao = ao + wG * (np.minimum(g_nar_r[0][..., 2], ao) - ao)
                        rough = rough + wG * (np.clip(g_nar_r[0][..., 3] * get_sca(scalars, "LayerG Roughness Scalar", 1.0), 0.06, 0.98) - rough)

            color = np.clip(color * get_sca(scalars, "AfterAOColorAmount", 1.0), 0.0, 1.0)
            rough = np.clip(resize_f32_hw(rough, (SZ_AUX, SZ_AUX)), 0.12, 0.98)
            ao = np.clip(resize_f32_hw(ao, (SZ_AUX, SZ_AUX)), 0.25, 1.0)
            N_aux = normalize_n(resize_f32_hw(N * 0.5 + 0.5, (SZ_AUX, SZ_AUX)) * 2.0 - 1.0)

            vmat_p.write_text(
                "Layer0\n{\n"
                '\tshader "csgo_complex.vfx"\n'
                "\tF_METALNESS_TEXTURE 0\n"
                '\tg_flMetalness "0.000000"\n'
                "\tF_SELF_ILLUM 0\n\tF_ALPHA_TEST 0\n\tF_TRANSLUCENT 0\n"
                f'\tTextureColor "{emit_color(color)}"\n'
                f'\tTextureNormal "{emit_normal(N_aux)}"\n'
                f'\tTextureRoughness "{emit_scalar_tex(rough, 0.80, "r")}"\n'
                f'\tTextureAmbientOcclusion "{emit_scalar_tex(ao, 1.0, "ao")}"\n'
                "}\n",
                encoding="utf-8",
            )
            return [(str(vmat_p), "rock")]

    def write_overlay_vmat(out_path: Path, col_v: str, nrm_v: str, rgh_v: str, ao_v: str, alpha_v: str, op_s: str, mt_v: str = "materials/df_tp/shared/black.png"):
        out_path.write_text(
            "Layer0\n{\n"
            '\tshader "csgo_static_overlay.vfx"\n'
            "\tF_BLEND_MODE 1\n"
            "\tF_LIT 1\n"
            f'\tg_flOpacityScale "{op_s}"\n'
            f'\tTextureColor "{col_v}"\n'
            f'\tTextureNormal "{nrm_v}"\n'
            f'\tTextureRoughness "{rgh_v}"\n'
            f'\tTextureAmbientOcclusion "{ao_v}"\n'
            f'\tTextureTranslucency "{alpha_v}"\n'
            f'\tTextureMetalness "{mt_v}"\n'
            '\tTextureSelfIllumMask "materials/df_tp/shared/black.png"\n'
            "}\n",
            encoding="utf-8",
        )

    # ======================== 5. DEFERRED MESH DECALS (csgo_static_overlay.vfx) ========================
    if is_decal:
        bc_tp = pick_tp("BaseColorMap", "BaseColor", "DecalTex", "Diffuse")
        mrc_tp = pick_tp("Metalic_Roughness_Alpha_Map", "MACMap")
        mra_tp = mrc_tp or pick_tp("MRAMap")
        if bc_tp is None or root == "M_DeferredMeshDecal_NormalOnly":
            # Normal-only or missing-albedo decal -> invisible overlay (never opaque grey!)
            write_overlay_vmat(
                vmat_p,
                "[0.500000 0.500000 0.500000 0.000000]",
                "[0.500000 0.500000 1.000000 0.000000]",
                "[0.800000 0.800000 0.800000 0.000000]",
                "[1.000000 1.000000 1.000000 0.000000]",
                "materials/df_tp/shared/black.png",
                "0.00",
            )
            return [(str(vmat_p), "decal_skip")]
        bc_r = load_tex_f32(bc_tp, tex_index, tex_meta, cap=256, resample=Image.Resampling.LANCZOS)
        if bc_r is not None:
            bc, _ = bc_r
            col_hw = bc.shape[:2]
            bc_tint = get_vec(vectors, "BaseColor", "BaseColorTint", "ColorTint", default=(1, 1, 1, 1))
            tl_tint = get_vec(vectors, "TwoLayerColor", default=(1, 1, 1, 1))
            mra_r = load_tex_f32(mra_tp, tex_index, tex_meta, dims=(col_hw[1], col_hw[0]), force_linear=True)
            if mra_r is not None:
                mra, _ = mra_r
                w_tl = mra[..., 3:4] * tl_tint[3]
                c_tl = bc[..., :3] * tl_tint[:3]
                c_bc = bc[..., :3] * bc_tint[:3]
                base_lin = np.clip(c_tl + w_tl * (c_bc - c_tl), 0.0, 1.0)
                if mrc_tp is not None and root != "M_DeferredDecal" and not (float(mra[..., 2].min()) > 0.98 and float(bc[..., 3].min()) < 0.98):
                    # Metalic_Roughness_Alpha_Map (_MRC_HD): opacity = saturate(MRA.B * BaseColorTint.A)
                    alpha = np.clip(mra[..., 2] * bc_tint[3], 0.0, 1.0)
                    ao = None
                else:
                    # MRAMap (_MRA_HD on M_DeferredDecal): MRA.B is AO, opacity is BaseColor.A
                    alpha = np.clip(bc[..., 3] * bc_tint[3], 0.0, 1.0)
                    ao = np.clip(mra[..., 2], 0.0, 1.0)
                metal = np.clip(mra[..., 0], 0.0, 1.0)
                rough = np.clip(mra[..., 1], 0.06, 1.0)
            else:
                base_lin = np.clip(bc[..., :3] * bc_tint[:3], 0.0, 1.0)
                alpha = np.clip(bc[..., 3] * bc_tint[3], 0.0, 1.0)
                ao = None
                metal = np.zeros(col_hw, dtype=np.float32)
                rough = np.full(col_hw, 0.75, dtype=np.float32)

            if float(alpha.max()) < 0.02:
                alpha_v = "materials/df_tp/shared/black.png"
                op_s = "0.00"
                cat_d = "decal_skip"
            else:
                alpha_v = save_dedup_png(to_u8_lin(alpha), "L", "a")
                op_s = "1.00"
                cat_d = "decal_overlay"
            n_r = load_tex_f32(pick_tp("NormalMap"), tex_index, tex_meta, dims=(col_hw[1], col_hw[0]), force_linear=True)
            N = unpack_normal(n_r[0]) if n_r is not None else None
            write_overlay_vmat(
                vmat_p,
                emit_color(base_lin),
                emit_normal(N),
                emit_scalar_tex(rough, 0.75, "r"),
                emit_scalar_tex(ao, 1.0, "ao"),
                alpha_v,
                op_s,
            )
            return [(str(vmat_p), cat_d)]

    # ======================== 6. STANDARD PBR / NRMAC / TWOLAYER / SPEEDTREE ========================
    is_arch = any(k in mpath for k in ("/Structures/", "/Building/", "/Ground/", "/Wall", "/Floor", "/Road", "/Dam", "/Concrete", "/Terrain"))
    col_cap = 512 if (is_arch or "billboard" in name.lower() or "sign" in name.lower() or "poster" in name.lower()) else 256
    aux_cap = 256

    if is_foliage:
        bc_tp = pick_tp("BaseColorOpacity", "BaseColorMap", "BAMap", "ColorAo", "01_Base", "BaseColor", "Diffuse", "BaseTex", "01_R_Base")
    else:
        bc_tp = pick_tp("BAMap", "BaseColorMap", "ColorAo", "BaseColorOpacity", "01_Base", "BaseColor", "Diffuse", "BaseTex", "01_R_Base")
    bc_r = load_tex_f32(bc_tp, tex_index, tex_meta, cap=col_cap, resample=Image.Resampling.LANCZOS)
    if bc_r is None:
        if is_decal:
            write_overlay_vmat(
                vmat_p,
                "[0.500000 0.500000 0.500000 0.000000]",
                "[0.500000 0.500000 1.000000 0.000000]",
                "[0.800000 0.800000 0.800000 0.000000]",
                "[1.000000 1.000000 1.000000 0.000000]",
                "materials/df_tp/shared/black.png",
                "0.00",
            )
            return [(str(vmat_p), "decal_skip")]
        # Fallback neutral tinted material
        col_lin = np.clip(get_vec(vectors, "BaseColorScaler", "BaseColorTint", "BaseColor", default=(0.42, 0.42, 0.42, 1.0))[:3], 0.05, 0.95)
        cs = lin_to_srgb(col_lin)
        vmat_p.write_text(
            "Layer0\n{\n"
            '\tshader "csgo_complex.vfx"\n\tF_METALNESS_TEXTURE 0\n\tg_flMetalness "0.000000"\n'
            "\tF_SELF_ILLUM 0\n\tF_ALPHA_TEST 0\n\tF_TRANSLUCENT 0\n"
            f'\tTextureColor "[{cs[0]:.6f} {cs[1]:.6f} {cs[2]:.6f} 0.000000]"\n'
            '\tTextureNormal "[0.500000 0.500000 1.000000 0.000000]"\n'
            '\tTextureRoughness "[0.750000 0.750000 0.750000 0.000000]"\n'
            '\tTextureAmbientOcclusion "[1.000000 1.000000 1.000000 0.000000]"\n'
            "}\n",
            encoding="utf-8",
        )
        return [(str(vmat_p), "fallback_color")]

    bc_arr, bc_meta = bc_r
    base_lin = bc_arr[..., :3].copy()
    col_hw = base_lin.shape[:2]
    aux_w, aux_h = target_dims(col_hw[1], col_hw[0], aux_cap)
    aux_hw = (aux_h, aux_w)

    N = None
    rough = None
    metal = None
    ao = None
    alpha = None
    em_block = "\tF_SELF_ILLUM 0\n"

    # --- BasePBR / TwoLayerDiffuse / Road_2layerDetail ---
    if root in ("M_Scene_BasePBR_HD", "M_Scene_BasePBRSkeletal_HD", "M_Scene_WPOFlag_HD"):
        bcs = get_vec(vectors, "BaseColorScaler", "BaseColorTint", default=(1, 1, 1, 1))[:3]
        base_lin = np.clip(base_lin * bcs[None, None, :], 0.0, 1.0)
        mra_r = load_tex_f32(pick_tp("MRAMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if mra_r is not None:
            mra = mra_r[0]
            metal = np.clip(get_sca(scalars, "MetallicIndensityLow", 0.0) + mra[..., 0] * (get_sca(scalars, "MetallicIndensityHeigh", 1.0) - get_sca(scalars, "MetallicIndensityLow", 0.0)), 0.0, 1.0)
            rough = np.clip(get_sca(scalars, "RoughnessLow", 0.06) + mra[..., 1] * (get_sca(scalars, "RoughnessHigh", 1.0) - get_sca(scalars, "RoughnessLow", 0.06)), 0.04, 1.0)
            ao = np.clip(get_sca(scalars, "AOIndensityLow", 0.0) + mra[..., 2] * (get_sca(scalars, "AOIndensityHeigh", 1.0) - get_sca(scalars, "AOIndensityLow", 0.0)), 0.0, 1.0)
        if get_sw(switches, "UseOverlay", default=False):
            base_lin, rough = apply_uv1_overlay(base_lin, rough, pick_tp("Overlay_ColorMap"), tex_index, tex_meta, scalars, use_full_spatial=False)
        n_r = load_tex_f32(pick_tp("NormalMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if n_r is not None:
            N = unpack_normal(n_r[0])

    elif root == "M_Scene_TwoLayerDiffuse_HD":
        mk_r = load_tex_f32(pick_tp("TwoLayerMaskMap"), tex_index, tex_meta, dims=(col_hw[1], col_hw[0]), force_linear=True)
        sl = get_vec(vectors, "SecondLayerBaseColor_Roughness", default=(1, 1, 1, 1))
        if mk_r is not None:
            m2 = mk_r[0][..., 0:1]
            base_lin = np.clip(base_lin + m2 * (base_lin * sl[:3] - base_lin), 0.0, 1.0)
        mra_r = load_tex_f32(pick_tp("MRAMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if mra_r is not None:
            mra = mra_r[0]
            metal = np.clip(mra[..., 0], 0.0, 1.0)
            r0 = np.clip(mra[..., 1], 0.04, 1.0)
            if mk_r is not None:
                mm = resize_f32_hw(mk_r[0][..., 0], aux_hw)
                rough = np.clip(r0 + mm * (r0 * float(sl[3]) - r0), 0.04, 1.0)
            else:
                rough = r0
            ao = np.clip(mra[..., 2], 0.0, 1.0)
        if get_sw(switches, "UseOverlay", default=False):
            base_lin, rough = apply_uv1_overlay(base_lin, rough, pick_tp("Overlay_ColorMap"), tex_index, tex_meta, scalars, use_full_spatial=False)
        n_r = load_tex_f32(pick_tp("NormalMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if n_r is not None:
            N = unpack_normal(n_r[0])

    elif root == "M_Road_2layerDetail_HD":
        base_lin = np.clip(base_lin * get_vec(vectors, "BaseColorTint", default=(1, 1, 1, 1))[:3], 0.0, 1.0)
        n_r = load_tex_f32(pick_tp("NormalMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if n_r is not None:
            N = unpack_normal(n_r[0])
        hra_r = load_tex_f32(pick_tp("HRAMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        metal = np.zeros(aux_hw, dtype=np.float32)
        if hra_r is not None:
            rough = np.clip(hra_r[0][..., 1], 0.06, 1.0)
            ao = np.clip(hra_r[0][..., 2], 0.0, 1.0)

    # --- M_SW_NRMAC_* Family (1,200+ Zero Dam materials!) ---
    elif root == "M_SW_NRMAC_Master":
        base_lin = np.clip(base_lin * get_vec(vectors, "BaseColorScaler", default=(1, 1, 1, 1))[:3], 0.0, 1.0)
        ao = resize_f32_hw(bc_arr[..., 3], aux_hw)
        nr_r = load_tex_f32(pick_tp("NRMap", "NRMMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if nr_r is not None:
            nr, nr_m = nr_r
            N = unpack_normal(nr)
            if nr_m.get("format") != "PF_BC5":
                rough = np.clip(nr[..., 2], 0.04, 1.0)
                metal = np.clip(nr[..., 3], 0.0, 1.0)  # CRITICAL: NRMap.A IS Metallic!

    elif root == "M_SW_NRMAC_TwoLayerDiffuse_Master":
        nr_r = load_tex_f32(pick_tp("NRMap", "NRMMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        r_base = np.full(aux_hw, 0.55, dtype=np.float32)
        if nr_r is not None:
            N = unpack_normal(nr_r[0])
            if nr_r[1].get("format") != "PF_BC5":
                r_base = np.clip(nr_r[0][..., 2], 0.04, 1.0)
        mac_r = load_tex_f32(pick_tp("MACMap"), tex_index, tex_meta, dims=(col_hw[1], col_hw[0]), force_linear=True)
        sl = get_vec(vectors, "SecondLayerBaseColor_Roughness", default=(1, 1, 1, 1))
        if mac_r is not None:
            mac = mac_r[0]
            m2 = mac[..., 2:3]
            base_lin = np.clip(base_lin + m2 * (base_lin * sl[:3] - base_lin), 0.0, 1.0)
            mac_a = resize_f32_hw(mac, aux_hw)
            metal = np.clip(mac_a[..., 0], 0.0, 1.0)
            ao = np.clip(mac_a[..., 1], 0.0, 1.0)
            rough = np.clip(r_base + mac_a[..., 2] * (r_base * float(sl[3]) - r_base), 0.04, 1.0)
        else:
            rough = r_base

    elif root == "M_SW_NRMAC_OpacityMaskHD_Master":
        base_lin = np.clip(base_lin * get_vec(vectors, "BaseColorScaler", default=(1, 1, 1, 1))[:3], 0.0, 1.0)
        alpha = np.clip(bc_arr[..., 3], 0.0, 1.0)
        n_r = load_tex_f32(pick_tp("NormalMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if n_r is not None: N = unpack_normal(n_r[0])
        mra_r = load_tex_f32(pick_tp("MRAMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if mra_r is not None:
            metal, rough, ao = np.clip(mra_r[0][..., 0], 0, 1), np.clip(mra_r[0][..., 1], 0.04, 1), np.clip(mra_r[0][..., 2], 0, 1)

    elif root == "M_SW_NRMAC_OpacityMask_Master":
        base_lin = np.clip(base_lin * get_vec(vectors, "BaseColorScaler", default=(1, 1, 1, 1))[:3], 0.0, 1.0)
        nr_r = load_tex_f32(pick_tp("NRMap", "NRMMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if nr_r is not None:
            N = unpack_normal(nr_r[0])
            if nr_r[1].get("format") != "PF_BC5":
                rough = np.clip(nr_r[0][..., 2], 0.04, 1.0)
        mac_r = load_tex_f32(pick_tp("MACMap"), tex_index, tex_meta, dims=(col_hw[1], col_hw[0]), force_linear=True)
        if mac_r is not None:
            alpha = np.clip(mac_r[0][..., 2], 0.0, 1.0)
            mac_a = resize_f32_hw(mac_r[0], aux_hw)
            metal, ao = np.clip(mac_a[..., 0], 0, 1), np.clip(mac_a[..., 1], 0, 1)

    elif root in ("M_SW_NRMAC_TranslucentHD_Master", "M_SW_NRMAC_Translucent_Master"):
        bcs = get_vec(vectors, "BaseColorScaler", default=(1, 1, 1, 1))
        base_lin = np.clip(base_lin * bcs[:3], 0.0, 1.0)
        op_max = get_sca(scalars, "OpacityMaskMax", 1.0)
        op_min = get_sca(scalars, "OpacityMaskMin", 0.0)
        base_refl = get_sca(scalars, "BaseReflectFractionIn", 0.02)
        if root == "M_SW_NRMAC_TranslucentHD_Master":
            alpha = np.clip(bc_arr[..., 3] * (op_max - op_min) + op_min + base_refl, 0.0, 1.0)
            n_r = load_tex_f32(pick_tp("NormalMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
            if n_r is not None: N = unpack_normal(n_r[0])
            mra_r = load_tex_f32(pick_tp("MRAMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
            if mra_r is not None:
                metal, rough, ao = np.clip(mra_r[0][..., 0], 0, 1), np.clip(mra_r[0][..., 1], 0.04, 1), np.clip(mra_r[0][..., 2], 0, 1)
        else:
            nr_r = load_tex_f32(pick_tp("NRMap", "NRMMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
            if nr_r is not None:
                N = unpack_normal(nr_r[0])
                if nr_r[1].get("format") != "PF_BC5":
                    rough = np.clip(nr_r[0][..., 2], 0.04, 1.0)
            mac_r = load_tex_f32(pick_tp("MACMap"), tex_index, tex_meta, dims=(col_hw[1], col_hw[0]), force_linear=True)
            if mac_r is not None:
                alpha = np.clip(mac_r[0][..., 2] * (op_max - op_min) + op_min + base_refl, 0.0, 1.0)
                mac_a = resize_f32_hw(mac_r[0], aux_hw)
                metal, ao = np.clip(mac_a[..., 0], 0, 1), np.clip(mac_a[..., 1], 0, 1)

    elif "emission" in root_lo or "light_cpd" in root_lo or root == "M_ScreenLed":
        ao = resize_f32_hw(bc_arr[..., 3], aux_hw)
        nr_r = load_tex_f32(pick_tp("NRMMap", "NRMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if nr_r is not None:
            N = unpack_normal(nr_r[0])
            if nr_r[1].get("format") != "PF_BC5":
                rough = np.clip(nr_r[0][..., 2], 0.04, 1.0)
                metal = np.clip(nr_r[0][..., 3], 0.0, 1.0)
        else:
            n_r = load_tex_f32(pick_tp("NormalMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
            if n_r is not None: N = unpack_normal(n_r[0])
            mra_r = load_tex_f32(pick_tp("MRAMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
            if mra_r is not None:
                metal, rough, ao = np.clip(mra_r[0][..., 0], 0, 1), np.clip(mra_r[0][..., 1], 0.04, 1), np.clip(mra_r[0][..., 2], 0, 1)
        em_tp = pick_tp("EMMap", "EmissiveMap", "Emissive")
        em_r = load_tex_f32(em_tp, tex_index, tex_meta, dims=(aux_w, aux_h))
        if em_r is not None:
            em_lin = em_r[0][..., :3]
            em_peak = np.max(em_lin, axis=-1)
            if float(em_peak.max()) > 0.05:
                em_mask = np.clip(em_peak, 0.0, 1.0)
                em_v = save_dedup_png(to_u8_lin(em_mask), "L", "em")
                eb = get_vec(vectors, "EmissionColor_Bright", default=(1, 1, 1, 1))
                # Guard against UE4 magenta/pink placeholder EmissionColor_Bright (e.g., MI_FutureTech_Lighting_Emmsive_01_2)
                if eb[0] > 0.7 and eb[1] < 0.2 and eb[2] > 0.35:
                    eb = np.array([1.0, 0.94, 0.84, 1.0], dtype=np.float32)
                em_m = float(max(eb[0], eb[1], eb[2], 0.0) * max(eb[3], 0.0))
                si_bright = max(0.25, min(2.80, 0.6 + 0.9 * math.sqrt(max(em_m, 0.0))))
                eb_rgb = np.maximum(eb[:3], 0.0)
                eb_max = float(eb_rgb.max())
                eb_norm = (eb_rgb / eb_max) if eb_max > 1e-4 else np.array([1.0, 1.0, 1.0], dtype=np.float32)
                ts = lin_to_srgb(np.clip(eb_norm, 0.0, 1.0))
                em_block = (
                    f'\tF_SELF_ILLUM 1\n'
                    f'\tg_flSelfIllumAlbedoFactor "1.0"\n'
                    f'\tg_flSelfIllumScale "1.0"\n'
                    f'\tg_flSelfIllumBrightness "{si_bright:.4f}"\n'
                    f'\tg_vSelfIllumTint "[{ts[0]:.4f} {ts[1]:.4f} {ts[2]:.4f} 0.0000]"\n'
                    f'\tTextureSelfIllumMask "{em_v}"\n'
                )

    elif is_foliage:
        base_lin = np.clip(base_lin * get_vec(vectors, "BaseColorTint", "ColorTint", "TintColor", default=(1, 1, 1, 1))[:3], 0.0, 1.0)
        is_trunk = "trunk" in root_lo or "trunk" in name.lower()
        op_tp = pick_tp("Opacity")
        if not is_trunk:
            if op_tp is not None:
                op_r = load_tex_f32(op_tp, tex_index, tex_meta, dims=(col_hw[1], col_hw[0]), force_linear=True)
                if op_r is not None:
                    alpha = np.clip(op_r[0][..., 0], 0.0, 1.0)
            elif pick_tp("BaseColorOpacity") is not None or float(bc_arr[..., 3].min()) < 0.96:
                alpha = np.clip(bc_arr[..., 3], 0.0, 1.0)
            two_sided = True
        else:
            ao = resize_f32_hw(bc_arr[..., 3], aux_hw)
        n_r = load_tex_f32(pick_tp("NormalMaskTransmittance", "NormalMaskRoughness", "NormalTransmittance", "NormalMap", "NRMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if n_r is not None:
            N = unpack_normal(n_r[0])
            if is_trunk and n_r[1].get("format") != "PF_BC5":
                rough = np.clip(n_r[0][..., 3], 0.35, 0.98)
        if rough is None:
            rough = np.full(aux_hw, 0.78, dtype=np.float32)
        metal = np.zeros(aux_hw, dtype=np.float32)

    else:
        # Generic fallback PBR (respects BaseColorScaler/BaseColorTint, NRMap.A metallic, MRAMap, MACMap, ThreeLay 01_Normal)
        bcs = get_vec(vectors, "BaseColorScaler", "BaseColorTint", "ColorTint", default=(1, 1, 1, 1))[:3]
        base_lin = np.clip(base_lin * bcs[None, None, :], 0.0, 1.0)
        nr_r = load_tex_f32(pick_tp("NRMap", "NRMMap", "01_Normal"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        n_r = load_tex_f32(pick_tp("NormalMap", "Normal"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        mra_r = load_tex_f32(pick_tp("MRAMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        mac_r = load_tex_f32(pick_tp("MACMap"), tex_index, tex_meta, dims=(aux_w, aux_h), force_linear=True)
        if nr_r is not None:
            N = unpack_normal(nr_r[0])
            if nr_r[1].get("format") != "PF_BC5":
                rough = np.clip(nr_r[0][..., 2], 0.04, 1.0)
                if mac_r is None:
                    metal = np.clip(nr_r[0][..., 3], 0.0, 1.0)
        elif n_r is not None:
            N = unpack_normal(n_r[0])
        if mra_r is not None:
            metal, rough, ao = np.clip(mra_r[0][..., 0], 0, 1), np.clip(mra_r[0][..., 1], 0.04, 1), np.clip(mra_r[0][..., 2], 0, 1)
        elif mac_r is not None:
            metal, ao = np.clip(mac_r[0][..., 0], 0, 1), np.clip(mac_r[0][..., 1], 0, 1)
            if blend_mode in ("BLEND_Masked", "BLEND_Translucent") and not (float(mac_r[0][..., 2].min()) > 0.98 and float(bc_arr[..., 3].min()) < 0.96):
                alpha = np.clip(mac_r[0][..., 2], 0.0, 1.0)

    # Alpha / Masked / Translucent emission + Decal isolation/cloning
    is_masked = (blend_mode == "BLEND_Masked") or (is_foliage and alpha is not None)
    is_translucent = blend_mode in ("BLEND_Translucent", "BLEND_Additive") and not is_masked
    if alpha is None and (is_masked or is_translucent) and float(bc_arr[..., 3].min()) < 0.96:
        alpha = np.clip(bc_arr[..., 3], 0.0, 1.0)

    # Defensive guard: any glass/window-like translucent material never gets metalness>0 / ultra-low roughness
    if is_translucent and any(k in (name + " " + root).lower() for k in ("glass", "window")):
        base_lin = np.clip(base_lin, 0.02, 0.12)
        rough = np.full(aux_hw, 0.28, dtype=np.float32)
        metal = np.zeros(aux_hw, dtype=np.float32)
        em_block = "\tF_SELF_ILLUM 0\n"

    col_v = emit_color(base_lin)
    nrm_v = emit_normal(N)
    rgh_v = emit_scalar_tex(rough, 0.65, "r")
    ao_v = emit_scalar_tex(ao, 1.0, "ao")

    has_decal_alpha = (is_masked or is_translucent) and (alpha is not None) and (float(alpha.min()) < 0.96)
    if is_decal_only and has_decal_alpha:
        if float(alpha.max()) < 0.02:
            a_v, op_s, dcat = "materials/df_tp/shared/black.png", "0.00", "decal_skip"
        else:
            a_v, op_s, dcat = save_dedup_png(to_u8_lin(alpha), "L", "a"), "1.00", "decal_overlay"
        write_overlay_vmat(vmat_p, col_v, nrm_v, rgh_v, ao_v, a_v, op_s)
        return [(str(vmat_p), dcat)]

    alpha_lines = []
    if is_masked and alpha is not None and float(alpha.min()) < 0.96:
        a_v = save_dedup_png(to_u8_lin(alpha), "L", "a")
        alpha_lines = [
            "\tF_ALPHA_TEST 1",
            f'\tg_flAlphaTestReference "{max(0.15, min(0.85, clip_val)):.3f}"',
            "\tF_TRANSLUCENT 0",
            f'\tTextureTranslucency "{a_v}"',
        ]
    elif is_translucent and alpha is not None and float(alpha.min()) < 0.96:
        a_v = save_dedup_png(to_u8_lin(alpha), "L", "a")
        op_sc = float(np.clip(get_sca(scalars, "OpacityMaskMax", 0.26), 0.22, 0.32)) if any(k in (name + " " + root).lower() for k in ("glass", "window")) else 1.0
        alpha_lines = [
            "\tF_ALPHA_TEST 0",
            "\tF_TRANSLUCENT 1",
            f'\tg_flOpacityScale "{op_sc:.2f}"',
            f'\tTextureTranslucency "{a_v}"',
        ]
    else:
        alpha_lines = ["\tF_ALPHA_TEST 0", "\tF_TRANSLUCENT 0"]

    if two_sided:
        alpha_lines.append("\tF_RENDER_BACKFACES 1")

    has_mt, mt_s, mt_rel = emit_metal(None if is_translucent else metal)
    lines = [
        "Layer0", "{",
        '\tshader "csgo_complex.vfx"',
        f"\tF_METALNESS_TEXTURE {1 if has_mt else 0}",
        em_block.rstrip("\n"),
    ]
    lines.extend(alpha_lines)
    if not has_mt:
        lines.append(f'\tg_flMetalness "{mt_s:.6f}"')
    if abs(uv_sx - 1.0) > 1e-3 or abs(uv_sy - 1.0) > 1e-3:
        lines.append(f'\tg_vTexCoordScale "[{uv_sx:.4f} {uv_sy:.4f}]"')
    if abs(uv_ox) > 1e-3 or abs(uv_oy) > 1e-3:
        lines.append(f'\tg_vTexCoordOffset "[{uv_ox:.4f} {uv_oy:.4f}]"')
    lines.extend([
        f'\tTextureColor "{col_v}"',
        f'\tTextureNormal "{nrm_v}"',
        f'\tTextureRoughness "{rgh_v}"',
        f'\tTextureAmbientOcclusion "{ao_v}"',
    ])
    if has_mt and mt_rel:
        lines.append(f'\tTextureMetalness "{mt_rel}"')
    lines.append("}")
    vmat_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out_list = [(str(vmat_p), "pbr")]
    if needs_decal_clone and has_decal_alpha:
        clone_p = MAT_OUT / f"mat_{h16}_decal.vmat"
        if float(alpha.max()) < 0.02:
            a_v, op_s, dcat = "materials/df_tp/shared/black.png", "0.00", "decal_skip_clone"
        else:
            a_v, op_s, dcat = save_dedup_png(to_u8_lin(alpha), "L", "a"), "1.00", "decal_overlay_clone"
        write_overlay_vmat(clone_p, col_v, nrm_v, rgh_v, ao_v, a_v, op_s)
        out_list.append((str(clone_p), dcat))
    return out_list


def main():
    t0 = time.time()
    setup_sandbox()

    (MAT_OUT / "mat_fallback.vmat").write_text(
        'Layer0\n{\n\tshader "csgo_complex.vfx"\n\tF_METALNESS_TEXTURE 0\n\tg_flMetalness "0.000000"\n'
        '\tF_SELF_ILLUM 0\n\tF_ALPHA_TEST 0\n\tF_TRANSLUCENT 0\n'
        '\tTextureColor "[0.45 0.45 0.45 0.0]"\n\tTextureNormal "[0.5 0.5 1.0 0.0]"\n'
        '\tTextureRoughness "[0.75 0.75 0.75 0.0]"\n\tTextureAmbientOcclusion "[1.0 1.0 1.0 0.0]"\n}\n',
        encoding="utf-8",
    )

    # Clean non-oily blue-teal ocean water material (owned/upgraded by build_models_and_terrain.py)
    if not (MAT_OUT / "mat_tide_ocean.vmat").exists():
        (MAT_OUT / "mat_tide_ocean.vmat").write_text(
            'Layer0\n{\n'
            '\tshader "csgo_water_fancy.vfx"\n'
            '\tg_bDebug "0"\n'
            '\tg_flFogEnd "1100.000"\n'
            '\tg_flFogStart "40.000"\n'
            '\tg_vFogColor "[0.045 0.145 0.215 0.000]"\n'
            '\tg_flDebrisScale "1.000"\n'
            '\tg_flDebrisStrength "0.000"\n'
            '\tg_flDebrisOilyness "0.000"\n'
            '\tg_flDebrisMax "0.000"\n'
            '\tg_flNormalScale "1.200"\n'
            '\tg_flNormalStrength "0.650"\n'
            '\tg_vNormalScroll "[0.014 0.009]"\n'
            '\tg_flRefractionStrength "0.035"\n'
            '\tg_flWaterDecayStrength "2.400"\n'
            '\tg_vWaterDecayColor "[0.035 0.175 0.240 0.000]"\n'
            '\tg_flSpecularBloomBoostStrength "8.000"\n'
            '\tTextureNormal "materials/df_tp/shared/normal_flat.png"\n'
            '\tTextureFoamNormal "materials/df_tp/shared/normal_flat.png"\n'
            '}\n',
            encoding="utf-8",
        )

    mat_meta = json.loads((ASSETS / "materials_meta.json").read_text(encoding="utf-8-sig"))
    tex_index = json.loads((ASSETS / "texture_index.json").read_text(encoding="utf-8-sig"))
    tex_meta = json.loads((ASSETS / "texture_meta.json").read_text(encoding="utf-8-sig"))

    # Classify decal-only vs shared-with-non-decal materials (Bug 3 isolation)
    mi = json.loads((ASSETS / "mesh_index.json").read_text(encoding="utf-8-sig"))
    decal_mat_paths = set()
    non_decal_mat_paths = set()
    for mpath_m, minfo in mi.items():
        mh16 = minfo["hash"]
        meta_mp = ASSETS / "meshes" / mh16 / "meta.json"
        if not meta_mp.exists():
            continue
        mmeta = json.loads(meta_mp.read_text(encoding="utf-8-sig"))
        mname_m = (mmeta.get("name") or minfo.get("name") or "").lower()
        is_dec_mesh = ("decal" in mname_m) or ("decal" in mpath_m.lower())
        for sm in (mmeta.get("materials") or []):
            smp = sm.get("material") or ""
            if smp:
                (decal_mat_paths if is_dec_mesh else non_decal_mat_paths).add(smp)
    pl_p = ROOT / "extracted" / "placements.jsonl"
    if pl_p.exists():
        for ln in open(pl_p, encoding="utf-8-sig"):
            d = json.loads(ln)
            om = d.get("overrideMats")
            if not om:
                continue
            is_dec_mesh = "decal" in (d.get("mesh") or "").lower()
            for smp in om:
                if smp:
                    (decal_mat_paths if is_dec_mesh else non_decal_mat_paths).add(smp)

    print(f"Generating {len(mat_meta)} DXBC-decoded Tide Prison VMATs ({len(tex_index)} textures, {len(tex_meta)} metas)...", flush=True)

    changed_only = "--changed-only" in sys.argv
    old_vmat_hashes = {}
    if changed_only:
        for vp in MAT_OUT.glob("mat_*.vmat"):
            old_vmat_hashes[str(vp)] = hashlib.sha256(vp.read_bytes()).hexdigest()

    jobs = []
    for mp, info in mat_meta.items():
        is_dec_only = (mp in decal_mat_paths) and (mp not in non_decal_mat_paths)
        needs_clone = (mp in decal_mat_paths) and (mp in non_decal_mat_paths)
        jobs.append((mp, info, tex_index, tex_meta, (is_dec_only, needs_clone)))

    vmat_files = [str(MAT_OUT / "mat_fallback.vmat"), str(MAT_OUT / "mat_tide_ocean.vmat")]
    cat_counts = collections.Counter()
    decal_clone_map = {}
    decal_mat_cats = {}

    workers = max(4, min(12, os.cpu_count() or 8))
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(process_one_material, j) for j in jobs]
        done = 0
        for f in as_completed(futs):
            res_list = f.result()
            for vp, cat in res_list:
                vmat_files.append(vp)
                cat_counts[cat] += 1
                stem = Path(vp).stem
                if stem.endswith("_decal"):
                    base_h16 = stem[4:-6]
                    decal_clone_map[base_h16] = stem
                    decal_mat_cats[stem] = cat
                elif cat in ("decal_overlay", "decal_skip"):
                    decal_mat_cats[stem] = cat
            done += 1
            if done % 500 == 0 or done == len(jobs):
                print(f"  Baked {done}/{len(jobs)} VMATs ({time.time()-t0:.1f}s)", flush=True)

    (ROOT / "extracted" / "decal_clone_map.json").write_text(json.dumps(decal_clone_map, indent=2), encoding="utf-8")
    (ROOT / "extracted" / "decal_materials_info.json").write_text(json.dumps(decal_mat_cats, indent=2), encoding="utf-8")
    print(f"  Decal isolation: {len(decal_clone_map)} cloned _decal VMATs, {len(decal_mat_cats)} total decal overlay/skip VMATs", flush=True)

    print("  Material category breakdown:", dict(cat_counts), flush=True)
    png_cnt = sum(1 for _ in TEX_OUT.glob("*.png"))
    print(f"  Unique deduplicated PNGs in t2/: {png_cnt:,}", flush=True)

    if "--no-compile" in sys.argv:
        print("Skipping resourcecompiler (--no-compile).", flush=True)
        return

    if changed_only:
        to_compile = []
        for vp in vmat_files:
            p = Path(vp)
            vc = GAME / "materials" / "df_tp" / (p.name + "_c")
            new_h = hashlib.sha256(p.read_bytes()).hexdigest()
            if (not vc.exists()) or (old_vmat_hashes.get(vp) != new_h):
                to_compile.append(vp)
        print(f"  --changed-only: {len(to_compile)}/{len(vmat_files)} VMATs changed or missing .vmat_c", flush=True)
        vmat_files = to_compile
        if not vmat_files:
            return

    # Compile all VMATs via resourcecompiler.exe in chunks
    env = os.environ.copy()
    for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
        p = ROOT / "env" / k
        p.mkdir(parents=True, exist_ok=True)
        env[k] = str(p)

    # Remove old stale compiled vmat_c & t/ vtex_c so VPK stays lean and clean!
    old_t_dir = GAME / "materials" / "df_tp" / "t"
    if old_t_dir.exists():
        shutil.rmtree(old_t_dir, ignore_errors=True)

    chunk_size = 350
    total_chunks = (len(vmat_files) + chunk_size - 1) // chunk_size
    print(f"Compiling {len(vmat_files)} VMATs + textures with resourcecompiler.exe ({total_chunks} batches)...", flush=True)
    for ci in range(total_chunks):
        batch = vmat_files[ci * chunk_size : (ci + 1) * chunk_size]
        lst = ROOT / f"vmat_batch_{ci}.txt"
        lst.write_text("\n".join(batch) + "\n", encoding="utf-8")
        cmd = [str(RC_EXE), "-game", str(GAME), "-nop4", "-f", "-filelist", str(lst)]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        if r.returncode != 0:
            print(f"  BATCH {ci+1}/{total_chunks} rc={r.returncode} stderr={r.stderr[-400:]} stdout={r.stdout[-400:]}", flush=True)
        else:
            print(f"  Compiled VMAT batch {ci+1}/{total_chunks} ({time.time()-t0:.1f}s)", flush=True)

    compiled_vmats = list((GAME / "materials" / "df_tp").glob("*.vmat_c"))
    compiled_vtex = list((GAME / "materials" / "df_tp").rglob("*.vtex_c"))
    tot_mb = sum(p.stat().st_size for p in compiled_vmats + compiled_vtex) / (1024 * 1024)
    print(f"DONE build_materials v2 in {time.time()-t0:.1f}s! vmat_c={len(compiled_vmats)}/{len(vmat_files)}, vtex_c={len(compiled_vtex)}, total={tot_mb:.1f} MiB", flush=True)


if __name__ == "__main__":
    main()
