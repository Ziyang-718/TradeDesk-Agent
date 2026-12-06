"""SQLite 单写入口（A 维护）。

原则（docs/13-abc-parallel-work-plan.md §2）：
- **唯一 writer**：B/C 不持有业务库连接，只经 Store 的仓库方法写入。
- **短事务**：任何事务内禁止网络/LLM 调用。
- **证据不可变**：evidence 表有 UPDATE 触发器；修正必须新增行。
- **可重放**：证据先冻结成 snapshot，decision 的唯一键包含 snapshot，
  因此新证据可以用同一规则重算，旧决策不被覆盖。

对外只暴露 Store / connect / initialize / transaction / insert_message。
"""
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
    from .contracts import (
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


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = Path(__file__).with_name("schema.sql")
DEFAULT_DB = Path(os.environ.get("TRADEDESK_DB", Path(__file__).with_name("tradedesk.db")))

SCHEMA_VERSION = 2  # 2 = evidence_snapshot + 版本化 decision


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


class Store:
    """单写入口。一个进程内用一个实例；多 agent 通过 task 队列协作。"""

    def __init__(self, path: str | Path | None = None, *, auto_init: bool = True) -> None:
        self.path = Path(path or DEFAULT_DB)
        if auto_init:
            initialize(self.path)
        self.db = connect(self.path)

    # ------------------------------------------------------------------ 基础
    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def user_version(self) -> int:
        return int(self.db.execute("PRAGMA user_version").fetchone()[0])

    # ------------------------------------------------------------------ 运行
    def start_run(self, kind: str = "demo", meta: dict[str, Any] | None = None) -> str:
        run_id = new_id("run")
        self.db.execute(
            "INSERT INTO run(id, kind, status, meta_json) VALUES (?,?,?,?)",
            (run_id, kind, "running", canonical_json(meta or {})),
        )
        self.audit(run_id, "system", "run.started", "run", run_id, after={"kind": kind})
        return run_id

    def finish_run(self, run_id: str, status: str = "done") -> None:
        self.db.execute(
            "UPDATE run SET status = ?, finished_at = ? WHERE id = ?",
            (status, now_iso(), run_id),
        )

    # -------------------------------------------------------------- 询盘/主体
    def upsert_inquiry(
        self,
        run_id: str,
        case_id: str,
        *,
        channel: str,
        raw_text: str,
        received_at: str | None = None,
        requirement: Requirement | dict[str, Any] | None = None,
        status: str = "received",
    ) -> str:
        requirement_json = None
        if requirement is not None:
            data = requirement.to_dict() if isinstance(requirement, Requirement) else requirement
            requirement_json = canonical_json(data)
        existing = self.db.execute(
            "SELECT id FROM inquiry WHERE run_id = ? AND case_id = ?", (run_id, case_id)
        ).fetchone()
        if existing:
            if requirement_json is not None:
                self.db.execute(
                    "UPDATE inquiry SET requirement_json = ?, status = ? WHERE id = ?",
                    (requirement_json, status, existing["id"]),
                )
            return existing["id"]
        inquiry_id = new_id("inq")
        with transaction(self.db):
            self.db.execute(
                """INSERT INTO inquiry(id, run_id, case_id, channel, raw_text, received_at, requirement_json, status)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (inquiry_id, run_id, case_id, channel, raw_text,
                 received_at or now_iso(), requirement_json, status),
            )
            self.audit(run_id, "agent:intake", "inquiry.created", "inquiry", inquiry_id,
                       after={"case_id": case_id, "status": status})
        return inquiry_id

    def set_inquiry_status(self, run_id: str, case_id: str, status: str) -> None:
        inquiry = self.get_inquiry(run_id, case_id)
        if not inquiry:
            raise KeyError(f"unknown case {case_id!r} in run {run_id}")
        self.db.execute("UPDATE inquiry SET status = ? WHERE id = ?", (status, inquiry["id"]))

    def get_inquiry(self, run_id: str, case_id: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM inquiry WHERE run_id = ? AND case_id = ?", (run_id, case_id)
        ).fetchone()
        return _row_to_dict(row)

    def inquiry_requirement(self, inquiry_id: str) -> Requirement | None:
        row = self.db.execute("SELECT requirement_json FROM inquiry WHERE id = ?", (inquiry_id,)).fetchone()
        if not row or not row["requirement_json"]:
            return None
        return Requirement.from_dict(json.loads(row["requirement_json"]))

    def upsert_party(
        self,
        run_id: str,
        *,
        display_name: str | None = None,
        email: str | None = None,
        domain: str | None = None,
        country: str | None = None,
    ) -> str:
        domain = (domain or (email.split("@", 1)[1] if email and "@" in email else None))
        existing = None
        if domain:
            existing = self.db.execute(
                "SELECT id FROM party WHERE run_id = ? AND domain = ?", (run_id, domain)
            ).fetchone()
        if existing:
            return existing["id"]
        party_id = new_id("pty")
        self.db.execute(
            "INSERT INTO party(id, run_id, display_name, email, domain, country) VALUES (?,?,?,?,?,?)",
            (party_id, run_id, display_name, email, domain.lower() if domain else None, country),
        )
        return party_id

    # ------------------------------------------------------------------ 证据
    def append_evidence(
        self,
        run_id: str,
        party_id: str | None,
        drafts: Sequence[EvidenceDraft],
    ) -> list[str]:
        """批量追加证据：幂等（同 run/kind/subject/hash 复用），单事务。"""
        ids: list[str] = []
        if not drafts:
            return ids
        with transaction(self.db):
            for draft in drafts:
                digest = draft.resolved_hash()
                existing = self.db.execute(
                    "SELECT id FROM evidence WHERE run_id=? AND kind=? AND subject=? AND payload_sha256=?",
                    (run_id, draft.kind, draft.subject, digest),
                ).fetchone()
                if existing:
                    ids.append(existing["id"])
                    continue
                evidence_id = new_id("ev")
                self.db.execute(
                    """INSERT INTO evidence
                       (id, run_id, party_id, kind, subject, source, tool, tool_version,
                        facts_json, summary, confidence, raw_ref, payload_sha256, retrieved_at, is_sensitive)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (evidence_id, run_id, party_id, draft.kind, draft.subject, draft.source,
                     draft.tool, draft.tool_version, canonical_json(draft.envelope()), draft.summary,
                     float(draft.confidence), draft.raw_ref, digest,
                     draft.retrieved_at or now_iso(), int(draft.is_sensitive)),
                )
                ids.append(evidence_id)
            self.audit(run_id, "agent:dd", "evidence.appended", "party", party_id,
                       after={"evidence_ids": ids})
        return ids

    def record_tool_call(
        self,
        run_id: str,
        *,
        tool: str,
        subject: str,
        status: str,
        latency_ms: int = 0,
        cost_usd: float = 0.0,
        cache_hit: bool = False,
        error_code: str | None = None,
        evidence_id: str | None = None,
    ) -> str:
        call_id = new_id("tc")
        self.db.execute(
            """INSERT INTO tool_call(id, run_id, tool, subject, status, latency_ms, cost_usd, cache_hit, error_code, evidence_id)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (call_id, run_id, tool, subject, status, int(latency_ms), float(cost_usd),
             int(cache_hit), error_code, evidence_id),
        )
        return call_id

    def list_evidence(self, party_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM evidence WHERE party_id = ? ORDER BY retrieved_at, id", (party_id,)
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["envelope"] = json.loads(item.pop("facts_json"))
            result.append(item)
        return result

    def freeze_snapshot(self, run_id: str, party_id: str, evidence_ids: Iterable[str] | None = None) -> str:
        """冻结证据集合；相同集合返回同一 snapshot（幂等）。"""
        if evidence_ids is None:
            rows = self.db.execute(
                "SELECT id, payload_sha256 FROM evidence WHERE party_id = ? ORDER BY id", (party_id,)
            ).fetchall()
        else:
            ids = list(evidence_ids)
            if not ids:
                raise ValueError("cannot freeze an empty explicit evidence set")
            placeholders = ",".join("?" * len(ids))
            rows = self.db.execute(
                f"SELECT id, payload_sha256 FROM evidence WHERE id IN ({placeholders}) ORDER BY id", ids
            ).fetchall()
            if len(rows) != len(set(ids)):
                raise KeyError("some evidence ids do not exist")
        ids = [row["id"] for row in rows]
        if not ids:
            raise ValueError("cannot freeze an empty evidence set")
        evidence_hash = sha256_hex([[row["id"], row["payload_sha256"]] for row in rows])
        snapshot_id = f"snap_{evidence_hash[:24]}"
        with transaction(self.db):
            self.db.execute(
                """INSERT OR IGNORE INTO evidence_snapshot(id, run_id, party_id, evidence_ids_json, evidence_hash)
                   VALUES (?,?,?,?,?)""",
                (snapshot_id, run_id, party_id, canonical_json(ids), evidence_hash),
            )
        return snapshot_id

    def load_snapshot(self, snapshot_id: str) -> list[dict[str, Any]]:
        row = self.db.execute("SELECT * FROM evidence_snapshot WHERE id = ?", (snapshot_id,)).fetchone()
        if not row:
            raise KeyError(f"unknown snapshot {snapshot_id}")
        ids = json.loads(row["evidence_ids_json"])
        if not ids:
            return []
        placeholders = ",".join("?" * len(ids))
        rows = self.db.execute(f"SELECT * FROM evidence WHERE id IN ({placeholders})", ids).fetchall()
        by_id = {r["id"]: r for r in rows}
        result = []
        for evidence_id in ids:  # 保持快照内的稳定顺序
            item = dict(by_id[evidence_id])
            item["envelope"] = json.loads(item.pop("facts_json"))
            result.append(item)
        return result

    def latest_snapshot(self, party_id: str) -> str | None:
        row = self.db.execute(
            "SELECT id FROM evidence_snapshot WHERE party_id = ? ORDER BY frozen_at DESC LIMIT 1", (party_id,)
        ).fetchone()
        return row["id"] if row else None

    # -------------------------------------------------------------- 评估/决策
    def save_assessment(self, run_id: str, party_id: str, snapshot_id: str, assessment: Assessment) -> str:
        assessment_id = new_id("ra")
        self.db.execute(
            """INSERT INTO risk_assessment
               (id, run_id, party_id, rules_version, evidence_snapshot_id, dimension_json,
                total_score, band, hard_stops_json, missing_json, evidence_ids_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (assessment_id, run_id, party_id, assessment.rules_version, snapshot_id,
             canonical_json(assessment.dimension_scores), assessment.total_score, assessment.band,
             canonical_json(assessment.hard_stops), canonical_json(assessment.missing_evidence),
             canonical_json(assessment.evidence_ids)),
        )
        return assessment_id

    def save_decision(
        self,
        run_id: str,
        *,
        inquiry_id: str,
        party_id: str,
        snapshot_id: str,
        decision: DecisionDraft,
        assessment: Assessment | None = None,
    ) -> tuple[str, bool]:
        """原子写入 assessment + decision + audit。返回 (decision_id, created)。"""
        existing = self.db.execute(
            """SELECT id FROM decision
               WHERE inquiry_id = ? AND rules_version = ? AND evidence_snapshot_id = ?""",
            (inquiry_id, decision.rules_version, snapshot_id),
        ).fetchone()
        if existing:
            return existing["id"], False
        decision_id = new_id("dec")
        with transaction(self.db):
            if assessment is not None:
                self.save_assessment(run_id, party_id, snapshot_id, assessment)
            self.db.execute(
                """INSERT INTO decision
                   (id, run_id, inquiry_id, party_id, verdict, risk_score, risk_band,
                    evidence_snapshot_id, hard_stops_json, conditions_json, narrative_json,
                    missing_json, evidence_ids_json, rules_version, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (decision_id, run_id, inquiry_id, party_id, decision.verdict, decision.risk_score,
                 decision.risk_band, snapshot_id, canonical_json(decision.hard_stops),
                 canonical_json(decision.conditions), canonical_json(decision.narrative),
                 canonical_json(decision.missing_evidence), canonical_json(decision.evidence_ids),
                 decision.rules_version, decision.status),
            )
            self.audit(run_id, "agent:decision", "decision.created", "decision", decision_id,
                       after={"verdict": decision.verdict, "snapshot_id": snapshot_id,
                              "rules_version": decision.rules_version})
        return decision_id, True

    def latest_decision(self, inquiry_id: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM decision WHERE inquiry_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (inquiry_id,),
        ).fetchone()
        return _row_to_dict(row)

    def verdict_summary(self, run_id: str) -> dict[str, Any]:
        """按每个询盘的最新决策统计 verdict 分布。"""
        rows = self.db.execute(
            """SELECT d.verdict AS verdict, COUNT(*) AS n
                 FROM inquiry i
                 JOIN decision d ON d.id = (
                      SELECT d2.id FROM decision d2
                       WHERE d2.inquiry_id = i.id
                       ORDER BY d2.created_at DESC, d2.rowid DESC LIMIT 1)
                WHERE i.run_id = ?
                GROUP BY d.verdict""",
            (run_id,),
        ).fetchall()
        verdicts = {row["verdict"]: row["n"] for row in rows}
        return {"verdicts": verdicts, "decisions": sum(verdicts.values())}

    # -------------------------------------------------------------- 任务队列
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

    # ------------------------------------------------------------ 日志/消息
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

    # -------------------------------------------------------------- 缓存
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

    # ------------------------------------------------------------ 静态参照表
    def country_risk_level(self, country: str | None) -> str:
        if not country:
            return "unknown"
        row = self.db.execute("SELECT level FROM country_risk WHERE country = ?", (country.upper(),)).fetchone()
        return row["level"] if row else "unknown"

    def hs_requires_inspection(self, hs_code: str | None) -> bool:
        if not hs_code:
            return False
        prefix = str(hs_code)[:4]
        row = self.db.execute(
            "SELECT requires_inspection FROM hs_category WHERE hs_prefix = ?", (prefix,)
        ).fetchone()
        return bool(row and row["requires_inspection"])

    def is_free_email(self, email: str | None) -> bool:
        if not email or "@" not in email:
            return False
        domain = email.rsplit("@", 1)[1].lower()
        return bool(self.db.execute("SELECT 1 FROM free_email_domains WHERE domain = ?", (domain,)).fetchone())

    def is_disposable_email(self, email: str | None) -> bool:
        if not email or "@" not in email:
            return False
        domain = email.rsplit("@", 1)[1].lower()
        return bool(self.db.execute("SELECT 1 FROM disposable_domains WHERE domain = ?", (domain,)).fetchone())

    def sanctions_search(self, name: str, *, limit: int = 5) -> list[dict[str, Any]]:
        """FTS 取候选（OR 语义），打分交给上层的 rapidfuzz。"""
        import re
        tokens = [t for t in re.findall(r"\w+", (name or "").lower()) if len(t) > 1]
        if not tokens:
            return []
        expr = " OR ".join(f'"{token}"' for token in tokens)
        rows = self.db.execute(
            """SELECT e.list_id, e.entity_id, e.name, e.aliases, e.countries, e.dataset
                 FROM sanctions_fts f JOIN sanctions_entity e
                   ON e.list_id = f.list_id AND e.entity_id = f.entity_id
                WHERE sanctions_fts MATCH ?
                LIMIT ?""",
            (expr, limit),
        ).fetchall()
        return [dict(row) for row in rows]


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
