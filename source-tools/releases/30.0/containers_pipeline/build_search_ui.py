import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT = Path(r"F:\dfcs\df-containers-20261204")
CONTENT_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single")
GAME_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
OLD_INV_CSS = Path(r"F:\dfcs\df-spaceport-map-sparse-20261201\source-tools\releases\29.0\panorama\styles\custom_game\raid_inventory.css")
OLD_INV_XML = Path(r"F:\dfcs\df-spaceport-map-sparse-20261201\source-tools\releases\29.0\panorama\layout\custom_game\raid_inventory.xml")
RC_EXE = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourcecompiler.exe")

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


def collect_all_icon_css_rules():
    # 1. Existing 375 .Blk.IC_* rules from release29 raid_inventory.css
    old_css = OLD_INV_CSS.read_text(encoding="utf-8")
    ic_lines = [ln.strip() for ln in old_css.splitlines() if ln.strip().startswith(".Blk.IC_")]
    seen = set(ic_lines)

    # 2. All newly compiled White-Gold 2D icons under game/single/panorama/images/custom_game/df_items_all/ic_m_*.vtex_c
    ic_dir = GAME_ROOT / "panorama/images/custom_game/df_items_all"
    added = 0
    if ic_dir.exists():
        for vp in sorted(ic_dir.glob("ic_*.vtex_c")):
            stem = vp.name[:-len(".vtex_c")]  # e.g. ic_m_abc123
            cls = "IC_" + stem[3:]            # e.g. IC_m_abc123
            rule = f'.Blk.{cls} .BlkArt,.Insp.{cls} .InspArt{{background-image:url("s2r://panorama/images/custom_game/df_items_all/{stem}.vtex");}}'
            if rule not in seen:
                ic_lines.append(rule)
                seen.add(rule)
                added += 1
    print(f"  Collected {len(ic_lines)} total 2D icon CSS rules ({added} new White-Gold icons)", flush=True)
    return ic_lines


def build_search_ui(ic_lines: list[str]):
    def make_blk(pid: str) -> str:
        return (
            f'<Button id="{pid}" class="Blk">'
            f'<Panel class="BlkFill" hittest="false" />'
            f'<Panel class="BlkArt" hittest="false" />'
            f'<Panel class="BlkScrim" hittest="false" />'
            f'<Panel class="BlkBar" hittest="false" />'
            f'<Label class="BlkNm" text="{{s:{pid}_name}}" hittest="false" />'
            f'<Label class="BlkDim" text="{{s:{pid}_dim}}" hittest="false" />'
            f'<Label class="BlkTag" text="{{s:{pid}_tag}}" hittest="false" />'
            f'<Label class="BlkVal" text="{{s:{pid}_val}}" hittest="false" />'
            f'<Label class="BlkQty" text="{{s:{pid}_qty}}" hittest="false" />'
            f'</Button>'
        )

    # 6x7 maximum container grid (42 cells @ 76px each -> 456x532px)
    cells = "".join(
        f'<Panel class="Cell76 GX{x} GY{y}"><Panel class="CellDot" hittest="false" /></Panel>'
        for y in range(7) for x in range(6)
    )
    blks = "".join(make_blk(f"cnt_i_{i}") for i in range(16))

    xml = f'''<root><styles><include src="s2r://panorama/styles/custom_game/raid_container_search.vcss_c" /></styles>
<Panel class="Screen">
  <Panel id="RaidCntRoot" class="Root">
    <Button id="cnt_dim" class="Dim" />
    <Panel class="Win">
      <Panel class="Hd">
        <Panel class="HdBar" />
        <Label class="Title" text="{{s:cnt_title}}" />
        <Label class="Sub" text="{{s:cnt_sub}}" />
        <Panel class="HdRight">
          <Panel class="StatBox"><Label class="StatK" text="REVEALED VALUE" /><Label class="StatV ValAmb" text="${{s:cnt_value}}" /></Panel>
          <Panel class="StatBox"><Label class="StatK" text="STATUS" /><Label class="StatV ValGrn" text="{{s:cnt_prog}}" /></Panel>
          <Panel class="StatBox"><Label class="StatK" text="GRID" /><Label class="StatV" text="{{s:cnt_size}}" /></Panel>
          <Button id="cnt_close" class="CloseBtn"><Label text="ESC  CLOSE" /></Button>
        </Panel>
      </Panel>
      <Panel class="Body">
        <Panel class="ColLeft">
          <Panel class="SecHead">
            <Label class="SecT" text="CONTAINER STORAGE" />
            <Label class="SecSub" text="{{s:cnt_tier_badge}}" />
          </Panel>
          <Panel class="GridStage">
            <Panel id="CntGrid" class="GridWrap CW4 CH4">{cells}{blks}</Panel>
          </Panel>
          <Panel class="LeftActs">
            <Button id="cnt_take_all" class="ActBtn ActGrn BigBtn"><Label text="LOOT ALL REVEALED" /></Button>
            <Button id="cnt_toggle_lid" class="ActBtn BigBtn"><Label text="TOGGLE LID ANIM" /></Button>
          </Panel>
        </Panel>
        <Panel class="ColRight">
          <Panel class="SecHead">
            <Label class="SecT" text="ITEM INSPECTOR" />
            <Label class="SecSub" text="CLICK ITEM TO INSPECT • TAKE OR DROP 3D" />
          </Panel>
          <Panel id="CntInspector" class="Insp">
            <Panel class="InspTop" hittest="false" />
            <Panel class="InspBody">
              <Panel class="InspHead">
                <Label class="InspRar" text="{{s:csel_rarity}}" />
                <Label class="InspLoc" text="{{s:csel_cat}}" />
              </Panel>
              <Panel class="InspStage" hittest="false"><Panel class="InspArt" hittest="false" /></Panel>
              <Label class="InspName" text="{{s:csel_name}}" />
              <Label class="InspHint" text="{{s:cnt_status}}" />
              <Panel class="InspStats">
                <Panel class="IStat"><Label class="IStatK" text="VALUE" /><Label class="IStatV ValAmb" text="{{s:csel_val}}" /></Panel>
                <Panel class="IStat"><Label class="IStatK" text="WEIGHT" /><Label class="IStatV" text="{{s:csel_weight}}" /></Panel>
                <Panel class="IStat IStatLast"><Label class="IStatK" text="GRID SIZE" /><Label class="IStatV" text="{{s:csel_size}}" /></Panel>
              </Panel>
              <Panel class="ActRow">
                <Button id="cnt_take_bag" class="ActBtn ActGrn"><Label text="TAKE TO BAG" /></Button>
                <Button id="cnt_take_safe" class="ActBtn ActAmb"><Label text="TAKE TO SAFE" /></Button>
                <Button id="cnt_drop_world" class="ActBtn ActDanger"><Label text="DROP 3D PROP" /></Button>
              </Panel>
            </Panel>
          </Panel>
          <Panel class="SumCard">
            <Panel class="SumTop">
              <Label class="SumH" text="YOUR OPERATOR LOADOUT" />
              <Button id="cnt_open_bag" class="MiniBtn"><Label text="OPEN FULL BAG [B]" /></Button>
            </Panel>
            <Panel class="SumRow">
              <Panel class="SumCell"><Label class="SumK" text="Pockets (4x 1x1)" /><Label class="SumV" text="{{s:inv_pkt}}" /></Panel>
              <Panel class="SumCell SumCellR"><Label class="SumK" text="Belt / Rig (4x2)" /><Label class="SumV" text="{{s:inv_rig}}" /></Panel>
            </Panel>
            <Panel class="SumRow SumRowB">
              <Panel class="SumCell"><Label class="SumK" text="Safe Box (2x2)" /><Label class="SumV ValAmb" text="{{s:inv_saf}}" /></Panel>
              <Panel class="SumCell SumCellR"><Label class="SumK" text="Backpack (6x9)" /><Label class="SumV ValGrn" text="{{s:inv_bag}}" /></Panel>
            </Panel>
          </Panel>
        </Panel>
      </Panel>
      <Panel class="Ftr">
        <Label class="FtrL" text="PROGRESSIVE SLOT SEARCH  •  CLICK REVEALED ITEM TO SELECT  •  TAKE TO BAG / SAFE  •  [ESC] CLOSE" />
        <Label class="FtrR" text="DELTA FORCE EXTRACTION  //  CONTAINER SEARCH" />
      </Panel>
    </Panel>
  </Panel>
</Panel>
</root>'''

    # Grid position/size CSS (76px cells)
    pos_css = []
    for x in range(6):
        pos_css.append(f".GX{x}{{x:{x*76}px;}} .Blk.X{x}{{x:{x*76+2}px;}}")
    for y in range(7):
        pos_css.append(f".GY{y}{{y:{y*76}px;}} .Blk.Y{y}{{y:{y*76+2}px;}}")
    for w in range(1, 5):
        pos_css.append(f".Blk.W{w}{{width:{w*76-4}px;}}")
    for h in range(1, 5):
        pos_css.append(f".Blk.H{h}{{height:{h*76-4}px;}}")

    # Dynamic container width/height classes (3..6 cols, 3..7 rows)
    dim_css = []
    for cw in range(3, 7):
        dim_css.append(f".GridWrap.CW{cw}{{width:{cw*76}px;}}")
        for gx in range(cw, 6):
            dim_css.append(f".GridWrap.CW{cw} .GX{gx}{{visibility:collapse;}}")
    for ch in range(3, 8):
        dim_css.append(f".GridWrap.CH{ch}{{height:{ch*76}px;}}")
        for gy in range(ch, 7):
            dim_css.append(f".GridWrap.CH{ch} .GY{gy}{{visibility:collapse;}}")

    css = "\n".join([
        "/* Obsidian Extraction — Container Search UI */",
        ".Screen{width:100%;height:100%;z-index:99999;}",
        ".Root{width:100%;height:100%;visibility:collapse;}",
        ".Root.show{visibility:visible;}",
        ".Dim{width:100%;height:100%;background-color:#050608cc;}",
        ".Win{width:1360px;height:820px;horizontal-align:center;vertical-align:center;background-color:#0e1013fa;border:1px solid #282c33;flow-children:down;}",
        ".Hd{width:100%;height:58px;background-color:#141619;border-bottom:1px solid #282c33;padding:0px 26px;flow-children:right;}",
        ".HdBar{width:4px;height:24px;background-color:#E5A93B;vertical-align:center;margin-right:14px;}",
        ".Title{font-size:20px;font-weight:bold;color:#f3f4f6;letter-spacing:2px;vertical-align:center;}",
        ".Sub{font-size:11px;font-weight:bold;color:#7e8591;letter-spacing:1.3px;vertical-align:center;margin-left:14px;}",
        ".HdRight{horizontal-align:right;vertical-align:center;flow-children:right;}",
        ".StatBox{height:36px;background-color:#111316;border:1px solid #282c33;padding:0px 14px;margin-right:8px;vertical-align:center;flow-children:right;}",
        ".StatK{font-size:10px;font-weight:bold;color:#7a818c;letter-spacing:1.2px;vertical-align:center;margin-right:8px;}",
        ".StatV{font-size:14px;font-weight:bold;color:#eceef0;vertical-align:center;}",
        ".ValAmb{color:#E5A93B;}",
        ".ValGrn{color:#76C893;}",
        ".CloseBtn{height:36px;width:118px;vertical-align:center;background-color:#1c1f24;border:1px solid #353a43;margin-left:6px;}",
        ".CloseBtn:hover{background-color:#2c181a;border:1px solid #E05252;}",
        ".CloseBtn Label{horizontal-align:center;vertical-align:center;font-size:11px;font-weight:bold;color:#d6dae2;letter-spacing:1.2px;}",
        ".Body{width:100%;height:726px;flow-children:right;}",
        ".ColLeft{width:540px;height:726px;background-color:#101215;border-right-width:1px;border-right-color:#242830;border-style:solid;padding:18px 24px;flow-children:down;}",
        ".ColRight{width:818px;height:726px;background-color:#0e1013;padding:18px 26px;flow-children:down;}",
        ".SecHead{width:100%;height:26px;flow-children:right;margin-bottom:10px;}",
        ".SecT{font-size:12px;font-weight:bold;color:#cfd4dc;letter-spacing:1.5px;vertical-align:center;}",
        ".SecSub{horizontal-align:right;font-size:11px;font-weight:bold;color:#8c93a0;letter-spacing:1px;vertical-align:center;}",
        ".GridStage{width:100%;height:586px;background-color:#0b0d10;border:1px solid #22262e;}",
        ".GridWrap{horizontal-align:center;vertical-align:center;background-color:#12151a;border:1px solid #2b303a;}",
        ".Cell76{width:76px;height:76px;border:1px solid #1e222a;background-color:#121519;}",
        ".CellDot{width:3px;height:3px;horizontal-align:center;vertical-align:center;background-color:#282e38;}",
        ".LeftActs{width:100%;height:48px;margin-top:14px;flow-children:right;}",
        ".BigBtn{width:236px;height:42px;margin-right:16px;}",
        # Inspector card
        ".Insp{width:100%;height:470px;background-color:#15181d;border:1px solid #2b3038;flow-children:down;}",
        ".InspTop{width:100%;height:3px;background-color:#444b57;}",
        ".Insp.Q1 .InspTop{background-color:#9D9D9D;} .Insp.Q2 .InspTop{background-color:#38D97C;} .Insp.Q3 .InspTop{background-color:#45A6FF;} .Insp.Q4 .InspTop{background-color:#C06BFF;} .Insp.Q5 .InspTop{background-color:#F5B82E;} .Insp.Q6 .InspTop{background-color:#FF5450;}",
        ".InspBody{width:100%;height:466px;padding:18px 22px;flow-children:down;}",
        ".InspHead{width:100%;height:22px;flow-children:right;}",
        ".InspRar{font-size:11px;font-weight:bold;color:#9da4b0;letter-spacing:1.4px;}",
        ".Insp.Q1 .InspRar{color:#b8bec8;} .Insp.Q2 .InspRar{color:#38D97C;} .Insp.Q3 .InspRar{color:#45A6FF;} .Insp.Q4 .InspRar{color:#C06BFF;} .Insp.Q5 .InspRar{color:#F5B82E;} .Insp.Q6 .InspRar{color:#FF5450;}",
        ".InspLoc{horizontal-align:right;font-size:11px;font-weight:bold;color:#7e8591;letter-spacing:1.2px;}",
        ".InspStage{width:100%;height:190px;margin-top:10px;background-color:#0f1115;border:1px solid #242830;}",
        ".InspArt{width:76%;height:84%;horizontal-align:center;vertical-align:center;background-size:contain;background-position:50% 50%;}",
        ".InspName{font-size:21px;font-weight:bold;color:#f3f4f6;margin-top:14px;letter-spacing:0.6px;}",
        ".InspHint{font-size:12px;color:#98a0ad;margin-top:4px;height:20px;}",
        ".InspStats{width:100%;height:58px;margin-top:12px;background-color:#101216;border:1px solid #242830;flow-children:right;}",
        ".IStat{width:33%;height:100%;padding:8px 14px;border-right-width:1px;border-right-color:#242830;border-style:solid;flow-children:down;}",
        ".IStatLast{width:34%;border-right-width:0px;}",
        ".IStatK{font-size:9px;font-weight:bold;color:#747b87;letter-spacing:1.2px;}",
        ".IStatV{font-size:16px;font-weight:bold;color:#eceef0;margin-top:4px;}",
        ".ActRow{width:100%;height:44px;margin-top:14px;flow-children:right;}",
        ".ActBtn{width:232px;height:40px;margin-right:12px;background-color:#1c2028;border:1px solid #353c48;}",
        ".ActBtn:hover{background-color:#262c36;border:1px solid #636e82;}",
        ".ActBtn Label{horizontal-align:center;vertical-align:center;font-size:12px;font-weight:bold;color:#e5e9f0;letter-spacing:1.2px;}",
        ".ActGrn{background-color:#14281d;border:1px solid #2f7d52;} .ActGrn:hover{background-color:#1b3b29;border:1px solid #4cc480;}",
        ".ActAmb{background-color:#292112;border:1px solid #8a6420;} .ActAmb:hover{background-color:#3a2e16;border:1px solid #E5A93B;}",
        ".ActDanger{background-color:#2a1517;border:1px solid #7d2f36;} .ActDanger:hover{background-color:#3d1d20;border:1px solid #E05252;}",
        ".ActBtn.Dis{opacity:0.35;}",
        # Operator summary card
        ".SumCard{width:100%;height:168px;margin-top:16px;background-color:#13161b;border:1px solid #262b34;padding:14px 18px;flow-children:down;}",
        ".SumTop{width:100%;height:30px;flow-children:right;margin-bottom:8px;}",
        ".SumH{font-size:11px;font-weight:bold;color:#9da4b0;letter-spacing:1.4px;vertical-align:center;}",
        ".MiniBtn{horizontal-align:right;width:186px;height:28px;background-color:#1c2028;border:1px solid #3a414e;vertical-align:center;}",
        ".MiniBtn:hover{background-color:#272d38;border:1px solid #E5A93B;}",
        ".MiniBtn Label{horizontal-align:center;vertical-align:center;font-size:10px;font-weight:bold;color:#e5e9f0;letter-spacing:1.1px;}",
        ".SumRow{width:100%;height:48px;flow-children:right;margin-bottom:8px;}",
        ".SumRowB{margin-bottom:0px;}",
        ".SumCell{width:360px;height:46px;background-color:#0f1115;border:1px solid #22262e;padding:0px 14px;flow-children:right;margin-right:10px;}",
        ".SumCellR{margin-right:0px;}",
        ".SumK{font-size:11px;color:#8b929e;vertical-align:center;}",
        ".SumV{horizontal-align:right;font-size:13px;font-weight:bold;color:#eceef0;vertical-align:center;}",
        # Item blocks inside container
        ".Blk{visibility:collapse;background-color:#181b20;border:1px solid #3b414c;flow-children:none;}",
        ".Blk.show{visibility:visible;}",
        ".Blk.Sel{border:2px solid #ffffff;}",
        ".Blk.Unsearched{background-color:#14171c;border:1px solid #2f3642;}",
        ".Blk.Searching{background-color:#201b12;border:2px solid #E5A93B;}",
        ".Blk.Unsearched .BlkArt,.Blk.Searching .BlkArt{visibility:collapse;}",
        ".Blk.Unsearched .BlkBar{background-color:#3a4250;}",
        ".Blk.Searching .BlkBar{background-color:#E5A93B;}",
        ".Blk.Q1 .BlkFill{background-color:#9D9D9D14;} .Blk.Q1 .BlkBar{background-color:#9D9D9D;} .Blk.Q1{border:1px solid #595d66;}",
        ".Blk.Q2 .BlkFill{background-color:#38D97C18;} .Blk.Q2 .BlkBar{background-color:#38D97C;} .Blk.Q2{border:1px solid #2c8a55;}",
        ".Blk.Q3 .BlkFill{background-color:#45A6FF1a;} .Blk.Q3 .BlkBar{background-color:#45A6FF;} .Blk.Q3{border:1px solid #2d6da8;}",
        ".Blk.Q4 .BlkFill{background-color:#C06BFF1c;} .Blk.Q4 .BlkBar{background-color:#C06BFF;} .Blk.Q4{border:1px solid #7d45a6;}",
        ".Blk.Q5 .BlkFill{background-color:#F5B82E22;} .Blk.Q5 .BlkBar{background-color:#F5B82E;} .Blk.Q5{border:1px solid #a87e1d;}",
        ".Blk.Q6 .BlkFill{background-color:#FF545026;} .Blk.Q6 .BlkBar{background-color:#FF5450;} .Blk.Q6{border:1px solid #b53a37;}",
        ".BlkFill{width:100%;height:100%;}",
        ".BlkBar{width:100%;height:2px;vertical-align:bottom;}",
        ".BlkArt{width:82%;height:76%;horizontal-align:center;vertical-align:center;background-size:contain;background-position:50% 50%;}",
        ".BlkScrim{width:100%;height:100%;background-color:#00000033;}",
        ".BlkNm{x:5px;y:4px;width:92%;font-size:10px;font-weight:bold;color:#f0f2f5;}",
        ".BlkDim{horizontal-align:right;y:4px;margin-right:4px;font-size:9px;font-weight:bold;color:#8b929e;}",
        ".Blk.W1 .BlkDim{visibility:collapse;}",
        ".BlkTag{horizontal-align:center;vertical-align:center;font-size:13px;font-weight:bold;color:#e5a93b99;letter-spacing:1.2px;}",
        ".Blk.HasIcon .BlkTag{visibility:collapse;}",
        ".BlkVal{x:5px;vertical-align:bottom;margin-bottom:4px;font-size:10px;font-weight:bold;color:#E5A93B;}",
        ".BlkQty{horizontal-align:right;vertical-align:bottom;margin-right:4px;margin-bottom:4px;font-size:10px;font-weight:bold;color:#dfe3e8;}",
        ".Ftr{width:100%;height:34px;background-color:#121417;border-top:1px solid #242830;padding:0px 26px;flow-children:right;}",
        ".FtrL{font-size:10px;font-weight:bold;color:#78808c;letter-spacing:1.1px;vertical-align:center;}",
        ".FtrR{horizontal-align:right;font-size:10px;font-weight:bold;color:#E5A93B;letter-spacing:1.3px;vertical-align:center;}",
    ] + pos_css + dim_css + ic_lines)

    check_panorama_safe("raid_container_search", xml, css)

    lay_dir = CONTENT_ROOT / "panorama/layout/custom_game"
    sty_dir = CONTENT_ROOT / "panorama/styles/custom_game"
    lay_dir.mkdir(parents=True, exist_ok=True)
    sty_dir.mkdir(parents=True, exist_ok=True)

    xml_p = lay_dir / "raid_container_search.xml"
    css_p = sty_dir / "raid_container_search.css"
    xml_p.write_text(xml, encoding="utf-8")
    css_p.write_text(css, encoding="utf-8")

    # Also refresh raid_inventory.css with all newly compiled White-Gold 2D icon rules!
    inv_css_old = OLD_INV_CSS.read_text(encoding="utf-8")
    inv_base = "\n".join(ln for ln in inv_css_old.splitlines() if not ln.strip().startswith(".Blk.IC_"))
    inv_css_new = inv_base + "\n" + "\n".join(ic_lines) + "\n"
    inv_xml_text = OLD_INV_XML.read_text(encoding="utf-8")
    check_panorama_safe("raid_inventory_v2", inv_xml_text, inv_css_new)
    inv_xml_p = lay_dir / "raid_inventory.xml"
    inv_css_p = sty_dir / "raid_inventory.css"
    inv_xml_p.write_text(inv_xml_text, encoding="utf-8")
    inv_css_p.write_text(inv_css_new, encoding="utf-8")

    # Compile all 4 Panorama files via resourcecompiler.exe!
    targets = [str(css_p), str(xml_p), str(inv_css_p), str(inv_xml_p)]
    rc = subprocess.run([str(RC_EXE), "-game", str(GAME_ROOT), "-nop4", "-f"] + targets, env=env, capture_output=True, text=True, timeout=180)
    if rc.returncode != 0:
        print(rc.stdout[-2000:])
        print(rc.stderr[-2000:])
        sys.exit(rc.returncode)
    for rel in [
        "panorama/layout/custom_game/raid_container_search.vxml_c",
        "panorama/styles/custom_game/raid_container_search.vcss_c",
        "panorama/layout/custom_game/raid_inventory.vxml_c",
        "panorama/styles/custom_game/raid_inventory.vcss_c",
    ]:
        p = GAME_ROOT / rel
        assert p.exists(), f"Missing compiled {p}"
        print(f"  COMPILED {rel} ({p.stat().st_size:,} B)", flush=True)


def compile_all_new_icons():
    ic_src_dir = CONTENT_ROOT / "panorama/images/custom_game/df_items_all"
    vtex_files = []
    if ic_src_dir.exists():
        for png in sorted(ic_src_dir.glob("ic_*.png")):
            vt = png.with_suffix(".vtex")
            rel_png = png.relative_to(CONTENT_ROOT).as_posix()
            if not vt.exists():
                vt.write_text(
                    '<!-- dmx encoding keyvalues2_noids 1 format vtex 1 -->\n'
                    '"CDmeVtex"\n{\n'
                    '\t"m_inputTextureArray" "element_array"\n\t[\n'
                    '\t\t"CDmeInputTexture"\n\t\t{\n'
                    '\t\t\t"m_name" "string" "0"\n'
                    f'\t\t\t"m_fileName" "string" "{rel_png}"\n'
                    '\t\t\t"m_colorSpace" "string" "srgb"\n'
                    '\t\t\t"m_typeString" "string" "2D"\n'
                    '\t\t}\n\t]\n'
                    '\t"m_outputTypeString" "string" "2D"\n'
                    '\t"m_outputFormat" "string" "BGRA8888"\n'
                    '\t"m_textureOutputChannelArray" "element_array"\n\t[\n'
                    '\t\t"CDmeTextureOutputChannel"\n\t\t{\n'
                    '\t\t\t"m_inputTextureArray" "string_array" [ "0" ]\n'
                    '\t\t\t"m_srcChannels" "string" "rgba"\n'
                    '\t\t\t"m_dstChannels" "string" "rgba"\n'
                    '\t\t\t"m_mipAlgorithm" "CDmeImageProcessor" { "m_algorithm" "string" "None" }\n'
                    '\t\t\t"m_outputColorSpace" "string" "srgb"\n'
                    '\t\t}\n\t]\n'
                    '\t"m_bClampS" "bool" "1"\n'
                    '\t"m_bClampT" "bool" "1"\n'
                    '\t"m_bNoLod" "bool" "1"\n'
                    '}\n',
                    encoding="utf-8",
                )
            if not (GAME_ROOT / (vt.relative_to(CONTENT_ROOT).as_posix() + "_c")).exists():
                vtex_files.append(vt)
    print(f"  Compiling {len(vtex_files)} new White-Gold 2D icon .vtex files...", flush=True)
    for i in range(0, len(vtex_files), 80):
        batch = vtex_files[i:i+80]
        rc = subprocess.run([str(RC_EXE), "-game", str(GAME_ROOT), "-nop4"] + [str(p) for p in batch], env=env, capture_output=True, text=True, timeout=300)
        if rc.returncode != 0:
            print("VTEX ICON ERR:", rc.stdout[-1200:], rc.stderr[-1200:])
            sys.exit(rc.returncode)
        print(f"    compiled icons {i+1}..{i+len(batch)} / {len(vtex_files)}", flush=True)


if __name__ == "__main__":
    compile_all_new_icons()
    ic_lines = collect_all_icon_css_rules()
    build_search_ui(ic_lines)
