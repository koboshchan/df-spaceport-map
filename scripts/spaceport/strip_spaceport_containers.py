import json
import math
import pathlib
import re
import shutil
import struct
import subprocess
import tempfile

VMAP_PATH = pathlib.Path(r"F:\dfcs\df-spaceport-single-20261201\content\single\maps\df_spaceport_release30_0.vmap")
BACKUP_PATH = pathlib.Path(r"F:\dfcs\df-spaceport-single-20261201\content\single\maps\df_spaceport_release30_0.pre_container_strip.bak.vmap")
VPK_PATH = pathlib.Path(r"F:\dfcs\df-containers-20261204\out\df_spaceport_release30_0.vpk")
S2V_CLI = r"F:\dfcs\spaceport-kat-rebuild-20261105\vrf\Source2Viewer-CLI.exe"
OUT_JSON = pathlib.Path(r"F:\dfcs\cs2-spaceport-private\itemspawner\spaceport_containers.json")
OUT_JSON_WORK = pathlib.Path(r"F:\dfcs\df-containers-20261204\out\spaceport_containers.json")

# Exact 1-to-1 verified mapping of Spaceport static container models -> our 47 animated container IDs.
# Value None = paired inner tray/lid mesh that shares exact coordinates with its parent crate (strip only, don't double-spawn).
STATIC_TO_ANIM = {
    "models/df_v24/l_19b1ad9fff477a53.vmdl": "safe_code",
    "models/df_v24/l_739b12e721d3c311.vmdl": "small_safe",
    "models/df_v24/l_4fe5a0319818107c.vmdl": "aviation_crate",
    "models/df_v24/l_d0f094a4bbfc8f2d.vmdl": "flight_case",
    "models/df_v24/l_55ad453ce920d222.vmdl": "briefcase",
    "models/df_v24/l_d53679c3505c513e.vmdl": "luxury_suitcase",
    "models/df_v24/l_82323391c52e033e.vmdl": "drawer_cabinet",
    "models/df_v24/l_2d993fb74dae2ead.vmdl": "computer_case",
    "models/df_v24/l_c7ae5d4a53d2929b.vmdl": "server_rack",
    "models/df_v24/l_00d3adedfdc59202.vmdl": "personal_locker",
    "models/df_v24/l_cd99d50e4fab1704.vmdl": "large_weapon_crate",
    "models/df_compact/c_4b017013396dc0a6.vmdl": None,  # paired inner tray of l_cd99d50e4fab1704
    "models/df_v24/l_aefda1acc1c7a06a.vmdl": "ammo_crate",
    "models/df_v24/l_eb52635dc2e36a40.vmdl": "ammo_crate",
    "models/df_compact/c_913acb0ff8961db7.vmdl": None,  # paired inner insert of ammo_crate
    "models/df_v24/l_a95d72065a8e61ff.vmdl": "large_weapon_crate",
    "models/df_v24/l_a8ee40b4bd28000a.vmdl": "plastic_crate",
    "models/df_v24/l_adbcb6355e464eb4.vmdl": "express_box",
    "models/df_v24/l_92bf66c0b7dda29b.vmdl": "paper_box",
    "models/df_v24/l_6da6efbe7da7607c.vmdl": "medical_kit",
    "models/df_v24/l_46ead8b19f0cb1ad.vmdl": "med_supply_pile",
    "models/df_v24/l_b2ec185612836c5d.vmdl": "operational_bag",
    "models/df_v24/l_ebddb29a5da7d2ab.vmdl": "laptop_bag",
    "models/df_v24/l_570ad7062d756308.vmdl": "tool_cabinet",
    "models/df_v24/l_3491ae272658f952.vmdl": "tool_cabinet_b",
    "models/df_v24/l_097707dc61b65127.vmdl": "dumpster",
    "models/df_v24/l_cd7950e051086537.vmdl": "clothing",
    "models/df_v24/l_d4c3189d69e3fc64.vmdl": "lab_coat",
    "models/df_v24/l_d691ce4fa4880b04.vmdl": "hanging_coat",
    "models/df_v24/l_80f64a7af8de4592.vmdl": "hanging_coat",
}

def read_vpk_index(p):
    idx = {}
    with open(p, "rb") as f:
        sig, ver, tree_sz = struct.unpack("<III", f.read(12))
        if ver == 2:
            f.read(16)
        data_off = f.tell() + tree_sz
        def rstr():
            buf = bytearray()
            while True:
                b = f.read(1)
                if not b or b == b"\x00":
                    return buf.decode("utf-8", "ignore")
                buf += b
        while True:
            ext = rstr()
            if not ext:
                break
            while True:
                path = rstr()
                if not path:
                    break
                while True:
                    name = rstr()
                    if not name:
                        break
                    crc, pre_len, aidx, eoff, elen, term = struct.unpack("<IHHIIH", f.read(18))
                    pre = f.read(pre_len) if pre_len else b""
                    rel = f"{path}/{name}.{ext}" if path != " " else f"{name}.{ext}"
                    idx[rel] = (data_off + eoff, elen, pre)
    return idx

def get_zmin_map():
    """Measure exact zmin of each static model and animated model in VPK so bottom Z matches to 0.1u."""
    idx = read_vpk_index(VPK_PATH)
    zmin_static = {}
    zmin_anim = {}
    with tempfile.TemporaryDirectory() as td, open(VPK_PATH, "rb") as f:
        def measure(rel):
            if rel not in idx:
                return 0.0
            off, ln, pre = idx[rel]
            f.seek(off)
            tp = pathlib.Path(td) / (rel.replace("/", "_"))
            tp.write_bytes(pre + f.read(ln))
            out = subprocess.run([S2V_CLI, "-i", str(tp), "--all"], capture_output=True, text=True)
            mins = re.findall(r"m_vMinBounds\s*=\s*\[\s*([-\d.eE+]+),\s*([-\d.eE+]+),\s*([-\d.eE+]+)\s*\]", out.stdout)
            return float(mins[0][2]) if mins else 0.0

        for smdl, cid in STATIC_TO_ANIM.items():
            if cid is None:
                continue
            zmin_static[smdl] = measure(smdl + "_c")
            if cid not in zmin_anim:
                zmin_anim[cid] = measure(f"models/df_containers/{cid}/{cid}.vmdl_c")
    return zmin_static, zmin_anim

def main():
    if not BACKUP_PATH.exists():
        shutil.copy2(VMAP_PATH, BACKUP_PATH)
        print(f"Backed up original VMAP -> {BACKUP_PATH}")

    zmin_static, zmin_anim = get_zmin_map()
    print("Measured Z-bottom offsets for static vs animated models:")
    for smdl, cid in STATIC_TO_ANIM.items():
        if cid:
            dz = round(zmin_static[smdl] - zmin_anim[cid], 2)
            if abs(dz) > 1.0:
                print(f"  {pathlib.Path(smdl).stem:20s} -> {cid:20s} zmin_stat={zmin_static[smdl]:6.1f} zmin_anim={zmin_anim[cid]:6.1f} dz={dz:+.2f}")

    src = BACKUP_PATH.read_text(encoding="utf-8", errors="ignore")
    print(f"Loaded VMAP: {len(src):,} chars")

    # 1. Scan all EditGameClassProps blocks and identify target static container EGPs
    re_id = re.compile(r'"id"\s+"elementid"\s+"([0-9a-f-]+)"')
    re_cls = re.compile(r'"classname"\s+"string"\s+"([^"]+)"')
    re_mdl = re.compile(r'"model"\s+"string"\s+"([^"]+)"')
    re_ep = re.compile(r'"entity_properties"\s+"element"\s+"([0-9a-f-]+)"')
    re_orig = re.compile(r'"origin"\s+"vector3"\s+"([^"]+)"')
    re_ang = re.compile(r'"angles"\s+"qangle"\s+"([^"]+)"')

    def iter_dmx_blocks(text, block_type):
        token = f'"{block_type}"'
        pos = 0
        n = len(text)
        while True:
            idx = text.find(token, pos)
            if idx == -1:
                break
            line_start = text.rfind("\n", 0, idx) + 1
            brace = text.find("{", idx)
            if brace == -1:
                break
            depth = 0
            p = brace
            while p < n:
                ch = text[p]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        end = p + 1
                        while end < n and text[end] in " \t\r\n,":
                            end += 1
                        yield line_start, end, text[idx:p+1]
                        pos = end
                        break
                p += 1
            else:
                break

    egp_to_mdl = {}
    remove_spans = []

    for ls, end, blk in iter_dmx_blocks(src, "EditGameClassProps"):
        mc = re_cls.search(blk)
        if not mc or mc.group(1) != "prop_static":
            continue
        mm = re_mdl.search(blk)
        if not mm:
            continue
        mdl = mm.group(1)
        if mdl in STATIC_TO_ANIM:
            mi = re_id.search(blk)
            if mi:
                egp_to_mdl[mi.group(1)] = mdl
                remove_spans.append((ls, end))

    print(f"Found {len(egp_to_mdl)} static container EditGameClassProps to strip")

    # 2. Scan all CMapEntity blocks referencing those EGPs
    ent_ids_to_remove = set()
    exported = []
    for ls, end, blk in iter_dmx_blocks(src, "CMapEntity"):
        mep = re_ep.search(blk)
        if not mep or mep.group(1) not in egp_to_mdl:
            continue
        mdl = egp_to_mdl[mep.group(1)]
        mi = re_id.search(blk)
        if mi:
            ent_ids_to_remove.add(mi.group(1))
        remove_spans.append((ls, end))

        cid = STATIC_TO_ANIM[mdl]
        if cid is None:
            continue
        mo = re_orig.search(blk)
        ma = re_ang.search(blk)
        if not mo:
            continue
        x, y, z = map(float, mo.group(1).split())
        pitch, yaw, roll = map(float, ma.group(1).split()) if ma else (0.0, 0.0, 0.0)
        # Skip underground outliers
        if z < -400.0 or z > 2000.0:
            continue
        # Verified +90-deg Z alignment (M_BASIS turns UE +Y -> CS2 +X, so ANIM = Rz(+90) * STAT => anim_yaw = stat_yaw - 90)
        anim_yaw = round((yaw - 90.0) % 360.0, 2)
        dz = zmin_static[mdl] - zmin_anim[cid]
        exported.append({
            "id": cid,
            "x": round(x, 2),
            "y": round(y, 2),
            "z": round(z + dz, 2),
            "pitch": 0.0,
            "yaw": anim_yaw,
            "roll": 0.0,
            "src": pathlib.Path(mdl).stem,
        })

    print(f"Found {len(ent_ids_to_remove)} CMapEntity blocks to strip, {len(exported)} exact animated container spawns exported")

    # 3. Also remove `"element" "<ent_id>",` references from children arrays in a single pass!
    # First cut all block spans in reverse order
    remove_spans.sort(key=lambda t: t[0])
    out_parts = []
    cur = 0
    for ls, end in remove_spans:
        if ls < cur:
            continue
        out_parts.append(src[cur:ls])
        cur = end
    out_parts.append(src[cur:])
    stripped = "".join(out_parts)

    # Remove children references matching ent_ids_to_remove
    ref_re = re.compile(r'^[ \t]*"element"\s+"([0-9a-f-]+)",?\r?\n', re.MULTILINE)
    removed_refs = 0
    def ref_repl(m):
        nonlocal removed_refs
        if m.group(1) in ent_ids_to_remove:
            removed_refs += 1
            return ""
        return m.group(0)

    stripped = ref_re.sub(ref_repl, stripped)
    print(f"Removed {removed_refs} children element references (expected {len(ent_ids_to_remove)})")
    assert removed_refs == len(ent_ids_to_remove), f"Ref mismatch: {removed_refs} vs {len(ent_ids_to_remove)}"

    # Verify zero static container models remain in VMAP
    for smdl in STATIC_TO_ANIM:
        cnt = stripped.count(smdl)
        assert cnt == 0, f"{smdl} still appears {cnt} times in stripped VMAP!"

    VMAP_PATH.write_text(stripped, encoding="utf-8")
    print(f"Wrote stripped VMAP -> {VMAP_PATH} ({VMAP_PATH.stat().st_size:,} bytes)")

    # Write exact container spawn list for ItemSpawner plugin
    payload = json.dumps(exported, indent=2)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(payload, encoding="utf-8")
    OUT_JSON_WORK.write_text(payload, encoding="utf-8")
    print(f"Wrote {len(exported)} exact container transforms -> {OUT_JSON}")

if __name__ == "__main__":
    main()
