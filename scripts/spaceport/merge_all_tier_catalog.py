#!/usr/bin/env python3
"""
Merge all newly compiled White (Q1) -> Gold (Q5) Delta Force items + 2D Panorama icons
into F:\dfcs\cs2-spaceport-private\itemspawner\ (manifest.json, item-vmdl-manifest.json,
items-catalog.json, df_icon_map.json, verified-pack-receipt.json).
"""
import hashlib
import json
import shutil
from collections import Counter
from pathlib import Path

WORK = Path(r"F:\dfcs\df-containers-20261204")
CAT_DIR = Path(r"F:\dfcs\cs2-spaceport-private\itemspawner")
BACKUP_DIR = WORK / "catalog_backup_pre_alltiers"
GAME_ROOT = Path(r"F:\dfcs\df-spaceport-single-20261201\game\single")
REPO_DIR = Path(r"F:\dfcs\cs2-raid-repo\plugins\ItemSpawner")

CAT_TO_TAG = {
    "electronics": (1, 101),
    "medical": (1, 102),
    "tools": (1, 103),
    "intel": (1, 104),
    "household": (1, 105),
    "food": (1, 106),
    "craft": (1, 107),
    "energy": (1, 108),
    "treasure": (1, 107),
    "meds": (7, 701),
    "repair": (7, 702),
    "keycard": (8, 801),
}

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()

def clean_text(s: str) -> str:
    return "".join(ch for ch in (s or "") if ord(ch) >= 32).strip()

def main():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    for fn in ["manifest.json", "item-vmdl-manifest.json", "items-catalog.json", "df_icon_map.json", "verified-pack-receipt.json"]:
        src = CAT_DIR / fn
        dst = BACKUP_DIR / fn
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
            print(f"Backed up {fn} -> {dst}")

    all_items = json.loads((WORK / "all_tier_items.json").read_text(encoding="utf-8"))
    compiled_keys = set(json.loads((WORK / "compiled_item_keys.json").read_text(encoding="utf-8")))
    icon_dir = GAME_ROOT / "panorama/images/custom_game/df_items_all"
    compiled_icons = {p.name[:-len(".vtex_c")] for p in icon_dir.glob("ic_*.vtex_c")}  # e.g. ic_m_...

    # Load existing server catalogs from backup (idempotent re-runs!)
    manifest = json.loads((BACKUP_DIR / "manifest.json").read_text(encoding="utf-8"))
    vmdl_man = json.loads((BACKUP_DIR / "item-vmdl-manifest.json").read_text(encoding="utf-8"))
    enriched = json.loads((BACKUP_DIR / "items-catalog.json").read_text(encoding="utf-8"))
    icon_map = json.loads((BACKUP_DIR / "df_icon_map.json").read_text(encoding="utf-8"))
    receipt = json.loads((BACKUP_DIR / "verified-pack-receipt.json").read_text(encoding="utf-8"))

    manifest_by_id = {r["id"]: r for r in manifest}
    vmdl_by_id = {r["itemId"]: r for r in vmdl_man["items"]}
    enriched_by_id = {r["id"]: r for r in enriched}
    id_to_class = dict(icon_map.get("idToClass", {}))
    receipt_models = set(receipt.get("models", []))

    added_manifest = 0
    added_vmdl = 0
    updated_vmdl = 0
    added_enriched = 0
    added_icons = 0
    skipped_uncompiled = 0
    tier_counts_ready = Counter()

    for it in all_items:
        iid = str(it["id"]).strip()
        vmdl = str(it.get("vmdl", "")).strip()
        quality = int(it.get("quality", 1))
        cat = str(it.get("category", "household")).strip() or "household"
        name_en = clean_text(it.get("name_en", "")) or iid
        name_zh = clean_text(it.get("name_zh", "")) or name_en
        gw = max(1, min(4, int(it.get("gridW", 1))))
        gh = max(1, min(4, int(it.get("gridH", 1))))
        weight = round(float(it.get("weight", 0.5)), 2)
        price = max(100, int(it.get("price", 1000)))
        tag_main, tag_sub = CAT_TO_TAG.get(cat, (1, 105))

        is_new_vmdl = vmdl.startswith("models/df_items_all/")
        key = Path(vmdl).stem if is_new_vmdl else ""
        if is_new_vmdl:
            if key not in compiled_keys:
                skipped_uncompiled += 1
                continue
            vmdl_c = GAME_ROOT / (vmdl + "_c")
            if not vmdl_c.is_file():
                skipped_uncompiled += 1
                continue

        # 1. manifest.json
        if iid not in manifest_by_id:
            row = {
                "id": iid,
                "name_cn": name_zh,
                "name_localized": name_en,
                "quality": quality,
                "section": cat,
                "mesh": it.get("mesh_ue", ""),
                "tag_main": tag_main,
                "tag_sub": tag_sub,
                "status": "ok",
            }
            manifest.append(row)
            manifest_by_id[iid] = row
            added_manifest += 1

        # 2. item-vmdl-manifest.json
        if is_new_vmdl:
            existing_v = vmdl_by_id.get(iid)
            if existing_v is None:
                vrow = {
                    "itemId": iid,
                    "name": name_en,
                    "status": "ready",
                    "vmdlPath": vmdl,
                    "materialVariant": {"releaseVariant": key},
                    "sourceProvenance": {"mesh_ue": it.get("mesh_ue", ""), "tier": quality},
                    "unresolvedReasons": [],
                }
                vmdl_man["items"].append(vrow)
                vmdl_by_id[iid] = vrow
                added_vmdl += 1
            elif existing_v.get("status") != "ready" or not existing_v.get("vmdlPath"):
                existing_v["status"] = "ready"
                existing_v["vmdlPath"] = vmdl
                existing_v["name"] = existing_v.get("name") or name_en
                existing_v["unresolvedReasons"] = []
                updated_vmdl += 1
            receipt_models.add(vmdl)

        # 3. items-catalog.json (enriched metadata)
        if iid not in enriched_by_id:
            erow = {
                "id": iid,
                "name_en": name_en,
                "name_cn": name_zh,
                "category": cat,
                "quality": quality,
                "gridW": gw,
                "gridH": gh,
                "weight": weight,
                "price": price,
            }
            enriched.append(erow)
            enriched_by_id[iid] = erow
            added_enriched += 1
        else:
            erow = enriched_by_id[iid]
            if not erow.get("name_en"):
                erow["name_en"] = name_en
            if not erow.get("price"):
                erow["price"] = price

        # 4. df_icon_map.json
        if is_new_vmdl and f"ic_{key}" in compiled_icons:
            if iid not in id_to_class:
                id_to_class[iid] = f"IC_{key}"
                added_icons += 1
        elif iid not in id_to_class and key and f"ic_{key}" in compiled_icons:
            id_to_class[iid] = f"IC_{key}"
            added_icons += 1

    # Verify total ready items by quality
    for iid, vrow in vmdl_by_id.items():
        if vrow.get("status") == "ready" and vrow.get("vmdlPath") in receipt_models and iid in manifest_by_id:
            q = int(manifest_by_id[iid].get("quality", 1))
            tier_counts_ready[q] += 1

    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    vmdl_bytes = json.dumps(vmdl_man, ensure_ascii=False, indent=2).encode("utf-8")
    enriched_bytes = json.dumps(enriched, ensure_ascii=False, indent=2).encode("utf-8")
    icon_map["idToClass"] = id_to_class
    icon_bytes = json.dumps(icon_map, ensure_ascii=False, indent=2).encode("utf-8")

    receipt["sourceManifestSha256"] = sha256_bytes(manifest_bytes)
    receipt["assetManifestSha256"] = sha256_bytes(vmdl_bytes)
    receipt["map"] = "df_spaceport_release30_0"
    receipt["models"] = sorted(receipt_models)
    receipt_bytes = json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8")

    (CAT_DIR / "manifest.json").write_bytes(manifest_bytes)
    (CAT_DIR / "item-vmdl-manifest.json").write_bytes(vmdl_bytes)
    (CAT_DIR / "items-catalog.json").write_bytes(enriched_bytes)
    (CAT_DIR / "df_icon_map.json").write_bytes(icon_bytes)
    (CAT_DIR / "verified-pack-receipt.json").write_bytes(receipt_bytes)

    # Also copy updated containers_spec.json to both server & repo
    shutil.copy2(WORK / "containers_spec.json", CAT_DIR / "containers_spec.json")
    shutil.copy2(WORK / "containers_spec.json", REPO_DIR / "containers_spec.json")

    print(f"Merged all-tier catalog into {CAT_DIR}:")
    print(f"  manifest.json:        +{added_manifest} (total {len(manifest)})")
    print(f"  item-vmdl-manifest:   +{added_vmdl} added, {updated_vmdl} promoted to ready (total {len(vmdl_man['items'])})")
    print(f"  items-catalog.json:   +{added_enriched} (total {len(enriched)})")
    print(f"  df_icon_map.json:     +{added_icons} (total {len(id_to_class)})")
    print(f"  verified-pack-receipt: {len(receipt['models'])} total unique models")
    print(f"  skipped uncompiled:   {skipped_uncompiled}")
    print(f"  READY items by quality tier: {dict(sorted(tier_counts_ready.items()))} (sum={sum(tier_counts_ready.values())})")

if __name__ == "__main__":
    main()
