import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT = Path(r"F:\dfcs\df-containers-20261204")
OUT_BASE = ROOT / "mapvote_ui"
WORK = OUT_BASE / "_compile_work"
WC_C = WORK / "content/kat"
WC_G = WORK / "game/kat"
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
RC = CS / "game/bin/win64/resourcecompiler.exe"
ZD_360 = Path(r"F:\dfcs\df-zerodam-20261208\content\zerodam\panorama\images\map_icons\screenshots\360p")

MV_MAPS = [
    ("mv_spaceport", "kobosh_dfcs_spaceport.png"),
    ("mv_zerodam", "kobosh_dfcs_zerodam.png"),
    ("mv_tideprison", "kobosh_dfcs_tideprison.png"),
]

env = os.environ.copy()
for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
    p = ROOT / "env" / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)


def check_panorama_safe(name: str, xml_str: str, css_str: str):
    bad_css = set(re.findall(
        r"(font-family|text-shadow|background-repeat|brightness|text-overflow|gradient\(|border-right:|display:|gap:|clip-path|grid-template|flex-direction)",
        css_str,
    ))
    assert not bad_css, f"[{name}] Forbidden CS2 Panorama CSS found: {bad_css}"
    assert "hittestchildren" not in xml_str, f"[{name}] Forbidden hittestchildren in XML!"
    print(f"  VERIFIED PANORAMA SAFE: {name} (xml={len(xml_str):,}B, css={len(css_str):,}B)", flush=True)


def parse_rerl(blob: bytes):
    if len(blob) < 16:
        return []
    _, _, _, block_off, block_cnt = struct.unpack_from("<IHHII", blob, 0)
    if block_cnt > 64 or block_off > len(blob):
        return []
    blk_table = 8 + block_off
    refs = []
    for i in range(block_cnt):
        pos = blk_table + i * 12
        if pos + 12 > len(blob):
            break
        btype = blob[pos : pos + 4]
        boff, _ = struct.unpack_from("<II", blob, pos + 4)
        if btype == b"RERL":
            rstart = pos + 4 + boff
            if rstart + 8 > len(blob):
                break
            arr_off, arr_cnt = struct.unpack_from("<II", blob, rstart)
            elem_start = rstart + arr_off
            for j in range(arr_cnt):
                epos = elem_start + j * 16
                if epos + 16 > len(blob):
                    break
                _, str_off = struct.unpack_from("<QQ", blob, epos)
                spos = epos + 8 + str_off
                end = blob.find(b"\x00", spos)
                if end != -1:
                    refs.append(blob[spos:end].decode("utf-8", "ignore").lower().replace("\\", "/"))
    return refs


def build_xml_and_css():
    cards_xml = []
    for i in range(3):
        margin_cls = " CardLast" if i == 2 else ""
        cards_xml.append(
            f'''      <Button id="mv_card_{i}" class="Card{margin_cls}">
        <Panel class="CardArtBox" hittest="false">
          <Panel class="ArtLayer ArtSpaceport" hittest="false" />
          <Panel class="ArtLayer ArtZeroDam" hittest="false" />
          <Panel class="ArtLayer ArtTidePrison" hittest="false" />
          <Panel class="ArtScrim" hittest="false" />
          <Label class="KeyBadge" text="[{i + 1}]" hittest="false" />
          <Label class="CurBadge" text="CURRENT MAP" hittest="false" />
          <Label class="LeaderBadge" text="LEADING" hittest="false" />
          <Label class="SelBadge" text="YOUR VOTE" hittest="false" />
        </Panel>
        <Panel class="CardBar" hittest="false" />
        <Panel class="CardFoot" hittest="false">
          <Label class="CardName" text="{{s:mv_name_{i}}}" hittest="false" />
          <Label class="CardTag" text="{{s:mv_tag_{i}}}" hittest="false" />
          <Panel class="CardBottom" hittest="false">
            <Label class="CardVotes" text="{{s:mv_votes_{i}}}" hittest="false" />
            <Label class="CardAction" text="VOTE NOW" hittest="false" />
          </Panel>
        </Panel>
      </Button>'''
        )

    xml = f'''<root>
  <styles>
    <include src="s2r://panorama/styles/custom_game/raid_mapvote.vcss" />
  </styles>
  <Panel class="Screen" hittest="false">
    <Panel id="RaidMapVoteRoot" class="Root" hittest="false">
      <Panel class="Win">
        <Panel class="Hd">
          <Panel class="HdBar" hittest="false" />
          <Label class="Title" text="NEXT OPERATION VOTE" hittest="false" />
          <Label class="Sub" text="{{s:mv_subtitle}}" hittest="false" />
          <Panel class="HdRight" hittest="false">
            <Label class="TimerPill" text="{{s:mv_timer}}" hittest="false" />
          </Panel>
        </Panel>
        <Panel class="CardsRow">
{chr(10).join(cards_xml)}
        </Panel>
        <Panel class="Foot">
          <Label class="FootTxt" text="{{s:mv_footer}}" hittest="false" />
        </Panel>
      </Panel>
    </Panel>
  </Panel>
</root>
'''

    css = '''.Screen{width:100%;height:100%;z-index:99999;}
.Root{width:100%;height:100%;visibility:collapse;}
.Root.Open{visibility:visible;}
.Win{width:1220px;height:520px;horizontal-align:center;vertical-align:center;background-color:#0d0f13;border:1px solid #2b313c;flow-children:down;}

.Hd{width:100%;height:62px;background-color:#131720;border-bottom:1px solid #262c36;flow-children:right;}
.HdBar{width:5px;height:100%;background-color:#E5A93B;margin-right:16px;}
.Title{vertical-align:center;font-size:21px;font-weight:bold;color:#f3f5f8;letter-spacing:1.6px;margin-right:18px;}
.Sub{vertical-align:center;font-size:13px;font-weight:bold;color:#E5A93B;letter-spacing:1.1px;}
.HdRight{width:fill-parent-flow(1.0);height:100%;flow-children:right;horizontal-align:right;padding-right:18px;}
.TimerPill{vertical-align:center;padding:6px 16px;background-color:#1c222d;border:1px solid #E5A93B;color:#E5A93B;font-size:15px;font-weight:bold;horizontal-align:right;}

.CardsRow{width:100%;height:404px;padding:20px 24px 12px 24px;flow-children:right;}
.Card{width:378px;height:372px;margin-right:19px;background-color:#12161f;border:2px solid #2b3342;flow-children:down;visibility:collapse;}
.CardLast{margin-right:0px;}
.Card.Show{visibility:visible;}
.Card:hover{border:2px solid #E5A93B;background-color:#171d29;}
.Card.Leader{border:2px solid #E5A93B;}
.Card.Selected{border:2px solid #2eb872;background-color:#111f18;}

.CardArtBox{width:100%;height:212px;background-color:#0a0d12;}
.ArtLayer{width:100%;height:100%;background-size:100% 100%;background-position:50% 50%;visibility:collapse;}
.ArtSpaceport{background-image:url("s2r://panorama/images/custom_game/mv_spaceport.vtex");}
.ArtZeroDam{background-image:url("s2r://panorama/images/custom_game/mv_zerodam.vtex");}
.ArtTidePrison{background-image:url("s2r://panorama/images/custom_game/mv_tideprison.vtex");}
.Card.MapSpaceport .ArtSpaceport{visibility:visible;}
.Card.MapZeroDam .ArtZeroDam{visibility:visible;}
.Card.MapTidePrison .ArtTidePrison{visibility:visible;}

.ArtScrim{width:100%;height:100%;background-color:#080b1024;}

.KeyBadge{horizontal-align:left;vertical-align:top;margin-left:12px;margin-top:12px;padding:4px 10px;background-color:#0b0e14e0;border:1px solid #3f4b61;color:#eef2f7;font-size:13px;font-weight:bold;}
.CurBadge{horizontal-align:left;vertical-align:bottom;margin-left:12px;margin-bottom:10px;padding:3px 9px;background-color:#151c28e8;border:1px solid #4d5c78;color:#c8d4e8;font-size:11px;font-weight:bold;letter-spacing:1.0px;visibility:collapse;}
.Card.IsCurrent .CurBadge{visibility:visible;}

.LeaderBadge{horizontal-align:right;vertical-align:top;margin-right:12px;margin-top:12px;padding:4px 10px;background-color:#2b200ae8;border:1px solid #E5A93B;color:#ffd97d;font-size:11px;font-weight:bold;letter-spacing:1.1px;visibility:collapse;}
.Card.Leader .LeaderBadge{visibility:visible;}

.SelBadge{horizontal-align:right;vertical-align:bottom;margin-right:12px;margin-bottom:10px;padding:3px 10px;background-color:#0f2b1de8;border:1px solid #2eb872;color:#7bf5b7;font-size:11px;font-weight:bold;letter-spacing:1.1px;visibility:collapse;}
.Card.Selected .SelBadge{visibility:visible;}

.CardBar{width:100%;height:3px;background-color:#2b3342;}
.Card.Leader .CardBar{background-color:#E5A93B;}
.Card.Selected .CardBar{background-color:#2eb872;}

.CardFoot{width:100%;height:fill-parent-flow(1.0);padding:14px 16px 14px 16px;flow-children:down;}
.CardName{font-size:24px;font-weight:bold;color:#f5f7fa;letter-spacing:1.5px;margin-bottom:4px;}
.CardTag{font-size:12px;font-weight:bold;color:#8e9cb2;letter-spacing:1.0px;height:36px;}
.CardBottom{width:100%;height:fill-parent-flow(1.0);vertical-align:bottom;flow-children:right;}
.CardVotes{vertical-align:bottom;font-size:16px;font-weight:bold;color:#E5A93B;width:fill-parent-flow(1.0);}
.Card.Selected .CardVotes{color:#6ef0ae;}
.CardAction{vertical-align:bottom;padding:5px 12px;background-color:#1e2636;border:1px solid #3f4d66;color:#d6deeb;font-size:11px;font-weight:bold;letter-spacing:1.2px;}
.Card:hover .CardAction{background-color:#E5A93B;border:1px solid #ffd97d;color:#0e0b05;}
.Card.Selected .CardAction{background-color:#1b4730;border:1px solid #2eb872;color:#a8f7ce;}

.Foot{width:100%;height:54px;background-color:#10131a;border-top:1px solid #212733;padding-left:24px;padding-right:24px;flow-children:right;}
.FootTxt{vertical-align:center;font-size:12px;font-weight:bold;color:#8693a8;letter-spacing:0.8px;}
'''
    check_panorama_safe("raid_mapvote", xml, css)
    return xml, css


def cleanup_work():
    if WORK.exists():
        for sub in (WORK / "game/core", WORK / "game/csgo"):
            if sub.exists():
                subprocess.run(["cmd", "/c", "rmdir", str(sub)], capture_output=True)
        shutil.rmtree(WORK, ignore_errors=True)


def main():
    cleanup_work()
    (WC_C / "panorama/layout/custom_game").mkdir(parents=True, exist_ok=True)
    (WC_C / "panorama/styles/custom_game").mkdir(parents=True, exist_ok=True)
    (WC_C / "panorama/images/custom_game").mkdir(parents=True, exist_ok=True)
    WC_G.mkdir(parents=True, exist_ok=True)

    for jpath, target in [(WORK / "game/csgo", CS / "game/csgo"), (WORK / "game/core", CS / "game/core")]:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(jpath), str(target)], check=True, capture_output=True)

    gi = (CS / "game/csgo/gameinfo.gi").read_text(encoding="utf-8")
    gi = gi.replace("Game\tcsgo", "Game\tkat\n\t\t\tGame\tcsgo").replace("Mod\t\tcsgo", "Mod\t\tkat")
    (WC_G / "gameinfo.gi").write_text(gi, encoding="utf-8")

    # Stage 360p PNGs -> RGBA8888 .vtex (matching build_obsidian_uis.py p_dwolf.vtex) so Panorama renders true colors
    vtex_inputs = []
    for tex_name, png_name in MV_MAPS:
        src = ZD_360 / png_name
        assert src.is_file(), f"Missing {src}"
        dst_png = WC_C / "panorama/images/custom_game" / f"{tex_name}.png"
        shutil.copy2(src, dst_png)
        vtex_txt = f'''<!-- dmx encoding keyvalues2_noids 1 format vtex 1 -->
"CDmeVtex"
{{
\t"m_inputTextureArray" "element_array"
\t[
\t\t"CDmeInputTexture"
\t\t{{
\t\t\t"m_name" "string" "SheetTexture"
\t\t\t"m_fileName" "string" "panorama\\\\images\\\\custom_game\\\\{tex_name}.png"
\t\t\t"m_colorSpace" "string" "srgb"
\t\t\t"m_typeString" "string" "2D"
\t\t\t"m_imageProcessorArray" "element_array" []
\t\t}}
\t]
\t"m_outputTypeString" "string" "2D"
\t"m_outputFormat" "string" "RGBA8888"
\t"m_outputClearColor" "vector4" "0 0 0 0"
\t"m_nOutputMinDimension" "int" "0"
\t"m_nOutputMaxDimension" "int" "0"
\t"m_textureOutputChannelArray" "element_array"
\t[
\t\t"CDmeTextureOutputChannel"
\t\t{{
\t\t\t"m_inputTextureArray" "string_array" [ "SheetTexture" ]
\t\t\t"m_srcChannels" "string" "rgba"
\t\t\t"m_dstChannels" "string" "rgba"
\t\t\t"m_mipAlgorithm" "CDmeImageProcessor" {{ "m_algorithm" "string" "" "m_stringArg" "string" "" "m_vFloat4Arg" "vector4" "0 0 0 0" }}
\t\t\t"m_outputColorSpace" "string" "srgb"
\t\t}}
\t]
\t"m_vClamp" "vector3" "1 1 1"
\t"m_bNoLod" "bool" "1"
}}
'''
        vtex_in = WC_C / "panorama/images/custom_game" / f"{tex_name}.vtex"
        vtex_in.write_text(vtex_txt, encoding="utf-8")
        vtex_inputs.append((tex_name, vtex_in))

    xml, css = build_xml_and_css()
    xml_in = WC_C / "panorama/layout/custom_game/raid_mapvote.xml"
    css_in = WC_C / "panorama/styles/custom_game/raid_mapvote.css"
    xml_in.write_text(xml, encoding="utf-8")
    css_in.write_text(css, encoding="utf-8")

    # Also save clean source files to mapvote_ui/src/
    src_dir = OUT_BASE / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "raid_mapvote.xml").write_text(xml, encoding="utf-8")
    (src_dir / "raid_mapvote.css").write_text(css, encoding="utf-8")

    for t in [vi for _, vi in vtex_inputs] + [css_in, xml_in]:
        print(f"Compiling {t.name} ...", flush=True)
        rc = subprocess.run(
            [str(RC), "-i", str(t), "-game", str(WC_G), "-nop4", "-f", "-outroot", str(WORK / "game")],
            cwd=WORK, env=env, capture_output=True, text=True, timeout=180,
        )
        if rc.returncode != 0:
            print("COMPILE FAILED:", t.name)
            print(rc.stdout[-1500:])
            print(rc.stderr[-1500:])
            cleanup_work()
            sys.exit(rc.returncode)

    compiled_dir = OUT_BASE / "compiled"
    (compiled_dir / "panorama/layout/custom_game").mkdir(parents=True, exist_ok=True)
    (compiled_dir / "panorama/styles/custom_game").mkdir(parents=True, exist_ok=True)
    (compiled_dir / "panorama/images/custom_game").mkdir(parents=True, exist_ok=True)

    out_xml_c = compiled_dir / "panorama/layout/custom_game/raid_mapvote.vxml_c"
    out_css_c = compiled_dir / "panorama/styles/custom_game/raid_mapvote.vcss_c"
    shutil.copy2(WC_G / "panorama/layout/custom_game/raid_mapvote.vxml_c", out_xml_c)
    shutil.copy2(WC_G / "panorama/styles/custom_game/raid_mapvote.vcss_c", out_css_c)
    for tex_name, _ in MV_MAPS:
        dst_t = compiled_dir / "panorama/images/custom_game" / f"{tex_name}.vtex_c"
        shutil.copy2(WC_G / "panorama/images/custom_game" / f"{tex_name}.vtex_c", dst_t)
        print(f"  tex: {dst_t.name} ({dst_t.stat().st_size:,} B)")

    print("RERL refs in raid_mapvote.vxml_c:", parse_rerl(out_xml_c.read_bytes()))
    print("RERL refs in raid_mapvote.vcss_c:", parse_rerl(out_css_c.read_bytes()))
    print(f"Compiled OK: {out_xml_c} ({out_xml_c.stat().st_size:,} B), {out_css_c} ({out_css_c.stat().st_size:,} B)")
    cleanup_work()


if __name__ == "__main__":
    main()
