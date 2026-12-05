"""Small, dependency-free SQLite bootstrap and write helpers for local demo work."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = Path(__file__).with_name("schema.sql")
DEFAULT_DB = Path(__file__).with_name("tradedesk.db")


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    target = Path(path or os.environ.get("TRADEDESK_DB", DEFAULT_DB))
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA busy_timeout = 5000")
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA synchronous = NORMAL")
    return db


def initialize(path: str | Path | None = None) -> Path:
    target = Path(path or os.environ.get("TRADEDESK_DB", DEFAULT_DB))
    db = connect(target)
    try:
        db.executescript(SCHEMA.read_text(encoding="utf-8"))
        db.execute("PRAGMA user_version = 1")
    finally:
        db.close()
    return target


@contextmanager
def transaction(db: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run short local writes atomically; never call network/LLM tools in this scope."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    else:
        db.commit()


def insert_message(
    db: sqlite3.Connection,
    *,
    message_id: str,
    run_id: str,
    from_agent: str,
    to_agent: str,
    kind: str,
    payload: dict[str, Any],
    correlation_id: str | None = None,
) -> bool:
    """Insert a message once; return False for an identical idempotent retry."""
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    with transaction(db):
        existing = db.execute("SELECT * FROM message WHERE id = ?", (message_id,)).fetchone()
        if existing:
            expected = (run_id, from_agent, to_agent, kind, correlation_id, encoded)
            actual = tuple(existing[k] for k in (
                "run_id", "from_agent", "to_agent", "kind", "correlation_id", "payload_json"
            ))
            if actual != expected:
                raise ValueError(f"idempotency conflict for message {message_id}")
            return False
        db.execute(
            """INSERT INTO message
               (id, run_id, from_agent, to_agent, kind, correlation_id, payload_json)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (message_id, run_id, from_agent, to_agent, kind, correlation_id, encoded),
        )
        return True


if __name__ == "__main__":
    print(initialize())
