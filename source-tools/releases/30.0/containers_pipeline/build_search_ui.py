#!/usr/bin/env python3
"""
Build & compile Panorama-safe Design A (Obsidian Tactical Split:
Operator Inventory on the LEFT, Container Search Grid on the RIGHT)
+ update raid_inventory.vcss_c with all 727 2D item icons (existing + White-Gold).
"""
import os, re, subprocess, sys
from pathlib import Path

CONTENT_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single")
GAME_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
OUT_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\game")
RC = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourcecompiler.exe")
OLD_INV_CSS = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single\panorama\styles\custom_game\raid_inventory.css")
OLD_INV_XML = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single\panorama\layout\custom_game\raid_inventory.xml")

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
    ic_lines = [ln.strip() for ln in old_css.splitlines() if ln.strip().startswith(".Blk.IC_")]
    seen = set(ic_lines)
    ic_dir = GAME_ROOT / "panorama/images/custom_game/df_items_all"
    added = 0
    if ic_dir.exists():
        for vp in sorted(ic_dir.glob("ic_*.vtex_c")):
            stem = vp.name[:-len(".vtex_c")]
            cls = "IC_" + stem[3:]
            rule = f'.Blk.{cls} .BlkArt,.Insp.{cls} .InspArt{{background-image:url("s2r://panorama/images/custom_game/df_items_all/{stem}.vtex");}}'
            if rule not in seen:
                seen.add(rule)
                ic_lines.append(rule)
                added += 1
    print(f"Collected {len(ic_lines)} total 2D icon CSS rules ({added} new White-Gold)", flush=True)
    return ic_lines

def make_cells(cols: int, rows: int, cell_cls: str, gx_pref: str, gy_pref: str) -> str:
    out = []
    for y in range(rows):
        for x in range(cols):
            out.append(f'<Panel class="{cell_cls} {gx_pref}{x} {gy_pref}{y}"><Panel class="CellDot" hittest="false" /></Panel>')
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

def build_design_a(ic_lines: list[str]):
    # Design A: Obsidian Tactical Split — Operator Inventory LEFT, Container Search RIGHT
    pkt_cells = make_cells(4, 1, "Cell56", "IX", "IY")
    rig_cells = make_cells(4, 2, "Cell56", "IX", "IY")
    saf_cells = make_cells(2, 2, "Cell72", "SX", "SY")
    bag_cells = make_cells(6, 9, "Cell56", "IX", "IY")
    cnt_cells = make_cells(6, 7, "Cell72", "GX", "GY")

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
      <Panel class="Hd">
        <Panel class="HdBar" />
        <Label class="Title" text="{{s:cnt_title}}" />
        <Label class="Sub" text="{{s:cnt_sub}}" />
        <Panel class="HdRight">
          <Panel class="StatBox"><Label class="StatK" text="BAG VALUE" /><Label class="StatV ValAmb" text="${{s:inv_bag_val}}" /></Panel>
          <Panel class="StatBox"><Label class="StatK" text="CONTAINER" /><Label class="StatV ValAmb" text="${{s:cnt_value}}" /></Panel>
          <Panel class="StatBox"><Label class="StatK" text="SEARCH" /><Label class="StatV ValGrn" text="{{s:cnt_prog}}" /></Panel>
          <Button id="cnt_close" class="CloseBtn"><Label text="ESC  CLOSE" /></Button>
        </Panel>
      </Panel>
      <Panel class="Body">
        <Panel class="PaneLeft">
          <Panel class="SecHead">
            <Label class="SecT" text="YOUR OPERATOR INVENTORY" />
            <Label class="SecSub" text="{{s:inv_summary}}" />
          </Panel>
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
              <Panel class="GridBlock">
                <Panel class="GHead"><Label class="GLbl ValAmb" text="SAFE BOX (PROTECTED)" /><Label class="GDim ValAmb" text="{{s:inv_saf}}" /></Panel>
                <Panel class="GridFrame SafeFrame G144x144">{saf_cells}{saf_blks}</Panel>
              </Panel>
              <Panel class="LeftBottomActs">
                <Button id="cnt_open_bag" class="ActBtn FullW"><Label text="OPEN FULL BAG [B]" /></Button>
              </Panel>
            </Panel>
            <Panel class="InvColBag">
              <Panel class="GHead"><Label class="GLbl" text="BACKPACK STORAGE (6 x 9)" /><Label class="GDim ValGrn" text="{{s:inv_bag}}" /></Panel>
              <Panel class="GridFrame G336x504">{bag_cells}{bag_blks}</Panel>
            </Panel>
          </Panel>
        </Panel>
        <Panel class="PaneRight">
          <Panel class="SecHead">
            <Label class="SecT" text="CONTAINER STORAGE" />
            <Label class="SecSub ValAmb" text="{{s:cnt_tier_badge}}" />
          </Panel>
          <Panel class="CntStage">
            <Panel id="CntGrid" class="GridWrap CW4 CH4">{cnt_cells}{cnt_blks}</Panel>
          </Panel>
          <Label class="StatusLine" text="{{s:cnt_status}}" />
          <Panel id="CntInspector" class="Insp">
            <Panel class="InspBar" hittest="false" />
            <Panel class="InspThumb" hittest="false"><Panel class="InspArt" hittest="false" /></Panel>
            <Panel class="InspMeta">
              <Panel class="InspTopRow">
                <Label class="InspRar" text="{{s:csel_rarity}}" />
                <Label class="InspCat" text="{{s:csel_cat}}" />
              </Panel>
              <Label class="InspName" text="{{s:csel_name}}" />
              <Label class="InspSub" text="{{s:csel_meta}}" />
            </Panel>
          </Panel>
          <Panel class="ActRow">
            <Button id="cnt_take_bag" class="ActBtn ActGrn"><Label text="&lt;&lt; TO BAG" /></Button>
            <Button id="cnt_take_safe" class="ActBtn ActAmb"><Label text="&lt;&lt; TO SAFE" /></Button>
            <Button id="cnt_take_all" class="ActBtn ActGrn"><Label text="LOOT ALL" /></Button>
            <Button id="cnt_drop_world" class="ActBtn ActDanger"><Label text="DROP 3D" /></Button>
          </Panel>
          <Panel class="SubActRow">
            <Button id="cnt_toggle_lid" class="SubBtn"><Label text="TOGGLE CONTAINER LID ANIMATION" /></Button>
          </Panel>
        </Panel>
      </Panel>
      <Panel class="Ftr">
        <Label class="FtrL" text="LEFT: YOUR LOADOUT (POCKETS / RIG / SAFE / BACKPACK)  •  RIGHT: LIVE CONTAINER SEARCH  •  DOUBLE-CLICK ITEM TO QUICK-LOOT" />
        <Label class="FtrR" text="DELTA FORCE EXTRACTION  //  OBSIDIAN SPLIT" />
      </Panel>
    </Panel>
  </Panel>
</Panel>
</root>'''

    # Position & size helpers for 56px grids (Pockets, Rig, Backpack) and 72px grids (Safe Box, Container)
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
        "/* Design A: Obsidian Tactical Split — Operator Inventory Left, Container Search Right */",
        ".Screen{width:100%;height:100%;z-index:99999;}",
        ".Root{width:100%;height:100%;visibility:collapse;}",
        ".Root.show{visibility:visible;}",
        ".Dim{width:100%;height:100%;background-color:#050608cc;}",
        ".Win{width:1420px;height:836px;horizontal-align:center;vertical-align:center;background-color:#0e1013fa;border:1px solid #282c34;flow-children:down;}",
        ".Hd{width:100%;height:56px;background-color:#14161a;border-bottom:1px solid #282c34;padding:0px 24px;flow-children:right;}",
        ".HdBar{width:4px;height:22px;background-color:#E5A93B;vertical-align:center;margin-right:12px;}",
        ".Title{font-size:18px;font-weight:bold;color:#f3f4f6;letter-spacing:1.8px;vertical-align:center;}",
        ".Sub{font-size:11px;font-weight:bold;color:#7e8591;letter-spacing:1.1px;vertical-align:center;margin-left:14px;}",
        ".HdRight{horizontal-align:right;vertical-align:center;flow-children:right;}",
        ".StatBox{height:34px;background-color:#101216;border:1px solid #272c35;padding:0px 12px;margin-right:8px;vertical-align:center;flow-children:right;}",
        ".StatK{font-size:9px;font-weight:bold;color:#7a828f;letter-spacing:1.1px;vertical-align:center;margin-right:7px;}",
        ".StatV{font-size:13px;font-weight:bold;color:#eceef0;vertical-align:center;}",
        ".ValAmb{color:#E5A93B;}",
        ".ValGrn{color:#76C893;}",
        ".CloseBtn{height:34px;width:112px;vertical-align:center;background-color:#1c2026;border:1px solid #383e48;margin-left:4px;}",
        ".CloseBtn:hover{background-color:#2c181a;border:1px solid #E05252;}",
        ".CloseBtn Label{horizontal-align:center;vertical-align:center;font-size:11px;font-weight:bold;color:#d6dae2;letter-spacing:1.2px;}",
        ".Body{width:100%;height:746px;flow-children:right;}",
        ".PaneLeft{width:700px;height:746px;background-color:#0f1115;border-right-width:1px;border-right-color:#242830;border-style:solid;padding:18px 24px;flow-children:down;}",
        ".PaneRight{width:718px;height:746px;background-color:#111318;padding:18px 24px;flow-children:down;}",
        ".SecHead{width:100%;height:26px;border-bottom:1px solid #20242c;margin-bottom:12px;flow-children:right;}",
        ".SecT{font-size:12px;font-weight:bold;color:#dce1e8;letter-spacing:1.5px;vertical-align:center;}",
        ".SecSub{horizontal-align:right;font-size:10px;font-weight:bold;color:#828a98;letter-spacing:1px;vertical-align:center;}",
        ".InvSplit{width:100%;height:670px;flow-children:right;}",
        ".InvColSmall{width:260px;height:670px;margin-right:28px;flow-children:down;}",
        ".InvColBag{width:360px;height:670px;flow-children:down;}",
        ".GridBlock{width:100%;margin-bottom:16px;flow-children:down;}",
        ".GHead{width:100%;height:20px;margin-bottom:5px;flow-children:right;}",
        ".GLbl{font-size:10px;font-weight:bold;color:#9aa2b0;letter-spacing:1.2px;vertical-align:center;}",
        ".GDim{horizontal-align:right;font-size:10px;font-weight:bold;color:#737b88;vertical-align:center;}",
        ".GridFrame{background-color:#12151a;border:1px solid #2b303a;}",
        ".SafeFrame{background-color:#17140e;border:1px solid #59451f;}",
        ".G224x56{width:224px;height:56px;}",
        ".G224x112{width:224px;height:112px;}",
        ".G144x144{width:144px;height:144px;}",
        ".G336x504{width:336px;height:504px;}",
        ".Cell56{width:56px;height:56px;border:1px solid #1e222a;background-color:#121519;}",
        ".Cell72{width:72px;height:72px;border:1px solid #1e222a;background-color:#121519;}",
        ".SafeFrame .Cell72{background-color:#18150f;border:1px solid #382c16;}",
        ".CellDot{width:3px;height:3px;horizontal-align:center;vertical-align:center;background-color:#282e38;}",
        ".LeftBottomActs{width:224px;margin-top:16px;}",
        ".CntStage{width:100%;height:504px;background-color:#0b0d10;border:1px solid #22262e;}",
        ".GridWrap{horizontal-align:center;vertical-align:center;background-color:#12151a;border:1px solid #2b303a;}",
        ".StatusLine{width:100%;height:22px;margin-top:8px;font-size:11px;font-weight:bold;color:#E5A93B;letter-spacing:0.6px;}",
        ".Insp{width:100%;height:74px;margin-top:4px;background-color:#15181f;border:1px solid #2d3340;flow-children:right;}",
        ".InspBar{width:4px;height:100%;background-color:#4b5362;}",
        ".Insp.Q1 .InspBar{background-color:#9D9D9D;} .Insp.Q2 .InspBar{background-color:#38D97C;} .Insp.Q3 .InspBar{background-color:#45A6FF;} .Insp.Q4 .InspBar{background-color:#C06BFF;} .Insp.Q5 .InspBar{background-color:#F5B82E;} .Insp.Q6 .InspBar{background-color:#FF5450;}",
        ".InspThumb{width:62px;height:62px;vertical-align:center;margin-left:10px;background-color:#0c0e12;border:1px solid #262b34;}",
        ".InspArt{width:84%;height:84%;horizontal-align:center;vertical-align:center;background-size:contain;background-position:50% 50%;}",
        ".InspMeta{width:580px;height:100%;padding:8px 14px;flow-children:down;}",
        ".InspTopRow{width:100%;height:16px;flow-children:right;}",
        ".InspRar{font-size:10px;font-weight:bold;color:#9da4b0;letter-spacing:1.2px;}",
        ".Insp.Q1 .InspRar{color:#b8bec8;} .Insp.Q2 .InspRar{color:#38D97C;} .Insp.Q3 .InspRar{color:#45A6FF;} .Insp.Q4 .InspRar{color:#C06BFF;} .Insp.Q5 .InspRar{color:#F5B82E;} .Insp.Q6 .InspRar{color:#FF5450;}",
        ".InspCat{horizontal-align:right;font-size:10px;font-weight:bold;color:#7e8591;letter-spacing:1px;}",
        ".InspName{font-size:15px;font-weight:bold;color:#f3f4f6;margin-top:2px;}",
        ".InspSub{font-size:11px;color:#98a0ad;margin-top:2px;}",
        ".ActRow{width:100%;height:40px;margin-top:10px;flow-children:right;}",
        ".ActBtn{width:160px;height:38px;margin-right:10px;background-color:#1c2028;border:1px solid #353c48;}",
        ".ActBtn:hover{background-color:#262c36;border:1px solid #636e82;}",
        ".ActBtn Label{horizontal-align:center;vertical-align:center;font-size:11px;font-weight:bold;color:#e5e9f0;letter-spacing:1.1px;}",
        ".ActBtn.FullW{width:224px;margin-right:0px;}",
        ".ActGrn{background-color:#14281d;border:1px solid #2f7d52;} .ActGrn:hover{background-color:#1b3b29;border:1px solid #4cc480;}",
        ".ActAmb{background-color:#292112;border:1px solid #8a6420;} .ActAmb:hover{background-color:#3a2e16;border:1px solid #E5A93B;}",
        ".ActDanger{background-color:#2a1517;border:1px solid #7d2f36;margin-right:0px;} .ActDanger:hover{background-color:#3d1d20;border:1px solid #E05252;}",
        ".ActBtn.Dis{opacity:0.35;}",
        ".SubActRow{width:100%;height:28px;margin-top:6px;flow-children:right;}",
        ".SubBtn{width:100%;height:26px;background-color:#161920;border:1px solid #2b313d;}",
        ".SubBtn:hover{background-color:#1f242e;border:1px solid #E5A93B;}",
        ".SubBtn Label{horizontal-align:center;vertical-align:center;font-size:10px;font-weight:bold;color:#b2bac7;letter-spacing:1.2px;}",
        ".Blk{visibility:collapse;background-color:#181b20;border:1px solid #3b414c;flow-children:none;}",
        ".Blk.show{visibility:visible;}",
        ".Blk.Sel{border:2px solid #ffffff;}",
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
        ".Blk.Q1 .BlkFill{background-color:#9D9D9D14;} .Blk.Q1 .BlkBar{background-color:#9D9D9D;} .Blk.Q1{border:1px solid #595d66;}",
        ".Blk.Q2 .BlkFill{background-color:#38D97C18;} .Blk.Q2 .BlkBar{background-color:#38D97C;} .Blk.Q2{border:1px solid #2c8a55;}",
        ".Blk.Q3 .BlkFill{background-color:#45A6FF1a;} .Blk.Q3 .BlkBar{background-color:#45A6FF;} .Blk.Q3{border:1px solid #2d6da8;}",
        ".Blk.Q4 .BlkFill{background-color:#C06BFF1c;} .Blk.Q4 .BlkBar{background-color:#C06BFF;} .Blk.Q4{border:1px solid #7d45a6;}",
        ".Blk.Q5 .BlkFill{background-color:#F5B82E22;} .Blk.Q5 .BlkBar{background-color:#F5B82E;} .Blk.Q5{border:1px solid #a87e1d;}",
        ".Blk.Q6 .BlkFill{background-color:#FF545026;} .Blk.Q6 .BlkBar{background-color:#FF5450;} .Blk.Q6{border:1px solid #b53a37;}",
        ".BlkFill{width:100%;height:100%;}",
        ".BlkBar{width:100%;height:2px;vertical-align:bottom;}",
        ".BlkArt{width:80%;height:74%;horizontal-align:center;vertical-align:center;background-size:contain;background-position:50% 50%;}",
        ".BlkScrim{width:100%;height:100%;background-color:#00000033;}",
        ".BlkNm{x:4px;y:3px;width:92%;font-size:9px;font-weight:bold;color:#f0f2f5;}",
        ".BlkTag{horizontal-align:center;vertical-align:center;font-size:13px;font-weight:bold;color:#e5a93b99;letter-spacing:1px;}",
        ".Blk.HasIcon .BlkTag{visibility:collapse;}",
        ".BlkVal{x:4px;vertical-align:bottom;margin-bottom:3px;font-size:9px;font-weight:bold;color:#E5A93B;}",
        ".Ftr{width:100%;height:32px;background-color:#121418;border-top:1px solid #242830;padding:0px 24px;flow-children:right;}",
        ".FtrL{font-size:10px;font-weight:bold;color:#78808c;letter-spacing:1px;vertical-align:center;}",
        ".FtrR{horizontal-align:right;font-size:10px;font-weight:bold;color:#E5A93B;letter-spacing:1.3px;vertical-align:center;}",
    ] + pos_css + dim_css + ic_lines)

    assert_panorama_safe(xml, css)

    xml_out = CONTENT_ROOT / "panorama/layout/custom_game/raid_container_search.xml"
    css_out = CONTENT_ROOT / "panorama/styles/custom_game/raid_container_search.css"
    xml_out.write_text(xml, encoding="utf-8")
    css_out.write_text(css, encoding="utf-8")

    for src in [xml_out, css_out]:
        r = subprocess.run([str(RC), "-game", str(GAME_ROOT), "-nop4", "-f", "-outroot", str(OUT_ROOT), "-i", str(src)], capture_output=True, text=True)
        assert r.returncode == 0, (src.name, r.stdout[-600:], r.stderr[-600:])
    print("Compiled Design A raid_container_search.vxml_c + .vcss_c OK!", flush=True)
    for rel in ["panorama/layout/custom_game/raid_container_search.vxml_c", "panorama/styles/custom_game/raid_container_search.vcss_c"]:
        p = GAME_ROOT / rel
        print(f"  {rel}: {p.stat().st_size:,} B", flush=True)

if __name__ == "__main__":
    ic_lines = collect_all_icon_css_rules()
    build_design_a(ic_lines)
