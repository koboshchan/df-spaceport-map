import os
import sys
import re
import json
import shutil
import subprocess
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

MAP_NAME = "df_spaceport_release28_0"
R = Path(r"F:\dfcs\df-spaceport-single-20261201")
W = R / "obsidian_ui_work"
WC_C = W / "content/kat"
WC_G = W / "game/kat"
CS = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive")
EXE = CS / "game/bin/win64/resourcecompiler.exe"
S2V = Path(r"F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe")
PACK_REPLACE = Path(r"F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll")

OLD_INV_CSS = R / "water_inv_fix_work/content/kat/panorama/styles/custom_game/raid_inventory.css"
OLD_SHOP_CSS = R / "vpk_ui_diff/raid_shop.vcss_c.css"
DWOLF_PNG = Path(r"F:\dfcs\df-teamselect-assets-20261110\ready\portraits\AM_Kai_g_01.png")

if W.exists():
    for sub in [W / "game/core", W / "game/csgo"]:
        if sub.exists():
            subprocess.run(["cmd", "/c", "rmdir", str(sub)], capture_output=True)
    shutil.rmtree(W)

(WC_C / "panorama/layout/custom_game").mkdir(parents=True, exist_ok=True)
(WC_C / "panorama/styles/custom_game").mkdir(parents=True, exist_ok=True)
(WC_C / "panorama/images/custom_game").mkdir(parents=True, exist_ok=True)
WC_G.mkdir(parents=True, exist_ok=True)

for jpath, target in [(W / "game/csgo", CS / "game/csgo"), (W / "game/core", CS / "game/core")]:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(jpath), str(target)], check=True, capture_output=True)

gi = (CS / "game/csgo/gameinfo.gi").read_text(encoding="utf-8")
gi = gi.replace("Game\tcsgo", "Game\tkat\n\t\t\tGame\tcsgo").replace("Mod\t\tcsgo", "Mod\t\tkat")
(WC_G / "gameinfo.gi").write_text(gi, encoding="utf-8")

env = os.environ.copy()
for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
    p = R / "env" / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)
env["DOTNET_CLI_HOME"] = r"F:\dfcs\dotnet_home"
env["NUGET_PACKAGES"] = r"F:\dfcs\.cache\nuget"


def check_panorama_safe(name: str, xml_str: str, css_str: str):
    bad_css = set(re.findall(
        r"(font-family|text-shadow|background-repeat|brightness|text-overflow|gradient\(|border-right:|display:|gap:|clip-path|grid-template|flex-direction)",
        css_str,
    ))
    assert not bad_css, f"[{name}] Forbidden CS2 Panorama CSS found: {bad_css}"
    assert "hittestchildren" not in xml_str, f"[{name}] Forbidden hittestchildren in XML!"
    print(f"  VERIFIED PANORAMA SAFE: {name} (xml={len(xml_str):,}B, css={len(css_str):,}B)", flush=True)


# ==============================================================================
# 1. TACTICAL INVENTORY (raid_inventory.xml / raid_inventory.css)
#    Obsidian Extraction 1600x900 (scaled to fit 1920x1080 cleanly)
#    - 4 separate 1x1 Pockets (single-cell only, [X] STIMS)
#    - 4x2 Tactical Belt / Rig ([X] STIMS)
#    - 2x2 Safe Box + Protected Vault Card
#    - 6x9 Field Backpack (54 cells, 36 item slots) + AUTO-PACK
#    - Showcase Item Inspector (3 buttons: ROTATE [R], SAFE / BAG, DROP ITEM)
#    - Storage Capacity Breakdown + MediShot [X] & SSG Balance footer
# ==============================================================================
def generate_raid_inventory():
    # Extract all 373 .Blk.IC_* lines from existing sanitized raid_inventory.css
    old_css = OLD_INV_CSS.read_text(encoding="utf-8")
    ic_lines = [ln.strip() for ln in old_css.splitlines() if ln.strip().startswith(".Blk.IC_")]
    assert len(ic_lines) >= 370, f"Expected >=370 IC rules, got {len(ic_lines)}"
    # Add MediShot / Medkit icon rules (both vtex already exist in VPK!)
    ic_lines.append('.Blk.IC_med_injector .BlkArt,.Insp.IC_med_injector .InspArt{background-image:url("s2r://panorama/images/custom_game/df_items/ic_med_injector.vtex");}')
    ic_lines.append('.Blk.IC_med_kit .BlkArt,.Insp.IC_med_kit .InspArt{background-image:url("s2r://panorama/images/custom_game/df_items/ic_med_kit.vtex");}')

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

    # Pockets: 4 visually separated 1x1 cells (88px cells + 10px gap -> x=0, 98, 196, 294 inside 382px)
    pkt_cells = "".join(f'<Button id="pkt_c_{x}_0" class="PktCell PX{x}"><Panel class="CellDot" hittest="false" /></Button>' for x in range(4))
    pkt_blks = "".join(make_blk(f"pkt_i_{i}") for i in range(4))

    # Tactical Belt / Rig: 4x2 @ 96px (384x192)
    rig_cells = "".join(f'<Button id="rig_c_{x}_{y}" class="Cell96 CX{x} CY{y}"><Panel class="CellDot" hittest="false" /></Button>' for y in range(2) for x in range(4))
    rig_blks = "".join(make_blk(f"rig_i_{i}") for i in range(8))

    # Safe Box: 2x2 @ 96px (192x192)
    saf_cells = "".join(f'<Button id="saf_c_{x}_{y}" class="Cell96 CX{x} CY{y}"><Panel class="CellDot" hittest="false" /></Button>' for y in range(2) for x in range(2))
    saf_blks = "".join(make_blk(f"saf_i_{i}") for i in range(4))

    # Field Backpack: 6x9 @ 80px (480x720), 36 simultaneous item slots
    bag_cells = "".join(f'<Button id="bag_c_{x}_{y}" class="Cell80 BX{x} BY{y}"><Panel class="CellDot" hittest="false" /></Button>' for y in range(9) for x in range(6))
    bag_blks = "".join(make_blk(f"bag_i_{i}") for i in range(36))

    xml = f'''<root><styles><include src="s2r://panorama/styles/custom_game/raid_inventory.vcss_c" /></styles>
<Panel class="Screen">
  <Panel id="RaidInvRoot" class="Root">
    <Button id="inv_dim" class="Dim" />
    <Panel class="Win">
      <Panel class="Hd">
        <Panel class="HdBar" />
        <Label class="Title" text="TACTICAL INVENTORY" />
        <Label class="Sub" text="IN-RAID  //  SPACEPORT" />
        <Panel class="HdRight">
          <Panel class="StatBox"><Label class="StatK" text="LOOT VALUE" /><Label class="StatV ValAmb" text="${{s:inv_value}}" /></Panel>
          <Panel class="StatBox"><Label class="StatK" text="WEIGHT" /><Label class="StatV" text="{{s:inv_weight}}" /></Panel>
          <Panel class="StatBox"><Label class="StatK" text="GRID SLOTS" /><Label class="StatV ValGrn" text="{{s:inv_slots}}" /></Panel>
          <Button id="inv_close" class="CloseBtn"><Label text="ESC  CLOSE" /></Button>
        </Panel>
      </Panel>
      <Panel class="Body">
        <Panel class="ColLeft">
          <Panel class="SecHead">
            <Label class="SecT" text="01  POCKETS  (4x 1x1 ONLY)" />
            <Label class="XBadge" text="[X] STIMS" />
            <Label class="SecSub" text="{{s:pkt_usage}}" />
          </Panel>
          <Panel class="PktWrap">{pkt_cells}{pkt_blks}</Panel>

          <Panel class="SecHead SecGap">
            <Label class="SecT" text="02  TACTICAL BELT / RIG  (4x2)" />
            <Label class="XBadge" text="[X] STIMS" />
            <Label class="SecSub" text="{{s:rig_usage}}" />
          </Panel>
          <Panel class="GridWrap GWrapRig">{rig_cells}{rig_blks}</Panel>

          <Panel class="SecHead SecGap">
            <Label class="SecT ValAmb" text="03  SAFE BOX  (2x2)" />
            <Label class="SecSub ValAmb" text="SECURED  •  {{s:saf_usage}}" />
          </Panel>
          <Panel class="SafeRow">
            <Panel class="GridWrap GWrapSaf">{saf_cells}{saf_blks}</Panel>
            <Panel class="SafeCard">
              <Label class="SafeH" text="2x2 SECURE CASE" />
              <Label class="SafeP" text="Protected even if you fail to extract. Storage only." />
              <Label class="SafeK" text="VALUE PROTECTED" />
              <Label class="SafeV" text="${{s:saf_value}}" />
            </Panel>
          </Panel>

          <Panel class="OpStrip">
            <Panel class="OpL"><Label class="OpK" text="MEDISHOT QUICK-USE [X]" /><Label class="OpV ValGrn" text="{{s:med_ready}}" /></Panel>
            <Panel class="OpR"><Label class="OpK" text="SSG BALANCE" /><Label class="OpV ValAmb" text="${{s:ssg_balance}}" /></Panel>
          </Panel>
        </Panel>

        <Panel class="ColCenter">
          <Panel class="BagHead">
            <Label class="SecT" text="04  FIELD BACKPACK  (6x9)" />
            <Panel class="BagHeadR">
              <Label class="BagUsage" text="{{s:bag_usage}}" />
              <Button id="act_sort" class="SortBtn"><Label text="AUTO-PACK" /></Button>
            </Panel>
          </Panel>
          <Panel class="GridWrap GWrapBag">{bag_cells}{bag_blks}</Panel>
        </Panel>

        <Panel class="ColRight">
          <Panel class="SecHead">
            <Label class="SecT" text="ITEM INSPECTOR" />
            <Label class="SecSub" text="SELECTED ITEM" />
          </Panel>
          <Panel id="InvInspector" class="Insp">
            <Panel class="InspTop" hittest="false" />
            <Panel class="InspBody">
              <Panel class="InspHead">
                <Label class="InspRar" text="{{s:sel_rarity}}" />
                <Label class="InspLoc" text="{{s:sel_loc}}" />
              </Panel>
              <Panel class="InspStage" hittest="false"><Panel class="InspArt" hittest="false" /></Panel>
              <Label class="InspName" text="{{s:sel_name}}" />
              <Label class="InspHint" text="{{s:inv_status}}" />
              <Panel class="InspStats">
                <Panel class="IStat"><Label class="IStatK" text="VALUE" /><Label class="IStatV ValAmb" text="{{s:sel_val}}" /></Panel>
                <Panel class="IStat"><Label class="IStatK" text="WEIGHT" /><Label class="IStatV" text="{{s:sel_weight}}" /></Panel>
                <Panel class="IStat IStatLast"><Label class="IStatK" text="GRID SIZE" /><Label class="IStatV" text="{{s:sel_size}}" /></Panel>
              </Panel>
              <Panel class="ActRow">
                <Button id="act_rotate" class="ActBtn"><Label text="ROTATE [R]" /></Button>
                <Button id="act_safe" class="ActBtn ActAmb"><Label text="SAFE / BAG" /></Button>
                <Button id="act_drop" class="ActBtn ActDanger"><Label text="DROP ITEM" /></Button>
              </Panel>
            </Panel>
          </Panel>

          <Panel class="SumCard">
            <Label class="SumH" text="STORAGE CAPACITY BREAKDOWN  (70 TOTAL CELLS)" />
            <Panel class="SumRow">
              <Panel class="SumCell"><Label class="SumK" text="Pockets (4x 1x1)" /><Label class="SumV" text="{{s:pkt_short}}" /></Panel>
              <Panel class="SumCell SumCellR"><Label class="SumK" text="Belt / Rig (4x2)" /><Label class="SumV" text="{{s:rig_short}}" /></Panel>
            </Panel>
            <Panel class="SumRow SumRowB">
              <Panel class="SumCell"><Label class="SumK" text="Safe Box (2x2)" /><Label class="SumV ValAmb" text="{{s:saf_short}}" /></Panel>
              <Panel class="SumCell SumCellR"><Label class="SumK" text="Backpack (6x9)" /><Label class="SumV ValGrn" text="{{s:bag_short}}" /></Panel>
            </Panel>
          </Panel>
        </Panel>
      </Panel>
      <Panel class="Ftr">
        <Label class="FtrL" text="[B] TOGGLE BAG  •  CLICK ITEM TO SELECT  •  CLICK EMPTY CELL TO MOVE  •  [R] ROTATE  •  [X] MEDISHOT  •  [E] LOOT" />
        <Label class="FtrR" text="OBSIDIAN EXTRACTION  //  70 CELLS" />
      </Panel>
    </Panel>
  </Panel>
</Panel>
</root>'''

    # Build grid positioning classes cleanly:
    # - Pockets (.PktWrap): 4 separate 88px cells at x=0, 98, 196, 294; Blk inside PktWrap is 84x84 at x+2, y=2
    # - Rig/Safe (.GWrapRig / .GWrapSaf): 96px cells; Blk at x*96+2, y*96+2, size w*96-4 x h*96-4
    # - Backpack (.GWrapBag): 80px cells (6 cols x 9 rows = 480x720); Blk at x*80+2, y*80+2, size w*80-4 x h*80-4
    pos_css = []
    for x in range(4):
        pos_css.append(f".PktCell.PX{x}{{x:{x*98}px;y:0px;}}")
        pos_css.append(f".PktWrap .Blk.X{x}{{x:{x*98+2}px;y:2px;width:84px;height:84px;}}")
    for x in range(4):
        pos_css.append(f".Cell96.CX{x}{{x:{x*96}px;}}")
        pos_css.append(f".GWrapRig .Blk.X{x},.GWrapSaf .Blk.X{x}{{x:{x*96+2}px;}}")
    for y in range(2):
        pos_css.append(f".Cell96.CY{y}{{y:{y*96}px;}}")
        pos_css.append(f".GWrapRig .Blk.Y{y},.GWrapSaf .Blk.Y{y}{{y:{y*96+2}px;}}")
    for w in range(1, 5):
        pos_css.append(f".GWrapRig .Blk.W{w},.GWrapSaf .Blk.W{w}{{width:{w*96-4}px;}}")
    for h in range(1, 5):
        pos_css.append(f".GWrapRig .Blk.H{h},.GWrapSaf .Blk.H{h}{{height:{h*96-4}px;}}")
    for x in range(6):
        pos_css.append(f".Cell80.BX{x}{{x:{x*80}px;}}")
        pos_css.append(f".GWrapBag .Blk.X{x}{{x:{x*80+2}px;}}")
    for y in range(9):
        pos_css.append(f".Cell80.BY{y}{{y:{y*80}px;}}")
        pos_css.append(f".GWrapBag .Blk.Y{y}{{y:{y*80+2}px;}}")
    for w in range(1, 5):
        pos_css.append(f".GWrapBag .Blk.W{w}{{width:{w*80-4}px;}}")
    for h in range(1, 5):
        pos_css.append(f".GWrapBag .Blk.H{h}{{height:{h*80-4}px;}}")

    css = f'''
.Screen{{width:100%;height:100%;z-index:99999;}}
.Root{{width:100%;height:100%;visibility:collapse;}}
.Root.show{{visibility:visible;}}
.Dim{{width:100%;height:100%;background-color:#050608cc;}}
.Win{{width:1600px;height:900px;horizontal-align:center;vertical-align:center;background-color:#0e1013fa;border:1px solid #282c33;flow-children:down;}}

.Hd{{width:100%;height:58px;background-color:#141619;border-bottom:1px solid #282c33;padding:0px 28px;flow-children:right;}}
.HdBar{{width:4px;height:24px;background-color:#E5A93B;vertical-align:center;margin-right:14px;}}
.Title{{font-size:20px;font-weight:bold;color:#f3f4f6;letter-spacing:2px;vertical-align:center;}}
.Sub{{font-size:11px;font-weight:bold;color:#7e8591;letter-spacing:1.4px;vertical-align:center;margin-left:14px;}}
.HdRight{{horizontal-align:right;vertical-align:center;flow-children:right;}}
.StatBox{{height:36px;background-color:#111316;border:1px solid #282c33;padding:0px 14px;margin-right:8px;vertical-align:center;flow-children:right;}}
.StatK{{font-size:10px;font-weight:bold;color:#7a818c;letter-spacing:1.2px;vertical-align:center;margin-right:8px;}}
.StatV{{font-size:15px;font-weight:bold;color:#eceef0;vertical-align:center;}}
.ValAmb{{color:#E5A93B;}}
.ValGrn{{color:#76C893;}}
.CloseBtn{{height:36px;width:118px;vertical-align:center;background-color:#1c1f24;border:1px solid #353a43;margin-left:6px;}}
.CloseBtn:hover{{background-color:#2c181a;border:1px solid #E05252;}}
.CloseBtn Label{{horizontal-align:center;vertical-align:center;font-size:11px;font-weight:bold;color:#d6dae2;letter-spacing:1.2px;}}

.Body{{width:100%;height:808px;flow-children:right;}}
.ColLeft{{width:436px;height:808px;background-color:#101215;border-right-width:1px;border-right-color:#242830;border-style:solid;padding:18px 24px;flow-children:down;}}
.ColCenter{{width:534px;height:808px;background-color:#0c0e11;border-right-width:1px;border-right-color:#242830;border-style:solid;padding:18px 26px;flow-children:down;}}
.ColRight{{width:630px;height:808px;background-color:#101215;padding:18px 26px;flow-children:down;}}

.SecHead{{width:100%;height:28px;border-bottom:1px solid #22262e;margin-bottom:10px;flow-children:right;}}
.SecGap{{margin-top:18px;}}
.SecT{{font-size:11px;font-weight:bold;color:#a0a7b4;letter-spacing:1.6px;vertical-align:center;}}
.XBadge{{font-size:10px;font-weight:bold;color:#76C893;background-color:#16241c;border:1px solid #76C89366;padding:2px 7px;margin-left:8px;vertical-align:center;}}
.SecSub{{font-size:11px;font-weight:bold;color:#6c7380;vertical-align:center;horizontal-align:right;}}

/* Pockets: 4 separate 1x1 boxes */
.PktWrap{{width:384px;height:88px;flow-children:none;}}
.PktCell{{width:88px;height:88px;background-color:#090b0d;border:1px solid #2a2f38;flow-children:none;}}
.PktCell:hover{{background-color:#181c22;border:1px solid #E5A93B;}}

/* Grids */
.GridWrap{{background-color:#090b0d;border:1px solid #2a2f38;flow-children:none;}}
.GWrapRig{{width:386px;height:194px;}}
.GWrapSaf{{width:194px;height:194px;background-color:#14120c;border:1px solid #E5A93B77;}}
.GWrapBag{{width:482px;height:722px;}}

.Cell96{{width:96px;height:96px;border:1px solid #1b1f26;background-color:#0a0c0f;flow-children:none;}}
.Cell96:hover{{background-color:#181c22;border:1px solid #E5A93B;}}
.GWrapSaf .Cell96{{border:1px solid #2b2415;background-color:#13110c;}}
.GWrapSaf .Cell96:hover{{border:1px solid #E5A93B;}}

.Cell80{{width:80px;height:80px;border:1px solid #1b1f26;background-color:#0a0c0f;flow-children:none;}}
.Cell80:hover{{background-color:#181c22;border:1px solid #E5A93B;}}
.CellDot{{width:3px;height:3px;horizontal-align:center;vertical-align:center;background-color:#ffffff12;}}

.SafeRow{{width:386px;height:194px;flow-children:right;}}
.SafeCard{{width:178px;height:194px;margin-left:14px;background-color:#151410;border:1px solid #E5A93B44;padding:14px;flow-children:down;}}
.SafeH{{font-size:10px;font-weight:bold;color:#E5A93B;letter-spacing:1.3px;}}
.SafeP{{font-size:11px;color:#9b978a;margin-top:10px;}}
.SafeK{{font-size:10px;font-weight:bold;color:#827c6c;letter-spacing:1px;margin-top:34px;}}
.SafeV{{font-size:21px;font-weight:bold;color:#E5A93B;margin-top:2px;}}

.OpStrip{{width:386px;height:66px;margin-top:58px;background-color:#15181d;border:1px solid #242830;padding:12px 16px;flow-children:right;}}
.OpL{{vertical-align:center;flow-children:down;}}
.OpR{{horizontal-align:right;vertical-align:center;flow-children:down;}}
.OpK{{font-size:10px;font-weight:bold;color:#7a818c;letter-spacing:1px;}}
.OpV{{font-size:14px;font-weight:bold;color:#eceef0;margin-top:2px;}}

/* Backpack Header */
.BagHead{{width:482px;height:32px;border-bottom:1px solid #22262e;margin-bottom:10px;flow-children:right;}}
.BagHeadR{{horizontal-align:right;vertical-align:center;flow-children:right;}}
.BagUsage{{font-size:11px;font-weight:bold;color:#7e8591;vertical-align:center;margin-right:12px;}}
.SortBtn{{height:26px;padding:0px 12px;background-color:#242016;border:1px solid #E5A93B;vertical-align:center;}}
.SortBtn:hover{{background-color:#38301b;}}
.SortBtn Label{{horizontal-align:center;vertical-align:center;font-size:11px;font-weight:bold;color:#E5A93B;letter-spacing:1.2px;}}

/* Showcase Item Inspector */
.Insp{{width:578px;height:520px;background-color:#15181d;border:1px solid #2b3038;flow-children:down;}}
.InspTop{{width:100%;height:3px;background-color:#444b57;}}
.Insp.Q1 .InspTop{{background-color:#9D9D9D;}}
.Insp.Q2 .InspTop{{background-color:#76C893;}}
.Insp.Q3 .InspTop{{background-color:#539BF5;}}
.Insp.Q4 .InspTop{{background-color:#A875E8;}}
.Insp.Q5 .InspTop{{background-color:#E5A93B;}}
.Insp.Q6 .InspTop{{background-color:#E05252;}}
.InspBody{{width:100%;height:517px;padding:18px 20px;flow-children:down;}}
.InspHead{{width:100%;height:26px;flow-children:right;}}
.InspRar{{font-size:11px;font-weight:bold;color:#9D9D9D;letter-spacing:1.5px;vertical-align:center;}}
.Insp.Q2 .InspRar{{color:#76C893;}}
.Insp.Q3 .InspRar{{color:#539BF5;}}
.Insp.Q4 .InspRar{{color:#A875E8;}}
.Insp.Q5 .InspRar{{color:#E5A93B;}}
.Insp.Q6 .InspRar{{color:#E05252;}}
.InspLoc{{horizontal-align:right;vertical-align:center;font-size:10px;font-weight:bold;color:#E5A93B;background-color:#242016;border:1px solid #E5A93B55;padding:3px 10px;letter-spacing:1.2px;}}

.InspStage{{width:100%;height:190px;margin-top:12px;background-color:#0d0f12;border:1px solid #242830;}}
.InspArt{{width:150px;height:150px;horizontal-align:center;vertical-align:center;background-size:contain;background-position:50% 50%;}}
.InspName{{font-size:24px;font-weight:bold;color:#f3f4f6;margin-top:14px;}}
.InspHint{{font-size:12px;color:#8b929e;margin-top:4px;height:20px;}}

.InspStats{{width:100%;height:64px;margin-top:14px;flow-children:right;}}
.IStat{{width:174px;height:64px;margin-right:8px;background-color:#101216;border:1px solid #242830;padding:10px 12px;flow-children:down;}}
.IStatLast{{margin-right:0px;}}
.IStatK{{font-size:10px;font-weight:bold;color:#747b87;letter-spacing:1.1px;}}
.IStatV{{font-size:16px;font-weight:bold;color:#eceef0;margin-top:4px;}}

.ActRow{{width:100%;height:46px;margin-top:18px;flow-children:right;}}
.ActBtn{{width:172px;height:46px;margin-right:11px;background-color:#1c2026;border:1px solid #353b45;}}
.ActBtn:hover{{background-color:#272d36;border:1px solid #eceef0;}}
.ActBtn Label{{horizontal-align:center;vertical-align:center;font-size:12px;font-weight:bold;color:#e8ebef;letter-spacing:1.2px;}}
.ActAmb{{background-color:#262115;border:1px solid #E5A93B;}}
.ActAmb:hover{{background-color:#3a3019;}}
.ActAmb Label{{color:#E5A93B;}}
.ActDanger{{margin-right:0px;background-color:#261618;border:1px solid #E05252aa;}}
.ActDanger:hover{{background-color:#3d1d21;border:1px solid #E05252;}}
.ActDanger Label{{color:#E05252;}}
.ActBtn.Dis{{opacity:0.30;}}

/* Storage Capacity Breakdown */
.SumCard{{width:578px;height:142px;margin-top:72px;background-color:#14171c;border:1px solid #242830;padding:14px 18px;flow-children:down;}}
.SumH{{font-size:10px;font-weight:bold;color:#828996;letter-spacing:1.5px;margin-bottom:10px;}}
.SumRow{{width:100%;height:42px;margin-bottom:8px;flow-children:right;}}
.SumRowB{{margin-bottom:0px;}}
.SumCell{{width:267px;height:42px;margin-right:8px;background-color:#0f1115;border:1px solid #20242b;padding:0px 14px;flow-children:right;}}
.SumCellR{{margin-right:0px;}}
.SumK{{font-size:11px;font-weight:bold;color:#828996;vertical-align:center;}}
.SumV{{font-size:13px;font-weight:bold;color:#eceef0;vertical-align:center;horizontal-align:right;}}

.Ftr{{width:100%;height:34px;background-color:#121417;border-top:1px solid #242830;padding:0px 28px;flow-children:right;}}
.FtrL{{font-size:11px;font-weight:bold;color:#737a86;vertical-align:center;letter-spacing:0.6px;}}
.FtrR{{font-size:11px;font-weight:bold;color:#6c7380;vertical-align:center;horizontal-align:right;letter-spacing:1px;}}

/* Block Items */
.Blk{{visibility:collapse;background-color:#181b20;border:1px solid #3b414c;flow-children:none;}}
.Blk.show{{visibility:visible;}}
.BlkFill{{width:100%;height:100%;background-color:#9D9D9D14;}}
.BlkBar{{width:100%;height:2px;vertical-align:bottom;background-color:#9D9D9D;}}
.BlkArt{{width:82%;height:76%;horizontal-align:center;vertical-align:center;background-size:contain;background-position:50% 50%;}}
.Blk.Rot .BlkArt{{transform:rotateZ(90deg);}}
.BlkScrim{{width:100%;height:100%;background-color:#0b0d1058;}}
.Blk.HasIcon .BlkTag{{visibility:collapse;}}

.Blk.Q1{{border:1px solid #9D9D9D77;}} .Blk.Q1 .BlkFill{{background-color:#9D9D9D16;}} .Blk.Q1 .BlkBar{{background-color:#9D9D9D;}}
.Blk.Q2{{border:1px solid #76C893aa;}} .Blk.Q2 .BlkFill{{background-color:#76C8931a;}} .Blk.Q2 .BlkBar{{background-color:#76C893;}}
.Blk.Q3{{border:1px solid #539BF5aa;}} .Blk.Q3 .BlkFill{{background-color:#539BF518;}} .Blk.Q3 .BlkBar{{background-color:#539BF5;}}
.Blk.Q4{{border:1px solid #A875E8aa;}} .Blk.Q4 .BlkFill{{background-color:#A875E81a;}} .Blk.Q4 .BlkBar{{background-color:#A875E8;}}
.Blk.Q5{{border:1px solid #E5A93Bbb;}} .Blk.Q5 .BlkFill{{background-color:#E5A93B1c;}} .Blk.Q5 .BlkBar{{background-color:#E5A93B;}}
.Blk.Q6{{border:1px solid #E05252cc;}} .Blk.Q6 .BlkFill{{background-color:#E0525222;}} .Blk.Q6 .BlkBar{{background-color:#E05252;}}
.Blk.Sel{{border:2px solid #E5A93B;}}

.BlkNm{{x:6px;y:5px;width:86%;font-size:11px;font-weight:bold;color:#eff1f4;}}
.Blk.W1 .BlkNm{{font-size:10px;}}
.BlkDim{{horizontal-align:right;y:5px;margin-right:5px;font-size:9px;font-weight:bold;color:#8b929e;}}
.Blk.W1 .BlkDim{{visibility:collapse;}}
.BlkTag{{horizontal-align:center;vertical-align:center;font-size:14px;font-weight:bold;color:#ffffff22;letter-spacing:1.4px;}}
.BlkVal{{x:6px;vertical-align:bottom;margin-bottom:5px;font-size:10px;font-weight:bold;color:#E5A93B;}}
.BlkQty{{horizontal-align:right;vertical-align:bottom;margin-right:5px;margin-bottom:5px;font-size:10px;font-weight:bold;color:#dfe3e8;}}
''' + "\n".join(pos_css) + "\n" + "\n".join(ic_lines) + "\n"

    check_panorama_safe("raid_inventory", xml, css)
    (WC_C / "panorama/layout/custom_game/raid_inventory.xml").write_text(xml, encoding="utf-8")
    (WC_C / "panorama/styles/custom_game/raid_inventory.css").write_text(css, encoding="utf-8")


# ==============================================================================
# 2. ARMORY & FIELD SUPPLY (raid_shop.xml / raid_shop.css)
#    Option A Unified Single-Screen Layout + Option B Obsidian & Amber Theme
# ==============================================================================
def generate_raid_shop():
    # Exact CS2 weapon aspect ratios from raid_shop.vcss_c
    ASPECT = {
        "ak47": "276.56%", "armor_helmet": "152.34%", "aug": "236.98%", "awp": "342.19%",
        "bizon": "281.25%", "cz75a": "149.61%", "deagle": "158.59%", "elite": "213.28%",
        "famas": "243.23%", "fiveseven": "121.88%", "g3sg1": "291.41%", "galilar": "282.03%",
        "glock": "140.23%", "healthshot": "137.50%", "hkp2000": "100.52%", "kevlar": "81.25%",
        "m249": "301.82%", "m4a1": "245.64%", "m4a1_silencer": "301.56%", "mac10": "139.45%",
        "mag7": "210.94%", "mp5sd": "236.60%", "mp7": "153.52%", "mp9": "230.08%",
        "negev": "254.58%", "nova": "313.28%", "p250": "117.97%", "p90": "213.67%",
        "revolver": "164.06%", "sawedoff": "264.84%", "scar20": "306.25%", "sg556": "280.21%",
        "ssg08": "311.72%", "tec9": "163.67%", "ump45": "260.94%", "usp_silencer": "216.41%",
        "xm1014": "305.86%",
    }

    RIFLES = [
        ("galilar", "Galil AR", 1800), ("famas", "FAMAS", 2050), ("ak47", "AK-47", 2700), ("m4a1", "M4A4", 3100),
        ("m4a1_silencer", "M4A1-S", 2900), ("sg556", "SG 553", 3000), ("aug", "AUG", 3300), ("ssg08", "SSG 08", 1700),
        ("awp", "AWP", 4750), ("g3sg1", "G3SG1", 5000), ("scar20", "SCAR-20", 5000),
    ]
    MID = [
        ("mac10", "MAC-10", 1050), ("mp9", "MP9", 1250), ("mp7", "MP7", 1500), ("mp5sd", "MP5-SD", 1500),
        ("ump45", "UMP-45", 1200), ("p90", "P90", 2350), ("bizon", "PP-Bizon", 1400), ("nova", "Nova", 1050),
        ("xm1014", "XM1014", 2000), ("mag7", "MAG-7", 1300), ("sawedoff", "Sawed-Off", 1100), ("negev", "Negev", 1700),
        ("m249", "M249", 5200),
    ]
    PISTOLS = [
        ("glock", "Glock-18", 200), ("usp_silencer", "USP-S", 200), ("hkp2000", "P2000", 200), ("p250", "P250", 300),
        ("fiveseven", "Five-SeveN", 500), ("tec9", "Tec-9", 500), ("cz75a", "CZ75-Auto", 500), ("deagle", "Desert Eagle", 700),
        ("elite", "Dual Berettas", 300), ("revolver", "R8 Revolver", 600),
    ]
    ARMOR = [
        ("kevlar", "Kevlar Vest", 650),
        ("armor_helmet", "Kevlar + Helmet", 1000),
    ]

    def tile_btn(wid, nm, pr, cat, cls="WTile", id_prefix="buy_"):
        return (
            f'<Button id="{id_prefix}{wid}" class="{cls}">'
            f'<Panel class="WTAccent" hittest="false" />'
            f'<Panel class="WTTop" hittest="false"><Label class="WTNm" text="{nm}" /><Label class="WTChk" text="IN CART" /></Panel>'
            f'<Panel class="WTImgBox" hittest="false"><Image class="WTImg Z_{wid}" src="s2r://panorama/images/custom_game/i_{wid}.vsvg" hittest="false" /></Panel>'
            f'<Panel class="WTBot" hittest="false"><Label class="WTPr" text="${pr:,}" /><Label class="WTCat" text="{cat}" /></Panel>'
            f'</Button>'
        )

    def grid4_rows(items, cat):
        rows = []
        for i in range(0, len(items), 4):
            chunk = items[i:i+4]
            cells = []
            for j, (wid, nm, pr) in enumerate(chunk):
                c = "WTile WTileLast" if j == 3 else "WTile"
                cells.append(tile_btn(wid, nm, pr, cat, c))
            rows.append(f'<Panel class="WRow4">{"".join(cells)}</Panel>')
        return "".join(rows)

    def quick_pis_rows():
        qp = PISTOLS[:6]
        rows = []
        for i in range(0, 6, 3):
            cells = []
            for j, (wid, nm, pr) in enumerate(qp[i:i+3]):
                c = "QTile QTileLast" if j == 2 else "QTile"
                cells.append(tile_btn(wid, nm, pr, "SIDEARM", c, "qbuy_"))
            rows.append(f'<Panel class="QRow3">{"".join(cells)}</Panel>')
        return "".join(rows)

    eq_cards = "".join(tile_btn(wid, nm, pr, "ARMOR", "EqTile", "buy_") for wid, nm, pr in ARMOR)

    # Supply stepper rows for Pri1, Pri2, Sidearm + MediShot
    def sup_row(idx, prefix, title_var, sub_var, qty_var, tot_var, is_med=False):
        ic_html = (
            '<Image class="SIc Z_healthshot" src="s2r://panorama/images/custom_game/i_healthshot.vsvg" hittest="false" />'
            if is_med else
            ''.join(f'<Image class="SIc S_{w} Z_{w}" src="s2r://panorama/images/custom_game/i_{w}.vsvg" hittest="false" />' for w, _, _ in (RIFLES + MID if idx < 2 else PISTOLS))
        )
        return (
            f'<Panel id="sup_row_{prefix}" class="SRow{" show" if is_med else ""}">'
            f'  <Panel class="SIcBox" hittest="false">{ic_html}</Panel>'
            f'  <Panel class="SMid" hittest="false"><Label class="SNm" text="{{s:{title_var}}}" /><Label class="SSub" text="{{s:{sub_var}}}" /></Panel>'
            f'  <Panel class="Stepper">'
            f'    <Button id="sup_{prefix}_m" class="StBtn"><Label text="-" /></Button>'
            f'    <Label class="StQty" text="{{s:{qty_var}}}" />'
            f'    <Button id="sup_{prefix}_p" class="StBtn"><Label text="+" /></Button>'
            f'  </Panel>'
            f'  <Label class="STot" text="{{s:{tot_var}}}" />'
            f'</Panel>'
        )

    sup_rows = (
        sup_row(0, "p1", "sup_p1_nm", "sup_p1_sub", "sup_p1_qty", "sup_p1_tot") +
        sup_row(1, "p2", "sup_p2_nm", "sup_p2_sub", "sup_p2_qty", "sup_p2_tot") +
        sup_row(2, "ps", "sup_ps_nm", "sup_ps_sub", "sup_ps_qty", "sup_ps_tot") +
        sup_row(3, "med", "sup_med_nm", "sup_med_sub", "sup_med_qty", "sup_med_tot", is_med=True)
    )

    xml = f'''<root><styles><include src="s2r://panorama/styles/custom_game/raid_shop.vcss_c" /></styles>
<Panel class="Screen">
  <Panel id="RaidShopRoot" class="Root TabRif">
    <Button id="shop_dim" class="Dim" />
    <Panel class="Win">
      <Panel class="Hd">
        <Panel class="HdBar" />
        <Label class="Title" text="ARMORY &amp; FIELD SUPPLY" />
        <Label class="Sub" text="PRE-RAID LOADOUT  //  DIRECT SSG BALANCE" />
        <Panel class="HdRight">
          <Panel class="StatBox"><Label class="StatK" text="SSG BALANCE" /><Label class="StatV" text="${{s:shop_bal}}" /></Panel>
          <Panel class="StatBox"><Label class="StatK" text="CART TOTAL" /><Label class="StatV ValAmb" text="${{s:shop_cart}}" /></Panel>
          <Panel class="StatBox"><Label class="StatK" text="REMAINING" /><Label class="StatV ValGrn" text="${{s:shop_rem}}" /></Panel>
          <Button id="shop_close" class="CloseBtn"><Label text="ESC  CLOSE" /></Button>
        </Panel>
      </Panel>
      <Panel class="Main">
        <Panel class="Left">
          <Panel class="Tabs">
            <Button id="tab_rif" class="Tab TabBtnRif"><Label text="RIFLES &amp; SNIPERS  (11)" /></Button>
            <Button id="tab_mid" class="Tab TabBtnMid"><Label text="SMGs &amp; HEAVY  (13)" /></Button>
            <Button id="tab_pis" class="Tab TabBtnPis"><Label text="PISTOLS  (10)" /></Button>
          </Panel>

          <Panel class="CatPane PaneRif">
            <Panel class="SecHead"><Label class="SecT" text="RIFLES &amp; PRECISION" /><Label class="SecSub" text="SELECT UP TO 2 PRIMARIES" /></Panel>
            {grid4_rows(RIFLES, "PRIMARY")}
          </Panel>
          <Panel class="CatPane PaneMid">
            <Panel class="SecHead"><Label class="SecT" text="SMGs, SHOTGUNS &amp; HEAVY" /><Label class="SecSub" text="SELECT UP TO 2 PRIMARIES" /></Panel>
            {grid4_rows(MID, "PRIMARY")}
          </Panel>
          <Panel class="CatPane PanePis">
            <Panel class="SecHead"><Label class="SecT" text="ALL SIDEARMS" /><Label class="SecSub" text="SELECT 1 SIDEARM" /></Panel>
            {grid4_rows(PISTOLS, "SIDEARM")}
          </Panel>

          <Panel class="SubRow">
            <Panel class="SubEq">
              <Panel class="SecHead"><Label class="SecT" text="CS2 ARMOR" /><Label class="SecSub" text="1 ACTIVE" /></Panel>
              {eq_cards}
            </Panel>
            <Panel class="SubPis">
              <Panel class="SecHead"><Label class="SecT" text="QUICK SIDEARMS" /><Label class="SecSub" text="1 SIDEARM" /></Panel>
              {quick_pis_rows()}
            </Panel>
          </Panel>
        </Panel>

        <Panel class="Right">
          <Panel class="SecHead"><Label class="SecT" text="STAGED LOADOUT" /><Label class="SecSub" text="{{s:shop_slots}}" /></Panel>
          <Panel class="SlotGrid">
            <Panel class="SlotRow">
              <Panel class="RSlot"><Label class="RSlotK" text="PRIMARY 01" /><Label class="RSlotV" text="{{s:st_p1}}" /></Panel>
              <Panel class="RSlot RSlotR"><Label class="RSlotK" text="PRIMARY 02" /><Label class="RSlotV" text="{{s:st_p2}}" /></Panel>
            </Panel>
            <Panel class="SlotRow SlotRowB">
              <Panel class="RSlot"><Label class="RSlotK" text="SIDEARM" /><Label class="RSlotV" text="{{s:st_ps}}" /></Panel>
              <Panel class="RSlot RSlotR"><Label class="RSlotK" text="CS2 ARMOR" /><Label class="RSlotV" text="{{s:st_ar}}" /></Panel>
            </Panel>
          </Panel>

          <Panel class="SecHead SecGap"><Label class="SecT" text="AMMO &amp; MEDICAL SUPPLY" /><Label class="SecSub" text="LIVE ADJUST" /></Panel>
          <Panel class="SupList">{sup_rows}</Panel>

          <Panel class="PresetRow">
            <Button id="act_clear" class="PreBtn"><Label text="CLEAR CART" /></Button>
            <Button id="act_maxammo" class="PreBtn"><Label text="MAX AMMO" /></Button>
            <Button id="act_rebuy" class="PreBtn PreBtnR"><Label text="RE-BUY LAST" /></Button>
          </Panel>

          <Label class="ShopMsg" text="{{s:shop_msg}}" />

          <Panel class="Summary">
            <Panel class="SumLine"><Label class="SumLK" text="Weapons &amp; CS2 Armor" /><Label class="SumLV" text="${{s:shop_w_cost}}" /></Panel>
            <Panel class="SumLine"><Label class="SumLK" text="Spare Magazines &amp; MediShots" /><Label class="SumLV" text="${{s:shop_s_cost}}" /></Panel>
            <Panel class="SumLine SumTot"><Label class="SumTotK" text="TOTAL DEPLOYMENT COST" /><Label class="SumTotV" text="${{s:shop_cart}}" /></Panel>
            <Button id="act_confirm" class="ConfirmBtn"><Label text="CONFIRM LOADOUT &amp; SUPPLY" /></Button>
          </Panel>
        </Panel>
      </Panel>
    </Panel>
  </Panel>
</Panel>
</root>'''

    aspect_css = []
    for wid, pct in ASPECT.items():
        h_pct = "58%" if wid in ("glock", "hkp2000", "usp_silencer", "p250", "fiveseven", "tec9", "cz75a", "deagle", "elite", "revolver", "kevlar", "armor_helmet", "healthshot") else "62%"
        aspect_css.append(f".Z_{wid}{{height:{h_pct};width:height-percentage({pct});}}")
        aspect_css.append(f".SRow.W_{wid} .S_{wid}{{visibility:visible;}}")

    css = f'''
.Screen{{width:100%;height:100%;z-index:99999;}}
.Root{{width:100%;height:100%;visibility:collapse;}}
.Root.show{{visibility:visible;}}
.Dim{{width:100%;height:100%;background-color:#050608cc;}}
.Win{{width:1600px;height:900px;horizontal-align:center;vertical-align:center;background-color:#0e1013fa;border:1px solid #282c33;flow-children:down;}}

.Hd{{width:100%;height:58px;background-color:#141619;border-bottom:1px solid #282c33;padding:0px 28px;flow-children:right;}}
.HdBar{{width:4px;height:24px;background-color:#E5A93B;vertical-align:center;margin-right:14px;}}
.Title{{font-size:20px;font-weight:bold;color:#f3f4f6;letter-spacing:2px;vertical-align:center;}}
.Sub{{font-size:11px;font-weight:bold;color:#7e8591;letter-spacing:1.4px;vertical-align:center;margin-left:14px;}}
.HdRight{{horizontal-align:right;vertical-align:center;flow-children:right;}}
.StatBox{{height:36px;background-color:#111316;border:1px solid #282c33;padding:0px 14px;margin-right:8px;vertical-align:center;flow-children:right;}}
.StatK{{font-size:10px;font-weight:bold;color:#7a818c;letter-spacing:1.2px;vertical-align:center;margin-right:8px;}}
.StatV{{font-size:15px;font-weight:bold;color:#eceef0;vertical-align:center;}}
.ValAmb{{color:#E5A93B;}}
.ValGrn{{color:#76C893;}}
.CloseBtn{{height:36px;width:118px;vertical-align:center;background-color:#1c1f24;border:1px solid #353a43;margin-left:6px;}}
.CloseBtn:hover{{background-color:#2c181a;border:1px solid #E05252;}}
.CloseBtn Label{{horizontal-align:center;vertical-align:center;font-size:11px;font-weight:bold;color:#d6dae2;letter-spacing:1.2px;}}
.Root.PreGame .CloseBtn{{visibility:collapse;}}
.Root.LockedIn .ConfirmBtn{{background-color:#2eb872;}}
.Root.LockedIn .ConfirmBtn:hover{{background-color:#2eb872;}}

.Main{{width:100%;height:842px;flow-children:right;}}
.Left{{width:1124px;height:842px;padding:18px 26px 20px 26px;background-color:#0e1013;flow-children:down;}}
.Right{{width:476px;height:842px;padding:18px 22px 20px 22px;background-color:#13161a;border-left:1px solid #262b33;flow-children:down;}}

.Tabs{{width:100%;height:38px;margin-bottom:14px;flow-children:right;}}
.Tab{{height:38px;padding:0px 20px;margin-right:8px;background-color:#16191e;border:1px solid #282d36;}}
.Tab:hover{{background-color:#1e2229;border:1px solid #4a5260;}}
.Tab Label{{horizontal-align:center;vertical-align:center;font-size:12px;font-weight:bold;color:#828996;letter-spacing:1.4px;}}
.Root.TabRif .TabBtnRif,.Root.TabMid .TabBtnMid,.Root.TabPis .TabBtnPis{{background-color:#242016;border:1px solid #E5A93B;}}
.Root.TabRif .TabBtnRif Label,.Root.TabMid .TabBtnMid Label,.Root.TabPis .TabBtnPis Label{{color:#E5A93B;}}

.SecHead{{width:100%;height:26px;border-bottom:1px solid #22262e;margin-bottom:10px;flow-children:right;}}
.SecGap{{margin-top:14px;}}
.SecT{{font-size:11px;font-weight:bold;color:#a0a7b4;letter-spacing:1.6px;vertical-align:center;}}
.SecSub{{font-size:11px;font-weight:bold;color:#6c7380;vertical-align:center;horizontal-align:right;}}

.CatPane{{width:100%;height:500px;flow-children:down;visibility:collapse;}}
.Root.TabRif .PaneRif,.Root.TabMid .PaneMid,.Root.TabPis .PanePis{{visibility:visible;}}

.WRow4{{width:100%;height:106px;margin-bottom:9px;flow-children:right;}}
.WTile{{width:261px;height:106px;margin-right:9px;background-color:#16191e;border:1px solid #262b33;flow-children:none;}}
.WTileLast{{margin-right:0px;}}
.WTile:hover,.QTile:hover,.EqTile:hover{{background-color:#1e222a;border:1px solid #555e6e;}}
.WTile.Sel,.QTile.Sel,.EqTile.Sel{{background-color:#1f1c14;border:1px solid #E5A93B;}}
.WTAccent{{width:3px;height:100%;background-color:#E5A93B;visibility:collapse;}}
.Sel .WTAccent{{visibility:visible;}}

.WTTop{{width:100%;height:24px;padding:7px 11px 0px 11px;flow-children:right;}}
.WTNm{{font-size:13px;font-weight:bold;color:#eceef0;}}
.WTChk{{horizontal-align:right;font-size:10px;font-weight:bold;color:#E5A93B;letter-spacing:1px;visibility:collapse;}}
.Sel .WTChk{{visibility:visible;}}

.WTImgBox{{width:100%;height:56px;y:24px;}}
.WTImg{{horizontal-align:center;vertical-align:center;wash-color:#cfd3da;}}
.Sel .WTImg{{wash-color:#E5A93B;}}

.WTBot{{width:100%;height:24px;vertical-align:bottom;padding:0px 11px 6px 11px;flow-children:right;}}
.WTPr{{font-size:12px;font-weight:bold;color:#828996;}}
.Sel .WTPr{{color:#E5A93B;}}
.WTCat{{horizontal-align:right;font-size:10px;font-weight:bold;color:#5a606b;letter-spacing:1px;}}

/* Bottom Left: CS2 Armor + Quick Sidearms */
.SubRow{{width:100%;height:246px;margin-top:8px;flow-children:right;}}
.SubEq{{width:348px;height:246px;margin-right:16px;flow-children:down;}}
.SubPis{{width:708px;height:246px;flow-children:down;}}
.EqTile{{width:348px;height:98px;margin-bottom:10px;background-color:#16191e;border:1px solid #262b33;flow-children:none;}}
.QRow3{{width:708px;height:98px;margin-bottom:10px;flow-children:right;}}
.QTile{{width:229px;height:98px;margin-right:10px;background-color:#16191e;border:1px solid #262b33;flow-children:none;}}
.QTileLast{{margin-right:0px;}}
.QTile .WTImgBox,.EqTile .WTImgBox{{height:50px;y:22px;}}

/* Right Panel: Staged Loadout + Live Supply Steppers */
.SlotGrid{{width:432px;height:112px;flow-children:down;}}
.SlotRow{{width:432px;height:52px;margin-bottom:8px;flow-children:right;}}
.SlotRowB{{margin-bottom:0px;}}
.RSlot{{width:212px;height:52px;margin-right:8px;background-color:#181b20;border:1px solid #282d36;border-left:3px solid #E5A93B;padding:7px 10px;flow-children:down;}}
.RSlotR{{margin-right:0px;}}
.RSlotK{{font-size:10px;font-weight:bold;color:#7a818c;letter-spacing:1.1px;}}
.RSlotV{{font-size:13px;font-weight:bold;color:#eceef0;margin-top:2px;}}

.SupList{{width:432px;height:316px;flow-children:down;}}
.SRow{{width:432px;height:68px;margin-bottom:9px;background-color:#181b20;border:1px solid #282d36;padding:0px 12px;flow-children:right;visibility:collapse;}}
.SRow.show{{visibility:visible;}}
.SIcBox{{width:56px;height:40px;vertical-align:center;background-color:#111317;border:1px solid #232830;margin-right:12px;}}
.SIc{{horizontal-align:center;vertical-align:center;wash-color:#d4d8df;visibility:collapse;}}
.SRow .Z_healthshot{{visibility:visible;height:68%;width:height-percentage(137.50%);}}
.SMid{{width:162px;vertical-align:center;flow-children:down;}}
.SNm{{font-size:13px;font-weight:bold;color:#eceef0;}}
.SSub{{font-size:10px;color:#7a818c;margin-top:2px;}}
.Stepper{{width:128px;height:32px;vertical-align:center;flow-children:right;}}
.StBtn{{width:30px;height:30px;background-color:#22262e;border:1px solid #383e48;vertical-align:center;}}
.StBtn:hover{{background-color:#2e3440;border:1px solid #E5A93B;}}
.StBtn Label{{horizontal-align:center;vertical-align:center;font-size:16px;font-weight:bold;color:#eceef0;}}
.StQty{{width:68px;text-align:center;vertical-align:center;font-size:12px;font-weight:bold;color:#E5A93B;}}
.STot{{horizontal-align:right;vertical-align:center;font-size:12px;font-weight:bold;color:#76C893;}}

.PresetRow{{width:432px;height:36px;margin-top:8px;flow-children:right;}}
.PreBtn{{width:138px;height:36px;margin-right:9px;background-color:#181b20;border:1px solid #2d323c;}}
.PreBtnR{{margin-right:0px;}}
.PreBtn:hover{{background-color:#222730;border:1px solid #E5A93B;}}
.PreBtn Label{{horizontal-align:center;vertical-align:center;font-size:11px;font-weight:bold;color:#a0a7b4;letter-spacing:1.1px;}}

.ShopMsg{{width:432px;height:24px;margin-top:12px;font-size:12px;font-weight:bold;color:#E5A93B;}}

.Summary{{width:432px;margin-top:78px;border-top:1px solid #282d36;padding-top:14px;flow-children:down;}}
.SumLine{{width:100%;height:22px;margin-bottom:4px;flow-children:right;}}
.SumLK{{font-size:12px;color:#828996;}}
.SumLV{{font-size:12px;font-weight:bold;color:#cfd3da;horizontal-align:right;}}
.SumTot{{height:28px;margin-top:6px;margin-bottom:12px;}}
.SumTotK{{font-size:15px;font-weight:bold;color:#eceef0;vertical-align:center;}}
.SumTotV{{font-size:18px;font-weight:bold;color:#E5A93B;horizontal-align:right;vertical-align:center;}}
.ConfirmBtn{{width:432px;height:50px;background-color:#E5A93B;}}
.ConfirmBtn:hover{{background-color:#f2be54;}}
.ConfirmBtn Label{{horizontal-align:center;vertical-align:center;font-size:14px;font-weight:bold;color:#111214;letter-spacing:1.8px;}}
''' + "\n".join(aspect_css) + "\n"

    check_panorama_safe("raid_shop", xml, css)
    (WC_C / "panorama/layout/custom_game/raid_shop.xml").write_text(xml, encoding="utf-8")
    (WC_C / "panorama/styles/custom_game/raid_shop.css").write_text(css, encoding="utf-8")


# ==============================================================================
# 3. OPERATOR SELECT (raid_operator_select.xml / raid_operator_select.css + p_dwolf.vtex)
#    Exact Delta Force IMG_0772 layout in English — 4 implemented operators only,
#    NO ability button, green Deployed bar, CONFIRM CTA
# ==============================================================================
def generate_operator_select():
    # Stage AM_Kai_g_01.png -> p_dwolf.png + p_dwolf.vtex
    shutil.copy2(DWOLF_PNG, WC_C / "panorama/images/custom_game/p_dwolf.png")
    vtex = '''<!-- dmx encoding keyvalues2_noids 1 format vtex 1 -->
"CDmeVtex"
{
\t"m_inputTextureArray" "element_array"
\t[
\t\t"CDmeInputTexture"
\t\t{
\t\t\t"m_name" "string" "SheetTexture"
\t\t\t"m_fileName" "string" "panorama\\\\images\\\\custom_game\\\\p_dwolf.png"
\t\t\t"m_colorSpace" "string" "srgb"
\t\t\t"m_typeString" "string" "2D"
\t\t\t"m_imageProcessorArray" "element_array"
\t\t\t[
\t\t\t]
\t\t}
\t]
\t"m_outputTypeString" "string" "2D"
\t"m_outputFormat" "string" "RGBA8888"
\t"m_outputClearColor" "vector4" "0 0 0 0"
\t"m_nOutputMinDimension" "int" "0"
\t"m_nOutputMaxDimension" "int" "0"
\t"m_textureOutputChannelArray" "element_array"
\t[
\t\t"CDmeTextureOutputChannel"
\t\t{
\t\t\t"m_inputTextureArray" "string_array"
\t\t\t[
\t\t\t\t"SheetTexture"
\t\t\t]
\t\t\t"m_srcChannels" "string" "rgba"
\t\t\t"m_dstChannels" "string" "rgba"
\t\t\t"m_mipAlgorithm" "CDmeImageProcessor"
\t\t\t{
\t\t\t\t"m_algorithm" "string" ""
\t\t\t\t"m_stringArg" "string" ""
\t\t\t\t"m_vFloat4Arg" "vector4" "0 0 0 0"
\t\t\t}
\t\t\t"m_outputColorSpace" "string" "srgb"
\t\t}
\t]
\t"m_vClamp" "vector3" "1 1 1"
\t"m_bNoLod" "bool" "1"
}
'''
    (WC_C / "panorama/images/custom_game/p_dwolf.vtex").write_text(vtex, encoding="utf-8")

    # Operator IDs match DeltaOps OperatorId enum: 1=D-Wolf, 2=Stinger, 3=Luna, 4=Vyron
    xml = '''<root><styles><include src="s2r://panorama/styles/custom_game/raid_operator_select.vcss_c" /></styles>
<Panel class="Screen">
  <Panel id="OpSelRoot" class="Root Sel1">
    <Panel class="Bg" />
    <Panel class="Stage">
      <Panel class="WallScreen" hittest="false" />
      <Panel class="TopLeft" hittest="false">
        <Panel class="CdBox">
          <Panel class="Cb TL" /><Panel class="Cb TR" /><Panel class="Cb BL" /><Panel class="Cb BR" />
          <Label class="CdNum" text="{s:op_cd}" />
        </Panel>
        <Label class="TopTitle" text="Select Operator" />
      </Panel>

      <Panel class="HeroWrap" hittest="false">
        <Panel class="HeroImg Hero1" />
        <Panel class="HeroImg Hero2" />
        <Panel class="HeroImg Hero3" />
        <Panel class="HeroImg Hero4" />
        <Panel class="HeroShade" />
        <Panel class="NameTag">
          <Panel class="NtRow">
            <Image class="NtIc IcAssault" src="s2r://panorama/images/custom_game/cls_2.vtex" />
            <Image class="NtIc IcSupport" src="s2r://panorama/images/custom_game/cls_3.vtex" />
            <Image class="NtIc IcRecon" src="s2r://panorama/images/custom_game/cls_1.vtex" />
            <Label class="NtPlayer" text="{s:op_player}" />
          </Panel>
          <Label class="NtSub" text="{s:op_sub}" />
        </Panel>
      </Panel>

      <Panel class="Dock">
        <Panel class="Groups">
          <Panel class="Grp">
            <Panel class="GrpHead">
              <Image class="GrpIc" src="s2r://panorama/images/custom_game/cls_2.vtex" />
              <Label class="GrpLbl" text="Assault" />
            </Panel>
            <Panel class="GrpTiles">
              <Button id="op_1" class="OpTile OpTile1">
                <Panel class="TilePor Por1" hittest="false" />
                <Panel class="TileShade" hittest="false" />
                <Label class="DepBadge" text="Deployed" hittest="false" />
                <Label class="TileNm" text="D-Wolf" hittest="false" />
              </Button>
              <Button id="op_4" class="OpTile OpTile4 OpTileLast">
                <Panel class="TilePor Por4" hittest="false" />
                <Panel class="TileShade" hittest="false" />
                <Label class="DepBadge" text="Deployed" hittest="false" />
                <Label class="TileNm" text="Vyron" hittest="false" />
              </Button>
            </Panel>
          </Panel>

          <Panel class="Grp">
            <Panel class="GrpHead">
              <Image class="GrpIc" src="s2r://panorama/images/custom_game/cls_3.vtex" />
              <Label class="GrpLbl" text="Support" />
            </Panel>
            <Panel class="GrpTiles">
              <Button id="op_2" class="OpTile OpTile2 OpTileLast">
                <Panel class="TilePor Por2" hittest="false" />
                <Panel class="TileShade" hittest="false" />
                <Label class="DepBadge" text="Deployed" hittest="false" />
                <Label class="TileNm" text="Stinger" hittest="false" />
              </Button>
            </Panel>
          </Panel>

          <Panel class="Grp GrpLast">
            <Panel class="GrpHead">
              <Image class="GrpIc" src="s2r://panorama/images/custom_game/cls_1.vtex" />
              <Label class="GrpLbl" text="Recon" />
            </Panel>
            <Panel class="GrpTiles">
              <Button id="op_3" class="OpTile OpTile3 OpTileLast">
                <Panel class="TilePor Por3" hittest="false" />
                <Panel class="TileShade" hittest="false" />
                <Label class="DepBadge" text="Deployed" hittest="false" />
                <Label class="TileNm" text="Luna" hittest="false" />
              </Button>
            </Panel>
          </Panel>
        </Panel>

        <Button id="op_confirm" class="ConfirmBtn"><Label text="CONFIRM" /></Button>
      </Panel>
    </Panel>
  </Panel>
</Panel>
</root>'''

    css = '''
.Screen{width:100%;height:100%;z-index:99999;}
.Root{width:100%;height:100%;visibility:collapse;}
.Root.show{visibility:visible;}
.Bg{width:100%;height:100%;background-color:#0b0e12f2;}
.Stage{width:1600px;height:900px;horizontal-align:center;vertical-align:center;flow-children:none;}

.WallScreen{x:130px;y:96px;width:1340px;height:446px;background-color:#152e38;border:1px solid #76C89344;}

.TopLeft{x:54px;y:24px;height:64px;flow-children:right;}
.CdBox{width:64px;height:64px;flow-children:none;margin-right:18px;}
.CdNum{horizontal-align:center;vertical-align:center;font-size:40px;font-weight:bold;color:#E5A93B;}
.Cb{width:8px;height:8px;}
.TL{horizontal-align:left;vertical-align:top;border-top:2px solid #9ea5b2;border-left:2px solid #9ea5b2;}
.TR{horizontal-align:right;vertical-align:top;border-top:2px solid #9ea5b2;border-right-width:2px;border-right-color:#9ea5b2;border-style:solid;}
.BL{horizontal-align:left;vertical-align:bottom;border-bottom:2px solid #9ea5b2;border-left:2px solid #9ea5b2;}
.BR{horizontal-align:right;vertical-align:bottom;border-bottom:2px solid #9ea5b2;border-right-width:2px;border-right-color:#9ea5b2;border-style:solid;}
.TopTitle{vertical-align:center;font-size:22px;font-weight:bold;color:#eef1f4;letter-spacing:1.6px;}

.HeroWrap{x:560px;y:106px;width:480px;height:470px;flow-children:none;}
.HeroImg{width:460px;height:460px;horizontal-align:center;vertical-align:top;background-size:contain;background-position:50% 0%;visibility:collapse;}
.Hero1{background-image:url("s2r://panorama/images/custom_game/p_dwolf.vtex");}
.Hero2{background-image:url("s2r://panorama/images/custom_game/p_1.vtex");}
.Hero3{background-image:url("s2r://panorama/images/custom_game/p_2.vtex");}
.Hero4{background-image:url("s2r://panorama/images/custom_game/p_3.vtex");}
.Root.Sel1 .Hero1,.Root.Sel2 .Hero2,.Root.Sel3 .Hero3,.Root.Sel4 .Hero4{visibility:visible;}

.HeroShade{width:480px;height:96px;vertical-align:bottom;background-color:#0b0e12d8;}
.NameTag{width:480px;height:74px;vertical-align:bottom;padding-top:10px;flow-children:down;}
.NtRow{horizontal-align:center;height:28px;flow-children:right;}
.NtIc{width:18px;height:18px;vertical-align:center;margin-right:8px;visibility:collapse;}
.Root.Sel1 .IcAssault,.Root.Sel4 .IcAssault,.Root.Sel2 .IcSupport,.Root.Sel3 .IcRecon{visibility:visible;}
.NtPlayer{font-size:18px;font-weight:bold;color:#f3f4f6;vertical-align:center;}
.NtSub{horizontal-align:center;font-size:13px;font-weight:bold;color:#cfd6de;letter-spacing:1.2px;margin-top:3px;}

.Dock{x:130px;y:648px;width:1340px;height:184px;flow-children:right;}
.Groups{height:184px;vertical-align:bottom;flow-children:right;}
.Grp{height:184px;margin-right:48px;flow-children:down;}
.GrpLast{margin-right:0px;}
.GrpHead{width:100%;height:30px;border-bottom:1px solid #ffffff38;margin-bottom:12px;flow-children:right;}
.GrpIc{width:16px;height:16px;vertical-align:center;margin-right:8px;}
.GrpLbl{font-size:14px;font-weight:bold;color:#e8edf2;letter-spacing:1.2px;vertical-align:center;}
.GrpTiles{height:130px;flow-children:right;}

.OpTile{width:124px;height:124px;margin-right:10px;background-color:#15181d;border:1px solid #ffffff38;flow-children:none;}
.OpTileLast{margin-right:0px;}
.OpTile:hover{border:2px solid #E5A93B;}
.Root.Sel1 .OpTile1,.Root.Sel2 .OpTile2,.Root.Sel3 .OpTile3,.Root.Sel4 .OpTile4{border:2px solid #ffffff;}
.TilePor{width:100%;height:100%;background-size:cover;background-position:50% 0%;}
.Por1{background-image:url("s2r://panorama/images/custom_game/p_dwolf.vtex");}
.Por2{background-image:url("s2r://panorama/images/custom_game/p_1.vtex");}
.Por3{background-image:url("s2r://panorama/images/custom_game/p_2.vtex");}
.Por4{background-image:url("s2r://panorama/images/custom_game/p_3.vtex");}
.TileShade{width:100%;height:34px;vertical-align:bottom;background-color:#080a0ecc;}
.TileNm{x:8px;vertical-align:bottom;margin-bottom:6px;font-size:13px;font-weight:bold;color:#f3f4f6;}
.DepBadge{width:100%;height:24px;background-color:#2eb872;color:#ffffff;font-size:11px;font-weight:bold;text-align:center;padding-top:4px;letter-spacing:1px;visibility:collapse;}
.Root.Sel1 .OpTile1 .DepBadge,.Root.Sel2 .OpTile2 .DepBadge,.Root.Sel3 .OpTile3 .DepBadge,.Root.Sel4 .OpTile4 .DepBadge{visibility:visible;}

.ConfirmBtn{horizontal-align:right;vertical-align:bottom;margin-bottom:12px;width:248px;height:54px;background-color:#2eb872;}
.ConfirmBtn:hover{background-color:#3ad685;}
.ConfirmBtn Label{horizontal-align:center;vertical-align:center;font-size:16px;font-weight:bold;color:#08140d;letter-spacing:2px;}
'''

    check_panorama_safe("raid_operator_select", xml, css)
    (WC_C / "panorama/layout/custom_game/raid_operator_select.xml").write_text(xml, encoding="utf-8")
    (WC_C / "panorama/styles/custom_game/raid_operator_select.css").write_text(css, encoding="utf-8")


# ==============================================================================
# 4. SPECTATOR SQUAD / DUO LOBBY UI (raid_lobby.xml / raid_lobby.css)
#    Obsidian & Amber theme — choose solo/duo squads while in Spectator before
#    Operator Select and Armory Loadout prep.
# ==============================================================================
def generate_raid_lobby():
    player_rows = []
    for i in range(12):
        player_rows.append(
            f'<Panel id="lob_r_{i}" class="PRow">'
            f'<Panel class="PRowBar" hittest="false" />'
            f'<Label class="PName" text="{{s:lob_p{i}_name}}" hittest="false" />'
            f'<Label class="PSq" text="{{s:lob_p{i}_sq}}" hittest="false" />'
            f'<Label class="PSt" text="{{s:lob_p{i}_st}}" hittest="false" />'
            f'<Button id="lob_inv_{i}" class="PActBtn"><Label text="{{s:lob_p{i}_act}}" hittest="false" /></Button>'
            f'</Panel>'
        )
    rows_xml = "".join(player_rows)

    xml = f'''<root><styles><include src="s2r://panorama/styles/custom_game/raid_lobby.vcss_c" /></styles>
<Panel class="Screen">
  <Panel id="RaidLobbyRoot" class="Root">
    <Button id="lob_dim" class="Dim" />
    <Panel class="Win">
      <Panel class="Hd">
        <Panel class="HdBar" />
        <Label class="Title" text="SPACEPORT EXTRACTION // SQUAD LOBBY" />
        <Label class="Sub" text="{{s:lob_phase}}" />
        <Panel class="HdRight">
          <Label class="TimerPill" text="{{s:lob_timer}}" />
          <Label class="ReadyPill" text="{{s:lob_ready_cnt}}" />
        </Panel>
      </Panel>

      <Panel id="lob_inv_banner" class="InvBanner">
        <Panel class="InvDot" />
        <Label class="InvMsg" text="{{s:lob_inv_msg}}" />
        <Panel class="InvBtns">
          <Button id="lob_inv_accept" class="InvAcc"><Label text="ACCEPT DUO" hittest="false" /></Button>
          <Button id="lob_inv_decline" class="InvDec"><Label text="DECLINE" hittest="false" /></Button>
        </Panel>
      </Panel>

      <Panel class="FlowStrip">
        <Label class="StepActive" text="1. SQUADS (SPECTATOR)" />
        <Label class="StepSep" text="&gt;" />
        <Label class="StepIdle" text="2. OPERATOR SELECT" />
        <Label class="StepSep" text="&gt;" />
        <Label class="StepIdle" text="3. ARMORY LOADOUT" />
        <Label class="StepSep" text="&gt;" />
        <Label class="StepIdle" text="4. DEPLOY TO SPACEPORT" />
      </Panel>

      <Panel class="Body">
        <Panel class="ColLeft">
          <Panel class="SecHd">
            <Label class="SecTitle" text="PLAYERS IN SPECTATOR LOBBY" />
            <Label class="SecHint" text="DUO MAX 2 PER SQUAD" />
          </Panel>
          <Panel class="PList">
            {rows_xml}
          </Panel>
        </Panel>

        <Panel class="ColRight">
          <Panel class="SquadCard">
            <Panel class="SecHd">
              <Label class="SecTitle" text="{{s:lob_my_sq}}" />
              <Label class="SecTag" text="{{s:lob_my_mode}}" />
            </Panel>
            <Panel class="MemSlot">
              <Label class="MemLbl" text="SLOT 1 (YOU)" />
              <Label class="MemName" text="{{s:lob_m1_name}}" />
              <Label class="MemSt" text="{{s:lob_m1_st}}" />
            </Panel>
            <Panel class="MemSlot MemSlot2">
              <Label class="MemLbl" text="SLOT 2 (PARTNER)" />
              <Label class="MemName" text="{{s:lob_m2_name}}" />
              <Label class="MemSt" text="{{s:lob_m2_st}}" />
            </Panel>
            <Panel class="SqBtnRow">
              <Button id="lob_solo" class="SqBtn"><Label text="GO SOLO" hittest="false" /></Button>
              <Button id="lob_leave" class="SqBtn SqBtnDanger"><Label text="LEAVE DUO" hittest="false" /></Button>
            </Panel>
          </Panel>

          <Panel class="RosterCard">
            <Label class="SecTitle" text="FORMED SQUADS" />
            <Label class="RosterTxt" text="{{s:lob_teams}}" />
          </Panel>

          <Panel class="WalletBar">
            <Label class="WalletLbl" text="SSG WALLET" />
            <Label class="WalletTag" text="{{s:lob_ssg_tag}}" />
            <Label class="WalletVal" text="{{s:lob_ssg}}" />
            <Button id="lob_link_open" class="WalletLinkBtn"><Label text="LINK SSG" hittest="false" /></Button>
          </Panel>

          <Button id="lob_ready" class="ReadyBtn">
            <Label text="{{s:lob_ready_btn}}" hittest="false" />
          </Button>
          <Button id="lob_start_now" class="StartBtn">
            <Label text="ADVANCE TO OPERATOR &amp; LOADOUT NOW" hittest="false" />
          </Button>
          <Label class="FootHint" text="{{s:lob_hint}}" />
        </Panel>
      </Panel>
    </Panel>

    <Panel id="lob_link_gate" class="LinkGate">
      <Panel class="LinkCard">
        <Panel class="LinkTopBar" />
        <Panel class="LinkBody">
          <Panel class="LinkHd">
            <Panel class="HdBar" />
            <Label class="LinkTitle" text="SSG WALLET // LINK YOUR ACCOUNT" />
            <Label class="LinkPill" text="{{s:lnk_status}}" />
          </Panel>
          <Label class="LinkSub" text="{{s:lnk_sub}}" />

          <Panel class="LinkStep">
            <Label class="LinkStepK" text="STEP 1  //  OPEN IN YOUR BROWSER" />
            <Label class="LinkUrl" text="{{s:lnk_url}}" />
          </Panel>

          <Panel class="LinkStep LinkStepCode">
            <Label class="LinkStepK" text="STEP 2  //  APPROVE THIS LINK CODE" />
            <Label class="LinkCode" text="{{s:lnk_code}}" />
          </Panel>

          <Panel class="LinkActions">
            <Button id="lnk_poll" class="LinkBtnPri LinkLiveOnly"><Label text="CHECK LINK STATUS" hittest="false" /></Button>
            <Button id="lnk_new" class="LinkBtnSec LinkLiveOnly"><Label text="NEW CODE" hittest="false" /></Button>
            <Button id="lnk_local_ok" class="LinkBtnPri LinkLocalOnly"><Label text="ENTER LOBBY (LOCAL $16,000 WALLET)" hittest="false" /></Button>
          </Panel>
          <Label class="LinkFoot" text="{{s:lnk_foot}}" />
        </Panel>
      </Panel>
    </Panel>
  </Panel>
</Panel>
</root>'''

    css = '''.Screen{width:100%;height:100%;z-index:99999;}
.Root{width:100%;height:100%;visibility:collapse;}
.Root.Open{visibility:visible;}
.Dim{width:100%;height:100%;background-color:#06080cd8;}
.Win{width:1320px;height:780px;horizontal-align:center;vertical-align:center;background-color:#0d0f13;border:1px solid #2b313c;flow-children:down;}

.Hd{width:100%;height:60px;background-color:#131720;border-bottom:1px solid #262c36;flow-children:right;}
.HdBar{width:5px;height:100%;background-color:#E5A93B;margin-right:16px;}
.Title{vertical-align:center;font-size:20px;font-weight:bold;color:#f3f5f8;letter-spacing:1.5px;margin-right:18px;}
.Sub{vertical-align:center;font-size:12px;font-weight:bold;color:#E5A93B;letter-spacing:1.2px;}
.HdRight{width:fill-parent-flow(1.0);height:100%;flow-children:right;horizontal-align:right;padding-right:16px;}
.TimerPill{vertical-align:center;padding:5px 12px;background-color:#1c222d;border:1px solid #353f52;color:#E5A93B;font-size:13px;font-weight:bold;margin-right:10px;horizontal-align:right;}
.ReadyPill{vertical-align:center;padding:5px 12px;background-color:#14281f;border:1px solid #2eb872;color:#6ef0ae;font-size:13px;font-weight:bold;margin-right:12px;}
.CloseBtn{vertical-align:center;width:72px;height:32px;background-color:#1e2430;border:1px solid #384254;}
.CloseBtn:hover{background-color:#2c3546;}
.CloseBtn Label{horizontal-align:center;vertical-align:center;font-size:12px;font-weight:bold;color:#d6dce6;}

.InvBanner{width:100%;height:50px;background-color:#261e0e;border-bottom:1px solid #E5A93B;padding-left:20px;padding-right:20px;flow-children:right;visibility:collapse;}
.Root.HasInv .InvBanner{visibility:visible;}
.InvDot{width:10px;height:10px;border-radius:5px;background-color:#E5A93B;vertical-align:center;margin-right:12px;}
.InvMsg{vertical-align:center;font-size:14px;font-weight:bold;color:#ffdf99;width:fill-parent-flow(1.0);}
.InvBtns{height:100%;flow-children:right;}
.InvAcc{vertical-align:center;width:128px;height:32px;background-color:#2eb872;margin-right:8px;}
.InvAcc:hover{background-color:#3ad685;}
.InvAcc Label{horizontal-align:center;vertical-align:center;font-size:12px;font-weight:bold;color:#06140c;}
.InvDec{vertical-align:center;width:96px;height:32px;background-color:#3a1d20;border:1px solid #8a353b;}
.InvDec:hover{background-color:#52272c;}
.InvDec Label{horizontal-align:center;vertical-align:center;font-size:12px;font-weight:bold;color:#f5b8bd;}

.FlowStrip{width:100%;height:34px;background-color:#10131a;border-bottom:1px solid #20252f;padding-left:20px;flow-children:right;}
.StepActive{vertical-align:center;font-size:11px;font-weight:bold;color:#E5A93B;letter-spacing:1.2px;}
.StepIdle{vertical-align:center;font-size:11px;font-weight:bold;color:#667084;letter-spacing:1.1px;}
.StepSep{vertical-align:center;font-size:11px;font-weight:bold;color:#3d4656;margin-left:12px;margin-right:12px;}

.Body{width:100%;height:fill-parent-flow(1.0);padding:18px;flow-children:right;}
.ColLeft{width:760px;height:100%;background-color:#12161e;border:1px solid #242a35;padding:14px;margin-right:16px;flow-children:down;}
.ColRight{width:fill-parent-flow(1.0);height:100%;flow-children:down;}

.SecHd{width:100%;height:26px;margin-bottom:10px;flow-children:right;}
.SecTitle{vertical-align:center;font-size:13px;font-weight:bold;color:#cfd6e3;letter-spacing:1.3px;width:fill-parent-flow(1.0);}
.SecHint{vertical-align:center;font-size:11px;font-weight:bold;color:#7e8a9e;}
.SecTag{vertical-align:center;font-size:11px;font-weight:bold;color:#E5A93B;padding:2px 8px;background-color:#261f12;border:1px solid #5c4720;}

.PList{width:100%;height:fill-parent-flow(1.0);flow-children:down;}
.PRow{width:100%;height:44px;margin-bottom:6px;background-color:#171c26;border:1px solid #252c38;flow-children:right;visibility:collapse;}
.PRow.Show{visibility:visible;}
.PRow.Me{border:1px solid #E5A93B;background-color:#1d1b16;}
.PRow.Mate{border:1px solid #2eb872;background-color:#122019;}
.PRowBar{width:4px;height:100%;background-color:#3a4354;margin-right:12px;}
.PRow.Me .PRowBar{background-color:#E5A93B;}
.PRow.Mate .PRowBar{background-color:#2eb872;}
.PRow.Ready .PRowBar{background-color:#2eb872;}
.PName{vertical-align:center;width:270px;font-size:14px;font-weight:bold;color:#eef2f7;}
.PSq{vertical-align:center;width:140px;font-size:12px;font-weight:bold;color:#E5A93B;}
.PSt{vertical-align:center;width:120px;font-size:12px;font-weight:bold;color:#8fa0b8;}
.PRow.Ready .PSt{color:#6ef0ae;}
.PActBtn{vertical-align:center;width:154px;height:30px;margin-right:10px;background-color:#232b3a;border:1px solid #44536d;visibility:collapse;}
.PRow.CanInv .PActBtn{visibility:visible;}
.PActBtn:hover{background-color:#E5A93B;border:1px solid #ffcf70;}
.PActBtn Label{horizontal-align:center;vertical-align:center;font-size:11px;font-weight:bold;color:#e6ecf5;}
.PActBtn:hover Label{color:#120d05;}

.SquadCard{width:100%;background-color:#12161e;border:1px solid #252c38;padding:14px;margin-bottom:12px;flow-children:down;}
.MemSlot{width:100%;height:50px;background-color:#181d27;border:1px solid #2a3242;padding-left:12px;padding-right:12px;margin-bottom:8px;flow-children:right;}
.MemSlot2{margin-bottom:12px;}
.MemLbl{vertical-align:center;width:125px;font-size:11px;font-weight:bold;color:#7e8a9e;}
.MemName{vertical-align:center;width:fill-parent-flow(1.0);font-size:14px;font-weight:bold;color:#f0f4f8;}
.MemSt{vertical-align:center;font-size:11px;font-weight:bold;color:#E5A93B;}
.SqBtnRow{width:100%;height:36px;flow-children:right;}
.SqBtn{width:fill-parent-flow(1.0);height:36px;background-color:#1c2330;border:1px solid #354156;margin-right:8px;}
.SqBtn:hover{background-color:#283347;border:1px solid #E5A93B;}
.SqBtnDanger{margin-right:0px;background-color:#261619;border:1px solid #633138;}
.SqBtnDanger:hover{background-color:#3d1f24;border:1px solid #e05252;}
.SqBtn Label{horizontal-align:center;vertical-align:center;font-size:12px;font-weight:bold;color:#dfe5ef;}

.RosterCard{width:100%;height:150px;background-color:#12161e;border:1px solid #252c38;padding:14px;margin-bottom:12px;flow-children:down;}
.RosterTxt{margin-top:8px;font-size:12px;color:#b4bfd0;width:100%;}

.WalletBar{width:100%;height:42px;background-color:#151a23;border:1px solid #2a3342;padding-left:14px;padding-right:10px;margin-bottom:12px;flow-children:right;}
.WalletLbl{vertical-align:center;font-size:11px;font-weight:bold;color:#8491a6;letter-spacing:1.2px;margin-right:10px;}
.WalletTag{vertical-align:center;font-size:10px;font-weight:bold;color:#6ef0ae;background-color:#14281f;border:1px solid #2eb872;padding:2px 7px;margin-right:10px;}
.WalletVal{vertical-align:center;font-size:15px;font-weight:bold;color:#E5A93B;width:fill-parent-flow(1.0);text-align:right;margin-right:8px;}
.WalletLinkBtn{vertical-align:center;height:26px;padding:0px 10px;background-color:#262115;border:1px solid #E5A93B;}
.WalletLinkBtn:hover{background-color:#3a3019;}
.WalletLinkBtn Label{horizontal-align:center;vertical-align:center;font-size:10px;font-weight:bold;color:#E5A93B;letter-spacing:1px;}
.Root.SsgLinked .WalletLinkBtn{visibility:collapse;}

.LinkGate{width:100%;height:100%;background-color:#05070cf2;visibility:collapse;}
.Root.NeedLink .LinkGate{visibility:visible;}
.LinkCard{width:760px;height:520px;horizontal-align:center;vertical-align:center;background-color:#0f1218;border:1px solid #353e4f;flow-children:down;}
.LinkTopBar{width:100%;height:4px;background-color:#E5A93B;}
.LinkBody{width:100%;height:fill-parent-flow(1.0);padding:26px 32px;flow-children:down;}
.LinkHd{width:100%;height:34px;flow-children:right;margin-bottom:10px;}
.LinkTitle{vertical-align:center;font-size:20px;font-weight:bold;color:#f3f5f8;letter-spacing:1.5px;width:fill-parent-flow(1.0);}
.LinkPill{vertical-align:center;padding:4px 12px;background-color:#261f12;border:1px solid #E5A93B;color:#E5A93B;font-size:11px;font-weight:bold;letter-spacing:1.2px;}
.LinkSub{width:100%;font-size:13px;color:#a8b3c4;margin-bottom:22px;}
.LinkStep{width:100%;background-color:#151922;border:1px solid #262e3d;padding:16px 20px;margin-bottom:14px;flow-children:down;}
.LinkStepCode{background-color:#191610;border:1px solid #E5A93B88;padding:20px;}
.LinkStepK{font-size:11px;font-weight:bold;color:#828ea3;letter-spacing:1.3px;margin-bottom:8px;}
.LinkUrl{font-size:16px;font-weight:bold;color:#7ec0ff;}
.LinkCode{width:100%;text-align:center;font-size:30px;font-weight:bold;color:#E5A93B;letter-spacing:3px;margin-top:4px;}
.LinkActions{width:100%;height:48px;margin-top:14px;flow-children:right;}
.LinkBtnPri{width:fill-parent-flow(1.0);height:48px;background-color:#E5A93B;margin-right:10px;}
.LinkBtnPri:hover{background-color:#f4be55;}
.LinkBtnPri Label{horizontal-align:center;vertical-align:center;font-size:14px;font-weight:bold;color:#0e0b05;letter-spacing:1.6px;}
.LinkBtnSec{width:180px;height:48px;background-color:#1b212e;border:1px solid #3c485e;}
.LinkBtnSec:hover{background-color:#263042;border:1px solid #E5A93B;}
.LinkBtnSec Label{horizontal-align:center;vertical-align:center;font-size:13px;font-weight:bold;color:#dfe5ef;letter-spacing:1.2px;}
.LinkLiveOnly{visibility:collapse;}
.LinkLocalOnly{visibility:collapse;margin-right:0px;}
.Root.LinkLive .LinkLiveOnly{visibility:visible;}
.Root.LinkLocal .LinkLocalOnly{visibility:visible;}
.LinkFoot{width:100%;text-align:center;font-size:11px;color:#7a869b;margin-top:16px;}

.ReadyBtn{width:100%;height:54px;background-color:#E5A93B;margin-bottom:8px;}
.ReadyBtn:hover{background-color:#f4be55;}
.Root.IsReady .ReadyBtn{background-color:#2eb872;}
.Root.IsReady .ReadyBtn:hover{background-color:#3cd486;}
.ReadyBtn Label{horizontal-align:center;vertical-align:center;font-size:15px;font-weight:bold;color:#0e0b05;letter-spacing:1.8px;}

.StartBtn{width:100%;height:36px;background-color:#1c2330;border:1px solid #3c4a62;margin-bottom:8px;}
.StartBtn:hover{background-color:#29344a;border:1px solid #E5A93B;}
.StartBtn Label{horizontal-align:center;vertical-align:center;font-size:12px;font-weight:bold;color:#d6deeb;letter-spacing:1px;}

.FootHint{font-size:11px;color:#7a869b;width:100%;text-align:center;}
'''

    check_panorama_safe("raid_lobby", xml, css)
    (WC_C / "panorama/layout/custom_game/raid_lobby.xml").write_text(xml, encoding="utf-8")
    (WC_C / "panorama/styles/custom_game/raid_lobby.css").write_text(css, encoding="utf-8")


if __name__ == "__main__":
    generate_raid_inventory()
    generate_raid_shop()
    generate_operator_select()
    generate_raid_lobby()

    targets = [
        WC_C / "panorama/images/custom_game/p_dwolf.vtex",
        WC_C / "panorama/styles/custom_game/raid_inventory.css",
        WC_C / "panorama/layout/custom_game/raid_inventory.xml",
        WC_C / "panorama/styles/custom_game/raid_shop.css",
        WC_C / "panorama/layout/custom_game/raid_shop.xml",
        WC_C / "panorama/styles/custom_game/raid_operator_select.css",
        WC_C / "panorama/layout/custom_game/raid_operator_select.xml",
        WC_C / "panorama/styles/custom_game/raid_lobby.css",
        WC_C / "panorama/layout/custom_game/raid_lobby.xml",
    ]

    for t in targets:
        print("Compiling", t.name, "...", flush=True)
        rc = subprocess.run(
            [str(EXE), "-i", str(t), "-game", str(WC_G), "-nop4", "-outroot", str(W / "game")],
            cwd=W, env=env, capture_output=True, text=True, timeout=180,
        )
        if rc.returncode != 0:
            print("COMPILE FAILED:", t.name)
            print(rc.stdout[-1500:])
            print(rc.stderr[-1500:])
            sys.exit(rc.returncode)

    pack_map = {}
    for p in sorted(WC_G.rglob("*_c")):
        if p.is_file():
            rel = p.relative_to(WC_G).as_posix().lower()
            pack_map[rel] = str(p)
            print(f"  STAGED UI {rel} ({p.stat().st_size:,} bytes)", flush=True)

    lever_dir = R / "lever_compiled"
    if lever_dir.exists():
        for p in sorted(lever_dir.rglob("*_c")):
            if p.is_file():
                rel = p.relative_to(lever_dir).as_posix().lower()
                pack_map[rel] = str(p)
                print(f"  STAGED LEVER {rel} ({p.stat().st_size:,} bytes)", flush=True)

    srv_vpk = Path(r"F:\dfcs\cs2-spaceport-private\latest-20261104") / f"{MAP_NAME}.vpk"
    out_vpk = R / "out" / f"{MAP_NAME}_obsidian_ui.vpk"
    out_vpk.parent.mkdir(parents=True, exist_ok=True)

    man_p = W / "manifest.json"
    rem_p = W / "remove.json"
    man_p.write_text(json.dumps(pack_map, indent=2), encoding="utf-8")
    rem_p.write_text("[]", encoding="utf-8")

    print(f"Packing {len(pack_map)} compiled UI files into {out_vpk}...", flush=True)
    pr = subprocess.run(
        ["dotnet", str(PACK_REPLACE), str(srv_vpk), str(man_p), str(out_vpk), str(rem_p)],
        env=env, capture_output=True, text=True, timeout=180,
    )
    print(pr.stdout)
    if pr.returncode != 0:
        print(pr.stderr)
        sys.exit(pr.returncode)

    print("Verifying VPK with Source2Viewer-CLI --vpk_verify...", flush=True)
    vr = subprocess.run([str(S2V), "-i", str(out_vpk), "--vpk_verify"], capture_output=True, text=True, timeout=180)
    print(vr.stdout[-600:])
    if vr.returncode != 0:
        print(vr.stderr[-600:])
        sys.exit(vr.returncode)

    print("OBSIDIAN_UI_PACK_AND_VERIFY_OK:", out_vpk)
