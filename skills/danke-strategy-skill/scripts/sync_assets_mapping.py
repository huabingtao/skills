#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sync_assets_mapping.py - 校验 danke-strategy-skill 映射表与 danke-assets/public/manifest.json 的一致性，
并列出尚未在 image_mapping.json 中显式登记的 danke-assets 新资产。
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compile import resolve_danke_assets_dir


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path, default=ROOT / "packs/danke")
    args = parser.parse_args()

    pack_dir = args.pack.resolve()
    config = json.loads((pack_dir / "project.json").read_text(encoding="utf-8"))
    assets_dir = Path(resolve_danke_assets_dir(str(pack_dir), config))
    manifest_path = assets_dir / config.get("manifest_file", "manifest.json")

    if not manifest_path.is_file():
        print(f"❌ 找不到 manifest.json: {manifest_path}")
        sys.exit(1)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8")).get("assets", {})
    mapping = json.loads((pack_dir / "image_mapping.json").read_text(encoding="utf-8"))

    broken = [k for k, rel in mapping.items() if not (assets_dir / rel).is_file()]
    mapped_paths = set(mapping.values())
    unregistered = [
        {"key": k, "name_cn": v.get("name_cn", ""), "png": v.get("png", "").lstrip("/")}
        for k, v in manifest.items()
        if v.get("png", "").lstrip("/") not in mapped_paths
    ]

    print(json.dumps({
        "assets_dir": str(assets_dir),
        "manifest_total": len(manifest),
        "mapping_keys": len(mapping),
        "broken_mappings": broken,
        "unregistered_in_mapping_count": len(unregistered),
        "note": "未在 image_mapping.json 登记的资产也可由 ImageResolver 通过 manifest.json 的 name_cn/aliases 自动解析。",
    }, ensure_ascii=False, indent=2))
    return 1 if broken else 0


if __name__ == "__main__":
    raise SystemExit(main())
