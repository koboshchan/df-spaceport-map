#!/usr/bin/env python3
"""
Build & compile Ultra-Minimalist Design A (Pure Obsidian Split Grids):
- EXACT SAME WINDOW & GRID DIMENSIONS AS BAG UI (1600 x 820)!
  - Pockets: 4x1 @ 88px (identical to raid_inventory)
  - Chest Rig: 4x2 @ 96px (identical to raid_inventory)
  - Safe Box: 2x2 @ 96px (identical to raid_inventory)
  - Backpack: 6x9 @ 80px (identical to raid_inventory)
  - Container Storage (Right, 628px pane): dynamic 3x3..6x7 @ 90px cells!
- ZERO top header bar, ZERO footer bar, ZERO buttons, ZERO inspector/status clutter!
- EVERY cell on both sides is a clickable <Button> for instant click-to-move!
- Crisp rotated icon rendering (swapped .BlkArt dimensions + background-size:100% 100%, zero tiling!)
- Zero rarity color leak while searching/unsearched.
"""
import os, subprocess, sys
from pathlib import Path

CONTENT_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single")
GAME_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
OUT_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\game")
RC = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourcecompiler.exe")
OLD_INV_CSS = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single\panorama\styles\custom_game\raid_inventory.css")

FORBIDDEN_CSS = [
    "font-family", "text-shadow", "brightness",
    "text-overflow", "gradient(", "border-right:", "display:",
    "gap:", "clip-path", "grid-template", "flex-direction",
]

def assert_panorama_safe(xml_text: str, css_text: str):
    if "hittestchildren" in xml_text:
        raise AssertionError("Forbidden XML attribute: hittestchildren")
    for bad in FORBIDDEN_CSS:
        if bad in css_text:
            raise AssertionError(f"Forbidden Panorama CSS token: {bad}")

def collect_all_icon_css_rules() -> list[str]:
    old_css = OLD_INV_CSS.read_text(encoding="utf-8")
    by_cls = {}
    for ln in old_css.splitlines():
        s = ln.strip()
        if not s.startswith(".Blk.IC_"):
            continue
        cls = s.split(" ")[0][5:]
        if ",.Insp." in s:
            parts = s.split("{", 1)
            sel = parts[0].split(",")[0]
            s = f"{sel}{{{parts[1]}"
        by_cls[cls] = s
    ic_dir = GAME_ROOT / "panorama/images/custom_game/df_items_all"
    added = 0
    if ic_dir.exists():
        for vp in sorted(ic_dir.glob("ic_*.vtex_c")):
            stem = vp.name[:-len(".vtex_c")]
            cls = "IC_" + stem[3:]
            if cls not in by_cls:
                by_cls[cls] = f'.Blk.{cls} .BlkArt{{background-image:url("s2r://panorama/images/custom_game/df_items_all/{stem}.vtex");}}'
                added += 1
    out = [by_cls[k] for k in sorted(by_cls)]
    print(f"Collected {len(out)} unique 2D icon CSS rules ({added} new)", flush=True)
    return out

def make_clickable_cells(prefix: str, cols: int, rows: int, cell_cls: str, gx_pref: str, gy_pref: str) -> str:
    out = []
    for y in range(rows):
        for x in range(cols):
            cid = f"{prefix}_c_{x}_{y}"
            out.append(f'<Button id="{cid}" class="{cell_cls} {gx_pref}{x} {gy_pref}{y}"><Panel class="CellDot" hittest="false" /></Button>')
    return "".join(out)

def make_blks(prefix: str, count: int, extra_cls: str = "") -> str:
    cls = f"Blk {extra_cls}".strip()
    out = []
    for i in range(count):
        pid = f"{prefix}_{i}"
        out.append(
            f'<Button id="{pid}" class="{cls}">'
            f'<Panel class="BlkFill" hittest="false" />'
            f'<Panel class="BlkArt" hittest="false" />'
            f'<Panel class="BlkScrim" hittest="false" />'
            f'<Panel class="BlkBar" hittest="false" />'
            f'<Label class="BlkNm" text="{{s:{pid}_name}}" hittest="false" />'
            f'<Label class="BlkTag" text="{{s:{pid}_tag}}" hittest="false" />'
            f'<Label class="BlkVal" text="{{s:{pid}_val}}" hittest="false" />'
            f'</Button>'
        )
    return "".join(out)

def build_matched_1600_ui(ic_lines: list[str]):
    # Exact pixel-matched cell sizes with raid_inventory (1600 x 820):
    # Pockets: 4x1 @ 88px (gap 10px -> 382x88)
    # Rig:     4x2 @ 96px (384x192)
    # Safe:    2x2 @ 96px (192x192)
    # Bag:     6x9 @ 80px (480x720)
    # Container: 6x7 max @ 90px (up to 540x630 inside 578x722 stage!)
    pkt_cells = "".join(f'<Button id="cpkt_c_{x}_0" class="PktCell PX{x}"><Panel class="CellDot" hittest="false" /></Button>' for x in range(4))
    rig_cells = make_clickable_cells("crig", 4, 2, "Cell96", "RX", "RY")
    saf_cells = make_clickable_cells("csaf", 2, 2, "Cell96", "RX", "RY")
    bag_cells = make_clickable_cells("cbag", 6, 9, "Cell80", "BX", "BY")
    cnt_cells = make_clickable_cells("cnt",  6, 7, "Cell90", "GX", "GY")

    # Corpse container right-pane grids (Pockets 4x1 @ 58px, Chest Rig 4x2 @ 58px, Backpack 6x9 @ 60px)
    dpkt_cells = make_clickable_cells("dpkt", 4, 1, "Cell58", "CX", "CY")
    drig_cells = make_clickable_cells("drig", 4, 2, "Cell58", "CX", "CY")
    dbag_cells = make_clickable_cells("dbag", 6, 9, "Cell60", "DX", "DY")

    pkt_blks = make_blks("cpkt_i", 4, "BlkPkt")
    rig_blks = make_blks("crig_i", 8, "Blk96")
    saf_blks = make_blks("csaf_i", 4, "Blk96")
    bag_blks = make_blks("cbag_i", 36, "Blk80")
    cnt_blks = make_blks("cnt_i", 16, "Blk90")

    dpkt_blks = make_blks("dpkt_i", 4, "Blk58")
    drig_blks = make_blks("drig_i", 8, "Blk58")
    dbag_blks = make_blks("dbag_i", 36, "Blk60")

    xml = f'''<root><styles><include src="s2r://panorama/styles/custom_game/raid_container_search.vcss_c" /></styles>
<Panel class="Screen">
  <Panel id="RaidCntRoot" class="Root">
    <Button id="cnt_dim" class="Dim" />
    <Panel class="Win">
      <Panel class="ColLeft">
        <Panel class="GHead"><Label class="GLbl" text="POCKETS" /><Label class="GDim" text="{{s:inv_pkt}}" /></Panel>
        <Panel class="PktWrap">{pkt_cells}{pkt_blks}</Panel>
        <Panel class="GHead GGap"><Label class="GLbl" text="CHEST RIG" /><Label class="GDim" text="{{s:inv_rig}}" /></Panel>
        <Panel class="GridFrame GWrapRig">{rig_cells}{rig_blks}</Panel>
        <Panel class="GHead GGap"><Label class="GLbl ValAmb" text="SAFE BOX" /><Label class="GDim ValAmb" text="{{s:inv_saf}}" /></Panel>
        <Panel class="GridFrame SafeFrame GWrapSaf">{saf_cells}{saf_blks}</Panel>
      </Panel>
      <Panel class="ColCenter">
        <Panel class="GHead"><Label class="GLbl" text="BACKPACK" /><Label class="GDim ValGrn" text="{{s:inv_bag}}" /></Panel>
        <Panel class="GridFrame GWrapBag">{bag_cells}{bag_blks}</Panel>
      </Panel>
      <Panel class="ColRight">
        <Panel class="GHead"><Label class="CntTitle" text="{{s:cnt_title}}" /><Label class="CntVal" text="${{s:cnt_value}}" /></Panel>
        <Panel class="CntStage">
          <Panel id="CntGrid" class="GridWrap CW4 CH4">{cnt_cells}{cnt_blks}</Panel>
        </Panel>
        <Panel class="CorpseStage">
          <Panel class="CorpseTopRow">
            <Panel class="CorpseBox">
              <Panel class="GHeadMini"><Label class="GLbl" text="POCKETS" /><Label class="GDim" text="{{s:corpse_pkt}}" /></Panel>
              <Panel class="GridFrame GWrapDPkt">{dpkt_cells}{dpkt_blks}</Panel>
            </Panel>
            <Panel class="CorpseBox CorpseBoxGap">
              <Panel class="GHeadMini"><Label class="GLbl" text="CHEST RIG" /><Label class="GDim" text="{{s:corpse_rig}}" /></Panel>
              <Panel class="GridFrame GWrapDRig">{drig_cells}{drig_blks}</Panel>
            </Panel>
          </Panel>
          <Panel class="CorpseBagBox">
            <Panel class="GHeadMini GHeadBag"><Label class="GLbl" text="BACKPACK" /><Label class="GDim ValGrn" text="{{s:corpse_bag}}" /></Panel>
            <Panel class="GridFrame GWrapDBag">{dbag_cells}{dbag_blks}</Panel>
          </Panel>
        </Panel>
      </Panel>
    </Panel>
  </Panel>
</Panel>
</root>'''

    pos_css = []
    # Pockets (88px + 10px gap = 98px pitch, exact match with raid_inventory!)
    for x in range(4):
        pos_css.append(f".PktCell.PX{x}{{x:{x*98}px;y:0px;}} .BlkPkt.X{x}{{x:{x*98+2}px;y:2px;width:84px;height:84px;}}")
    # Rig & Safe (96px pitch)
    for x in range(4):
        pos_css.append(f".RX{x}{{x:{x*96}px;}} .Blk96.X{x}{{x:{x*96+2}px;}}")
    for y in range(2):
        pos_css.append(f".RY{y}{{y:{y*96}px;}} .Blk96.Y{y}{{y:{y*96+2}px;}}")
    # Backpack (80px pitch)
    for x in range(6):
        pos_css.append(f".BX{x}{{x:{x*80}px;}} .Blk80.X{x}{{x:{x*80+2}px;}}")
    for y in range(9):
        pos_css.append(f".BY{y}{{y:{y*80}px;}} .Blk80.Y{y}{{y:{y*80+2}px;}}")
    # Container (90px pitch -> 6x5 = 540x450, 5x7 = 450x630 inside 578x722!)
    for x in range(6):
        pos_css.append(f".GX{x}{{x:{x*90}px;}} .Blk90.X{x}{{x:{x*90+2}px;}}")
    for y in range(7):
        pos_css.append(f".GY{y}{{y:{y*90}px;}} .Blk90.Y{y}{{y:{y*90+2}px;}}")
    # Corpse Pockets & Chest Rig (58px pitch)
    for x in range(4):
        pos_css.append(f".CX{x}{{x:{x*58}px;}} .Blk58.X{x}{{x:{x*58+2}px;}}")
    for y in range(2):
        pos_css.append(f".CY{y}{{y:{y*58}px;}} .Blk58.Y{y}{{y:{y*58+2}px;}}")
    # Corpse Backpack (60px pitch -> 6x9 = 360x540)
    for x in range(6):
        pos_css.append(f".DX{x}{{x:{x*60}px;}} .Blk60.X{x}{{x:{x*60+2}px;}}")
    for y in range(9):
        pos_css.append(f".DY{y}{{y:{y*60}px;}} .Blk60.Y{y}{{y:{y*60+2}px;}}")
    for w in range(1, 5):
        pos_css.append(
            f".Blk96.W{w}{{width:{w*96-4}px;}} .Blk80.W{w}{{width:{w*80-4}px;}} "
            f".Blk90.W{w}{{width:{w*90-4}px;}} .Blk58.W{w}{{width:{w*58-4}px;}} .Blk60.W{w}{{width:{w*60-4}px;}}"
        )
    for h in range(1, 5):
        pos_css.append(
            f".Blk96.H{h}{{height:{h*96-4}px;}} .Blk80.H{h}{{height:{h*80-4}px;}} "
            f".Blk90.H{h}{{height:{h*90-4}px;}} .Blk58.H{h}{{height:{h*58-4}px;}} .Blk60.H{h}{{height:{h*60-4}px;}}"
        )

    dim_css = [
        ".GridWrap.CW3{width:270px;} .GridWrap.CW3 .GX3,.GridWrap.CW3 .GX4,.GridWrap.CW3 .GX5{visibility:collapse;}",
        ".GridWrap.CW4{width:360px;} .GridWrap.CW4 .GX4,.GridWrap.CW4 .GX5{visibility:collapse;}",
        ".GridWrap.CW5{width:450px;} .GridWrap.CW5 .GX5{visibility:collapse;}",
        ".GridWrap.CW6{width:540px;}",
        ".GridWrap.CH3{height:270px;} .GridWrap.CH3 .GY3,.GridWrap.CH3 .GY4,.GridWrap.CH3 .GY5,.GridWrap.CH3 .GY6{visibility:collapse;}",
        ".GridWrap.CH4{height:360px;} .GridWrap.CH4 .GY4,.GridWrap.CH4 .GY5,.GridWrap.CH4 .GY6{visibility:collapse;}",
        ".GridWrap.CH5{height:450px;} .GridWrap.CH5 .GY5,.GridWrap.CH5 .GY6{visibility:collapse;}",
        ".GridWrap.CH6{height:540px;} .GridWrap.CH6 .GY6{visibility:collapse;}",
        ".GridWrap.CH7{height:630px;}",
    ]

    css = "\n".join([
        "/* Ultra-Minimalist Design A — 1600x820 Pixel-Matched with Tactical Inventory Bag UI */",
        ".Screen{width:100%;height:100%;z-index:99999;}",
        ".Root{width:100%;height:100%;visibility:collapse;}",
        ".Root.show{visibility:visible;}",
        ".Dim{width:100%;height:100%;background-color:#050608cc;}",
        ".Win{width:1600px;height:820px;horizontal-align:center;vertical-align:center;background-color:#0e1013fa;border:1px solid #282c33;flow-children:right;}",
        ".ValAmb{color:#E5A93B;}",
        ".ValGrn{color:#76C893;}",
        ".ColLeft{width:436px;height:818px;background-color:#101215;border-right-width:1px;border-right-color:#242830;border-style:solid;padding:24px 24px;flow-children:down;}",
        ".ColCenter{width:534px;height:818px;background-color:#0c0e11;border-right-width:1px;border-right-color:#242830;border-style:solid;padding:24px 26px;flow-children:down;}",
        ".ColRight{width:628px;height:818px;background-color:#101215;padding:24px 24px;flow-children:down;}",
        ".GHead{width:100%;height:22px;margin-bottom:8px;flow-children:right;}",
        ".GGap{margin-top:26px;}",
        ".GLbl{font-size:11px;font-weight:bold;color:#9aa2b0;letter-spacing:1.4px;vertical-align:center;}",
        ".GDim{horizontal-align:right;font-size:11px;font-weight:bold;color:#737b88;vertical-align:center;}",
        ".PktWrap{width:384px;height:88px;flow-children:none;}",
        ".PktCell{width:88px;height:88px;background-color:#090b0d;border:1px solid #2a2f38;flow-children:none;}",
        ".PktCell:hover{background-color:#181c22;border:1px solid #E5A93B;}",
        ".GridFrame{background-color:#090b0d;border:1px solid #2a2f38;flow-children:none;}",
        ".GWrapRig{width:386px;height:194px;}",
        ".GWrapSaf{width:194px;height:194px;background-color:#14120c;border:1px solid #E5A93B77;}",
        ".GWrapBag{width:482px;height:722px;}",
        ".Cell96{width:96px;height:96px;border:1px solid #1b1f26;background-color:#0a0c0f;flow-children:none;}",
        ".Cell96:hover{background-color:#181c22;border:1px solid #E5A93B;}",
        ".SafeFrame .Cell96{border:1px solid #2b2415;background-color:#13110c;}",
        ".SafeFrame .Cell96:hover{border:1px solid #E5A93B;}",
        ".Cell80{width:80px;height:80px;border:1px solid #1b1f26;background-color:#0a0c0f;flow-children:none;}",
        ".Cell80:hover{background-color:#181c22;border:1px solid #E5A93B;}",
        ".Cell90{width:90px;height:90px;border:1px solid #1b1f26;background-color:#0a0c0f;flow-children:none;}",
        ".Cell90:hover{background-color:#181c22;border:1px solid #E5A93B;}",
        ".CellDot{width:3px;height:3px;horizontal-align:center;vertical-align:center;background-color:#ffffff14;}",
        ".CntTitle{font-size:12px;font-weight:bold;color:#dce1e8;letter-spacing:1.5px;vertical-align:center;}",
        ".CntVal{horizontal-align:right;font-size:12px;font-weight:bold;color:#E5A93B;vertical-align:center;}",
        ".CntStage{width:578px;height:722px;background-color:#0b0d10;border:1px solid #22262e;}",
        ".Root.CorpseMode .CntStage{visibility:collapse;}",
        ".CorpseStage{width:578px;height:740px;background-color:#0b0d10;border:1px solid #22262e;padding:12px 16px;flow-children:down;visibility:collapse;}",
        ".Root.CorpseMode .CorpseStage{visibility:visible;}",
        ".CorpseTopRow{width:100%;height:142px;flow-children:right;}",
        ".CorpseBox{width:236px;flow-children:down;}",
        ".CorpseBoxGap{margin-left:28px;}",
        ".CorpseBagBox{margin-top:8px;horizontal-align:center;flow-children:down;}",
        ".GHeadMini{width:234px;height:18px;margin-bottom:4px;flow-children:right;}",
        ".GHeadBag{width:362px;}",
        ".GWrapDPkt{width:234px;height:60px;}",
        ".GWrapDRig{width:234px;height:118px;}",
        ".GWrapDBag{width:362px;height:542px;}",
        ".Cell58{width:58px;height:58px;border:1px solid #1b1f26;background-color:#0a0c0f;flow-children:none;}",
        ".Cell58:hover{background-color:#181c22;border:1px solid #E5A93B;}",
        ".Cell60{width:60px;height:60px;border:1px solid #1b1f26;background-color:#0a0c0f;flow-children:none;}",
        ".Cell60:hover{background-color:#181c22;border:1px solid #E5A93B;}",
        ".GridWrap{horizontal-align:center;vertical-align:center;background-color:#090b0d;border:1px solid #2a2f38;}",
        ".Blk{visibility:collapse;background-color:#181b20;border:1px solid #3b414c;flow-children:none;}",
        ".Blk.show{visibility:visible;}",
        ".Blk.Sel{border:2px solid #ffffff;}",
        ".Blk.Q1 .BlkFill{background-color:#9D9D9D14;} .Blk.Q1 .BlkBar{background-color:#9D9D9D;} .Blk.Q1{border:1px solid #595d66;}",
        ".Blk.Q2 .BlkFill{background-color:#38D97C18;} .Blk.Q2 .BlkBar{background-color:#38D97C;} .Blk.Q2{border:1px solid #2c8a55;}",
        ".Blk.Q3 .BlkFill{background-color:#45A6FF1a;} .Blk.Q3 .BlkBar{background-color:#45A6FF;} .Blk.Q3{border:1px solid #2d6da8;}",
        ".Blk.Q4 .BlkFill{background-color:#C06BFF1c;} .Blk.Q4 .BlkBar{background-color:#C06BFF;} .Blk.Q4{border:1px solid #7d45a6;}",
        ".Blk.Q5 .BlkFill{background-color:#F5B82E22;} .Blk.Q5 .BlkBar{background-color:#F5B82E;} .Blk.Q5{border:1px solid #a87e1d;}",
        ".Blk.Q6 .BlkFill{background-color:#FF545026;} .Blk.Q6 .BlkBar{background-color:#FF5450;} .Blk.Q6{border:1px solid #b53a37;}",
        ".Blk.Unsearched{background-color:#13161c;border:1px solid #2c3340;}",
        ".Blk.Searching{background-color:#191e26;border:2px solid #cbd3e0;}",
        ".Blk.Unsearched .BlkFill{background-color:#13161c;}",
        ".Blk.Searching .BlkFill{background-color:#1b2029;}",
        ".Blk.Unsearched .BlkArt,.Blk.Searching .BlkArt{visibility:collapse;}",
        ".Blk.Unsearched .BlkBar{background-color:#2e3645;}",
        ".Blk.Searching .BlkBar{background-color:#cbd3e0;}",
        ".Blk.Unsearched .BlkTag{color:#6f7887;}",
        ".Blk.Searching .BlkTag{color:#dce3ef;}",
        ".Blk.Unsearched .BlkVal,.Blk.Searching .BlkVal{visibility:collapse;}",
        ".BlkFill{width:100%;height:100%;}",
        ".BlkBar{width:100%;height:2px;vertical-align:bottom;}",
        ".BlkArt{width:82%;height:76%;horizontal-align:center;vertical-align:center;background-size:contain;background-repeat:no-repeat;background-position:50% 50%;}",
        ".Blk.Rot .BlkArt{transform:rotateZ(90deg);background-size:contain;background-repeat:no-repeat;background-position:50% 50%;}",
        ".Blk80.Rot.H1 .BlkArt{width:58px;} .Blk80.Rot.H2 .BlkArt{width:124px;} .Blk80.Rot.H3 .BlkArt{width:190px;} .Blk80.Rot.H4 .BlkArt{width:256px;}",
        ".Blk80.Rot.W1 .BlkArt{height:58px;} .Blk80.Rot.W2 .BlkArt{height:124px;} .Blk80.Rot.W3 .BlkArt{height:190px;} .Blk80.Rot.W4 .BlkArt{height:256px;}",
        ".Blk96.Rot.H1 .BlkArt{width:72px;} .Blk96.Rot.H2 .BlkArt{width:150px;} .Blk96.Rot.H3 .BlkArt{width:228px;} .Blk96.Rot.H4 .BlkArt{width:306px;}",
        ".Blk96.Rot.W1 .BlkArt{height:72px;} .Blk96.Rot.W2 .BlkArt{height:150px;} .Blk96.Rot.W3 .BlkArt{height:228px;} .Blk96.Rot.W4 .BlkArt{height:306px;}",
        ".Blk90.Rot.H1 .BlkArt{width:68px;} .Blk90.Rot.H2 .BlkArt{width:140px;} .Blk90.Rot.H3 .BlkArt{width:212px;} .Blk90.Rot.H4 .BlkArt{width:284px;}",
        ".Blk90.Rot.W1 .BlkArt{height:68px;} .Blk90.Rot.W2 .BlkArt{height:140px;} .Blk90.Rot.W3 .BlkArt{height:212px;} .Blk90.Rot.W4 .BlkArt{height:284px;}",
        ".Blk58.Rot.H1 .BlkArt{width:42px;} .Blk58.Rot.H2 .BlkArt{width:92px;} .Blk58.Rot.H3 .BlkArt{width:142px;} .Blk58.Rot.H4 .BlkArt{width:192px;}",
        ".Blk58.Rot.W1 .BlkArt{height:42px;} .Blk58.Rot.W2 .BlkArt{height:92px;} .Blk58.Rot.W3 .BlkArt{height:142px;} .Blk58.Rot.W4 .BlkArt{height:192px;}",
        ".Blk60.Rot.H1 .BlkArt{width:44px;} .Blk60.Rot.H2 .BlkArt{width:96px;} .Blk60.Rot.H3 .BlkArt{width:148px;} .Blk60.Rot.H4 .BlkArt{width:200px;}",
        ".Blk60.Rot.W1 .BlkArt{height:44px;} .Blk60.Rot.W2 .BlkArt{height:96px;} .Blk60.Rot.W3 .BlkArt{height:148px;} .Blk60.Rot.W4 .BlkArt{height:200px;}",
        ".Blk58 .BlkNm,.Blk60 .BlkNm{font-size:9px;x:4px;y:3px;}",
        ".Blk58 .BlkVal,.Blk60 .BlkVal{font-size:9px;x:4px;margin-bottom:3px;}",
        ".BlkScrim{width:100%;height:100%;background-color:#0b0d1058;}",
        ".BlkNm{x:6px;y:5px;width:88%;font-size:10px;font-weight:bold;color:#eff1f4;}",
        ".BlkTag{horizontal-align:center;vertical-align:center;font-size:14px;font-weight:bold;color:#8c95a6;letter-spacing:1.2px;}",
        ".Blk.HasIcon .BlkTag{visibility:collapse;}",
        ".BlkVal{x:6px;vertical-align:bottom;margin-bottom:5px;font-size:10px;font-weight:bold;color:#E5A93B;}",
    ] + pos_css + dim_css + ic_lines)

    assert_panorama_safe(xml, css)

    xml_out = CONTENT_ROOT / "panorama/layout/custom_game/raid_container_search.xml"
    css_out = CONTENT_ROOT / "panorama/styles/custom_game/raid_container_search.css"
    xml_out.write_text(xml, encoding="utf-8")
    css_out.write_text(css, encoding="utf-8")

    for src in [xml_out, css_out]:
        r = subprocess.run([str(RC), "-game", str(GAME_ROOT), "-nop4", "-f", "-outroot", str(OUT_ROOT), "-i", str(src)], capture_output=True, text=True)
        assert r.returncode == 0, (src.name, r.stdout[-600:], r.stderr[-600:])
    print("Compiled 1600x820 Pixel-Matched Container Search UI OK!", flush=True)
    for rel in ["panorama/layout/custom_game/raid_container_search.vxml_c", "panorama/styles/custom_game/raid_container_search.vcss_c"]:
        p = GAME_ROOT / rel
        print(f"  {rel}: {p.stat().st_size:,} B", flush=True)

if __name__ == "__main__":
    ic_lines = collect_all_icon_css_rules()
    build_matched_1600_ui(ic_lines)
