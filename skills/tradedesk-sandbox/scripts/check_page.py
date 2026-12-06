#!/usr/bin/env python3
"""Validate TradeDesk sandbox HTML reports before delivery.

Checks: UTF-8, size limit, non-empty <title>, no external subresources or
runtime network calls, and a visible data-mode hint.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

MAX_BYTES = 2 * 1024 * 1024
TITLE = re.compile(r"<title(?:\s[^>]*)?>(.*?)</title\s*>", re.I | re.S)
EXTERNAL_RULES = (
    (re.compile(r"""<(?:script|img|iframe|link|source|video|audio)\b[^>]*\b(?:src|href)\s*=\s*["']\s*https?://""", re.I),
     "外部子资源（脚本/图片/样式/框架）"),
    (re.compile(r"""@import\s+(?:url\()?\s*["']?\s*https?://""", re.I), "外部 CSS @import"),
    (re.compile(r"\bfetch\s*\("), "fetch() 网络请求"),
    (re.compile(r"\bXMLHttpRequest\b"), "XMLHttpRequest 网络请求"),
    (re.compile(r"\bnew\s+WebSocket\b"), "WebSocket 连接"),
)
DATA_MODE = re.compile(r"fixture|样例数据|模拟数据|演示案例|示例数据|is_simulated|data-mode|data_mode", re.I)


def find_repo_root(start: Path) -> Path:
    for candidate in [start, *start.parents]:
        if (candidate / "demo" / "sandbox_pages.py").exists():
            return candidate
    return Path.cwd()


def check_page(path: Path, *, max_bytes: int = MAX_BYTES) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    result = {"path": str(path), "bytes": 0, "ok": False, "errors": errors, "warnings": warnings}
    if not path.is_file():
        errors.append("文件不存在")
        return result
    data = path.read_bytes()
    result["bytes"] = len(data)
    if len(data) > max_bytes:
        errors.append(f"文件超过 {max_bytes} 字节（实际 {len(data)}）")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        errors.append(f"不是合法的 UTF-8：{exc}")
        return result
    title = TITLE.search(text)
    if not title or not title.group(1).strip():
        errors.append("缺少非空 <title>（首页和归档依赖它命名）")
    for pattern, label in EXTERNAL_RULES:
        if pattern.search(text):
            errors.append(f"包含{label}，离线预览会被 CSP 拦截")
    if not DATA_MODE.search(text):
        warnings.append("未发现数据模式标注（fixture / 样例数据 / data-mode）")
    if re.search(r"\binnerHTML\s*=", text):
        warnings.append("使用了 innerHTML；动态文本优先 textContent 或 HTML 转义")
    if "<base " in text.lower():
        warnings.append("<base> 会被 CSP 的 base-uri 'none' 拦截")
    if "<form " in text.lower():
        warnings.append("<form> 会被 CSP 的 form-action 'none' 拦截")
    result["ok"] = not errors
    return result


def default_pages(repo: Path) -> list[Path]:
    return sorted((repo / "apps" / "web" / "dashboard" / "sandbox").glob("*.html"))


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description="Validate sandbox HTML reports")
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--max-bytes", type=int, default=MAX_BYTES)
    args = parser.parse_args(argv)

    repo = find_repo_root(Path(__file__).resolve())
    files = args.files or default_pages(repo)
    if not files:
        print("没有找到待检查的 HTML 文件", file=sys.stderr)
        return 2

    results = [check_page(path, max_bytes=args.max_bytes) for path in files]
    failed = [item for item in results if not item["ok"]]
    if args.json:
        print(json.dumps({"ok": not failed, "results": results}, ensure_ascii=False, indent=2))
    else:
        for item in results:
            mark = "OK " if item["ok"] else "FAIL"
            print(f"[{mark}] {item['path']} ({item['bytes']} bytes)")
            for error in item["errors"]:
                print(f"       error: {error}")
            for warning in item["warnings"]:
                print(f"       warn:  {warning}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
