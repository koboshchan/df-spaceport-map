"""Generate and compile CS2 End-of-Match Map Vote & Loading Screen thumbnails
for all DFCS maps (Spaceport, Zero Dam, Tide Prison) into:
  panorama/images/map_icons/screenshots/{360p,720p,1080p}/<mapname>_png.vtex_c
"""
import subprocess
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ROOT = Path(r"F:\dfcs\df-zerodam-20261208")
CONTENT = ROOT / "content" / "zerodam"
GAME = ROOT / "game" / "zerodam"
RC = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourcecompiler.exe")

SP_IMG = Path(r"F:\dfcs\df-spaceport-single-20261201\spaceport_radar_1024.png")
ZD_IMG = CONTENT / "panorama" / "images" / "overheadmaps" / "kobosh_dfcs_zerodam_radar.png"
TP_IMG = Path(r"F:\dfcs\df-tideprison-20261208\extracted\radar_raw\Tide\Tide_She2_8K.png")

MAPS = [
    ("kobosh_dfcs_spaceport_dev_0293d40", "SPACEPORT",   "HAZARD OPERATIONS  //  OCEAN LAUNCH FACILITY", SP_IMG, (18, 128, 195)),
    ("kobosh_dfcs_spaceport",             "SPACEPORT",   "HAZARD OPERATIONS  //  OCEAN LAUNCH FACILITY", SP_IMG, (18, 128, 195)),
    ("kobosh_dfcs_zerodam",               "ZERO DAM",    "HAZARD OPERATIONS  //  HYDROELECTRIC VALLEY",  ZD_IMG, (212, 148, 42)),
    ("kobosh_dfcs_tideprison",            "TIDE PRISON", "HAZARD OPERATIONS  //  OFFSHORE PENITENTIARY", TP_IMG, (34, 168, 152)),
]

SIZES = [
    ("360p",  (640, 360)),
    ("720p",  (1280, 720)),
    ("1080p", (1920, 1080)),
]


def load_font(size: int, bold: bool = True):
    candidates = (
        [r"C:\Windows\Fonts\bahnschrift.ttf", r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"]
        if bold
        else [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"]
    )
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def make_card(title: str, subtitle: str, src_img: Path | None, accent_rgb: tuple, size: tuple) -> Image.Image:
    w, h = size
    if src_img is not None and src_img.is_file():
        im = Image.open(src_img).convert("RGB")
        # Crop central 16:9 slice with slight zoom for crisp detail
        sw, sh = im.size
        crop_w = int(sw * 0.86)
        crop_h = int(crop_w * h / w)
        if crop_h > sh:
            crop_h = sh
            crop_w = int(crop_h * w / h)
        x0 = (sw - crop_w) // 2
        y0 = (sh - crop_h) // 2
        bg = im.crop((x0, y0, x0 + crop_w, y0 + crop_h)).resize((w, h), Image.Resampling.LANCZOS)
        bg = ImageEnhance.Contrast(bg).enhance(1.18)
        bg = ImageEnhance.Color(bg).enhance(1.15)
        bg = ImageEnhance.Brightness(bg).enhance(0.82)
    else:
        # Sleek dark maritime tactical backdrop for Tide Prison (upgraded once Tide radar extracts)
        bg = Image.new("RGB", (w, h), (10, 22, 30))
        d0 = ImageDraw.Draw(bg)
        for y in range(h):
            t = y / max(1, h - 1)
            r = int(10 + 14 * (1 - t))
            g = int(26 + 34 * (1 - t))
            b = int(38 + 44 * (1 - t))
            d0.line([(0, y), (w, y)], fill=(r, g, b))
        # Subtle tactical grid lines
        step = max(24, w // 24)
        for x in range(0, w, step):
            d0.line([(x, 0), (x, h)], fill=(22, 54, 66), width=1)
        for y in range(0, h, step):
            d0.line([(0, y), (w, y)], fill=(22, 54, 66), width=1)
        # Stylized island contour rings
        cx, cy = w // 2, int(h * 0.44)
        for rad, col in ((int(h * 0.34), (24, 72, 82)), (int(h * 0.24), (32, 98, 108)), (int(h * 0.14), (44, 130, 136))):
            d0.ellipse([cx - int(rad * 1.4), cy - rad, cx + int(rad * 1.4), cy + rad], outline=col, width=max(2, w // 320))

    bg = bg.convert("RGBA")

    # Dark cinematic gradient at bottom & slight top vignette
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for y in range(h):
        ny = y / max(1, h - 1)
        if ny > 0.42:
            a = int(min(225, ((ny - 0.42) / 0.58) ** 1.35 * 225))
            od.line([(0, y), (w, y)], fill=(6, 10, 14, a))
        elif ny < 0.16:
            a = int(((0.16 - ny) / 0.16) * 90)
            od.line([(0, y), (w, y)], fill=(6, 10, 14, a))
    bg = Image.alpha_composite(bg, overlay)

    draw = ImageDraw.Draw(bg)
    pad_x = int(w * 0.055)
    bar_y = int(h * 0.65)
    bar_w = int(w * 0.012)
    bar_h = int(h * 0.24)
    draw.rectangle([pad_x, bar_y, pad_x + bar_w, bar_y + bar_h], fill=(*accent_rgb, 255))

    # Top-left tactical tag
    f_tag = load_font(max(12, int(h * 0.042)), bold=True)
    tag_txt = "DELTA FORCE  //  DFCS"
    draw.rectangle([pad_x, int(h * 0.065), pad_x + int(w * 0.27), int(h * 0.135)], fill=(8, 12, 16, 175))
    draw.rectangle([pad_x, int(h * 0.065), pad_x + max(3, bar_w // 2), int(h * 0.135)], fill=(*accent_rgb, 255))
    draw.text((pad_x + int(w * 0.018), int(h * 0.078)), tag_txt, font=f_tag, fill=(235, 242, 248, 245))

    # Main Map Title & Subtitle
    f_title = load_font(max(24, int(h * 0.145)), bold=True)
    f_sub = load_font(max(11, int(h * 0.042)), bold=False)
    tx = pad_x + bar_w + int(w * 0.022)
    ty = bar_y - int(h * 0.015)
    # Soft drop shadow
    draw.text((tx + 2, ty + 2), title, font=f_title, fill=(0, 0, 0, 210))
    draw.text((tx, ty), title, font=f_title, fill=(250, 252, 255, 255))
    draw.text((tx + 1, ty + int(h * 0.165)), subtitle, font=f_sub, fill=(195, 210, 222, 235))

    # Subtle bottom accent hairline
    draw.rectangle([0, h - max(3, h // 120), w, h], fill=(*accent_rgb, 230))
    return bg.convert("RGB")


def main():
    vtex_files = []
    for map_name, title, subtitle, src_img, accent in MAPS:
        for tier, sz in SIZES:
            out_dir = CONTENT / "panorama" / "images" / "map_icons" / "screenshots" / tier
            out_dir.mkdir(parents=True, exist_ok=True)
            png_path = out_dir / f"{map_name}.png"
            vtex_path = out_dir / f"{map_name}_png.vtex"
            im = make_card(title, subtitle, src_img, accent, sz)
            im.save(png_path, "PNG", optimize=True)
            rel_png = png_path.relative_to(CONTENT).as_posix()
            vtex_path.write_text(
                '<!-- dmx encoding keyvalues2_noids 1 format vtex 1 -->\n'
                '"CDmeVtex"\n'
                '{\n'
                '  "m_inputTextureArray" "element_array"\n'
                '  [\n'
                '    "CDmeInputTexture"\n'
                '    {\n'
                '      "m_name" "string" "input0"\n'
                f'      "m_fileName" "string" "{rel_png}"\n'
                '      "m_colorSpace" "string" "srgb"\n'
                '      "m_typeString" "string" "2D"\n'
                '      "m_imageProcessorArray" "element_array" []\n'
                '    }\n'
                '  ]\n'
                '  "m_outputTypeString" "string" "2D"\n'
                '  "m_outputFormat" "string" "DXT1"\n'
                '  "m_outputClearColor" "vector4" "0 0 0 1"\n'
                '  "m_nOutputMinDimension" "int" "0"\n'
                '  "m_nOutputMaxDimension" "int" "0"\n'
                '  "m_textureOutputChannelArray" "element_array"\n'
                '  [\n'
                '    "CDmeTextureOutputChannel"\n'
                '    {\n'
                '      "m_inputTextureArray" "string_array" [ "input0" ]\n'
                '      "m_srcChannels" "string" "rgba"\n'
                '      "m_dstChannels" "string" "rgba"\n'
                '      "m_mipAlgorithm" "CDmeImageProcessor" { "m_algorithm" "string" "None" "m_stringArg" "string" "" "m_vFloat4Arg" "vector4" "0 0 0 0" }\n'
                '      "m_outputColorSpace" "string" "srgb"\n'
                '    }\n'
                '  ]\n'
                '  "m_vClamp" "vector3" "0 0 0"\n'
                '  "m_bNoLod" "bool" "1"\n'
                '}\n',
                encoding="utf-8",
            )
            vtex_files.append(str(vtex_path))

    print(f"Compiling {len(vtex_files)} map vote & loading screen thumbnails...", flush=True)
    r = subprocess.run(
        [str(RC), "-nop4", "-fshallow", "-game", str(GAME), "-outroot", str(ROOT / "game"), "-i"] + vtex_files,
        capture_output=True, text=True, timeout=120,
    )
    print(r.stdout[-800:], flush=True)
    if r.returncode != 0:
        print(r.stderr[-800:], flush=True)
        sys.exit(r.returncode)
    out_cnt = len(list((GAME / "panorama" / "images" / "map_icons").rglob("*.vtex_c")))
    print(f"OK! Compiled {out_cnt} map_icons .vtex_c thumbnails!", flush=True)


if __name__ == "__main__":
    main()
