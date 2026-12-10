"""Convert the Zero Dam BP_Breakable_Glass actor dump (probe `glassdump`) -> extracted/breakable_glass.json.

Input : extracted/glass_actors_dump.json  (358 actors: umap, actor, cls, loc, rot, scl, mats)
Output: extracted/breakable_glass.json     (one row per usable pane; CS2 centre / normal / angles / size)
Skips : unresolved attached children (root RelativeLocation ~ 0 => parent not resolved) and out-of-bounds panes.
Run   : python extract_breakable_glass_json.py [dump.json]
"""
import json
import math
import os
import sys
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True
ROOT = Path(r"F:\dfcs\df-zerodam-20261208")
sys.path.insert(0, str(ROOT))
import zd_glass_common as G  # noqa: E402

OX, OY, OZ = -129600.0, -275760.0, 6120.0
MAX_COORD = 15950.0


def ue_to_cs2_pos(p):
    return [G.SCALE * p[0] + OX, -G.SCALE * p[1] + OY, G.SCALE * p[2] + OZ]


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "extracted" / "glass_actors_dump.json"
    data = json.loads(src.read_bytes().decode("utf-8-sig"))
    rows, skipped = [], {"unresolved_attached": [], "out_of_bounds": [], "bad_class": []}
    for a in data:
        loc = a["loc"]
        pos = [float(loc["X"]), float(loc["Y"]), float(loc["Z"])]
        if max(abs(pos[0]), abs(pos[1]), abs(pos[2])) < 1000.0:  # root is attached to an unresolved parent
            skipped["unresolved_attached"].append(a["actor"])
            continue
        sz = G.pane_size_cs2(a["cls"], a.get("scl"))
        if sz is None:
            skipped["bad_class"].append(a["actor"])
            continue
        r = a.get("rot") or {}
        rot = [G.norm_deg(r.get("Pitch", 0.0)), G.norm_deg(r.get("Yaw", 0.0)), G.norm_deg(r.get("Roll", 0.0))]
        c = ue_to_cs2_pos(pos)
        ang, n = G.pane_qangle_cs2(rot)
        w, h = sz
        # all four corners must stay inside the playable cube
        _, wa, ha = G.pane_axes_cs2(rot)
        corners = [[c[i] + sx * w * 0.5 * wa[i] + sy * h * 0.5 * ha[i] for i in range(3)] for sx in (-1, 1) for sy in (-1, 1)]
        if any(max(abs(v) for v in p) > MAX_COORD for p in corners + [c]):
            skipped["out_of_bounds"].append(a["actor"])
            continue
        scl = a.get("scl")
        rows.append({
            "actor": a["actor"],
            "cls": a["cls"],
            "umap": a["umap"].split("/")[-1],
            "pos": [round(v, 3) for v in pos],                       # UE cm (root RelativeLocation == pane centre)
            "rot": [round(v, 5) for v in rot],                       # UE pitch,yaw,roll (normalised to [-180,180])
            "scale": [float(scl["X"]), float(scl["Y"]), float(scl["Z"])] if scl else [1.0, 1.0, 1.0],
            "pos_cs2": [round(v, 3) for v in c],
            "normal_cs2": [round(v, 5) for v in n],
            "angles_cs2": ang,                                       # [pitch,yaw,roll] for prop_physics (model +X = normal)
            "yaw_cs2": ang[1],
            "w_cs2": round(w, 3),                                    # unrounded CS2 width  (UE cm * scale * 0.36)
            "h_cs2": round(h, 3),
            "mat": (((a.get("mats") or [{}])[0].get("ObjectName", "") or "''").split("'") + ["", ""])[1],
        })
    out = ROOT / "extracted" / "breakable_glass.json"
    out.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(f"dump actors: {len(data)}  -> panes written: {len(rows)}  -> {out}")
    for k, v in skipped.items():
        print(f"  skipped {k}: {len(v)} {v[:6]}")


if __name__ == "__main__":
    main()
