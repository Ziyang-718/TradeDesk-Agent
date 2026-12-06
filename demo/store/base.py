"""Store 的基座：连接、初始化、事务、公共 helper 与核心方法。"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

try:  # 兼容 `python demo/xxx.py` 与 `python -m demo.xxx`
    from ..contracts import (
        Assessment,
        DecisionDraft,
        EvidenceDraft,
        Requirement,
        canonical_json,
        now_iso,
        sha256_hex,
    )
except ImportError:  # pragma: no cover
    from contracts import (  # type: ignore
        Assessment,
        DecisionDraft,
        EvidenceDraft,
        Requirement,
        canonical_json,
        now_iso,
        sha256_hex,
    )

"""SQLite 单写入口（A 维护）。

原则（docs/13-abc-parallel-work-plan.md §2）：
- **唯一 writer**：B/C 不持有业务库连接，只经 Store 的仓库方法写入。
- **短事务**：任何事务内禁止网络/LLM 调用。
- **证据不可变**：evidence 表有 UPDATE 触发器；修正必须新增行。
- **可重放**：证据先冻结成 snapshot，decision 的唯一键包含 snapshot，
  因此新证据可以用同一规则重算，旧决策不被覆盖。

对外只暴露 Store / connect / initialize / transaction / insert_message。
"""

try:  # 兼容 `python demo/xxx.py` 与 `python -m demo.xxx`
    from ..contracts import (
        Assessment,
        DecisionDraft,
        EvidenceDraft,
        Requirement,
        canonical_json,
        now_iso,
        sha256_hex,
    )
except ImportError:  # pragma: no cover
    from contracts import (  # type: ignore
        Assessment,
        DecisionDraft,
        EvidenceDraft,
        Requirement,
        canonical_json,
        now_iso,
        sha256_hex,
    )

ROOT = Path(__file__).resolve().parents[2]

SCHEMA = Path(__file__).resolve().parents[1] / "schema.sql"

DEFAULT_DB = Path(os.environ.get("TRADEDESK_DB", Path(__file__).resolve().parents[1] / "tradedesk.db"))

SCHEMA_VERSION = 6  # 2=快照 3=trade_flow 4=真实性 5=引用/版本 6=洞察

MIGRATIONS = [
    (1, "001_evidence_snapshot"),
    (2, "002_dashboard_indexes"),
    (3, "003_trade_flow"),
    (4, "004_evidence_simulated"),
    (5, "005_versioning_citations"),
    (6, "006_insights"),
]

_SANCTIONS_UPSERT = """INSERT OR REPLACE INTO sanctions_entity
    (list_id, entity_id, schema, name, name_norm, aliases, countries, dataset)
    VALUES (?,?,?,?,?,?,?,?)"""

def _norm_name(value: str) -> str:
    import re
    text = re.sub(r"[^\w\s]+", " ", (value or "").lower())
    return re.sub(r"\s+", " ", text).strip()

def _iso(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().upper()
    return text or None

def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace(",", "").strip()
    try:
        return float(text)
    except ValueError:
        return None

def connect(path: str | Path | None = None) -> sqlite3.Connection:
    target = Path(path or DEFAULT_DB)
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA busy_timeout = 5000")
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA synchronous = NORMAL")
    return db

def initialize(path: str | Path | None = None) -> Path:
    target = Path(path or DEFAULT_DB)
    db = connect(target)
    try:
        db.executescript(SCHEMA.read_text(encoding="utf-8"))
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        for version, name in MIGRATIONS:
            db.execute(
                "INSERT OR IGNORE INTO schema_migration(version, name, applied_by) VALUES (?,?,?)",
                (version, name, "initialize"),
            )
    finally:
        db.close()
    return target

@contextmanager
def transaction(db: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """短事务；不要在此作用域内调用网络或 LLM。"""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    else:
        db.commit()

def new_id(prefix: str) -> str:
    """时间有序的短 ID：<prefix>_<base36 时间>_<随机>。"""
    stamp = f"{int(time.time() * 1000):x}"
    return f"{prefix}_{stamp}_{secrets.token_hex(3)}"

def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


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
    """插入一条消息；相同 id 且内容相同返回 False（幂等重试）。"""
    encoded = canonical_json(payload)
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


class CoreStore:
    def __init__(self, path: str | Path | None = None, *, auto_init: bool = True) -> None:
        self.path = Path(path or DEFAULT_DB)
        if auto_init:
            initialize(self.path)
        self.db = connect(self.path)

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def user_version(self) -> int:
        return int(self.db.execute("PRAGMA user_version").fetchone()[0])

    def start_run(self, kind: str = "demo", meta: dict[str, Any] | None = None) -> str:
        run_id = new_id("run")
        self.db.execute(
            "INSERT INTO run(id, kind, status, meta_json) VALUES (?,?,?,?)",
            (run_id, kind, "running", canonical_json(meta or {})),
        )
        self.audit(run_id, "system", "run.started", "run", run_id, after={"kind": kind})
        return run_id

    def run_meta(self, run_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT meta_json FROM run WHERE id = ?", (run_id,)).fetchone()
        return json.loads(row["meta_json"]) if row else {}

    def finish_run(self, run_id: str, status: str = "done") -> None:
        self.db.execute(
            "UPDATE run SET status = ?, finished_at = ? WHERE id = ?",
            (status, now_iso(), run_id),
        )

    def audit(
        self,
        run_id: str | None,
        actor: str,
        action: str,
        target_type: str | None = None,
        target_id: str | None = None,
        *,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ) -> None:
        self.db.execute(
            """INSERT INTO audit_event(run_id, actor, action, target_type, target_id, before_json, after_json, trace_id)
               VALUES (?,?,?,?,?,?,?,?)""",
            (run_id, actor, action, target_type, target_id,
             canonical_json(before) if before is not None else None,
             canonical_json(after) if after is not None else None, trace_id),
        )

    def cache_put(self, key: str, *, tool: str, subject: str, body: Any, expires_at: str | None = None) -> bool:
        cursor = self.db.execute(
            """INSERT OR REPLACE INTO cache(key, tool, subject, status, body_json, sha256, fetched_at, expires_at)
               VALUES (?,?,?,'ok',?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'),?)""",
            (key, tool, subject, canonical_json(body), sha256_hex(body), expires_at),
        )
        return cursor.rowcount > 0

    def cache_get(self, key: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM cache WHERE key = ?", (key,)).fetchone()
        return _row_to_dict(row)

    def log_agent(
        self,
        run_id: str,
        agent: str,
        event: str,
        *,
        level: str = "info",
        detail: dict[str, Any] | None = None,
    ) -> None:
        self.db.execute(
            "INSERT INTO agent_log(run_id, agent, level, event, detail_json) VALUES (?,?,?,?,?)",
            (run_id, agent, level, event, canonical_json(detail or {})),
        )

    def emit_message(
        self,
        run_id: str,
        *,
        from_agent: str,
        to_agent: str,
        kind: str,
        payload: dict[str, Any] | None = None,
        correlation_id: str | None = None,
        message_id: str | None = None,
    ) -> str:
        message_id = message_id or new_id("msg")
        insert_message(
            self.db,
            message_id=message_id,
            run_id=run_id,
            from_agent=from_agent,
            to_agent=to_agent,
            kind=kind,
            payload=payload or {},
            correlation_id=correlation_id,
        )
        return message_id

    def schema_migrations(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM schema_migration ORDER BY version").fetchall()
        return [dict(row) for row in rows]
