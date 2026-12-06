#!/usr/bin/env python3
"""
Build & compile Ultra-Minimalist Design A (Pure Obsidian Split Grids):
- ZERO top header bar, ZERO footer bar, ZERO buttons, ZERO inspector/status clutter!
- Left pane: Pockets (4x1), Chest Rig (4x2), Safe Box (2x2), Backpack (6x9)
- Right pane: Container Name + compact value/search count, centered dynamic Container Grid (3x3..6x7)
- EVERY cell on both sides is a clickable <Button> for instant click-to-move!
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
    "font-family", "text-shadow", "background-repeat", "brightness",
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
        cls = s.split(" ")[0][5:]  # after ".Blk."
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

def build_minimal_ui(ic_lines: list[str]):
    pkt_cells = make_clickable_cells("cpkt", 4, 1, "Cell56", "IX", "IY")
    rig_cells = make_clickable_cells("crig", 4, 2, "Cell56", "IX", "IY")
    saf_cells = make_clickable_cells("csaf", 2, 2, "Cell72", "SX", "SY")
    bag_cells = make_clickable_cells("cbag", 6, 9, "Cell56", "IX", "IY")
    cnt_cells = make_clickable_cells("cnt",  6, 7, "Cell72", "GX", "GY")

    pkt_blks = make_blks("cpkt_i", 4, "Blk56")
    rig_blks = make_blks("crig_i", 8, "Blk56")
    saf_blks = make_blks("csaf_i", 4, "Blk72")
    bag_blks = make_blks("cbag_i", 24, "Blk56")
    cnt_blks = make_blks("cnt_i", 16, "Blk72")

    xml = f'''<root><styles><include src="s2r://panorama/styles/custom_game/raid_container_search.vcss_c" /></styles>
<Panel class="Screen">
  <Panel id="RaidCntRoot" class="Root">
    <Button id="cnt_dim" class="Dim" />
    <Panel class="Win">
      <Panel class="PaneLeft">
        <Panel class="InvSplit">
          <Panel class="InvColSmall">
            <Panel class="GridBlock">
              <Panel class="GHead"><Label class="GLbl" text="POCKETS" /><Label class="GDim" text="{{s:inv_pkt}}" /></Panel>
              <Panel class="GridFrame G224x56">{pkt_cells}{pkt_blks}</Panel>
            </Panel>
            <Panel class="GridBlock">
              <Panel class="GHead"><Label class="GLbl" text="CHEST RIG" /><Label class="GDim" text="{{s:inv_rig}}" /></Panel>
              <Panel class="GridFrame G224x112">{rig_cells}{rig_blks}</Panel>
            </Panel>
            <Panel class="GridBlock GridBlockLast">
              <Panel class="GHead"><Label class="GLbl ValAmb" text="SAFE BOX" /><Label class="GDim ValAmb" text="{{s:inv_saf}}" /></Panel>
              <Panel class="GridFrame SafeFrame G144x144">{saf_cells}{saf_blks}</Panel>
            </Panel>
          </Panel>
          <Panel class="InvColBag">
            <Panel class="GHead"><Label class="GLbl" text="BACKPACK" /><Label class="GDim ValGrn" text="{{s:inv_bag}}" /></Panel>
            <Panel class="GridFrame G336x504">{bag_cells}{bag_blks}</Panel>
          </Panel>
        </Panel>
      </Panel>
      <Panel class="PaneRight">
        <Panel class="CntHead">
          <Label class="CntTitle" text="{{s:cnt_title}}" />
          <Label class="CntVal" text="${{s:cnt_value}}" />
        </Panel>
        <Panel class="CntStage">
          <Panel id="CntGrid" class="GridWrap CW4 CH4">{cnt_cells}{cnt_blks}</Panel>
        </Panel>
      </Panel>
    </Panel>
  </Panel>
</Panel>
</root>'''

    pos_css = []
    for x in range(6):
        pos_css.append(f".IX{x}{{x:{x*56}px;}} .Blk56.X{x}{{x:{x*56+2}px;}}")
        pos_css.append(f".GX{x}{{x:{x*72}px;}} .Blk72.X{x}{{x:{x*72+2}px;}}")
    for x in range(2):
        pos_css.append(f".SX{x}{{x:{x*72}px;}}")
    for y in range(9):
        pos_css.append(f".IY{y}{{y:{y*56}px;}} .Blk56.Y{y}{{y:{y*56+2}px;}}")
    for y in range(7):
        pos_css.append(f".GY{y}{{y:{y*72}px;}} .Blk72.Y{y}{{y:{y*72+2}px;}}")
    for y in range(2):
        pos_css.append(f".SY{y}{{y:{y*72}px;}}")
    for w in range(1, 5):
        pos_css.append(f".Blk56.W{w}{{width:{w*56-4}px;}} .Blk72.W{w}{{width:{w*72-4}px;}}")
    for h in range(1, 5):
        pos_css.append(f".Blk56.H{h}{{height:{h*56-4}px;}} .Blk72.H{h}{{height:{h*72-4}px;}}")

    dim_css = [
        ".GridWrap.CW3{width:216px;} .GridWrap.CW3 .GX3,.GridWrap.CW3 .GX4,.GridWrap.CW3 .GX5{visibility:collapse;}",
        ".GridWrap.CW4{width:288px;} .GridWrap.CW4 .GX4,.GridWrap.CW4 .GX5{visibility:collapse;}",
        ".GridWrap.CW5{width:360px;} .GridWrap.CW5 .GX5{visibility:collapse;}",
        ".GridWrap.CW6{width:432px;}",
        ".GridWrap.CH3{height:216px;} .GridWrap.CH3 .GY3,.GridWrap.CH3 .GY4,.GridWrap.CH3 .GY5,.GridWrap.CH3 .GY6{visibility:collapse;}",
        ".GridWrap.CH4{height:288px;} .GridWrap.CH4 .GY4,.GridWrap.CH4 .GY5,.GridWrap.CH4 .GY6{visibility:collapse;}",
        ".GridWrap.CH5{height:360px;} .GridWrap.CH5 .GY5,.GridWrap.CH5 .GY6{visibility:collapse;}",
        ".GridWrap.CH6{height:432px;} .GridWrap.CH6 .GY6{visibility:collapse;}",
        ".GridWrap.CH7{height:504px;}",
    ]

    css = "\n".join([
        "/* Ultra-Minimalist Design A — Pure Obsidian Split Grids, Zero Buttons/Headers/Footers */",
        ".Screen{width:100%;height:100%;z-index:99999;}",
        ".Root{width:100%;height:100%;visibility:collapse;}",
        ".Root.show{visibility:visible;}",
        ".Dim{width:100%;height:100%;background-color:#050608a6;}",
        ".Win{width:1240px;height:596px;horizontal-align:center;vertical-align:center;background-color:#0e1013fa;border:1px solid #282c34;flow-children:right;}",
        ".ValAmb{color:#E5A93B;}",
        ".ValGrn{color:#76C893;}",
        ".PaneLeft{width:648px;height:594px;background-color:#0f1115;border-right-width:1px;border-right-color:#242830;border-style:solid;padding:24px 28px;flow-children:down;}",
        ".PaneRight{width:590px;height:594px;background-color:#111318;padding:24px 28px;flow-children:down;}",
        ".InvSplit{width:100%;height:544px;flow-children:right;}",
        ".InvColSmall{width:228px;height:544px;margin-right:26px;flow-children:down;}",
        ".InvColBag{width:336px;height:544px;flow-children:down;}",
        ".GridBlock{width:100%;margin-bottom:22px;flow-children:down;}",
        ".GridBlockLast{margin-bottom:0px;}",
        ".GHead{width:100%;height:20px;margin-bottom:6px;flow-children:right;}",
        ".GLbl{font-size:10px;font-weight:bold;color:#9aa2b0;letter-spacing:1.3px;vertical-align:center;}",
        ".GDim{horizontal-align:right;font-size:10px;font-weight:bold;color:#737b88;vertical-align:center;}",
        ".GridFrame{background-color:#12151a;border:1px solid #2b303a;}",
        ".SafeFrame{background-color:#17140e;border:1px solid #59451f;}",
        ".G224x56{width:224px;height:56px;}",
        ".G224x112{width:224px;height:112px;}",
        ".G144x144{width:144px;height:144px;}",
        ".G336x504{width:336px;height:504px;}",
        ".Cell56{width:56px;height:56px;border:1px solid #1e222a;background-color:#121519;}",
        ".Cell56:hover{background-color:#1c222c;border:1px solid #526075;}",
        ".Cell72{width:72px;height:72px;border:1px solid #1e222a;background-color:#121519;}",
        ".Cell72:hover{background-color:#1c222c;border:1px solid #526075;}",
        ".SafeFrame .Cell72{background-color:#18150f;border:1px solid #382c16;}",
        ".SafeFrame .Cell72:hover{background-color:#262013;border:1px solid #9e7828;}",
        ".CellDot{width:3px;height:3px;horizontal-align:center;vertical-align:center;background-color:#282e38;}",
        ".CntHead{width:100%;height:20px;margin-bottom:6px;flow-children:right;}",
        ".CntTitle{font-size:11px;font-weight:bold;color:#dce1e8;letter-spacing:1.4px;vertical-align:center;}",
        ".CntVal{horizontal-align:right;font-size:11px;font-weight:bold;color:#E5A93B;vertical-align:center;}",
        ".CntStage{width:100%;height:504px;background-color:#0b0d10;border:1px solid #22262e;}",
        ".GridWrap{horizontal-align:center;vertical-align:center;background-color:#12151a;border:1px solid #2b303a;}",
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
        ".BlkArt{width:80%;height:74%;horizontal-align:center;vertical-align:center;background-size:contain;background-position:50% 50%;}",
        ".BlkScrim{width:100%;height:100%;background-color:#00000033;}",
        ".BlkNm{x:4px;y:3px;width:92%;font-size:9px;font-weight:bold;color:#f0f2f5;}",
        ".BlkTag{horizontal-align:center;vertical-align:center;font-size:13px;font-weight:bold;color:#8c95a6;letter-spacing:1px;}",
        ".Blk.HasIcon .BlkTag{visibility:collapse;}",
        ".BlkVal{x:4px;vertical-align:bottom;margin-bottom:3px;font-size:9px;font-weight:bold;color:#E5A93B;}",
    ] + pos_css + dim_css + ic_lines)

    assert_panorama_safe(xml, css)

    xml_out = CONTENT_ROOT / "panorama/layout/custom_game/raid_container_search.xml"
    css_out = CONTENT_ROOT / "panorama/styles/custom_game/raid_container_search.css"
    xml_out.write_text(xml, encoding="utf-8")
    css_out.write_text(css, encoding="utf-8")

    for src in [xml_out, css_out]:
        r = subprocess.run([str(RC), "-game", str(GAME_ROOT), "-nop4", "-f", "-outroot", str(OUT_ROOT), "-i", str(src)], capture_output=True, text=True)
        assert r.returncode == 0, (src.name, r.stdout[-600:], r.stderr[-600:])
    print("Compiled Ultra-Minimalist Design A raid_container_search.vxml_c + .vcss_c OK!", flush=True)
    for rel in ["panorama/layout/custom_game/raid_container_search.vxml_c", "panorama/styles/custom_game/raid_container_search.vcss_c"]:
        p = GAME_ROOT / rel
        print(f"  {rel}: {p.stat().st_size:,} B", flush=True)

if __name__ == "__main__":
    ic_lines = collect_all_icon_css_rules()
    build_minimal_ui(ic_lines)
