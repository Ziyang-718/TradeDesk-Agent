"""任务队列（claim/lease/retry）。（A 维护，Store 的 mixin 之一）。"""
from __future__ import annotations

import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

from .base import (
    Assessment,
    DecisionDraft,
    EvidenceDraft,
    Requirement,
    DEFAULT_DB,
    MIGRATIONS,
    ROOT,
    SCHEMA,
    SCHEMA_VERSION,
    _SANCTIONS_UPSERT,
    _iso,
    _norm_name,
    _number,
    _row_to_dict,
    canonical_json,
    connect,
    initialize,
    insert_message,
    new_id,
    now_iso,
    sha256_hex,
    transaction,
)


class TaskQueueMixin:
    def enqueue(
        self,
        run_id: str,
        *,
        kind: str,
        agent: str,
        payload: dict[str, Any] | None = None,
        priority: int = 0,
        max_attempts: int = 3,
        task_id: str | None = None,
    ) -> str:
        task_id = task_id or new_id("tsk")
        self.db.execute(
            """INSERT OR IGNORE INTO task
               (id, run_id, kind, agent, status, priority, payload_json, max_attempts)
               VALUES (?,?,?,?, 'queued', ?,?,?)""",
            (task_id, run_id, kind, agent, int(priority), canonical_json(payload or {}), int(max_attempts)),
        )
        return task_id

    def reclaim_expired(self) -> int:
        cursor = self.db.execute(
            """UPDATE task SET status='queued', claimed_by=NULL, lease_until=NULL,
                      updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
               WHERE status='leased' AND lease_until IS NOT NULL
                 AND lease_until < strftime('%Y-%m-%dT%H:%M:%fZ','now')"""
        )
        return cursor.rowcount

    def claim(self, agent: str, *, lease_seconds: int = 60) -> dict[str, Any] | None:
        """原子领取一个任务；lease_until 同时充当重试退避的 not-before。"""
        return self._claim(lambda: (agent,), lease_seconds=lease_seconds)

    def claim_any(self, *, lease_seconds: int = 60) -> dict[str, Any] | None:
        """不区分 agent 的领取（单进程调度器用）。"""
        return self._claim(None, lease_seconds=lease_seconds)

    def _claim(self, agent_filter, *, lease_seconds: int) -> dict[str, Any] | None:
        lease = f"+{int(lease_seconds)} seconds"
        if agent_filter is None:
            row = self.db.execute(
                """UPDATE task
                      SET status='leased', claimed_by='dispatcher', attempts=attempts+1,
                          lease_until=strftime('%Y-%m-%dT%H:%M:%fZ','now',?),
                          updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                    WHERE id = (
                          SELECT id FROM task
                           WHERE status='queued'
                             AND (lease_until IS NULL
                                  OR lease_until <= strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                           ORDER BY priority DESC, created_at, id
                           LIMIT 1)
                    RETURNING *""",
                (lease,),
            ).fetchone()
        else:
            (agent,) = agent_filter()
            row = self.db.execute(
                """UPDATE task
                      SET status='leased', claimed_by=:agent, attempts=attempts+1,
                          lease_until=strftime('%Y-%m-%dT%H:%M:%fZ','now',:lease),
                          updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                    WHERE id = (
                          SELECT id FROM task
                           WHERE status='queued'
                             AND (agent=:agent OR agent='any')
                             AND (lease_until IS NULL
                                  OR lease_until <= strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                           ORDER BY priority DESC, created_at, id
                           LIMIT 1)
                    RETURNING *""",
                {"agent": agent, "lease": lease},
            ).fetchone()
        if not row:
            return None
        return self._task_row(row)

    @staticmethod
    def _task_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["payload"] = json.loads(item.pop("payload_json") or "{}")
        if item.get("result_json"):
            item["result"] = json.loads(item["result_json"])
        return item

    def heartbeat(self, task_id: str, *, lease_seconds: int = 60) -> None:
        self.db.execute(
            """UPDATE task SET lease_until=strftime('%Y-%m-%dT%H:%M:%fZ','now',?),
                      updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
               WHERE id=? AND status='leased'""",
            (f"+{int(lease_seconds)} seconds", task_id),
        )

    def complete(self, task_id: str, result: dict[str, Any] | None = None) -> None:
        with transaction(self.db):
            self.db.execute(
                """UPDATE task SET status='done', result_json=?, error=NULL,
                          lease_until=NULL, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                   WHERE id=?""",
                (canonical_json(result or {}), task_id),
            )

    def fail(self, task_id: str, error: str, *, backoff_seconds: int = 5) -> str:
        row = self.db.execute("SELECT attempts, max_attempts FROM task WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise KeyError(task_id)
        dead = int(row["attempts"]) >= int(row["max_attempts"])
        if dead:
            self.db.execute(
                """UPDATE task SET status='dead', error=?, lease_until=NULL,
                          updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?""",
                (error[:2000], task_id),
            )
            return "dead"
        self.db.execute(
            """UPDATE task SET status='queued', claimed_by=NULL, error=?,
                      lease_until=strftime('%Y-%m-%dT%H:%M:%fZ','now',?),
                      updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
               WHERE id=?""",
            (error[:2000], f"+{int(backoff_seconds)} seconds", task_id),
        )
        return "queued"

    def task_counts(self, run_id: str) -> dict[str, int]:
        rows = self.db.execute(
            "SELECT status, COUNT(*) AS n FROM task WHERE run_id = ? GROUP BY status", (run_id,)
        ).fetchall()
        return {row["status"]: row["n"] for row in rows}
