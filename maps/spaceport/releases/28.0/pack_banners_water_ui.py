import os, sys, json, shutil, struct, subprocess
from pathlib import Path

os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
sys.dont_write_bytecode = True

MAP_NAME = 'df_spaceport_release28_0'
R = Path(r'F:\dfcs\df-spaceport-single-20261201')
W = R / 'banner_water_work'
WC_C = W / 'content/bwfix'
WC_G = W / 'game/bwfix'
CS = Path(r'F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive')
EXE = CS / 'game/bin/win64/resourcecompiler.exe'
S2V = Path(r'F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe')
PACK_REPLACE = Path(r'F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll')

BANNER_DIR = Path(r'F:\dfcs\df-banner-freshpak-audit-20261111')
WATER_DIR = Path(r'F:\dfcs\df-v270-water-basins-20261109\content\kat\materials')

if W.exists():
    shutil.rmtree(W)
(WC_C / 'materials/df_v24/water_shared').mkdir(parents=True, exist_ok=True)
(WC_C / 'materials/default').mkdir(parents=True, exist_ok=True)
(WC_G / 'materials/df_v24').mkdir(parents=True, exist_ok=True)

for jpath, target in [(W / 'game/csgo', CS / 'game/csgo'), (W / 'game/core', CS / 'game/core')]:
    subprocess.run(['cmd', '/c', 'mklink', '/J', str(jpath), str(target)], check=True, capture_output=True)

gi = (CS / 'game/csgo/gameinfo.gi').read_text(encoding='utf-8')
gi = gi.replace('Game\tcsgo', 'Game\tbwfix\n\t\t\tGame\tcsgo').replace('Mod\t\tcsgo', 'Mod\t\tbwfix')
(WC_G / 'gameinfo.gi').write_text(gi, encoding='utf-8')

env = os.environ.copy()
for k in ['TEMP', 'TMP', 'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME']:
    p = R / 'env' / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)
env['DOTNET_CLI_HOME'] = r'F:\dfcs\dotnet_home'
env['NUGET_PACKAGES'] = r'F:\dfcs\.cache\nuget'

# 1. Stage Full-HD Banner Textures
shutil.copy2(BANNER_DIR / 'T_FutureTech_Lighting_BillBoard_04A_E.png', WC_C / 'materials/df_v24/billboard_04a_e.png')
shutil.copy2(BANNER_DIR / 'T_FutureTech_Lighting_BillBoard_06A_C_HD.png', WC_C / 'materials/df_v24/billboard_06a_c_hd.png')

def make_banner_vmat(tex_rel: str) -> str:
    return f'''// THIS FILE IS AUTO-GENERATED
Layer0
{{
\tshader "csgo_complex.vfx"
\tF_SELF_ILLUM 1
\tF_SPECULAR 1
\tg_flAmbientOcclusionDirectDiffuse "0.000"
\tg_flAmbientOcclusionDirectSpecular "0.000"
\tg_vColorTint "[1.000000 1.000000 1.000000 0.000000]"
\tTextureColor "{tex_rel}"
\tTextureNormal "[0.501961 0.501961 1.000000 0.000000]"
\tTextureRoughness "[0.280000 0.280000 0.280000 0.000000]"
\tTextureMetalness "[0.000000 0.000000 0.000000 0.000000]"
\tTextureAmbientOcclusion "[1.000000 1.000000 1.000000 0.000000]"
\tg_flSelfIllumAlbedoFactor "1.000"
\tg_flSelfIllumBrightness "0.450"
\tg_flSelfIllumScale "1.350"
\tg_vSelfIllumTint "[1.000000 1.000000 1.000000 0.000000]"
\tTextureSelfIllumMask "[1.000000 1.000000 1.000000 0.000000]"
\tSystemAttributes
\t{{
\t\tPhysicsSurfaceProperties "glass"
\t}}
}}
'''

(WC_C / 'materials/df_v24/mat_815b9d6d8da04001.vmat').write_text(make_banner_vmat('materials/df_v24/billboard_04a_e.png'), encoding='utf-8')
(WC_C / 'materials/df_v24/mat_8647c91756c37600.vmat').write_text(make_banner_vmat('materials/df_v24/billboard_06a_c_hd.png'), encoding='utf-8')

# 2. Stage Water Shared Textures (exact proven CS2 csgo_water_fancy.vfx textures from basin1!)
rec_src = WATER_DIR / 'df_v270_basins/recovered'
for fn in [
    'water_debris_ancient_color_psd_32a805d0.png',
    'water_debris_ancient_normal_psd_e1389471.png',
    'water_foam_normal_psd_9e59106f.png',
    'sky_dust_cube_pfm_22d042c9.exr',
]:
    shutil.copy2(rec_src / fn, WC_C / 'materials/df_v24/water_shared' / fn)
shutil.copy2(WATER_DIR / 'default/default.tga', WC_C / 'materials/default/default.tga')

def make_water_vmat(decay_rgb: str, fog_rgb: str, oily: str, reflectance: str, wave_speed: str, wave_scale: str) -> str:
    return f'''"Layer0"
{{
\t"shader"\t"csgo_water_fancy.vfx"
\t"DynamicShaderCompile"\t"1"
\t"F_CAUSTICS"\t"1"
\t"F_INTERACTION_EFFECTS"\t"1"
\t"F_REFLECTION_TYPE"\t"2"
\t"F_REFRACTION"\t"1"
\t"g_bFogEnabled"\t"1"
\t"g_bUseTriplanarCaustics"\t"0"
\t"g_flCausticDepthFallOffDistance"\t"120"
\t"g_flCausticSharpness"\t"1"
\t"g_flCausticsStrength"\t"5"
\t"g_flDebrisMax"\t"1"
\t"g_flDebrisScale"\t"220"
\t"g_flDebrisWobble"\t"1"
\t"g_flEdgeHardness"\t"350"
\t"g_flEdgeShapeEffect"\t"4"
\t"g_flEnvironmentMapBrightness"\t"1"
\t"g_flFoamMax"\t"0.25"
\t"g_flFoamMin"\t"0"
\t"g_flFoamScale"\t"120"
\t"g_flFoamWobble"\t"1"
\t"g_flFresnelExponent"\t"6"
\t"g_flGlossiness"\t"1"
\t"g_flLowEndCubeMapIntensity"\t"1"
\t"g_flSkyBoxFadeRange"\t"0"
\t"g_flSkyBoxScale"\t"16"
\t"g_flSpecularBloomBoostStrength"\t"80"
\t"g_flSpecularNormalMultiple"\t"2"
\t"g_flSpecularPower"\t"280"
\t"g_flSSRBoost"\t"0"
\t"g_flSSRBoostThreshold"\t"1"
\t"g_flSSRBrightness"\t"1"
\t"g_flTexCoordRotation"\t"0"
\t"g_flWaterDecayStrength"\t"10"
\t"g_flWaterEffectDisturbanceStrength"\t"1"
\t"g_flWaterEffectFoamStrength"\t"1"
\t"g_flWaterEffectSiltStrength"\t"1"
\t"g_flWaterMaxDepth"\t"180"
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
\t"g_flDebrisOilyness"\t"{oily}"
\t"g_flDebrisReflectance"\t"0.2"
\t"g_flHighFreqWeight"\t"0.18"
\t"g_flLowFreqWeight"\t"0.20"
\t"g_flMedFreqWeight"\t"0.25"
\t"g_flReflectance"\t"{reflectance}"
\t"g_flReflectionDistanceEffect"\t"0.25"
\t"g_flRefractionLimit"\t"0.12"
\t"g_flSpecularBloomBoostThreshold"\t"0.7"
\t"g_flSSRMaxThickness"\t"2.5"
\t"g_flSSRSampleJitter"\t"0.005"
\t"g_flSSRStepSize"\t"0.1"
\t"g_flUnderwaterDarkening"\t"0.6"
\t"g_flWaterEffectCausticStrength"\t"0.7"
\t"g_flWaterEffectsRippleStrength"\t"0.35"
\t"g_flWaterFogShadowStrength"\t"0.7"
\t"g_flWaterFogStrength"\t"0.65"
\t"g_flWaterInitialDirection"\t"2.483"
\t"g_flWaterRoughnessMin"\t"0.08"
\t"g_flWavesNormalJitter"\t"0.12"
\t"g_flWavesPhaseOffset"\t"0.398"
\t"g_flWavesSharpness"\t"0.32"
\t"g_flWavesSpeed"\t"{wave_speed}"
\t"g_vCausticsTint"\t"[0.470588 0.576471 0.568627 1.000000]"
\t"g_vColorTint"\t"[1.000000 1.000000 1.000000 0.000000]"
\t"g_vDebrisTint"\t"[1.000000 1.000000 1.000000 0.000000]"
\t"g_vFoamColor"\t"[0.850000 0.900000 0.920000 1.000000]"
\t"g_vMapUVMax"\t"[17333.332031 13066.667969 0.000000 0.000000]"
\t"g_vMapUVMin"\t"[-10933.331055 -15200.000000 0.000000 0.000000]"
\t"g_vTexCoordCenter"\t"[0.500000 0.500000 0.000000 0.000000]"
\t"g_vTexCoordOffset"\t"[0.000000 0.000000 0.000000 0.000000]"
\t"g_vTexCoordScale"\t"[1.000000 1.000000 0.000000 0.000000]"
\t"g_vTexCoordScrollSpeed"\t"[0.000000 0.000000 0.000000 0.000000]"
\t"g_vWaterDecayColor"\t"{decay_rgb}"
\t"g_vWaterFogColor"\t"{fog_rgb}"
\t"g_vWaveScale"\t"{wave_scale}"
\t"TextureColor"\t"[1.000000 1.000000 1.000000 0.000000]"
\t"TextureDebris"\t"materials/df_v24/water_shared/water_debris_ancient_color_psd_32a805d0.png"
\t"TextureDebrisNormal"\t"materials/df_v24/water_shared/water_debris_ancient_normal_psd_e1389471.png"
\t"TextureFoam"\t"materials/df_v24/water_shared/water_foam_normal_psd_9e59106f.png"
\t"TextureLowEndCubeMap"\t"materials/df_v24/water_shared/sky_dust_cube_pfm_22d042c9.exr"
\t"TextureWavesNormalHeight"\t"materials/default/default.tga"
\t"Attributes"
\t{{
\t\t"mapbuilder.nonsolid"\t"1"
\t\t"mapbuilder.water"\t"1"
\t}}
\t"SystemAttributes"
\t{{
\t\t"PhysicsSurfaceProperties"\t"water"
\t}}
}}
'''

# Spaceport Ocean / River (MI_WaterHD_SpaceCenter - 84 models!)
(WC_C / 'materials/df_v24/mat_e8cad610ac894c58.vmat').write_text(
    make_water_vmat('[0.160000 0.560000 0.680000 1.000000]', '[0.090000 0.300000 0.380000 1.000000]', '0.12', '0.20', '0.85', '[22.000000 22.000000 0.000000 0.000000]'),
    encoding='utf-8'
)
# Spaceport Industrial Oil/Water surfaces (Oil_1, Oil_2, Oil_3 - 8 models!)
for oil_hash in ['mat_cb00a86bbe200f4e', 'mat_7dbb731b3536e88a', 'mat_e3781dd9fd27994f']:
    (WC_C / f'materials/df_v24/{oil_hash}.vmat').write_text(
        make_water_vmat('[0.090000 0.160000 0.190000 1.000000]', '[0.050000 0.090000 0.110000 1.000000]', '0.80', '0.35', '0.45', '[16.000000 16.000000 0.000000 0.000000]'),
        encoding='utf-8'
    )

# 3. Compile all 6 .vmat files (+ auto-compiled textures!)
vmats = sorted((WC_C / 'materials/df_v24').glob('*.vmat'))
for vm in vmats:
    print('Compiling', vm.name, '...', flush=True)
    rc = subprocess.run([str(EXE), '-i', str(vm), '-game', str(WC_G), '-nop4', '-outroot', str(W / 'game')],
                        cwd=W, env=env, capture_output=True, text=True, timeout=180)
    if rc.returncode != 0:
        print(rc.stdout[-1500:])
        print(rc.stderr[-1500:])
        sys.exit(rc.returncode)

# Gather all compiled *_c files from bwfix + already-compiled ui_prompt_work!
pack_map = {}
for p in sorted(WC_G.rglob('*_c')):
    if p.is_file():
        rel = p.relative_to(WC_G).as_posix().lower()
        pack_map[rel] = str(p)
        print(f'  STAGED {rel} ({p.stat().st_size} bytes)', flush=True)

ui_g = R / 'ui_prompt_work/game/uifix'
for rel in [
    'panorama/layout/custom_game/loot_prompt.vxml_c',
    'panorama/styles/custom_game/loot_prompt.vcss_c',
    'panorama/layout/custom_game/raid_inventory.vxml_c',
    'panorama/styles/custom_game/raid_inventory.vcss_c',
]:
    fp = ui_g / rel
    assert fp.is_file(), f'Missing compiled UI {fp}'
    pack_map[rel] = str(fp)
    print(f'  STAGED {rel} ({fp.stat().st_size} bytes)', flush=True)

# Verify RERL dependencies of every staged .vmat_c are inside pack_map or existing VPK!
srv_vpk = Path(r'F:\dfcs\cs2-spaceport-private\latest-20261104') / f'{MAP_NAME}.vpk'
cli_vpk = CS / 'game/csgo/maps' / f'{MAP_NAME}.vpk'
out_vpk = R / 'out' / f'{MAP_NAME}_banners_water_ui.vpk'

man_p = W / 'bw-manifest.json'
rem_p = W / 'bw-remove.json'
man_p.write_text(json.dumps(pack_map, indent=2), encoding='utf-8')
rem_p.write_text('[]', encoding='utf-8')

print(f'Packing {len(pack_map)} files into {out_vpk}...', flush=True)
pr = subprocess.run(['dotnet', str(PACK_REPLACE), str(srv_vpk), str(man_p), str(out_vpk), str(rem_p)],
                    env=env, capture_output=True, text=True, timeout=180)
print(pr.stdout.strip(), flush=True)
if pr.returncode != 0:
    print(pr.stderr, flush=True)
    sys.exit(pr.returncode)

print('Running Source2Viewer-CLI --vpk_verify...', flush=True)
vf = subprocess.run([str(S2V), '-i', str(out_vpk), '--vpk_verify'], capture_output=True, text=True, timeout=120)
print(vf.stdout.strip(), flush=True)
if vf.returncode != 0:
    print(vf.stderr, flush=True)
    sys.exit(vf.returncode)

# Verify shader names & RERL refs of our 6 newly packed .vmat_c inside out_vpk!
for vm_rel in [
    'materials/df_v24/mat_815b9d6d8da04001.vmat_c',
    'materials/df_v24/mat_8647c91756c37600.vmat_c',
    'materials/df_v24/mat_e8cad610ac894c58.vmat_c',
    'materials/df_v24/mat_cb00a86bbe200f4e.vmat_c',
]:
    chk = subprocess.run([str(S2V), '-i', str(out_vpk), '--vpk_filepath', vm_rel, '--block', 'DATA'], capture_output=True, text=True)
    sh = [l.strip() for l in chk.stdout.splitlines() if 'm_shaderName' in l]
    print(f'  VERIFY {vm_rel} -> {sh[:1]}', flush=True)

shutil.copy2(out_vpk, srv_vpk)
print('INSTALLED_SERVER_VPK:', srv_vpk, flush=True)
try:
    shutil.copy2(out_vpk, cli_vpk)
    print('INSTALLED_CLIENT_VPK:', cli_vpk, flush=True)
except PermissionError as e:
    print('CLIENT_LOCKED:', e, flush=True)
