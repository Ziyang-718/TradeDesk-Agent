#!/usr/bin/env python3
"""重新生成 PACKAGE_MANIFEST.json（sha256 + bytes），供安装/校验使用。"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
MANIFEST = SKILL / "PACKAGE_MANIFEST.json"
EXCLUDE_NAMES = {"PACKAGE_MANIFEST.json"}
EXCLUDE_DIRS = {"__pycache__", ".pytest_cache", ".git"}


def main() -> int:
    files = []
    for path in sorted(SKILL.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(SKILL)
        if any(part in EXCLUDE_DIRS for part in relative.parts):
            continue
        if path.name in EXCLUDE_NAMES:
            continue
        data = path.read_bytes()
        files.append({
            "name": relative.as_posix(),
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
        })
    version = (SKILL / "VERSION").read_text(encoding="utf-8").strip()
    manifest = {
        "package_name": "tradedesk-insight",
        "version": version,
        "status": "released" if version.count(".") == 2 else "candidate",
        "generated_by": "scripts/build_manifest.py",
        "files": files,
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {MANIFEST} ({len(files)} files, version {version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
