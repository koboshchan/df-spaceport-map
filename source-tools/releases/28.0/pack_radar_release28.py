import os, sys, json, shutil, hashlib, subprocess
from pathlib import Path

os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
sys.dont_write_bytecode = True

MAP_NAME = 'df_spaceport_release28_0'
R = Path(r'F:\dfcs\df-spaceport-single-20261201')
RW = R / 'radar_work'
RC_C = RW / 'content/radar'
RC_G = RW / 'game/radar'
CS = Path(r'F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive')
EXE = CS / 'game/bin/win64/resourcecompiler.exe'
S2V = Path(r'F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe')
PACK_REPLACE = Path(r'F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll')

if RW.exists():
    shutil.rmtree(RW)
(RC_C / 'panorama/images/overheadmaps').mkdir(parents=True, exist_ok=True)
(RC_G / 'resource/overviews').mkdir(parents=True, exist_ok=True)

for jpath, target in [(RW / 'game/csgo', CS / 'game/csgo'), (RW / 'game/core', CS / 'game/core')]:
    subprocess.run(['cmd', '/c', 'mklink', '/J', str(jpath), str(target)], check=True, capture_output=True)

gi = (CS / 'game/csgo/gameinfo.gi').read_text(encoding='utf-8')
gi = gi.replace('Game\tcsgo', 'Game\tradar\n\t\t\tGame\tcsgo').replace('Mod\t\tcsgo', 'Mod\t\tradar')
(RC_G / 'gameinfo.gi').write_text(gi, encoding='utf-8')

env = os.environ.copy()
for k in ['TEMP', 'TMP', 'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME']:
    p = R / 'env' / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)

# Stage crisp 1024x1024 Spaceport radar PNG + .vtex source matching Valve cs_office_radar_psd.vtex_c!
png_dst = RC_C / f'panorama/images/overheadmaps/{MAP_NAME}_radar.png'
shutil.copy2(R / 'spaceport_radar_1024.png', png_dst)

vtex_src = RC_C / f'panorama/images/overheadmaps/{MAP_NAME}_radar_psd.vtex'
vtex_src.write_text(f'''<!-- dmx encoding keyvalues2_noids 1 format vtex 1 -->
"CDmeVtex"
{{
\t"m_inputTextureArray" "element_array"
\t[
\t\t"CDmeInputTexture"
\t\t{{
\t\t\t"m_name" "string" "0"
\t\t\t"m_fileName" "string" "panorama/images/overheadmaps/{MAP_NAME}_radar.png"
\t\t\t"m_colorSpace" "string" "srgb"
\t\t\t"m_typeString" "string" "2D"
\t\t\t"m_imageProcessorArray" "element_array"
\t\t\t[
\t\t\t]
\t\t}}
\t]
\t"m_outputTypeString" "string" "2D"
\t"m_outputFormat" "string" "BGRA8888"
\t"m_outputClearColor" "vector4" "0 0 0 0"
\t"m_nOutputMinDimension" "int" "0"
\t"m_nOutputMaxDimension" "int" "1024"
\t"m_textureOutputChannelArray" "element_array"
\t[
\t\t"CDmeTextureOutputChannel"
\t\t{{
\t\t\t"m_inputTextureArray" "string_array"
\t\t\t[
\t\t\t\t"0"
\t\t\t]
\t\t\t"m_srcChannels" "string" "rgba"
\t\t\t"m_dstChannels" "string" "rgba"
\t\t\t"m_mipAlgorithm" "CDmeImageProcessor"
\t\t\t{{
\t\t\t\t"m_algorithm" "string" "None"
\t\t\t\t"m_stringArg" "string" ""
\t\t\t\t"m_vFloat4Arg" "vector4" "0 0 0 0"
\t\t\t}}
\t\t\t"m_outputColorSpace" "string" "srgb"
\t\t}}
\t]
\t"m_vClamp" "vector3" "1 1 0"
\t"m_bNoLod" "bool" "1"
}}
''', encoding='utf-8')

print('Compiling Spaceport 1024x1024 radar VTEX...', flush=True)
rc = subprocess.run([str(EXE), '-i', str(vtex_src), '-game', str(RC_G), '-nop4', '-fshallow', '-outroot', str(RW / 'game')],
                    cwd=RW, env=env, capture_output=True, text=True, timeout=120)
if rc.returncode != 0:
    print(rc.stdout[-1500:])
    print(rc.stderr[-1500:])
    sys.exit(rc.returncode)

vtex_c = RC_G / f'panorama/images/overheadmaps/{MAP_NAME}_radar_psd.vtex_c'
assert vtex_c.is_file(), f'Missing compiled {vtex_c}'
chk = subprocess.run([str(S2V), '-i', str(vtex_c), '--block', 'DATA'], capture_output=True, text=True)
print('Compiled radar VTEX DATA:\n', '\n'.join(chk.stdout.splitlines()[:25]), flush=True)

# Write resource/overviews/df_spaceport_release28_0.txt
ov_txt = RC_G / f'resource/overviews/{MAP_NAME}.txt'
ov_txt.write_text(f'''"{MAP_NAME}"
{{
\t"material"\t"overviews/{MAP_NAME}"
\t"pos_x"\t\t"-14747.33"
\t"pos_y"\t\t"12111.02"
\t"scale"\t\t"28.759074"
}}
''', encoding='utf-8')

# Also check if panorama/images/overheadmaps/{MAP_NAME}_radar.vtex_c or .png is ever referenced — pack BOTH _radar_psd.vtex_c and overview txt!
src_vpk = R / f'out/{MAP_NAME}.vpk'
out_vpk = R / f'out/{MAP_NAME}_with_radar.vpk'
man = {
    f'panorama/images/overheadmaps/{MAP_NAME}_radar_psd.vtex_c': str(vtex_c),
    f'resource/overviews/{MAP_NAME}.txt': str(ov_txt),
}
man_p = RW / 'radar-manifest.json'
rem_p = RW / 'radar-remove.json'
man_p.write_text(json.dumps(man, indent=2), encoding='utf-8')
rem_p.write_text('[]', encoding='utf-8')

print('Packing radar into df_spaceport_release28_0.vpk via PackReplace.dll...', flush=True)
rp = subprocess.run(['dotnet', str(PACK_REPLACE), str(src_vpk), str(man_p), str(out_vpk), str(rem_p)],
                    capture_output=True, text=True, timeout=600)
print(rp.stdout.strip(), flush=True)
if rp.returncode != 0:
    print('STDERR:', rp.stderr, flush=True)
    sys.exit(rp.returncode)

print('Verifying --vpk_verify...', flush=True)
vr = subprocess.run([str(S2V), '-i', str(out_vpk), '--vpk_verify'], capture_output=True, text=True, timeout=300)
assert vr.returncode == 0, (vr.stdout, vr.stderr)
print('Source2Viewer-CLI --vpk_verify: PASS', flush=True)

# Replace out/df_spaceport_release28_0.vpk cleanly
shutil.move(str(out_vpk), str(src_vpk))

def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for ch in iter(lambda: f.read(4*1024*1024), b''):
            h.update(ch)
    return h.hexdigest()

sha = sha256_file(src_vpk)
srv_dst = Path(r'F:\dfcs\cs2-spaceport-private\latest-20261104') / f'{MAP_NAME}.vpk'
shutil.copy2(src_vpk, srv_dst)
assert sha256_file(srv_dst) == sha

vpr_p = Path(r'F:\dfcs\cs2-spaceport-private\itemspawner\verified-pack-receipt.json')
vpr = json.loads(vpr_p.read_text(encoding='utf-8'))
vpr['map'] = MAP_NAME
vpr['vpkSha256'] = sha
vpr_p.write_text(json.dumps(vpr, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

print(f'RADAR PACKED & DEPLOYED TO SERVER: {src_vpk.stat().st_size/1048576:.2f} MiB, sha256={sha[:16]}', flush=True)
