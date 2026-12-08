#!/usr/bin/env python3
"""
Downscale White-Gold item textures (max 256px), container textures (max 512px),
and 2D HUD icons (max 128px) so all 24 animated containers + 351 items + 352 icons
fit cleanly inside the 2 GiB single-VPK ceiling on df_spaceport_release30_0.vpk.
"""
import os, subprocess, sys
from pathlib import Path
from PIL import Image

CONTENT = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single")
GAME = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
RC = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourcecompiler.exe")
OUTROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\game")

def cap_pngs(folder: Path, max_dim: int) -> int:
    changed = 0
    for p in folder.rglob("*.png"):
        with Image.open(p) as im:
            w, h = im.size
            if max(w, h) > max_dim:
                scale = max_dim / float(max(w, h))
                nw = max(4, int(round(w * scale)))
                nh = max(4, int(round(h * scale)))
                im2 = im.resize((nw, nh), Image.LANCZOS)
                im2.save(p)
                changed += 1
    return changed

def compile_batch(files: list[Path], label: str, batch_size: int = 80):
    print(f"Recompiling {len(files)} {label}...", flush=True)
    for i in range(0, len(files), batch_size):
        chunk = files[i:i+batch_size]
        cmd = [str(RC), "-game", str(GAME), "-nop4", "-f", "-outroot", str(OUTROOT)]
        for f in chunk:
            cmd.extend(["-i", str(f)])
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(f"  WARN batch {i}: rc={r.returncode} {r.stdout[-300:]} {r.stderr[-300:]}", flush=True)
            # fallback 1-by-1
            for f in chunk:
                r1 = subprocess.run([str(RC), "-game", str(GAME), "-nop4", "-f", "-outroot", str(OUTROOT), "-i", str(f)], capture_output=True, text=True)
                if r1.returncode != 0:
                    print(f"    FAIL {f.name}", flush=True)

def main():
    c1 = cap_pngs(CONTENT / "materials/df_items_all", 256)
    c2 = cap_pngs(CONTENT / "materials/df_containers", 512)
    c3 = cap_pngs(CONTENT / "panorama/images/custom_game/df_items_all", 128)
    print(f"Resized PNGs: items_all={c1}, containers={c2}, icons={c3}", flush=True)

    # Recompile materials & vtex icons (force -f so updated PNGs regenerate .vtex_c!)
    item_vmats = sorted((CONTENT / "materials/df_items_all").rglob("*.vmat"))
    cnt_vmats = sorted((CONTENT / "materials/df_containers").rglob("*.vmat"))
    icon_vtex = sorted((CONTENT / "panorama/images/custom_game/df_items_all").rglob("*.vtex"))

    compile_batch(item_vmats, "item materials", batch_size=80)
    compile_batch(cnt_vmats, "container materials", batch_size=40)
    compile_batch(icon_vtex, "2D HUD icons", batch_size=100)

    # Measure new compiled sizes
    for label, d in [
        ("materials/df_items_all", GAME / "materials/df_items_all"),
        ("materials/df_containers", GAME / "materials/df_containers"),
        ("panorama/images/df_items_all", GAME / "panorama/images/custom_game/df_items_all"),
    ]:
        tot = sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
        print(f"  Compiled {label:32s}: {tot/1048576:6.2f} MiB", flush=True)

if __name__ == "__main__":
    main()
