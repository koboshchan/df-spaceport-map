import os, sys, json, math, hashlib, subprocess, collections
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed
import numpy as np
from PIL import Image

WORK = Path(r"F:\dfcs\df-layered-spaceport-20261201")
RES_DIR = WORK / "resolved"
CONTENT = WORK / "content" / "kat"
GAME = WORK / "game" / "kat"
MAT_OUT = CONTENT / "materials" / "df_v24"
TEX_OUT = MAT_OUT / "layered517"
LOGS = WORK / "logs"

for d in [CONTENT, GAME, MAT_OUT, TEX_OUT, LOGS]:
    d.mkdir(parents=True, exist_ok=True)

CS2_ROOT = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC_EXE = CS2_ROOT / "game" / "bin" / "win64" / "resourcecompiler.exe"
INV_PATH = Path(r"D:\df-layered-20261109\batch517\inventory-reconciled.json")

# Create game\core and game\csgo junctions + gameinfo.gi
for sub in ("core", "csgo"):
    jpath = WORK / "game" / sub
    if not jpath.exists():
        subprocess.run(["cmd", "/c", "mklink", "/J", str(jpath), str(CS2_ROOT / "game" / sub)], check=True)

(GAME / "gameinfo.gi").write_text("""\"GameInfo\"
{
\tgame "kat"
\ttitle "kat"
\ttype multiplayer_only
\tFileSystem
\t{
\t\tSearchPaths
\t\t{
\t\t\tGame\tkat
\t\t\tGame\tcsgo
\t\t\tGame\tcore
\t\t}
\t}
}
""", encoding="utf-8")

def srgb_to_lin(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)

def lin_to_srgb(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * (x ** (1.0 / 2.4)) - 0.055)

def to_u8_srgb(lin_rgb: np.ndarray) -> np.ndarray:
    return (np.clip(lin_to_srgb(lin_rgb), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)

def to_u8_lin(x: np.ndarray) -> np.ndarray:
    return (np.clip(x, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)

def load_tex(obj_path: str | None, meta: dict, tile: float, out_sz: int, force_linear: bool | None = None):
    if not obj_path:
        return None
    info = meta.get(obj_path)
    if not info or "file" not in info or not os.path.exists(info["file"]):
        return None
    img = Image.open(info["file"]).convert("RGBA")
    arr = np.asarray(img, dtype=np.float32) / 255.0
    is_srgb = bool(info.get("srgb", True)) if force_linear is None else (not force_linear)

    h, w, _ = arr.shape
    ys = (np.linspace(0.0, tile, out_sz, endpoint=False) % 1.0) * (h - 1)
    xs = (np.linspace(0.0, tile, out_sz, endpoint=False) % 1.0) * (w - 1)
    y0 = np.floor(ys).astype(np.int32)
    x0 = np.floor(xs).astype(np.int32)
    y1 = (y0 + 1) % h
    x1 = (x0 + 1) % w
    fy = (ys - y0)[:, None, None]
    fx = (xs - x0)[None, :, None]

    c00 = arr[y0[:, None], x0[None, :]]
    c10 = arr[y0[:, None], x1[None, :]]
    c01 = arr[y1[:, None], x0[None, :]]
    c11 = arr[y1[:, None], x1[None, :]]
    sampled = (c00 * (1.0 - fx) + c10 * fx) * (1.0 - fy) + (c01 * (1.0 - fx) + c11 * fx) * fy
    if is_srgb:
        sampled[..., :3] = srgb_to_lin(sampled[..., :3])
    return sampled

def get_vec(vecs: dict, name: str, default=(1.0, 1.0, 1.0, 1.0)):
    v = vecs.get(name)
    if isinstance(v, dict):
        return np.array([
            float(v.get("R", default[0])),
            float(v.get("G", default[1])),
            float(v.get("B", default[2])),
            float(v.get("A", default[3])),
        ], dtype=np.float32)
    return np.array(default, dtype=np.float32)

def get_sca(scas: dict, name: str, default: float) -> float:
    v = scas.get(name)
    if v is None:
        return float(default)
    try:
        return float(v)
    except Exception:
        return float(default)

def unpack_n(nt: np.ndarray) -> np.ndarray:
    nx = nt[..., 0] * 2.0 - 1.0
    ny = nt[..., 1] * 2.0 - 1.0
    nz = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0.01, 1.0))
    return np.stack([nx, ny, nz], axis=-1)

def pack_n(N: np.ndarray) -> np.ndarray:
    N = N / np.maximum(np.linalg.norm(N, axis=-1, keepdims=True), 1e-5)
    out = np.empty((N.shape[0], N.shape[1], 3), dtype=np.uint8)
    out[..., 0] = np.clip((N[..., 0] * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    out[..., 1] = np.clip((N[..., 1] * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    out[..., 2] = np.clip((N[..., 2] * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    return out

def rnm_blend(n_base: np.ndarray, n_detail: np.ndarray, detail_strength: float = 0.65) -> np.ndarray:
    """Reoriented Normal Mapping blend (preserves macro bevels + adds micro layer grain)."""
    t = np.stack([n_base[..., 0], n_base[..., 1], n_base[..., 2] + 1.0], axis=-1)
    u = np.stack([-n_detail[..., 0] * detail_strength, -n_detail[..., 1] * detail_strength, n_detail[..., 2]], axis=-1)
    dot = np.sum(t * u, axis=-1, keepdims=True)
    r = t * (dot / np.maximum(t[..., 2:3], 1e-4)) - u
    return r / np.maximum(np.linalg.norm(r, axis=-1, keepdims=True), 1e-5)

def bake_one(job: tuple):
    ident, mat_hash, mat, meta, usage = job
    root = mat.get("root", "")
    texs = mat.get("texs", {})
    scas = mat.get("scas", {})
    vecs = mat.get("vecs", {})
    sws  = mat.get("switches", {})

    # UV0 Props get full 2D BlendMask + Overlay; UV3-mask Structures/Ground get seamless UV0 heightblend
    # using spatial mean of UV3 BlendMask so macro silhouettes don't repeat as blotches on tiled walls!
    is_props = (root == "M_MatBlend_Props_Master")
    is_three_ground = (root == "M_MatBlend_ThreeGround_Master")

    # Resolution: 1024 for high-use props/overlays, 512 for standard tiled materials (fast + crisp + compact VPK)
    if is_props and (usage >= 15 or sws.get("UseOverlay")):
        SZ = 1024
    else:
        SZ = 512

    t1 = get_sca(scas, "Texcoord_01_R", 1.0)
    t2 = get_sca(scas, "Texcoord_02_G", 1.0)
    t3 = get_sca(scas, "Texcoord_03_B", 1.0)

    if not is_props:
        # For tiled Structures/Ground on UV0, snap tile factors to positive integers so UV0 wraps seamlessly!
        # Also keep tiling moderate (1..3) because the mesh UV0 itself already tiles across walls/floors!
        def clean_tile(t: float) -> float:
            if t <= 0.05:
                return 1.0
            if t < 1.5:
                return 1.0
            return float(min(3, max(1, round(t))))
        t1 = clean_tile(t1)
        t2 = clean_tile(t2)
        t3 = clean_tile(t3)

    c1 = load_tex(texs.get("01_R_Base"), meta, tile=t1, out_sz=SZ)
    c2 = load_tex(texs.get("02_G_Base"), meta, tile=t2, out_sz=SZ)
    c3 = load_tex(texs.get("03_B_Base"), meta, tile=t3, out_sz=SZ)
    if c1 is None and c2 is not None:
        c1 = c2.copy()
    if c1 is None:
        c1 = np.full((SZ, SZ, 4), 0.35, dtype=np.float32)
        c1[..., 3] = 0.5
    if c2 is None:
        c2 = c1.copy()

    # Load BlendMask (linear RGBA)
    raw_mask = load_tex(texs.get("BlendMask"), meta, tile=1.0, out_sz=SZ if is_props else 128, force_linear=True)
    if raw_mask is None:
        mask = np.zeros((SZ, SZ, 4), dtype=np.float32)
        mask[..., 0] = 1.0
    elif is_props:
        mask = raw_mask
    else:
        # Seamless UV0 bake for UV3-mask Structures/Ground:
        # Use spatial mean of BlendMask so the wall/ground has the exact intended dominant layer + tint mix
        # while the tiled heightmaps (c1.A - c2.A) provide crisp seamless micro-variation!
        mean_m = np.mean(raw_mask, axis=(0, 1), dtype=np.float32)
        mask = np.broadcast_to(mean_m[None, None, :], (SZ, SZ, 4)).copy()

    mra1 = load_tex(texs.get("01_R_MRA"), meta, tile=t1, out_sz=SZ, force_linear=True)
    mra2 = load_tex(texs.get("02_G_MRA"), meta, tile=t2, out_sz=SZ, force_linear=True)
    mra3 = load_tex(texs.get("03_B_MRA"), meta, tile=t3, out_sz=SZ, force_linear=True)
    if mra1 is None:
        mra1 = np.stack([np.zeros((SZ, SZ)), np.full((SZ, SZ), 0.55), np.ones((SZ, SZ))], axis=-1).astype(np.float32)
    if mra2 is None:
        mra2 = mra1.copy()

    cover_scale = get_sca(scas, "Heightblend Cover Scale", 1.0)
    base_scale  = get_sca(scas, "Heightblend Base Scale", 1.0)
    hb_offset   = get_sca(scas, "Heightblend Offset", 0.0)
    hb_hardness = get_sca(scas, "Heightblend Hardness", 5.0)
    hb_origin   = get_sca(scas, "HeightBlend Origin", 1.0)
    hb_origin_tint = get_sca(scas, "HeightBlend Origin_TintColor", 1.0)

    dh = c1[..., 3] * cover_scale - c2[..., 3] * base_scale
    hb_bias = ((base_scale - cover_scale) - 1.0) * 0.5 + hb_offset

    s1 = get_vec(vecs, "BaseColorScaler_01_R", (1.0, 1.0, 1.0, 1.0))[:3]
    s2 = get_vec(vecs, "BaseColorScaler_02_G", (1.0, 1.0, 1.0, 1.0))[:3]
    s3 = get_vec(vecs, "BaseColorScaler_03_B", (1.0, 1.0, 1.0, 1.0))[:3]

    is_three_layers = bool(sws.get("Three Layers?", False)) and (c3 is not None)

    if is_three_ground:
        hb_orig_r = get_sca(scas, "HeightBlend Origin R", 1.0)
        hb_orig_g = get_sca(scas, "HeightBlend Origin G", 1.0)
        hb_orig_b = get_sca(scas, "HeightBlend Origin_LayerB", 1.0)
        orig_vec = np.array([hb_orig_r, hb_orig_g, hb_orig_b], dtype=np.float32)
        m3 = mask[..., :3]
        x = m3 + hb_bias + dh[..., None]
        hb = x * hb_hardness
        w = np.clip(orig_vec * (m3 - hb) + hb, 0.0, 1.0)

        col1 = c1[..., :3] * s1
        col2 = c2[..., :3] * s2
        w12 = 1.0 - w[..., 0:1]
        base = col1 + w12 * (col2 - col1)
        rough = mra1[..., 1] + (1.0 - w[..., 0]) * (mra2[..., 1] - mra1[..., 1])
        metal = mra1[..., 0] + (1.0 - w[..., 0]) * (mra2[..., 0] - mra1[..., 0])
        ao_l  = mra1[..., 2] + (1.0 - w[..., 0]) * (mra2[..., 2] - mra1[..., 2])
        if c3 is not None:
            col3 = c3[..., :3] * s3
            base = base + w[..., 1:2] * (col3 - base)
            if mra3 is not None:
                rough = rough + w[..., 1] * (mra3[..., 1] - rough)
                metal = metal + w[..., 1] * (mra3[..., 0] - metal)
                ao_l  = ao_l  + w[..., 1] * (mra3[..., 2] - ao_l)
        tint_b = get_vec(vecs, "Layer B", (0.930555, 0.930555, 0.930555, 0.0))
        wb = w[..., 2:3] * tint_b[3]
        base  = base  + wb * (tint_b[:3] - base)
        rough = rough + w[..., 2] * tint_b[3] * (get_sca(scas, "Tint B Roughness", 1.0) - rough)
        metal = metal + w[..., 2] * tint_b[3] * (get_sca(scas, "Layer B Metal", 0.0) - metal)
        w_l3 = w[..., 1:2]
    elif is_three_layers:
        m4 = np.stack([mask[..., 0], mask[..., 3], mask[..., 1], mask[..., 2]], axis=-1)
        orig_vec = np.array([hb_origin, hb_origin, hb_origin_tint, hb_origin_tint], dtype=np.float32)
        x = m4 + hb_bias + dh[..., None]
        hb = x * hb_hardness
        w = np.clip(orig_vec * (m4 - hb) + hb, 0.0, 1.0)

        col1 = c1[..., :3] * s1
        col2 = c2[..., :3] * s2
        col3 = c3[..., :3] * s3
        w12 = 1.0 - w[..., 0:1]
        base = col1 + w12 * (col2 - col1)
        base = base + w[..., 1:2] * (col3 - base)

        rough = mra1[..., 1] + (1.0 - w[..., 0]) * (mra2[..., 1] - mra1[..., 1])
        metal = mra1[..., 0] + (1.0 - w[..., 0]) * (mra2[..., 0] - mra1[..., 0])
        ao_l  = mra1[..., 2] + (1.0 - w[..., 0]) * (mra2[..., 2] - mra1[..., 2])
        if mra3 is not None:
            rough = rough + w[..., 1] * (mra3[..., 1] - rough)
            metal = metal + w[..., 1] * (mra3[..., 0] - metal)
            ao_l  = ao_l  + w[..., 1] * (mra3[..., 2] - ao_l)

        t01 = get_vec(vecs, "Layer01Tint", (0.930555, 0.930555, 0.930555, 0.0))
        t02 = get_vec(vecs, "Layer02Tint", (0.930555, 0.930555, 0.930555, 0.0))
        w_t1 = w[..., 2:3] * t01[3]
        w_t2 = w[..., 3:4] * t02[3]
        base  = base  + w_t1 * (t01[:3] - base)
        base  = base  + w_t2 * (t02[:3] - base)
        rough = rough + w_t1[..., 0] * (get_sca(scas, "Layer01Roughness", 1.0) - rough)
        rough = rough + w_t2[..., 0] * (get_sca(scas, "Layer02Roughness", 1.0) - rough)
        metal = metal + w_t1[..., 0] * (get_sca(scas, "Layer01Metal", 0.0) - metal)
        metal = metal + w_t2[..., 0] * (get_sca(scas, "Layer02Metal", 0.0) - metal)
        w_l3 = w[..., 1:2]
    else:
        orig_vec = np.array([hb_origin, hb_origin_tint, hb_origin_tint], dtype=np.float32)
        m3 = mask[..., :3]
        x = m3 + hb_bias + dh[..., None]
        hb = x * hb_hardness
        w = np.clip(orig_vec * (m3 - hb) + hb, 0.0, 1.0)

        col1 = c1[..., :3] * s1
        col2 = c2[..., :3] * s2
        w12 = 1.0 - w[..., 0:1]
        base = col1 + w12 * (col2 - col1)

        rough = mra1[..., 1] + (1.0 - w[..., 0]) * (mra2[..., 1] - mra1[..., 1])
        metal = mra1[..., 0] + (1.0 - w[..., 0]) * (mra2[..., 0] - mra1[..., 0])
        ao_l  = mra1[..., 2] + (1.0 - w[..., 0]) * (mra2[..., 2] - mra1[..., 2])

        t01 = get_vec(vecs, "Layer01Tint", (0.930555, 0.930555, 0.930555, 0.0))
        t02 = get_vec(vecs, "Layer02Tint", (0.930555, 0.930555, 0.930555, 0.0))
        w_t1 = w[..., 1:2] * t01[3]
        w_t2 = w[..., 2:3] * t02[3]
        base  = base  + w_t1 * (t01[:3] - base)
        base  = base  + w_t2 * (t02[:3] - base)
        rough = rough + w_t1[..., 0] * (get_sca(scas, "Layer01Roughness", 1.0) - rough)
        rough = rough + w_t2[..., 0] * (get_sca(scas, "Layer02Roughness", 1.0) - rough)
        metal = metal + w_t1[..., 0] * (get_sca(scas, "Layer01Metal", 0.0) - metal)
        metal = metal + w_t2[..., 0] * (get_sca(scas, "Layer02Metal", 0.0) - metal)
        w_l3 = None

    # Exact UseOverlay math (Props only — UV0 overlay!)
    if is_props and sws.get("UseOverlay") and texs.get("Overlay_ColorMap"):
        ov = load_tex(texs.get("Overlay_ColorMap"), meta, tile=1.0, out_sz=SZ)
        if ov is not None:
            op = get_sca(scas, "Overlay_Opcaity", 0.5)
            ov_adj = ov[..., :3] + (1.0 - op) * (0.5 - ov[..., :3])
            base = np.clip(2.0 * base * ov_adj, 0.0, 1.0)

    # Normal + AO blending
    nmap = load_tex(texs.get("NormalMap"), meta, tile=1.0, out_sz=SZ, force_linear=True)
    n1   = load_tex(texs.get("01_R_Normal"), meta, tile=t1, out_sz=SZ, force_linear=True)
    n2   = load_tex(texs.get("02_G_Normal"), meta, tile=t2, out_sz=SZ, force_linear=True)
    n3   = load_tex(texs.get("03_B_Normal"), meta, tile=t3, out_sz=SZ, force_linear=True) if (w_l3 is not None) else None

    # Micro blended normal
    N_micro = None
    if n1 is not None:
        N1 = unpack_n(n1)
        if n2 is not None:
            N2 = unpack_n(n2)
            N_micro = N1 + (1.0 - w[..., 0:1]) * (N2 - N1)
        else:
            N_micro = N1
        if n3 is not None and w_l3 is not None:
            N3 = unpack_n(n3)
            N_micro = N_micro + w_l3 * (N3 - N_micro)

    ao = np.clip(ao_l, 0.25, 1.0)
    if nmap is not None:
        N_macro = unpack_n(nmap)
        N_final = rnm_blend(N_macro, N_micro, 0.55) if N_micro is not None else N_macro
        if float(nmap[..., 2].min()) < 0.95:
            ao = np.clip(ao * np.clip(nmap[..., 2], 0.35, 1.0), 0.25, 1.0)
    elif N_micro is not None:
        N_final = N_micro
    else:
        N_final = np.zeros((SZ, SZ, 3), dtype=np.float32)
        N_final[..., 2] = 1.0

    # Save PBR maps
    stem = f"mat_{mat_hash}"
    col_p = TEX_OUT / f"{stem}_c.png"
    rgh_p = TEX_OUT / f"{stem}_r.png"
    mtl_p = TEX_OUT / f"{stem}_m.png"
    nrm_p = TEX_OUT / f"{stem}_n.png"
    ao_p  = TEX_OUT / f"{stem}_ao.png"

    Image.fromarray(to_u8_srgb(base), mode="RGB").save(col_p)
    Image.fromarray(to_u8_lin(np.clip(rough, 0.06, 0.98)), mode="L").save(rgh_p)
    Image.fromarray(pack_n(N_final), mode="RGB").save(nrm_p)
    Image.fromarray(to_u8_lin(ao), mode="L").save(ao_p)

    has_metal = float(metal.max()) > 0.04
    if has_metal:
        Image.fromarray(to_u8_lin(metal), mode="L").save(mtl_p)

    def rel(p: Path) -> str:
        return p.relative_to(CONTENT).as_posix()

    lines = [
        "Layer0",
        "{",
        '\tshader "csgo_complex.vfx"',
        "\tF_PAINT_VERTEX_COLORS 0",
        "\tF_ADDITIVE_BLEND 0",
        "\tF_ALPHA_TEST 0",
        "\tF_SELF_ILLUM 0",
        f"\tF_METALNESS_TEXTURE {1 if has_metal else 0}",
        "\tg_bFogEnabled 1",
        '\tg_vColorTint "[1 1 1 1]"',
        f'\tTextureColor "{rel(col_p)}"',
        f'\tTextureRoughness "{rel(rgh_p)}"',
        f'\tTextureNormal "{rel(nrm_p)}"',
        f'\tTextureAmbientOcclusion "{rel(ao_p)}"',
    ]
    if has_metal:
        lines.append(f'\tTextureMetalness "{rel(mtl_p)}"')
    lines.append("}")

    vmat_p = MAT_OUT / f"{stem}.vmat"
    vmat_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return (stem, root, SZ, has_metal)

def main():
    inv = json.loads(INV_PATH.read_text(encoding="utf-8"))
    resolved = json.loads((RES_DIR / "resolved_materials.json").read_text(encoding="utf-8"))
    meta = json.loads((RES_DIR / "textures_meta.json").read_text(encoding="utf-8"))

    jobs = []
    for entry in inv["materials"]:
        ident = entry["identity"]
        mat_path = ident.split(".")[0]
        mat_hash = hashlib.sha256(ident.encode()).hexdigest()[:16]
        mat = resolved.get(mat_path)
        if not mat:
            raise RuntimeError(f"Missing resolved material for {mat_path}")
        jobs.append((ident, mat_hash, mat, meta, int(entry.get("historicalComponentUsage", 0))))

    print(f"Baking {len(jobs)} Spaceport layered materials across 8 workers...")
    stats = collections.Counter()
    with ProcessPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(bake_one, j) for j in jobs]
        done = 0
        for f in as_completed(futs):
            stem, root, sz, has_m = f.result()
            stats[root] += 1
            if has_m: stats["with_metal"] += 1
            if sz == 1024: stats["res_1024"] += 1
            else: stats["res_512"] += 1
            done += 1
            if done % 100 == 0 or done == len(jobs):
                print(f"  Baked {done}/{len(jobs)}...")

    print("Bake summary:", dict(stats))
    (WORK / "bake-stats.json").write_text(json.dumps(dict(stats), indent=2), encoding="utf-8")

    # Compile all 517 VMATs + baked textures via CS2 resourcecompiler.exe
    env = os.environ.copy()
    tmp = WORK / "tmp"
    tmp.mkdir(exist_ok=True)
    for k in ("TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"):
        env[k] = str(tmp)

    print("Compiling 517 Spaceport layered VMATs + textures with resourcecompiler.exe...")
    cmd = [str(RC_EXE), "-game", str(GAME), "-i", str(MAT_OUT / "*.vmat"), "-f", "-r", "-nop4", "-noassert"]
    res = subprocess.run(cmd, env=env, capture_output=True, text=True)
    (LOGS / "compile_layered517.log").write_text(res.stdout + "\n=== STDERR ===\n" + res.stderr, encoding="utf-8")
    print(f"  rc={res.returncode} | tail:\n" + "\n".join(res.stdout.splitlines()[-10:]))
    if res.returncode != 0:
        raise RuntimeError("resourcecompiler failed for layered517")

    vmat_c = list((GAME / "materials" / "df_v24").glob("*.vmat_c"))
    vtex_c = list((GAME / "materials" / "df_v24" / "layered517").glob("*.vtex_c"))
    print(f"VERIFIED COMPILED: {len(vmat_c)} vmat_c, {len(vtex_c)} vtex_c!")
    assert len(vmat_c) == 517, f"Expected 517 vmat_c, got {len(vmat_c)}"
    print("SPACEPORT_LAYERED_517_COMPILED_OK")

if __name__ == "__main__":
    main()
