from pathlib import Path

XML_PATH = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single\panorama\layout\custom_game\raid_shop.xml")
CSS_PATH = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single\panorama\styles\custom_game\raid_shop.css")

# Read existing weapon panes (lines 22-33) & Z_ rules from current raid_shop.xml / raid_shop.css
old_xml = XML_PATH.read_text(encoding="utf-8")
old_css = CSS_PATH.read_text(encoding="utf-8")

# Extract existing PaneRif, PaneMid, PanePis blocks verbatim
p_rif_start = old_xml.index('<Panel class="CatPane PaneRif">')
p_pis_end = old_xml.index('<Panel class="SubRow">')
weapon_panes_xml = old_xml[p_rif_start:p_pis_end].rstrip()

# Extract existing .Z_* rules verbatim
z_rules = [ln for ln in old_css.splitlines() if ln.startswith(".Z_")]

calibers = [
    ("556x45", "5.56x45mm",   "M4A4 / M4A1-S / FAMAS / AUG", "ic_ammo_556x45_q4.vtex", 30,
     [(3, "M855",  "$150"), (4, "M855A1", "$330"), (5, "M995", "$660")]),
    ("762x39", "7.62x39mm",   "AK-47",                       "ic_ammo_762x39_q4.vtex", 30,
     [(3, "PS",    "$180"), (4, "BP",     "$360"), (5, "AP",   "$720")]),
    ("762x51", "7.62x51mm",   "SSG 08 / SCAR-20 / G3SG1",    "ic_ammo_762x51_q4.vtex", 20,
     [(3, "BPZ",   "$160"), (4, "M80",    "$320"), (5, "M62",  "$640")]),
    ("9x19",   "9x19mm",      "MP9 / MP5-SD / Glock / USP",  "ic_ammo_9x19_q4.vtex",   30,
     [(3, "AP6.3", "$120"), (4, "PBP",    "$270"), (5, "7N21", "$540")]),
    ("45acp",  ".45 ACP",     "MAC-10 / UMP-45",             "ic_ammo_45acp_q4.vtex",  30,
     [(3, "FMJ",   "$150"), (4, "AP",     "$300"), (5, "Super","$600")]),
    ("57x28",  "5.7x28mm",    "P90 / MP7 / Five-SeveN",      "ic_ammo_57x28_q4.vtex",  30,
     [(3, "L191",  "$150"), (4, "SS193",  "$300"), (5, "SS190","$600")]),
    ("357_50", ".50 AE/.357", "Desert Eagle / R8 / P250",    "ic_ammo_357_50_q5.vtex",  7,
     [(3, "JHP",   "$42"),  (4, "FMJ",    "$84"),  (5, "AP",   "$168")]),
    ("12g",    "12 Gauge",    "Nova / XM1014 / MAG-7",       "ic_ammo_12g_q4.vtex",     8,
     [(3, "Flch",  "$32"),  (4, "AP-20",  "$72"),  (5, "APZ",  "$144")]),
    ("338mag", ".338 Lapua",  "AWP  (Max Stack 20)",         "ic_ammo_338mag_std.vtex", 5,
     [(6, "Lapua AP", "$180")]),
]

ammo_rows_xml = []
for row_i in range(3):
    row_cards = []
    for col_i in range(3):
        cid, cnm, cguns, cic, cpack, ctiers = calibers[row_i * 3 + col_i]
        last_cls = " CalLast" if col_i == 2 else ""
        if len(ctiers) == 3:
            btns = []
            for ti, (lvl, tnm, tpr) in enumerate(ctiers):
                blast = " ATLast" if ti == 2 else ""
                btns.append(
                    f'<Button id="add_ammo_{cid}_{lvl}" class="ATBtn AT{lvl}{blast}">'
                    f'<Panel class="ATBar" hittest="false" />'
                    f'<Label class="ATNm" text="LV{lvl} {tnm}" hittest="false" />'
                    f'<Panel class="ATBot" hittest="false">'
                    f'<Label class="ATPr" text="{tpr}" hittest="false" />'
                    f'<Label class="ATAdd" text="{{s:ac_{cid}_{lvl}}}" hittest="false" />'
                    f'</Panel></Button>'
                )
            trow = '<Panel class="ATRow">' + "".join(btns) + "</Panel>"
        else:
            lvl, tnm, tpr = ctiers[0]
            trow = (
                f'<Panel class="ATRow">'
                f'<Button id="add_ammo_{cid}_{lvl}" class="ATBtn AT6 ATFull">'
                f'<Panel class="ATBar" hittest="false" />'
                f'<Label class="ATNm6" text="{tnm} (LV6 RED)  •  +{cpack} rds" hittest="false" />'
                f'<Label class="ATAdd6" text="{tpr}  {{s:ac_{cid}_{lvl}}}" hittest="false" />'
                f'</Button></Panel>'
            )
        row_cards.append(
            f'<Panel id="cal_{cid}" class="CalCard{last_cls}">'
            f'<Panel class="CalAccent" hittest="false" />'
            f'<Panel class="CalTop" hittest="false">'
            f'<Panel class="CalIcBox" hittest="false"><Image class="CalIc" src="s2r://panorama/images/custom_game/df_ammo/{cic}" hittest="false" /></Panel>'
            f'<Panel class="CalInfo" hittest="false">'
            f'<Panel class="CalHead" hittest="false"><Label class="CalNm" text="{cnm}" hittest="false" /><Label class="CalMatch" text="IN LOADOUT" hittest="false" /></Panel>'
            f'<Label class="CalGuns" text="{cguns}" hittest="false" />'
            f'<Label class="CalPack" text="+{cpack} rds per click" hittest="false" />'
            f'</Panel></Panel>{trow}</Panel>'
        )
    ammo_rows_xml.append('<Panel class="CalRow">' + "".join(row_cards) + "</Panel>")

pane_sup_xml = (
    '<Panel class="CatPane PaneSup">\n'
    '            <Panel class="SecHead"><Label class="SecT" text="AMMUNITION BY CALIBER &amp; LEVEL" /><Label class="SecSub" text="STACKS TO 60 (AWP 20)  •  MIX ANY LEVELS FREELY" /></Panel>\n'
    + "\n".join("            " + r for r in ammo_rows_xml) + "\n"
    '            <Panel class="SecHead SecMedGap"><Label class="SecT" text="MEDICAL &amp; FIELD CONSUMABLES" /><Label class="SecSub" text="POCKETS / TACTICAL BELT QUICK-USE [X]" /></Panel>\n'
    '            <Panel class="MedCard">\n'
    '              <Panel class="MedAccent" hittest="false" />\n'
    '              <Panel class="MedIcBox" hittest="false"><Image class="MedIc" src="s2r://panorama/images/custom_game/df_items_all/ic_m_843b24a61a6c23ae.vtex" hittest="false" /></Panel>\n'
    '              <Panel class="MedInfo" hittest="false">\n'
    '                <Label class="MedNm" text="Enhanced Injector" hittest="false" />\n'
    '                <Label class="MedSub" text="$55 / each  •  Heals +75 HP (up to 200 HP)  •  1x1 cell" hittest="false" />\n'
    '              </Panel>\n'
    '              <Button id="add_med_1" class="MedAddBtn"><Label text="+ ADD" /></Button>\n'
    '            </Panel>\n'
    '          </Panel>'
)

cart_rows_xml = []
for i in range(18):
    cart_rows_xml.append(
        f'<Panel id="cr_{i}" class="CRRow">'
        f'<Panel class="CRAccent" hittest="false" />'
        f'<Panel class="CRIcBox" hittest="false"><Panel class="CRIcon" hittest="false" /></Panel>'
        f'<Panel class="CRMid" hittest="false"><Label class="CRNm" text="{{s:cr_{i}_nm}}" hittest="false" /><Label class="CRSub" text="{{s:cr_{i}_sub}}" hittest="false" /></Panel>'
        f'<Panel class="CRStep">'
        f'<Button id="cr_{i}_m" class="StBtn"><Label text="-" /></Button>'
        f'<Label class="StQty" text="{{s:cr_{i}_qty}}" />'
        f'<Button id="cr_{i}_p" class="StBtn"><Label text="+" /></Button>'
        f'</Panel>'
        f'<Label class="CRTot" text="{{s:cr_{i}_tot}}" hittest="false" />'
        f'<Button id="cr_{i}_rem" class="CRRem"><Label text="X" /></Button>'
        f'</Panel>'
    )

new_xml = f'''<root><styles><include src="s2r://panorama/styles/custom_game/raid_shop.vcss_c" /></styles>
<Panel class="Screen">
  <Panel id="RaidShopRoot" class="Root TabRif">
    <Button id="shop_dim" class="Dim" />
    <Panel class="Win">
      <Panel class="Hd">
        <Panel class="HdBar" />
        <Label class="Title" text="OBSIDIAN ARMORY" />
        <Label class="Sub" text="SPACEPORT FIELD SUPPLY" />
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
            <Button id="tab_sup" class="Tab TabBtnSup"><Label text="AMMO &amp; MEDS" /></Button>
          </Panel>

          {weapon_panes_xml}

          {pane_sup_xml}

          <Panel class="SubRow">
            <Panel class="SubEq">
              <Panel class="SecHead"><Label class="SecT" text="DELTA FORCE ARMOR  (LV4 / LV5 / LV6)" /><Label class="SecSub" text="1 ACTIVE  •  200 BASE HP" /></Panel>
              <Panel class="EqRow3">
                <Button id="buy_armor_lv4" class="EqTile EqQ4"><Panel class="WTAccent" hittest="false" /><Panel class="WTTop" hittest="false"><Label class="WTNm" text="Lv4 Purple Armor" /><Label class="WTChk" text="IN CART" /></Panel><Panel class="WTImgBox" hittest="false"><Image class="WTImg Z_armor_helmet" src="s2r://panorama/images/custom_game/i_armor_helmet.vsvg" hittest="false" /></Panel><Panel class="WTBot" hittest="false"><Label class="WTPr" text="$920" /><Label class="WTCat" text="100 DUR" /></Panel></Button>
                <Button id="buy_armor_lv5" class="EqTile EqQ5"><Panel class="WTAccent" hittest="false" /><Panel class="WTTop" hittest="false"><Label class="WTNm" text="Lv5 Gold Armor" /><Label class="WTChk" text="IN CART" /></Panel><Panel class="WTImgBox" hittest="false"><Image class="WTImg Z_armor_helmet" src="s2r://panorama/images/custom_game/i_armor_helmet.vsvg" hittest="false" /></Panel><Panel class="WTBot" hittest="false"><Label class="WTPr" text="$1,650" /><Label class="WTCat" text="125 DUR" /></Panel></Button>
                <Button id="buy_armor_lv6" class="EqTile EqQ6 EqLast"><Panel class="WTAccent" hittest="false" /><Panel class="WTTop" hittest="false"><Label class="WTNm" text="Lv6 Red Armor" /><Label class="WTChk" text="IN CART" /></Panel><Panel class="WTImgBox" hittest="false"><Image class="WTImg Z_armor_helmet" src="s2r://panorama/images/custom_game/i_armor_helmet.vsvg" hittest="false" /></Panel><Panel class="WTBot" hittest="false"><Label class="WTPr" text="$2,850" /><Label class="WTCat" text="150 DUR" /></Panel></Button>
              </Panel>
            </Panel>
          </Panel>
        </Panel>

        <Panel class="Right">
          <Panel class="SecHead"><Label class="SecT" text="SUPPLY CART" /><Label class="SecSub" text="{{s:shop_slots}}" /></Panel>
          <Panel class="CartScroll">
            {"".join(cart_rows_xml)}
          </Panel>

          <Panel class="PresetRow">
            <Button id="act_clear" class="PreBtn"><Label text="CLEAR CART" /></Button>
            <Button id="act_rebuy" class="PreBtn PreBtnR"><Label text="RE-BUY LAST" /></Button>
          </Panel>

          <Panel class="Summary">
            <Panel class="SumLine"><Label class="SumLK" text="Weapons &amp; DF Armor" /><Label class="SumLV" text="${{s:shop_w_cost}}" /></Panel>
            <Panel class="SumLine"><Label class="SumLK" text="Ammo &amp; Enhanced Injectors" /><Label class="SumLV" text="${{s:shop_s_cost}}" /></Panel>
            <Panel class="SumLine SumTot"><Label class="SumTotK" text="TOTAL DEPLOYMENT COST" /><Label class="SumTotV" text="${{s:shop_cart}}" /></Panel>
            <Button id="act_confirm" class="ConfirmBtn"><Label text="CONFIRM LOADOUT &amp; SUPPLY" /></Button>
          </Panel>
        </Panel>
      </Panel>
    </Panel>
  </Panel>
</Panel>
</root>
'''

# Build CSS icon rules for all 34 guns + armor + 25 DF ammo boxes + Enhanced Injector
weapons = [
    "galilar","famas","ak47","m4a1","m4a1_silencer","sg556","aug","ssg08","awp","g3sg1","scar20",
    "mac10","mp9","mp7","mp5sd","ump45","p90","bizon","nova","xm1014","mag7","sawedoff","negev","m249",
    "glock","usp_silencer","hkp2000","p250","fiveseven","tec9","cz75a","deagle","elite","revolver"
]
icon_css = []
for w in weapons:
    icon_css.append(f'.CRRow.IC_w_{w} .CRIcon{{background-image:url("s2r://panorama/images/custom_game/i_{w}.vsvg");wash-color:#d8dce4;}}')
icon_css.append('.CRRow.IC_armor .CRIcon{background-image:url("s2r://panorama/images/custom_game/i_armor_helmet.vsvg");wash-color:#E5A93B;}')
icon_css.append('.CRRow.IC_med .CRIcon{background-image:url("s2r://panorama/images/custom_game/df_items_all/ic_m_843b24a61a6c23ae.vtex");}')
for cid, _, _, _, _, ctiers in calibers:
    for lvl, _, _ in ctiers:
        key = f"ammo_{cid}_std" if cid == "338mag" else f"ammo_{cid}_q{lvl}"
        icon_css.append(f'.CRRow.IC_{key} .CRIcon{{background-image:url("s2r://panorama/images/custom_game/df_ammo/ic_{key}.vtex");}}')

new_css = '''
.Screen{width:100%;height:100%;z-index:99999;}
.Root{width:100%;height:100%;visibility:collapse;}
.Root.show{visibility:visible;}
.Dim{width:100%;height:100%;background-color:#050608cc;}
.Win{width:1600px;height:900px;horizontal-align:center;vertical-align:center;background-color:#0e1013fa;border:1px solid #282c33;flow-children:down;}

.Hd{width:100%;height:58px;background-color:#141619;border-bottom:1px solid #282c33;padding:0px 28px;flow-children:right;}
.HdBar{width:4px;height:24px;background-color:#E5A93B;vertical-align:center;margin-right:14px;}
.Title{font-size:20px;font-weight:bold;color:#f3f4f6;letter-spacing:2px;vertical-align:center;}
.Sub{font-size:11px;font-weight:bold;color:#7e8591;letter-spacing:1.4px;vertical-align:center;margin-left:14px;}
.HdRight{horizontal-align:right;vertical-align:center;flow-children:right;}
.StatBox{height:36px;background-color:#111316;border:1px solid #282c33;padding:0px 14px;margin-right:8px;vertical-align:center;flow-children:right;}
.StatK{font-size:10px;font-weight:bold;color:#7a818c;letter-spacing:1.2px;vertical-align:center;margin-right:8px;}
.StatV{font-size:15px;font-weight:bold;color:#eceef0;vertical-align:center;}
.ValAmb{color:#E5A93B;}
.ValGrn{color:#76C893;}
.CloseBtn{height:36px;width:118px;vertical-align:center;background-color:#1c1f24;border:1px solid #353a43;margin-left:6px;}
.CloseBtn:hover{background-color:#2c181a;border:1px solid #E05252;}
.CloseBtn Label{horizontal-align:center;vertical-align:center;font-size:11px;font-weight:bold;color:#d6dae2;letter-spacing:1.2px;}
.Root.PreGame .CloseBtn{visibility:collapse;}
.Root.LockedIn .ConfirmBtn{background-color:#2eb872;}
.Root.LockedIn .ConfirmBtn:hover{background-color:#2eb872;}

.Main{width:100%;height:842px;flow-children:right;}
.Left{width:1124px;height:842px;padding:18px 26px 20px 26px;background-color:#0e1013;flow-children:down;}
.Right{width:476px;height:842px;padding:18px 22px 20px 22px;background-color:#13161a;border-left:1px solid #262b33;flow-children:down;}

.Tabs{width:100%;height:38px;margin-bottom:12px;flow-children:right;}
.Tab{height:38px;padding:0px 18px;margin-right:8px;background-color:#16191e;border:1px solid #282d36;}
.Tab:hover{background-color:#1e2229;border:1px solid #4a5260;}
.Tab Label{horizontal-align:center;vertical-align:center;font-size:12px;font-weight:bold;color:#828996;letter-spacing:1.4px;}
.Root.TabRif .TabBtnRif,.Root.TabMid .TabBtnMid,.Root.TabPis .TabBtnPis,.Root.TabSup .TabBtnSup{background-color:#242016;border:1px solid #E5A93B;}
.Root.TabRif .TabBtnRif Label,.Root.TabMid .TabBtnMid Label,.Root.TabPis .TabBtnPis Label,.Root.TabSup .TabBtnSup Label{color:#E5A93B;}

.SecHead{width:100%;height:24px;border-bottom:1px solid #22262e;margin-bottom:8px;flow-children:right;}
.SecMedGap{margin-top:8px;}
.SecT{font-size:11px;font-weight:bold;color:#a0a7b4;letter-spacing:1.6px;vertical-align:center;}
.SecSub{font-size:11px;font-weight:bold;color:#6c7380;vertical-align:center;horizontal-align:right;}

.CatPane{width:100%;height:582px;flow-children:down;visibility:collapse;}
.Root.TabRif .PaneRif,.Root.TabMid .PaneMid,.Root.TabPis .PanePis,.Root.TabSup .PaneSup{visibility:visible;}

.WRow4{width:100%;height:106px;margin-bottom:9px;flow-children:right;}
.WTile{width:261px;height:106px;margin-right:9px;background-color:#16191e;border:1px solid #262b33;flow-children:none;}
.WTileLast{margin-right:0px;}
.WTile:hover,.EqTile:hover{background-color:#1e222a;border:1px solid #555e6e;}
.WTile.Sel,.EqTile.Sel{background-color:#1f1c14;border:1px solid #E5A93B;}
.WTAccent{width:3px;height:100%;background-color:#E5A93B;visibility:collapse;}
.Sel .WTAccent{visibility:visible;}
.WTTop{width:100%;height:24px;padding:7px 11px 0px 11px;flow-children:right;}
.WTNm{font-size:13px;font-weight:bold;color:#eceef0;}
.WTChk{horizontal-align:right;font-size:10px;font-weight:bold;color:#E5A93B;letter-spacing:1px;visibility:collapse;}
.Sel .WTChk{visibility:visible;}
.WTImgBox{width:100%;height:56px;y:24px;}
.WTImg{horizontal-align:center;vertical-align:center;wash-color:#cfd3da;}
.Sel .WTImg{wash-color:#E5A93B;}
.WTBot{width:100%;height:24px;vertical-align:bottom;padding:0px 11px 6px 11px;flow-children:right;}
.WTPr{font-size:12px;font-weight:bold;color:#828996;}
.Sel .WTPr{color:#E5A93B;}
.WTCat{horizontal-align:right;font-size:10px;font-weight:bold;color:#5a606b;letter-spacing:1px;}

/* AMMO & MEDS Tab: 3x3 Caliber Cards + Enhanced Injector */
.CalRow{width:1072px;height:118px;margin-bottom:9px;flow-children:right;}
.CalCard{width:349px;height:118px;margin-right:12px;background-color:#16191e;border:1px solid #262b33;flow-children:none;}
.CalLast{margin-right:0px;}
.CalCard.InLoadout{border:1px solid #568268;}
.CalAccent{width:3px;height:100%;background-color:#76C893;visibility:collapse;}
.CalCard.InLoadout .CalAccent{visibility:visible;}
.CalTop{width:349px;height:66px;padding:9px 10px 0px 10px;flow-children:right;}
.CalIcBox{width:50px;height:50px;background-color:#0e1014;border:1px solid #242931;margin-right:10px;}
.CalIc{width:44px;height:44px;horizontal-align:center;vertical-align:center;}
.CalInfo{width:268px;height:54px;flow-children:down;}
.CalHead{width:100%;height:19px;flow-children:right;}
.CalNm{font-size:13px;font-weight:bold;color:#f0f2f5;}
.CalMatch{horizontal-align:right;font-size:9px;font-weight:bold;color:#76C893;background-color:#16261c;border:1px solid #76C89388;padding:1px 6px;visibility:collapse;}
.CalCard.InLoadout .CalMatch{visibility:visible;}
.CalGuns{font-size:10px;color:#828996;margin-top:1px;}
.CalPack{font-size:10px;font-weight:bold;color:#666e7c;margin-top:1px;}

.ATRow{width:329px;height:40px;x:10px;y:69px;flow-children:right;}
.ATBtn{width:105px;height:40px;margin-right:7px;background-color:#111418;border:1px solid #2e3440;flow-children:none;}
.ATLast{margin-right:0px;}
.ATFull{width:329px;margin-right:0px;background-color:#1c1113;border:1px solid #E05252aa;}
.ATBar{width:100%;height:3px;background-color:#539BF5;}
.AT3 .ATBar{background-color:#539BF5;}
.AT4 .ATBar{background-color:#A875E8;}
.AT5 .ATBar{background-color:#E5A93B;}
.AT6 .ATBar{background-color:#E05252;}
.AT3:hover,.AT3.HasCart{background-color:#142236;border:1px solid #539BF5;}
.AT4:hover,.AT4.HasCart{background-color:#261a36;border:1px solid #A875E8;}
.AT5:hover,.AT5.HasCart{background-color:#2a2212;border:1px solid #E5A93B;}
.AT6:hover,.AT6.HasCart{background-color:#2e1416;border:1px solid #E05252;}
.ATNm{x:6px;y:6px;font-size:10px;font-weight:bold;color:#d2d7e0;}
.AT3.HasCart .ATNm{color:#8cc0ff;}
.AT4.HasCart .ATNm{color:#d5b4ff;}
.AT5.HasCart .ATNm{color:#f2c260;}
.ATBot{width:100%;height:16px;y:22px;padding:0px 6px;flow-children:right;}
.ATPr{font-size:10px;font-weight:bold;color:#969eaa;}
.ATAdd{horizontal-align:right;font-size:9px;font-weight:bold;color:#8cc0ff;}
.AT4 .ATAdd{color:#d5b4ff;}
.AT5 .ATAdd{color:#f2c260;}
.HasCart .ATAdd{color:#ffffff;font-size:10px;}
.ATNm6{x:10px;y:12px;font-size:11px;font-weight:bold;color:#ff8a8a;}
.ATAdd6{horizontal-align:right;margin-right:10px;y:12px;font-size:11px;font-weight:bold;color:#eceef0;}

.MedCard{width:528px;height:68px;background-color:#181c1a;border:1px solid #76C893aa;flow-children:right;}
.MedAccent{width:4px;height:100%;background-color:#76C893;}
.MedIcBox{width:50px;height:50px;vertical-align:center;margin-left:12px;background-color:#0e1014;border:1px solid #2c3a32;}
.MedIc{width:44px;height:44px;horizontal-align:center;vertical-align:center;}
.MedInfo{width:352px;vertical-align:center;margin-left:12px;flow-children:down;}
.MedNm{font-size:14px;font-weight:bold;color:#f0f4f2;}
.MedSub{font-size:11px;color:#9aaea2;margin-top:2px;}
.MedAddBtn{width:82px;height:36px;vertical-align:center;horizontal-align:right;margin-right:14px;background-color:#162a1e;border:1px solid #76C893;}
.MedAddBtn:hover{background-color:#1f3d2b;}
.MedAddBtn Label{horizontal-align:center;vertical-align:center;font-size:12px;font-weight:bold;color:#76C893;letter-spacing:1px;}

/* Bottom Left: Delta Force Armor Lv4/Lv5/Lv6 */
.SubRow{width:100%;height:142px;margin-top:8px;flow-children:right;}
.SubEq{width:1072px;height:142px;flow-children:down;}
.EqRow3{width:1072px;height:106px;flow-children:right;}
.EqTile{width:348px;height:102px;margin-right:14px;background-color:#16191e;border:1px solid #262b33;flow-children:none;}
.EqLast{margin-right:0px;}
.EqQ4{border-bottom:2px solid #A875E8;}
.EqQ5{border-bottom:2px solid #E5A93B;}
.EqQ6{border-bottom:2px solid #E05252;}
.EqTile .WTImgBox{height:48px;y:22px;}

/* Right Panel: Full-Height Scrollable Unified Supply Cart */
.CartScroll{width:432px;height:562px;overflow:squish scroll;flow-children:down;padding-right:4px;}
.CRRow{width:420px;height:52px;margin-bottom:6px;background-color:#181b20;border:1px solid #282d36;flow-children:right;visibility:collapse;}
.CRRow.show{visibility:visible;}
.CRAccent{width:3px;height:100%;background-color:#E5A93B;}
.CRRow.KindArm4 .CRAccent,.CRRow.KindLv4 .CRAccent{background-color:#A875E8;}
.CRRow.KindLv3 .CRAccent{background-color:#539BF5;}
.CRRow.KindArm5 .CRAccent,.CRRow.KindLv5 .CRAccent,.CRRow.KindGun .CRAccent{background-color:#E5A93B;}
.CRRow.KindArm6 .CRAccent,.CRRow.KindLv6 .CRAccent{background-color:#E05252;}
.CRRow.KindMed .CRAccent{background-color:#76C893;}

.CRIcBox{width:38px;height:38px;vertical-align:center;margin-left:8px;margin-right:10px;background-color:#111317;border:1px solid #232830;}
.CRIcon{width:32px;height:32px;horizontal-align:center;vertical-align:center;background-size:contain;background-repeat:no-repeat;background-position:50% 50%;}

.CRMid{width:170px;vertical-align:center;flow-children:down;}
.CRNm{font-size:12px;font-weight:bold;color:#eceef0;}
.CRSub{font-size:10px;font-weight:bold;color:#828996;margin-top:1px;}
.CRRow.KindLv3 .CRSub{color:#539BF5;}
.CRRow.KindLv4 .CRSub{color:#A875E8;}
.CRRow.KindLv5 .CRSub{color:#E5A93B;}
.CRRow.KindLv6 .CRSub{color:#E05252;}
.CRRow.KindMed .CRSub{color:#76C893;}

.CRStep{width:118px;height:28px;vertical-align:center;flow-children:right;visibility:collapse;}
.CRRow.HasStepper .CRStep{visibility:visible;}
.StBtn{width:26px;height:26px;background-color:#22262e;border:1px solid #383e48;vertical-align:center;}
.StBtn:hover{background-color:#2e3440;border:1px solid #E5A93B;}
.StBtn Label{horizontal-align:center;vertical-align:center;font-size:14px;font-weight:bold;color:#eceef0;}
.StQty{width:64px;text-align:center;vertical-align:center;font-size:11px;font-weight:bold;color:#E5A93B;}

.CRTot{horizontal-align:right;vertical-align:center;margin-right:10px;font-size:12px;font-weight:bold;color:#76C893;}
.CRRow.KindGun .CRTot,.CRRow.KindArm4 .CRTot,.CRRow.KindArm5 .CRTot,.CRRow.KindArm6 .CRTot{color:#E5A93B;}

.CRRem{width:24px;height:24px;vertical-align:center;margin-right:8px;background-color:#261618;border:1px solid #b44a4a;}
.CRRem:hover{background-color:#3d1d21;border:1px solid #E05252;}
.CRRem Label{horizontal-align:center;vertical-align:center;font-size:10px;font-weight:bold;color:#e06060;}
.CRRow.HasStepper .CRRem{visibility:collapse;}

.PresetRow{width:432px;height:34px;margin-top:10px;flow-children:right;}
.PreBtn{width:fill-parent-flow(1.0);height:34px;margin-right:10px;background-color:#181b20;border:1px solid #2d323c;}
.PreBtnR{margin-right:0px;}
.PreBtn:hover{background-color:#222730;border:1px solid #E5A93B;}
.PreBtn Label{horizontal-align:center;vertical-align:center;font-size:11px;font-weight:bold;color:#a0a7b4;letter-spacing:1.1px;}

.Summary{width:432px;margin-top:10px;border-top:1px solid #282d36;padding-top:10px;flow-children:down;}
.SumLine{width:100%;height:20px;margin-bottom:3px;flow-children:right;}
.SumLK{font-size:11px;color:#828996;}
.SumLV{font-size:12px;font-weight:bold;color:#cfd3da;horizontal-align:right;}
.SumTot{height:26px;margin-top:4px;margin-bottom:10px;}
.SumTotK{font-size:14px;font-weight:bold;color:#eceef0;vertical-align:center;}
.SumTotV{font-size:17px;font-weight:bold;color:#E5A93B;horizontal-align:right;vertical-align:center;}
.ConfirmBtn{width:432px;height:46px;background-color:#E5A93B;}
.ConfirmBtn:hover{background-color:#f2be54;}
.ConfirmBtn Label{horizontal-align:center;vertical-align:center;font-size:14px;font-weight:bold;color:#0e0b05;letter-spacing:1.6px;}
''' + "\n".join(z_rules) + "\n" + "\n".join(icon_css) + "\n"

XML_PATH.write_text(new_xml, encoding="utf-8")
CSS_PATH.write_text(new_css, encoding="utf-8")
print("WROTE", XML_PATH, len(new_xml), "bytes")
print("WROTE", CSS_PATH, len(new_css), "bytes")
