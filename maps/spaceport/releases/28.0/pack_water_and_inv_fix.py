import os, sys, re, json, shutil, subprocess
from pathlib import Path

os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
sys.dont_write_bytecode = True

MAP_NAME = 'df_spaceport_release28_0'
R = Path(r'F:\dfcs\df-spaceport-single-20261201')
W = R / 'water_inv_fix_work'
WC_C = W / 'content/kat'
WC_G = W / 'game/kat'
CS = Path(r'F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive')
EXE = CS / 'game/bin/win64/resourcecompiler.exe'
S2V = Path(r'F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe')
PACK_REPLACE = Path(r'F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll')

WATER_DIR = Path(r'F:\dfcs\df-v270-water-basins-20261109\content\kat\materials')
INV_SRC_DIR = Path(r'F:\dfcs\df-teamselect-assets-20261110')

if W.exists():
    for sub in [W / 'game/core', W / 'game/csgo']:
        if sub.exists():
            subprocess.run(['cmd', '/c', 'rmdir', str(sub)], capture_output=True)
    shutil.rmtree(W)

(WC_C / 'materials/df_v24/water_shared').mkdir(parents=True, exist_ok=True)
(WC_C / 'materials/default').mkdir(parents=True, exist_ok=True)
(WC_C / 'panorama/layout/custom_game').mkdir(parents=True, exist_ok=True)
(WC_C / 'panorama/styles/custom_game').mkdir(parents=True, exist_ok=True)
WC_G.mkdir(parents=True, exist_ok=True)

for jpath, target in [(W / 'game/csgo', CS / 'game/csgo'), (W / 'game/core', CS / 'game/core')]:
    subprocess.run(['cmd', '/c', 'mklink', '/J', str(jpath), str(target)], check=True, capture_output=True)

gi = (CS / 'game/csgo/gameinfo.gi').read_text(encoding='utf-8')
gi = gi.replace('Game\tcsgo', 'Game\tkat\n\t\t\tGame\tcsgo').replace('Mod\t\tcsgo', 'Mod\t\tkat')
(WC_G / 'gameinfo.gi').write_text(gi, encoding='utf-8')

env = os.environ.copy()
for k in ['TEMP', 'TMP', 'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME']:
    p = R / 'env' / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)
env['DOTNET_CLI_HOME'] = r'F:\dfcs\dotnet_home'
env['NUGET_PACKAGES'] = r'F:\dfcs\.cache\nuget'

# ==============================================================================
# PART 1: FIX THE 2 BROKEN BOUNDLESS POOL WATER MATERIALS (M_FlowMapPool)
#   - materials/df_v24/mat_9d9202b5f118b2f9.vmat (MI_GEN_Marble_BoundlessPool_03 @ -8840, 3018, 11.9 -> user's exact spot!)
#   - materials/df_v24/mat_7a8d4a002b9fc83f.vmat (MI_GEN_Marble_BoundlessPool_04 @ -4186, -6172, 6.8)
# Uses exact proven basin1.vmat csgo_water_fancy.vfx shallow courtyard pool parameters!
# ==============================================================================
rec_src = WATER_DIR / 'df_v270_basins/recovered'
for fn in [
    'water_debris_ancient_color_psd_32a805d0.png',
    'water_debris_ancient_normal_psd_e1389471.png',
    'water_foam_normal_psd_9e59106f.png',
    'sky_dust_cube_pfm_22d042c9.exr',
]:
    shutil.copy2(rec_src / fn, WC_C / 'materials/df_v24/water_shared' / fn)
shutil.copy2(WATER_DIR / 'default/default.tga', WC_C / 'materials/default/default.tga')

POOL_VMAT = '''"Layer0"
{
\t"shader"\t"csgo_water_fancy.vfx"
\t"DynamicShaderCompile"\t"1"
\t"F_CAUSTICS"\t"1"
\t"F_INTERACTION_EFFECTS"\t"1"
\t"F_REFLECTION_TYPE"\t"2"
\t"F_REFRACTION"\t"1"
\t"g_bFogEnabled"\t"1"
\t"g_bUseTriplanarCaustics"\t"0"
\t"g_flCausticDepthFallOffDistance"\t"100"
\t"g_flCausticSharpness"\t"1"
\t"g_flCausticsStrength"\t"7"
\t"g_flDebrisMax"\t"1"
\t"g_flDebrisScale"\t"200"
\t"g_flDebrisWobble"\t"1"
\t"g_flEdgeHardness"\t"400"
\t"g_flEdgeShapeEffect"\t"4"
\t"g_flEnvironmentMapBrightness"\t"1"
\t"g_flFoamMax"\t"0"
\t"g_flFoamMin"\t"0"
\t"g_flFoamScale"\t"100"
\t"g_flFoamWobble"\t"1"
\t"g_flFresnelExponent"\t"7"
\t"g_flGlossiness"\t"1"
\t"g_flLowEndCubeMapIntensity"\t"1"
\t"g_flSkyBoxFadeRange"\t"0"
\t"g_flSkyBoxScale"\t"16"
\t"g_flSpecularBloomBoostStrength"\t"100"
\t"g_flSpecularNormalMultiple"\t"2"
\t"g_flSpecularPower"\t"300"
\t"g_flSSRBoost"\t"0"
\t"g_flSSRBoostThreshold"\t"1"
\t"g_flSSRBrightness"\t"1"
\t"g_flTexCoordRotation"\t"0"
\t"g_flWaterDecayStrength"\t"12"
\t"g_flWaterEffectDisturbanceStrength"\t"1"
\t"g_flWaterEffectFoamStrength"\t"1"
\t"g_flWaterEffectSiltStrength"\t"1"
\t"g_flWaterMaxDepth"\t"100"
\t"g_flWaterPlaneOffset"\t"0"
\t"g_flWaterRoughnessMax"\t"1"
\t"g_flWavesHeightOffset"\t"0"
\t"g_flWavesNormalStrength"\t"1"
\t"g_nScaleTexCoordUByModelScaleAxis"\t"0"
\t"g_nScaleTexCoordVByModelScaleAxis"\t"0"
\t"g_nSSRMaxForwardSteps"\t"35"
\t"g_nTextureAddressModeU"\t"0"
\t"g_nTextureAddressModeV"\t"0"
\t"g_nWaveIterations"\t"3"
\t"g_flCausticDistortion"\t"0.4"
\t"g_flCausticShadowCutOff"\t"0.2"
\t"g_flCausticUVScaleMultiple"\t"1.2"
\t"g_flDebrisMin"\t"0.07"
\t"g_flDebrisOilyness"\t"0.1"
\t"g_flDebrisReflectance"\t"0.1"
\t"g_flHighFreqWeight"\t"0.15"
\t"g_flLowFreqWeight"\t"0.15"
\t"g_flMedFreqWeight"\t"0.25"
\t"g_flReflectance"\t"0.15"
\t"g_flReflectionDistanceEffect"\t"0.25"
\t"g_flRefractionLimit"\t"0.1"
\t"g_flSpecularBloomBoostThreshold"\t"0.7"
\t"g_flSSRMaxThickness"\t"2.5"
\t"g_flSSRSampleJitter"\t"0.005"
\t"g_flSSRStepSize"\t"0.1"
\t"g_flUnderwaterDarkening"\t"0.6"
\t"g_flWaterEffectCausticStrength"\t"0.7"
\t"g_flWaterEffectsRippleStrength"\t"0.3"
\t"g_flWaterFogShadowStrength"\t"0.7"
\t"g_flWaterFogStrength"\t"0.6"
\t"g_flWaterInitialDirection"\t"2.483"
\t"g_flWaterRoughnessMin"\t"0.1"
\t"g_flWavesNormalJitter"\t"0.1"
\t"g_flWavesPhaseOffset"\t"0.398"
\t"g_flWavesSharpness"\t"0.3"
\t"g_flWavesSpeed"\t"0.8"
\t"g_vCausticsTint"\t"[0.470588 0.576471 0.568627 1.000000]"
\t"g_vColorTint"\t"[1.000000 1.000000 1.000000 0.000000]"
\t"g_vDebrisTint"\t"[1.000000 1.000000 1.000000 0.000000]"
\t"g_vFoamColor"\t"[0.800000 0.800000 0.800000 1.000000]"
\t"g_vMapUVMax"\t"[17333.332031 13066.667969 0.000000 0.000000]"
\t"g_vMapUVMin"\t"[-10933.331055 -15200.000000 0.000000 0.000000]"
\t"g_vTexCoordCenter"\t"[0.500000 0.500000 0.000000 0.000000]"
\t"g_vTexCoordOffset"\t"[0.000000 0.000000 0.000000 0.000000]"
\t"g_vTexCoordScale"\t"[1.000000 1.000000 0.000000 0.000000]"
\t"g_vTexCoordScrollSpeed"\t"[0.000000 0.000000 0.000000 0.000000]"
\t"g_vWaterDecayColor"\t"[0.439216 0.878431 0.956863 1.000000]"
\t"g_vWaterFogColor"\t"[0.737255 0.709804 0.521569 1.000000]"
\t"g_vWaveScale"\t"[15.000000 15.000000 0.000000 0.000000]"
\t"TextureColor"\t"[1.000000 1.000000 1.000000 0.000000]"
\t"TextureDebris"\t"materials/df_v24/water_shared/water_debris_ancient_color_psd_32a805d0.png"
\t"TextureDebrisNormal"\t"materials/df_v24/water_shared/water_debris_ancient_normal_psd_e1389471.png"
\t"TextureFoam"\t"materials/df_v24/water_shared/water_foam_normal_psd_9e59106f.png"
\t"TextureLowEndCubeMap"\t"materials/df_v24/water_shared/sky_dust_cube_pfm_22d042c9.exr"
\t"TextureWavesNormalHeight"\t"materials/default/default.tga"
\t"Attributes"
\t{
\t\t"mapbuilder.nonsolid"\t"1"
\t\t"mapbuilder.water"\t"1"
\t}
\t"SystemAttributes"
\t{
\t\t"PhysicsSurfaceProperties"\t"water"
\t}
}
'''

for mat_name in ['mat_9d9202b5f118b2f9', 'mat_7a8d4a002b9fc83f']:
    (WC_C / f'materials/df_v24/{mat_name}.vmat').write_text(POOL_VMAT, encoding='utf-8')

# ==============================================================================
# PART 2: SANITIZE raid_inventory.xml / raid_inventory.css TO EXACT PROVEN CS2 PANORAMA DIALECT
#   Matches extracthud.vxml_c + raid_shop.vxml_c + raid_operator_select.vxml_c 100%:
#   - Root wrapper: <Panel class="Screen"><Panel id="RaidInvRoot" class="Root"> (NO hittest="false"!)
#   - ZERO hittestchildren attributes
#   - ZERO font-family, text-shadow, gradient(), background-repeat, brightness, text-overflow, border-right
#   - .Screen has z-index: 99999;
# ==============================================================================
xml_raw = (INV_SRC_DIR / 'inventory12.xml').read_text(encoding='utf-8')
css_raw = (INV_SRC_DIR / 'inventory12.css').read_text(encoding='utf-8')

# Sanitize XML:
xml_clean = xml_raw
xml_clean = xml_clean.replace('<Panel class="Outer" hittest="false">', '<Panel class="Screen">')
xml_clean = xml_clean.replace('<Panel id="RaidInvRoot" class="Root" hittest="false">', '<Panel id="RaidInvRoot" class="Root">')
xml_clean = re.sub(r'\s+hittestchildren="[^"]*"', '', xml_clean)
# Make sure Button tags don't have redundant hittest="true"
xml_clean = xml_clean.replace('<Button id="inv_dim" class="Dim" hittest="true" />', '<Button id="inv_dim" class="Dim" />')
xml_clean = xml_clean.replace('<Panel class="Win" hittest="true">', '<Panel class="Win">')

# Sanitize CSS:
css_clean = css_raw
css_clean = css_clean.replace('.Outer{width:100%;height:100%;}', '.Screen{width:100%;height:100%;z-index:99999;}')
# Strip font-family
css_clean = re.sub(r'font-family:[^;]+;', '', css_clean)
# Strip invalid 3-arg text-shadow
css_clean = re.sub(r'text-shadow:[^;]+;', '', css_clean)
# Strip background-repeat (CS2 Panorama defaults to no-repeat with background-size:contain; raid_operator_select never uses background-repeat)
css_clean = re.sub(r'background-repeat:[^;]+;', '', css_clean)
# Strip brightness & text-overflow
css_clean = re.sub(r'brightness:[^;]+;', '', css_clean)
css_clean = re.sub(r'text-overflow:[^;]+;', '', css_clean)
# Replace gradient(...) with clean subtle translucent dark scrim
css_clean = re.sub(r'background-color:gradient\([^;]+\);', 'background-color:#070b0f66;', css_clean)
# Replace border-right shorthand with border-right-width + border-right-color (proven in extracthud.css)
css_clean = css_clean.replace('border-right:2px solid #0FF796;', 'border-right-width:2px;border-right-color:#0FF796;border-style:solid;')
# Remove empty rules left behind (like .BlkNm{} after stripping text-shadow)
css_clean = re.sub(r'[^{}\n]+\{\s*\}', '', css_clean)

(WC_C / 'panorama/layout/custom_game/raid_inventory.xml').write_text(xml_clean, encoding='utf-8')
(WC_C / 'panorama/styles/custom_game/raid_inventory.css').write_text(css_clean, encoding='utf-8')

# ALSO compile a tiny 15-line A/B diagnostic layout raid_inv_lite.vxml_c (ZERO icons, ZERO dialog vars)
# Mirrors extracthud.vxml_c + raid_operator_select.vxml_c strictly!
LITE_XML = '''<root>
\t<styles>
\t\t<include src="s2r://panorama/styles/custom_game/raid_inv_lite.vcss_c" />
\t</styles>
\t<Panel class="Screen">
\t\t<Panel id="InvLiteRoot" class="Root">
\t\t\t<Panel class="Card">
\t\t\t\t<Label class="Ttl" text="TACTICAL INVENTORY DIAGNOSTIC" />
\t\t\t\t<Label class="Sub" text="Minimal layout test (zero icons, zero dialog vars)" />
\t\t\t\t<Button id="inv_close" class="CloseBtn">
\t\t\t\t\t<Label text="CLOSE" />
\t\t\t\t</Button>
\t\t\t</Panel>
\t\t</Panel>
\t</Panel>
</root>
'''
LITE_CSS = '''.Screen{width:100%;height:100%;z-index:99999;}
.Root{width:100%;height:100%;background-color:#04070ac8;visibility:collapse;}
.Root.show{visibility:visible;}
.Card{width:640px;height:260px;horizontal-align:center;vertical-align:center;background-color:#0d1319;border:2px solid #0FF796;flow-children:down;padding:28px;}
.Ttl{font-size:26px;font-weight:bold;color:#0FF796;letter-spacing:2px;}
.Sub{font-size:16px;color:#EAEBEB;margin-top:16px;}
.CloseBtn{width:160px;height:48px;margin-top:32px;background-color:#131b23;border:1px solid #0FF796;}
.CloseBtn:hover{background-color:#0c2b1f;}
.CloseBtn Label{horizontal-align:center;vertical-align:center;font-size:15px;font-weight:bold;color:#EAEBEB;}
'''
(WC_C / 'panorama/layout/custom_game/raid_inv_lite.xml').write_text(LITE_XML, encoding='utf-8')
(WC_C / 'panorama/styles/custom_game/raid_inv_lite.css').write_text(LITE_CSS, encoding='utf-8')

# Verify NO forbidden CSS properties remain in raid_inventory.css!
leftover = set(re.findall(r'(font-family|text-shadow|background-repeat|brightness|text-overflow|gradient\(|border-right:)', css_clean))
assert not leftover, f'Forbidden CSS still present: {leftover}'
assert 'hittestchildren' not in xml_clean, 'hittestchildren still in xml!'
print('Sanitized raid_inventory XML/CSS verified clean! (zero forbidden properties)', flush=True)

# Compile all targets!
targets = [
    WC_C / 'materials/df_v24/mat_9d9202b5f118b2f9.vmat',
    WC_C / 'materials/df_v24/mat_7a8d4a002b9fc83f.vmat',
    WC_C / 'panorama/styles/custom_game/raid_inventory.css',
    WC_C / 'panorama/layout/custom_game/raid_inventory.xml',
    WC_C / 'panorama/styles/custom_game/raid_inv_lite.css',
    WC_C / 'panorama/layout/custom_game/raid_inv_lite.xml',
]

for t in targets:
    print('Compiling', t.name, '...', flush=True)
    rc = subprocess.run(
        [str(EXE), '-i', str(t), '-game', str(WC_G), '-nop4', '-outroot', str(W / 'game')],
        cwd=W, env=env, capture_output=True, text=True, timeout=180
    )
    if rc.returncode != 0:
        print(rc.stdout[-1500:])
        print(rc.stderr[-1500:])
        sys.exit(rc.returncode)

pack_map = {}
for p in sorted(WC_G.rglob('*_c')):
    if p.is_file():
        rel = p.relative_to(WC_G).as_posix().lower()
        pack_map[rel] = str(p)
        print(f'  STAGED {rel} ({p.stat().st_size} bytes)', flush=True)

# Pack into df_spaceport_release28_0.vpk!
srv_vpk = Path(r'F:\dfcs\cs2-spaceport-private\latest-20261104') / f'{MAP_NAME}.vpk'
out_vpk = R / 'out' / f'{MAP_NAME}_water_inv_fix.vpk'
out_vpk.parent.mkdir(parents=True, exist_ok=True)

man_p = W / 'manifest.json'
rem_p = W / 'remove.json'
man_p.write_text(json.dumps(pack_map, indent=2), encoding='utf-8')
rem_p.write_text('[]', encoding='utf-8')

print(f'Packing {len(pack_map)} files into {out_vpk}...', flush=True)
pr = subprocess.run(['dotnet', str(PACK_REPLACE), str(srv_vpk), str(man_p), str(out_vpk), str(rem_p)],
                    env=env, capture_output=True, text=True, timeout=180)
print(pr.stdout)
if pr.returncode != 0:
    print(pr.stderr)
    sys.exit(pr.returncode)

print('Verifying VPK with Source2Viewer-CLI --vpk_verify...', flush=True)
vr = subprocess.run([str(S2V), '-i', str(out_vpk), '--vpk_verify'], capture_output=True, text=True, timeout=180)
print(vr.stdout[-600:])
if vr.returncode != 0:
    print(vr.stderr[-600:])
    sys.exit(vr.returncode)

print('PACK_AND_VERIFY_OK:', out_vpk)
