"""Versioned local HTML artifacts for the TradeDesk sandbox."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from html import escape, unescape
from pathlib import Path

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
MAX_HTML_BYTES = 2 * 1024 * 1024
PREVIEW_POLICY = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; font-src data:; base-uri 'none'; form-action 'none'"
)
DELETION_SCHEMA = """
CREATE TABLE IF NOT EXISTS sandbox_report_deletion (
    report_id TEXT NOT NULL,
    revision_token TEXT NOT NULL,
    title TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    deleted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    deleted_by TEXT NOT NULL DEFAULT 'local',
    reason TEXT,
    restored_at TEXT,
    PRIMARY KEY (report_id, revision_token)
)
"""
DELETION_COLUMNS = {
    "deleted_by": "TEXT NOT NULL DEFAULT 'local'",
    "reason": "TEXT",
    "restored_at": "TEXT",
}


def revision_token(page) -> str:
    return str(page.get("modified_ns", "")) if isinstance(page, dict) else ""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%fZ")


def _ensure_deletion_table(db: sqlite3.Connection) -> None:
    """Create the tombstone table in the sandbox DB and add new columns."""
    db.execute(DELETION_SCHEMA)
    existing = {row[1] for row in db.execute("PRAGMA table_info(sandbox_report_deletion)")}
    for name, ddl in DELETION_COLUMNS.items():
        if name not in existing:
            db.execute(f"ALTER TABLE sandbox_report_deletion ADD COLUMN {name} {ddl}")


def _validate_entries(entries: list[dict]) -> set[tuple[str, str]]:
    if not 1 <= len(entries) <= 200:
        raise ValueError("每次请选择 1–200 份报告")
    if any(
        not isinstance(entry, dict) or not isinstance(entry.get("id"), str)
        or not isinstance(entry.get("revision_token"), str)
        for entry in entries
    ):
        raise ValueError("报告标识或版本无效")
    requested = {(entry["id"], entry["revision_token"]) for entry in entries}
    if len(requested) != len(entries):
        raise ValueError("选中的报告包含重复项")
    return requested


def deleted_reports(db_path: Path) -> set[tuple[str, str]]:
    """Active tombstones live beside the page archive, not in the business DB."""
    path = pages_path(db_path)
    if not path.is_file():
        return set()
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sandbox_report_deletion'"
        ).fetchone():
            return set()
        columns = {row[1] for row in db.execute("PRAGMA table_info(sandbox_report_deletion)")}
        where = " WHERE restored_at IS NULL" if "restored_at" in columns else ""
        return set(db.execute(
            f"SELECT report_id, revision_token FROM sandbox_report_deletion{where}"
        ))


def catalog(db_path: Path, directory: Path) -> list[dict]:
    items = list_folder_pages(directory) + list_pages(db_path)
    removed = deleted_reports(db_path)
    for item in items:
        item["revision_token"] = revision_token(item)
    return [item for item in items if (str(item["id"]), item["revision_token"]) not in removed]


def delete_reports(
    db_path: Path,
    directory: Path,
    entries: list[dict],
    *,
    actor: str = "local",
    reason: str | None = None,
) -> str:
    requested = _validate_entries(entries)
    actor = actor.strip()[:80] or "local"
    reason = (reason or "").strip()[:200] or None
    with connect_pages(db_path) as db:
        _ensure_deletion_table(db)
        db.execute("BEGIN IMMEDIATE")
        current: dict[tuple[str, str], dict] = {}
        for page in list_folder_pages(directory):
            current[(str(page["id"]), revision_token(page))] = page
        for row in db.execute("SELECT id, slug, revision, title, created_at FROM page"):
            page = dict(row)
            current[(str(page["id"]), revision_token(page))] = page
        removed = {tuple(row) for row in db.execute(
            "SELECT report_id, revision_token FROM sandbox_report_deletion WHERE restored_at IS NULL"
        )}
        if not requested <= current.keys() - removed:
            db.rollback()
            raise KeyError("所选报告已更新或删除，请刷新归档后重试")
        batch = uuid.uuid4().hex
        now = _now()
        db.executemany(
            """INSERT INTO sandbox_report_deletion
                   (report_id, revision_token, title, batch_id, deleted_at, deleted_by, reason, restored_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
               ON CONFLICT(report_id, revision_token) DO UPDATE SET
                   title=excluded.title, batch_id=excluded.batch_id, deleted_at=excluded.deleted_at,
                   deleted_by=excluded.deleted_by, reason=excluded.reason, restored_at=NULL""",
            [(key, token, current[key, token]["title"], batch, now, actor, reason)
             for key, token in sorted(requested)],
        )
        db.commit()
    return batch


def restore_reports(db_path: Path, entries: list[dict]) -> int:
    """Undo a tombstone so the report shows up in the workspace again."""
    requested = _validate_entries(entries)
    with connect_pages(db_path) as db:
        _ensure_deletion_table(db)
        db.execute("BEGIN IMMEDIATE")
        now = _now()
        restored = 0
        for key, token in sorted(requested):
            cursor = db.execute(
                """UPDATE sandbox_report_deletion SET restored_at=?
                   WHERE report_id=? AND revision_token=? AND restored_at IS NULL""",
                (now, key, token),
            )
            restored += cursor.rowcount
        if restored != len(requested):
            db.rollback()
            raise KeyError("所选报告未被移除或已恢复，请刷新归档")
        db.commit()
    return restored



def folder_page_path(directory: Path, filename: str) -> Path:
    if (not filename.lower().endswith(".html") or filename.startswith(".")
            or not 6 <= len(filename) <= 240
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', filename)):
        raise ValueError("无效的 Sandbox HTML 文件名")
    path = directory / filename
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError(path.name)
    return path


def folder_page(directory: Path, filename: str, *, include_html: bool = False) -> dict:
    path = folder_page_path(directory, filename)
    stat = path.stat()
    if stat.st_size > MAX_HTML_BYTES:
        raise ValueError("HTML 文件超过 2 MiB")
    with path.open("rb") as source:
        data = source.read(MAX_HTML_BYTES + 1 if include_html else 16_384)
    if len(data) > MAX_HTML_BYTES:
        raise ValueError("HTML 文件超过 2 MiB")
    text = data.decode("utf-8-sig", errors="strict" if include_html else "replace")
    title = re.search(r"<title(?:\s[^>]*)?>(.*?)</title\s*>", text, re.I | re.S)
    modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc)
    page = {
        "id": f"file:{filename}", "slug": path.stem, "filename": filename,
        "title": (unescape(title[1]).strip()[:120] if title else "") or path.stem,
        "created_at": modified.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "modified_ns": str(stat.st_mtime_ns),
        "source": "folder",
    }
    if include_html:
        page["html"] = text
    return page


def list_folder_pages(directory: Path) -> list[dict]:
    items = []
    if not directory.is_dir():
        return items
    for path in directory.iterdir():
        try:
            items.append(folder_page(directory, path.name))
        except (FileNotFoundError, ValueError):
            continue
    return items


def pages_path(db_path: Path) -> Path:
    return db_path.with_suffix(db_path.suffix + ".sandbox.sqlite")


@contextmanager
def connect_pages(db_path: Path):
    with closing(sqlite3.connect(pages_path(db_path))) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("""CREATE TABLE IF NOT EXISTS page (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL,
            revision INTEGER NOT NULL,
            title TEXT NOT NULL,
            html TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            UNIQUE(slug, revision)
        )""")
        connection.execute("""CREATE TABLE IF NOT EXISTS page_sequence (
            slug TEXT PRIMARY KEY, revision INTEGER NOT NULL
        )""")
        yield connection


def publish(db_path: Path, slug: str, title: str, html: str) -> dict:
    if not SLUG.fullmatch(slug):
        raise ValueError("页面标识须为 1–64 位小写字母、数字或连字符，且以字母或数字开头")
    title = title.strip()
    if not title or len(title) > 120:
        raise ValueError("标题须为 1–120 个字符")
    if not html.strip() or len(html.encode("utf-8")) > MAX_HTML_BYTES:
        raise ValueError("HTML 须为非空的 UTF-8 文件且不超过 2 MiB")
    with connect_pages(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        revision = db.execute("""INSERT INTO page_sequence VALUES (?, 1)
            ON CONFLICT(slug) DO UPDATE SET revision=revision+1 RETURNING revision""",
            (slug,)).fetchone()[0]
        page_id = db.execute(
            "INSERT INTO page(slug, revision, title, html) VALUES(?,?,?,?)",
            (slug, revision, title, html),
        ).lastrowid
        db.commit()
    return {"id": page_id, "slug": slug, "revision": revision, "title": title}


def list_pages(db_path: Path) -> list[dict]:
    if not pages_path(db_path).is_file():
        return []
    with connect_pages(db_path) as db:
        return [dict(row) for row in db.execute(
            "SELECT id, slug, revision, title, created_at FROM page ORDER BY id DESC"
        )]


def read_page(db_path: Path, page_id: int):
    if not pages_path(db_path).is_file():
        return None
    with connect_pages(db_path) as db:
        return db.execute("SELECT * FROM page WHERE id=?", (page_id,)).fetchone()


def delete_page(db_path: Path, page_id: int) -> bool:
    if not pages_path(db_path).is_file():
        return False
    with connect_pages(db_path) as db:
        removed = db.execute("DELETE FROM page WHERE id=?", (page_id,)).rowcount
        db.commit()
        return bool(removed)


def export_page(page) -> str:
    title = escape(page["title"])
    document = "<meta http-equiv=\"Content-Security-Policy\" content=\"" + PREVIEW_POLICY + "\">" + page["html"]
    return (
        f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{title}</title>'
        '<style>html,body,iframe{margin:0;width:100%;height:100%;border:0}</style>'
        f'<iframe title="{title}" sandbox="allow-scripts" srcdoc="{escape(document, quote=True)}"></iframe></html>'
    )


def published_insights(db_path: Path, limit: int) -> list[dict]:
    uri = db_path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='insight'"
        ).fetchone()
        if not exists:
            return []
        return [dict(row) for row in db.execute(
            """SELECT i.id, i.kind, i.title, i.summary, i.severity, i.confidence, i.version,
                      i.playbook_version, i.metrics_json, i.published_at, r.data_mode
                 FROM insight i JOIN insight_run r ON i.insight_run_id=r.id
                WHERE i.status='published'
                ORDER BY i.published_at DESC, i.id DESC LIMIT ?""", (limit,)
        )]


def main() -> None:
    import os
    from .sqlite_store import DEFAULT_DB, ROOT

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("TRADEDESK_DB", DEFAULT_DB)))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    insights = commands.add_parser("insights", help="List published insights from the read-only business database")
    insights.add_argument("--limit", type=int, choices=range(1, 501), default=50, metavar="1-500")
    create = commands.add_parser("publish")
    create.add_argument("slug")
    create.add_argument("html", type=Path)
    create.add_argument("--title", required=True)
    args = parser.parse_args()
    try:
        if args.command == "list":
            directory = ROOT / "apps" / "web" / "dashboard" / "sandbox"
            result = catalog(args.db, directory)
        elif args.command == "insights":
            result = published_insights(args.db, args.limit)
        else:
            result = publish(args.db, args.slug, args.title, args.html.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
