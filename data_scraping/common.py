"""公共工具：HTTP 请求（带重试）、JSON 输出。只依赖 Python 标准库。"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "data" / "output"
RAW_DIR = BASE_DIR / "data" / "raw"

USER_AGENT = "trade-data-fetcher/1.0 (python-urllib)"


def build_url(base: str, params: dict[str, Any] | Iterable[tuple[str, Any]]) -> str:
    """构造 URL。参数值为 list 时展开为重复参数 (k=a&k=b)。None 会被忽略。"""
    items = params.items() if isinstance(params, dict) else params
    pairs: list[tuple[str, str]] = []
    for k, v in items:
        if v is None:
            continue
        if isinstance(v, (list, tuple)):
            pairs.extend((k, str(x)) for x in v)
        else:
            pairs.append((k, str(v)))
    if not pairs:
        return base
    return f"{base}?{urllib.parse.urlencode(pairs)}"


def http_get(url: str, headers: dict[str, str] | None = None, retries: int = 3,
             timeout: int = 60, backoff: float = 2.0) -> bytes:
    """GET 请求，对 429/5xx/网络错误做指数退避重试。"""
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json, */*"}
    if headers:
        hdrs.update(headers)
    last_err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            body = e.read()[:500].decode("utf-8", "replace")
            last_err = RuntimeError(f"HTTP {e.code} for {url}\n{body}")
            if e.code not in (429, 500, 502, 503, 504):
                raise last_err from None
        except (urllib.error.URLError, TimeoutError) as e:
            last_err = RuntimeError(f"网络错误 {url}: {e}")
        time.sleep(backoff ** attempt)
    assert last_err is not None
    raise last_err


def http_get_json(url: str, headers: dict[str, str] | None = None, **kw) -> Any:
    return json.loads(http_get(url, headers=headers, **kw).decode("utf-8"))


def download_file(url: str, dest: Path, headers: dict[str, str] | None = None,
                  max_age_hours: float = 24, chunk: int = 1 << 20) -> Path:
    """流式下载大文件；若本地缓存未超过 max_age_hours 则直接复用。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and (time.time() - dest.stat().st_mtime) < max_age_hours * 3600:
        print(f"[cache] 使用缓存 {dest}")
        return dest
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers=hdrs)
    print(f"[download] {url}")
    with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as f:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            buf = resp.read(chunk)
            if not buf:
                break
            f.write(buf)
            done += len(buf)
            if total:
                print(f"\r  {done / 1e6:.1f} / {total / 1e6:.1f} MB", end="", flush=True)
    print()
    tmp.replace(dest)
    return dest


def save_json(payload: Any, out_path: str | Path | None, default_name: str) -> Path:
    """保存 JSON（UTF-8、不转义中文）。out_path 为空时写入 data/output/<default_name>。"""
    path = Path(out_path) if out_path else OUTPUT_DIR / default_name
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"[saved] {path}")
    return path


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def split_csv_arg(value: str | None) -> list[str]:
    """'a,b, c' -> ['a','b','c']"""
    if not value:
        return []
    return [x.strip() for x in value.split(",") if x.strip()]
