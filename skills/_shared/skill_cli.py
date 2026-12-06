"""Shared CLI helpers for TradeDesk skills.

Standard library only. Imported by skill entry points after they add
``skills/_shared`` to ``sys.path``. Keeping this dependency-free is
deliberate: a skill must run on a bare Python install.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

EXIT_OK = 0
EXIT_ASSERT = 1
EXIT_ENV = 2
EXIT_BLOCKED = 3


def setup_stdio() -> None:
    """Force UTF-8 on stdout/stderr so Chinese output works under cp1252.

    ``PYTHONIOENCODING=cp1252`` or a legacy Windows console otherwise turns
    ``print("中文")`` into ``UnicodeEncodeError``. ``reconfigure`` is a no-op
    for redirected streams (StringIO has no such method), so tests still work.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            # Detached/closed stream: nothing useful to do.
            pass


def emit(payload, *, as_json: bool = True, stream=None) -> None:
    """Print a payload, degrading gracefully on broken pipes/encodings."""
    out = stream or sys.stdout
    text = (
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False)
        if as_json
        else str(payload)
    )
    try:
        print(text, file=out)
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except OSError:
            pass
        raise SystemExit(EXIT_OK) from None
    except UnicodeEncodeError:
        # Last resort: keep the process alive and machine-readable.
        fallback = (
            json.dumps(payload, ensure_ascii=True, indent=2)
            if as_json
            else text.encode("ascii", "backslashreplace").decode("ascii")
        )
        print(fallback, file=out)


def module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def stdout_encoding_state() -> tuple[bool, str]:
    """Return (ok, detail) for the current stdout encoding."""
    encoding = getattr(sys.stdout, "encoding", None)
    if encoding is None:
        return True, "non-text stream (assumed ok)"
    normalized = encoding.lower().replace("-", "").replace("_", "")
    return normalized in {"utf8", "utf8mb4"}, encoding


def temp_dir_writable() -> tuple[bool, str]:
    """Prove we can create, write, read, chmod and remove a temp directory."""
    path: Path | None = None
    try:
        path = Path(tempfile.mkdtemp(prefix="skill-check-"))
        probe = path / "probe.txt"
        probe.write_text("ok", encoding="utf-8")
        if probe.read_text(encoding="utf-8") != "ok":
            return False, f"{path}: readback mismatch"
        os.chmod(path, 0o700)
        return True, str(path)
    except OSError as exc:
        return False, f"{path or tempfile.gettempdir()}: {exc}"
    finally:
        if path is not None:
            shutil.rmtree(path, ignore_errors=True)


def skill_version(skill_dir: Path) -> str:
    """Read VERSION, falling back to the package manifest."""
    version_file = skill_dir / "VERSION"
    if version_file.exists():
        return version_file.read_text(encoding="utf-8").strip()
    manifest = skill_dir / "PACKAGE_MANIFEST.json"
    if manifest.exists():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return str(data.get("version") or data.get("candidate_version") or "unknown")
    return "unknown"
