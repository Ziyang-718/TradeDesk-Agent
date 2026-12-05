"""用本地 mermaid + Chrome headless 把 docs/11 的三张图渲染成 PNG（离线，走不通外网也能用）。"""
from __future__ import annotations

import html
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MD = ROOT / "docs" / "14-day1-roadmap.md"
OUT = ROOT / "docs" / "assets"
WORK = ROOT / ".tools" / "render"
MERMAID = ROOT / ".tools" / "node_modules" / "mermaid" / "dist" / "mermaid.min.js"
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
NAMES = ["day1-1-morning", "day1-2-afternoon", "day1-3-gantt"]
SIZES = [(1500, 900), (1500, 900), (1400, 1200)]  # CSS 视口，输出按 2x 缩放

TEMPLATE = """<!doctype html>
<html><head><meta charset="utf-8">
<style>
  html,body {{ margin:0; padding:0; background:#ffffff; }}
  #wrap {{ padding:24px; width:100%; box-sizing:border-box; }}
  .mermaid svg {{ width:100% !important; max-width:none !important; height:auto !important; }}
  body {{ font-family: "Segoe UI","Microsoft YaHei",sans-serif; }}
</style>
<script src="{mermaid}"></script>
</head><body>
<div id="wrap"><pre class="mermaid">{code}</pre></div>
<script>
  mermaid.initialize({{ startOnLoad: true, theme: "default", securityLevel: "loose",
                        flowchart: {{ htmlLabels: true, curve: "basis" }},
                        gantt: {{ useMaxWidth: true, barHeight: 22, fontSize: 13 }} }});
</script>
</body></html>
"""


def crop_png(path: Path) -> None:
    try:
        from PIL import Image, ImageChops
    except ImportError:
        return
    im = Image.open(path).convert("RGB")
    bg = Image.new("RGB", im.size, (255, 255, 255))
    diff = ImageChops.difference(im, bg)
    box = diff.getbbox()
    if not box:
        return
    pad = 24
    box = (max(0, box[0] - pad), max(0, box[1] - pad),
           min(im.width, box[2] + pad), min(im.height, box[3] + pad))
    im.crop(box).save(path)


def main() -> int:
    blocks = re.findall(r"```mermaid\n(.*?)```", MD.read_text(encoding="utf-8"), re.S)
    if len(blocks) < 3:
        print(f"expected 3 mermaid blocks, got {len(blocks)}")
        return 1
    WORK.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    for i, (name, (w, h)) in enumerate(zip(NAMES, SIZES)):
        page = WORK / f"{name}.html"
        page.write_text(TEMPLATE.format(mermaid=MERMAID.as_uri(),
                                        code=html.escape(blocks[i])), encoding="utf-8")
        png = OUT / f"{name}.png"
        profile = tempfile.mkdtemp(prefix="mmd-")
        cmd = [str(CHROME), "--headless=new", "--disable-gpu", "--no-sandbox",
               "--hide-scrollbars", f"--user-data-dir={profile}",
               "--force-device-scale-factor=2",
               f"--window-size={w},{h}", "--virtual-time-budget=10000",
               f"--screenshot={png}", page.as_uri()]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if not png.exists():
            print(f"FAIL {name}: {r.stderr[-300:]}")
            continue
        crop_png(png)
        shutil.rmtree(profile, ignore_errors=True)
        n = png.stat().st_size
        print(f"OK {name}: {n/1024:.0f} KB  ({png})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
