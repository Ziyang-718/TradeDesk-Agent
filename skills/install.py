#!/usr/bin/env python3
"""Install TradeDesk skills into an agent skills directory.

Default target is ``~/.agents/skills``; the command only creates symlinks
(junctions on Windows without symlink privileges) or, with ``--copy``, a
copied tree. It never deletes a real directory unless that directory is a
link managed by this repository.

Usage:
    python skills/install.py list
    python skills/install.py install [NAME ...] [--copy] [--force] [--dry-run]
    python skills/install.py uninstall [NAME ...] [--dry-run]
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

SKILLS_ROOT = Path(__file__).resolve().parent
SHARED_DIR = SKILLS_ROOT / "_shared"
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

from skill_cli import EXIT_ENV, EXIT_OK, emit, setup_stdio  # noqa: E402

DEFAULT_TARGET = Path.home() / ".agents" / "skills"


class InstallError(RuntimeError):
    pass


def frontmatter_name(skill_dir: Path) -> str | None:
    text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end == -1:
        return None
    for line in text[3:end].splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() == "name":
            return value.strip().strip("'\"")
    return None


def discover() -> dict[str, Path]:
    found: dict[str, Path] = {}
    for candidate in sorted(SKILLS_ROOT.iterdir()):
        if not candidate.is_dir() or candidate.name.startswith(("_", ".")):
            continue
        if not (candidate / "SKILL.md").exists():
            continue
        name = frontmatter_name(candidate)
        if name and name != candidate.name:
            raise InstallError(f"{candidate}: frontmatter name '{name}' != directory name")
        found[name or candidate.name] = candidate
    return found


def is_link_like(path: Path) -> bool:
    if path.is_symlink():
        return True
    checker = getattr(path, "is_junction", None)
    return bool(checker and checker())


def remove_link(path: Path) -> None:
    if getattr(path, "is_junction", lambda: False)():
        os.rmdir(path)
    else:
        path.unlink()


def create_link(source: Path, target: Path, copy: bool, dry_run: bool) -> str:
    if dry_run:
        return "copy" if copy else "link"
    if copy:
        shutil.copytree(source, target, symlinks=True)
        return "copy"
    try:
        os.symlink(source, target, target_is_directory=True)
        return "link"
    except OSError:
        if os.name != "nt":
            raise
    # Windows without symlink privileges: a junction works for directories.
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(target), str(source)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise InstallError(
            f"cannot create link {target}: {proc.stderr.strip() or proc.stdout.strip()}; "
            "re-run with --copy"
        )
    return "junction"


def install(names: list[str], target_dir: Path, *, copy: bool, force: bool, dry_run: bool) -> list[dict]:
    available = discover()
    selected = names or list(available)
    unknown = sorted(set(selected) - set(available))
    if unknown:
        raise InstallError(f"unknown skill(s): {', '.join(unknown)}; available: {', '.join(available)}")
    target_dir = target_dir.expanduser().resolve()
    if not dry_run:
        target_dir.mkdir(parents=True, exist_ok=True)

    results: list[dict] = []
    items = [(name, available[name]) for name in selected]
    shared = SKILLS_ROOT / "_shared"
    if shared.is_dir() and shared.resolve() not in {src.resolve() for _, src in items}:
        items.append(("_shared", shared))  # required by installed skill scripts
    for name, skill_dir in items:
        source = skill_dir.resolve()
        destination = target_dir / name
        try:
            if destination.exists() or is_link_like(destination):
                if is_link_like(destination) and destination.resolve() == source:
                    results.append({"skill": name, "status": "already-installed",
                                    "path": str(destination)})
                    continue
                if not force:
                    raise InstallError(
                        f"{destination} already exists and is not this repo's link; "
                        "use --force to replace a link, or --copy to a new name"
                    )
                if not is_link_like(destination):
                    raise InstallError(
                        f"refusing to delete real directory {destination}; remove it manually"
                    )
                if not dry_run:
                    remove_link(destination)
            kind = create_link(source, destination, copy, dry_run)
            results.append({"skill": name, "status": "dry-run" if dry_run else "installed",
                            "kind": kind, "path": str(destination)})
        except InstallError as exc:
            results.append({"skill": name, "status": "error", "detail": str(exc)})
    return results


def uninstall(names: list[str], target_dir: Path, *, dry_run: bool) -> list[dict]:
    available = discover()
    selected = names or list(available)
    target_dir = target_dir.expanduser().resolve()
    results: list[dict] = []
    for name in selected:
        destination = target_dir / name
        if not (destination.exists() or is_link_like(destination)):
            results.append({"skill": name, "status": "not-installed"})
            continue
        if not is_link_like(destination):
            results.append({"skill": name, "status": "error",
                            "detail": "not a managed link; refusing to delete a real directory"})
            continue
        resolved = destination.resolve()
        if resolved.parent != (SKILLS_ROOT / name).parent.resolve() or resolved.name != name:
            results.append({"skill": name, "status": "error",
                            "detail": f"link does not point into {SKILLS_ROOT}"})
            continue
        if not dry_run:
            remove_link(destination)
        results.append({"skill": name, "status": "dry-run" if dry_run else "removed",
                        "path": str(destination)})

    if not dry_run:
        remaining = [
            name for name, skill_dir in available.items()
            if is_link_like(target_dir / name)
            and (target_dir / name).resolve() == skill_dir.resolve()
        ]
        if not remaining:
            shared_dest = target_dir / "_shared"
            if is_link_like(shared_dest):
                remove_link(shared_dest)
                results.append({"skill": "_shared", "status": "removed",
                                "path": str(shared_dest)})
    return results


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Install TradeDesk skills for an agent")
    parser.add_argument("--target", default=str(DEFAULT_TARGET),
                        help=f"skill directory (default: {DEFAULT_TARGET})")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="list skills in this repository")

    p = sub.add_parser("install", help="link or copy skills into the target directory")
    p.add_argument("names", nargs="*")
    p.add_argument("--copy", action="store_true", help="copy instead of link")
    p.add_argument("--force", action="store_true", help="replace an existing managed link")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("uninstall", help="remove links created by this script")
    p.add_argument("names", nargs="*")
    p.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    setup_stdio()
    args = build_parser().parse_args(argv)
    try:
        available = discover()
        if args.command == "list":
            rows = [{"skill": name, "path": str(path), "version": _version(path)}
                    for name, path in available.items()]
            if args.json:
                emit({"skills": rows, "target": str(Path(args.target).expanduser())})
            else:
                for row in rows:
                    print(f"{row['skill']:32} {row['version']:8} {row['path']}")
            return EXIT_OK

        target = Path(args.target)
        if args.command == "install":
            results = install(args.names, target, copy=args.copy,
                              force=args.force, dry_run=args.dry_run)
        else:
            results = uninstall(args.names, target, dry_run=args.dry_run)

        failed = [row for row in results if row["status"] == "error"]
        if args.json:
            emit({"command": args.command, "target": str(target.expanduser()),
                  "results": results, "failed": len(failed)})
        else:
            for row in results:
                detail = row.get("detail") or row.get("kind") or ""
                print(f"[{row['status']:16}] {row['skill']:32} {detail}")
        return EXIT_ENV if failed else EXIT_OK
    except InstallError as exc:
        if args.json:
            emit({"command": args.command, "error": str(exc), "failed": 1})
        else:
            print(f"error: {exc}", file=sys.stderr)
        return EXIT_ENV


def _version(skill_dir: Path) -> str:
    version_file = skill_dir / "VERSION"
    if version_file.exists():
        return version_file.read_text(encoding="utf-8").strip()
    manifest = skill_dir / "PACKAGE_MANIFEST.json"
    if manifest.exists():
        import json
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return str(data.get("version") or data.get("candidate_version") or "-")
    return "-"


if __name__ == "__main__":
    raise SystemExit(main())
