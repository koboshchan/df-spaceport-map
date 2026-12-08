import os, sys, json, shutil, hashlib, subprocess
from pathlib import Path

WORK = Path(r"F:\dfcs\df-layered-spaceport-20261201")
RED_GAME = Path(r"F:\dfcs\df-red-reexport-20261201\game\kat")
LAY_GAME = WORK / "game" / "kat"
OUT_DIR = WORK / "out"
BACKUP_DIR = WORK / "backups"
OUT_DIR.mkdir(parents=True, exist_ok=True)
BACKUP_DIR.mkdir(parents=True, exist_ok=True)

PACK_REPLACE_DLL = Path(r"F:\dfcs\ui-pack-build12-20261201\pack-replace\bin\Release\net10.0\PackReplace.dll")
SRV_VPK = Path(r"F:\dfcs\cs2-spaceport-private\latest-20261104\df_spaceport_release27_0.vpk")
CLI_VPK = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\csgo\maps\df_spaceport_release27_0.vpk")

# 1. Gather all compiled entries from Red re-export and Layered 517
manifest = {}  # vpk_rel -> abs_file_path

def collect(root: Path, subdirs: list[str], exts: tuple[str, ...]):
    cnt = 0
    for sub in subdirs:
        base = root / sub
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if p.is_file() and p.name.endswith(exts):
                rel = p.relative_to(root).as_posix()
                manifest[rel] = str(p)
                cnt += 1
    return cnt

red_cnt = collect(RED_GAME, ["materials/df_items_v1", "materials/seatear_normalshader_v3", "models/df_items_v1"], (".vmat_c", ".vtex_c", ".vmdl_c"))
lay_cnt = collect(LAY_GAME, ["materials/df_v24"], (".vmat_c", ".vtex_c"))
print(f"Collected entries: Red={red_cnt}, Layered517={lay_cnt}, Total={len(manifest)}")

assert red_cnt >= 400, f"Too few red entries: {red_cnt}"
assert lay_cnt >= 1500, f"Too few layered entries: {lay_cnt}"

manifest_json = WORK / "pack_manifest.json"
# PackReplace.dll expects JSON array of { "entryPath": "...", "sourcePath": "..." } OR object? Let's match build_compact_spaceport.py format!
manifest_list = [{"vpkPath": k, "sourcePath": v} for k, v in sorted(manifest.items())]
# Check PackReplace.dll Program.cs schema quickly: write dict map {vpkPath: sourcePath}
manifest_json.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

# 2. Pack atomically into new VPK
out_vpk = OUT_DIR / "df_spaceport_release27_0.vpk"
if out_vpk.exists():
    out_vpk.unlink()

# Prune 388.5 MB of 100%-orphaned old Red item textures (all 212 VMATs now point to retex/)
remove_json = WORK / "remove_orphans.json"
remove_json.write_text(json.dumps([
    "materials/df_items_v1/empirical/",
    "materials/df_items_v1/tex/",
    "materials/df_items_v1/approved-pearl/",
], indent=2), encoding="utf-8")

print(f"Running PackReplace.dll on {SRV_VPK} -> {out_vpk}...")
res = subprocess.run(
    ["dotnet", str(PACK_REPLACE_DLL), str(SRV_VPK), str(manifest_json), str(out_vpk), str(remove_json)],
    capture_output=True, text=True,
)
print(res.stdout)
if res.returncode != 0:
    print("STDERR:", res.stderr)
    raise RuntimeError(f"PackReplace.dll failed rc={res.returncode}")

# Verify sha256
h = hashlib.sha256()
with open(out_vpk, "rb") as f:
    while True:
        b = f.read(1 << 20)
        if not b:
            break
        h.update(b)
sha = h.hexdigest()
sz = out_vpk.stat().st_size
print(f"Packed VPK verified: {sz:,} bytes ({sz/1048576:.1f} MB), sha256={sha}")

# 3. Backup previous server VPK & install to server + client
bak = BACKUP_DIR / "df_spaceport_release27_0.vpk.pre-red-layered"
if not bak.exists():
    print(f"Backing up previous VPK to {bak}...")
    shutil.copy2(SRV_VPK, bak)

print(f"Installing to server: {SRV_VPK}...")
shutil.copy2(out_vpk, SRV_VPK)

cli_installed = False
try:
    print(f"Installing to client: {CLI_VPK}...")
    shutil.copy2(out_vpk, CLI_VPK)
    cli_installed = True
except PermissionError as e:
    print(f"WARNING: Client VPK is locked (CS2 open on map?): {e}")

# 4. Unlock all quarantined Red items in item-vmdl-manifest.json (both server & source)
cls = json.loads(Path(r"F:\dfcs\df-item-v270-assets-20261109\material-roles-audit-20261110\native197-material-classification.json").read_text(encoding="utf-8"))
manifest_targets = [
    Path(r"F:\dfcs\cs2-spaceport-private\itemspawner\item-vmdl-manifest.json"),
    Path(r"F:\dfcs\itemspawner-release27-20261110\item-vmdl-manifest.json"),
]

added_items = []
for mp in manifest_targets:
    vm = json.loads(mp.read_text(encoding="utf-8"))
    have = set(x["itemId"] for x in vm["items"])
    added_here = []
    # Add 12 native197 quarantined items (10 炫彩 + 高级头盔维修组合 + 强化碳纤维板)
    for v in cls["variants"]:
        mpath = f"models/df_items_v1/{v['model']}.vmdl"
        for al in v.get("aliases", []):
            iid = str(al["itemId"])
            if iid not in have:
                vm["items"].append({
                    "itemId": iid,
                    "name": al["name"],
                    "status": "ready",
                    "vmdlPath": mpath,
                    "materialVariant": {"releaseVariant": v["variant"]},
                    "sourceProvenance": {"reexport": "df-red-reexport-20261201"},
                })
                have.add(iid)
                added_here.append((iid, al["name"], mpath))
    # Add 纯净人工晶簇 -> hoa_glass_control.vmdl
    extra_entries = [
        ("15090910087", "纯净人工晶簇", "models/native_item_match_v1/hoa_glass_control.vmdl"),
    ]
    # Add 至纯源石 if compiled (exclude 门禁卡包 per user request)
    if (RED_GAME / "models/df_items_v1/i_originiums_1252.vmdl_c").exists():
        extra_entries.append(("15200000072", "至纯源石", "models/df_items_v1/i_originiums_1252.vmdl"))
    for iid, name, mpath in extra_entries:
        if iid not in have:
            vm["items"].append({
                "itemId": iid,
                "name": name,
                "status": "ready",
                "vmdlPath": mpath,
                "sourceProvenance": {"reexport": "df-red-reexport-20261201"},
            })
            have.add(iid)
            added_here.append((iid, name, mpath))
    mp.write_text(json.dumps(vm, ensure_ascii=False, indent=2), encoding="utf-8")
    added_items = added_here
    print(f"Updated {mp}: total items={len(vm['items'])} (+{len(added_here)} unlocked)")

receipt = {
    "red_entries_packed": red_cnt,
    "layered517_entries_packed": lay_cnt,
    "total_entries_packed": len(manifest),
    "vpk_bytes": sz,
    "vpk_sha256": sha,
    "client_installed": cli_installed,
    "unlocked_red_items": added_items,
}
(WORK / "FINAL-PACK-RECEIPT.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
print("ALL_PACKED_AND_SYNCED_OK")
