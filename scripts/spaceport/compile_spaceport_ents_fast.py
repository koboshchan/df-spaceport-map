import io
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from srctools.dmx import Attribute, Element, ValueType

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

import argparse

ap = argparse.ArgumentParser()
ap.add_argument("--map-name", default="df_spaceport_release30_0")
ap.add_argument("--vmap", type=Path, default=None)
args = ap.parse_args()

MAP_NAME = args.map_name.strip()
SRC_VMAP = args.vmap if args.vmap is not None else Path(rf"F:\dfcs\df-spaceport-single-20261201\content\single\maps\{MAP_NAME}.vmap")
TMP_VMAP = Path(r"F:\dfcs\df-spaceport-single-20261201\content\single\maps\df_spaceport_ents_only.vmap")
GAME_DIR = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
RC_EXE = Path(r"F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\resourcecompiler.exe")
OUT_ENTS = GAME_DIR / "maps" / "df_spaceport_ents_only" / "entities" / "default_ents.vents_c"
DST_ENTS = GAME_DIR / "maps" / MAP_NAME / "entities" / "default_ents.vents_c"


def parse_vmap(text: str):
    hdr = text[: text.index('"CMapRootElement"')]
    m = re.search(r"format vmap (\d+)", hdr)
    fmt_ver = int(m.group(1)) if m else 40
    body = f"<!-- dmx encoding keyvalues2 4 format vmap {fmt_ver} -->\n" + text[text.index('"CMapRootElement"'):]
    body = re.sub(r'"uint64"\s+"([^"]+)"', r'"string" "__U64__\1"', body)
    return Element.parse(io.BytesIO(body.encode("utf-8")), unicode=True)[0], fmt_ver


def elem_cls(e):
    return e["entity_properties"].val_elem["classname"].val_str if "entity_properties" in e else ""


t0 = time.time()
root, fmt_ver = parse_vmap(SRC_VMAP.read_text(encoding="utf-8"))
world = root["world"].val_elem

stripped = 0
kept = 0


def strip_prop_static(e):
    global stripped, kept
    if "children" not in e:
        return
    keep = []
    for ch in e["children"].iter_elem():
        if elem_cls(ch) == "prop_static":
            stripped += 1
            continue
        kept += 1
        strip_prop_static(ch)
        keep.append(ch)
    e["children"] = Attribute.array("children", ValueType.ELEMENT, keep)


strip_prop_static(world)
b = io.BytesIO()
root.export_kv2(b, fmt_name="vmap", fmt_ver=fmt_ver, unicode="silent", flat=True)
text = re.sub(r'"string"\s+"__U64__([^"]+)"', r'"uint64" "\1"', b.getvalue().decode("utf-8"))
text = text.replace(f"encoding keyvalues2 1 format vmap {fmt_ver}", f"encoding keyvalues2 4 format vmap {fmt_ver}")
TMP_VMAP.write_text(text, encoding="utf-8")
print(f"Wrote {TMP_VMAP.name} ({TMP_VMAP.stat().st_size/1048576:.2f} MiB, stripped {stripped:,} prop_static, kept {kept:,} nodes) in {time.time()-t0:.1f}s", flush=True)

env = os.environ.copy()
for k in ["TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"]:
    p = Path(r"F:\dfcs\df-spaceport-single-20261201\env") / k
    p.mkdir(parents=True, exist_ok=True)
    env[k] = str(p)

r = subprocess.run(
    [str(RC_EXE), "-game", str(GAME_DIR), "-nop4", "-fshallow", "-entities", "-novpk", "-i", str(TMP_VMAP)],
    env=env, capture_output=True, text=True, timeout=180,
)
print(f"resourcecompiler rc={r.returncode} ({time.time()-t0:.1f}s)", flush=True)
if r.returncode != 0:
    print(r.stdout[-1500:], r.stderr[-500:], flush=True)
    sys.exit(r.returncode)

assert OUT_ENTS.is_file(), f"Missing {OUT_ENTS}"
DST_ENTS.parent.mkdir(parents=True, exist_ok=True)
DST_ENTS.write_bytes(OUT_ENTS.read_bytes())
print(f"Copied compiled entities ({DST_ENTS.stat().st_size:,} bytes) -> {DST_ENTS}", flush=True)
