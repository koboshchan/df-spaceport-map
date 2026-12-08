$ErrorActionPreference = 'Stop'
$env:TEMP = 'F:\dfcs\tmp'
$env:TMP = 'F:\dfcs\tmp'
$env:LOCALAPPDATA = 'F:\dfcs\localappdata'
$env:APPDATA = 'F:\dfcs\appdata'
$env:USERPROFILE = 'F:\dfcs\profile'
$env:HOME = 'F:\dfcs\profile'
$env:NUGET_PACKAGES = 'F:\dfcs\nuget'
$env:DOTNET_CLI_HOME = 'F:\dfcs\dotnet_home'
$env:PYTHONDONTWRITEBYTECODE = '1'
New-Item -ItemType Directory -Force -Path $env:TEMP, $env:LOCALAPPDATA, $env:APPDATA, $env:USERPROFILE | Out-Null

$rc = 'F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourcecompiler.exe'
$vmap = 'F:\dfcs\df-spaceport-single-20261201\content\single\maps\df_spaceport_release28_0.vmap'
$game = 'F:\dfcs\df-spaceport-single-20261201\game\single'
$outroot = 'F:\dfcs\df-spaceport-single-20261201\game'
$py = 'F:\dfcs\spaceport-kat-rebuild-20261105\material-venv\Scripts\python.exe'
$packer = 'F:\dfcs\df-spaceport-single-20261201\pack_v5_doors_preserve_overlays.py'

$v4bak = 'F:\dfcs\df-spaceport-single-20261201\game\single\maps\df_spaceport_release28_0.v4.bak.vpk'
$curvpk = 'F:\dfcs\df-spaceport-single-20261201\game\single\maps\df_spaceport_release28_0.vpk'
if (-not (Test-Path $v4bak)) {
    Copy-Item $curvpk $v4bak
}

Write-Host "[$(Get-Date -Format 'HH:mm:ss')] Compiling entities-only for df_spaceport_release28_0.vmap (static world/phys unchanged since v4!)..."
& $rc -i $vmap -game $game -nop4 -fshallow -outroot $outroot -entities -nobakedlighting
if ($LASTEXITCODE -ne 0) {
    Write-Error "resourcecompiler failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

Write-Host "[$(Get-Date -Format 'HH:mm:ss')] Compile succeeded! Packing with all overlays preserved..."
& $py $packer df_spaceport_release28_0
if ($LASTEXITCODE -ne 0) {
    Write-Error "pack_v5_doors_preserve_overlays.py failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}
Write-Host "[$(Get-Date -Format 'HH:mm:ss')] V5 DOORS COMPILE + PACK + VERIFY COMPLETE!"
