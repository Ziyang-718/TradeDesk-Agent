"""Versioned local HTML artifacts for the TradeDesk sandbox."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from html import escape
from pathlib import Path

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
MAX_HTML_BYTES = 2 * 1024 * 1024
PREVIEW_POLICY = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; font-src data:; base-uri 'none'; form-action 'none'"
)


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
    from .sqlite_store import DEFAULT_DB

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
            result = list_pages(args.db)
        elif args.command == "insights":
            result = published_insights(args.db, args.limit)
        else:
            result = publish(args.db, args.slug, args.title, args.html.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
