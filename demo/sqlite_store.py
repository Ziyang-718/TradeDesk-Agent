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

    def run_meta(self, run_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT meta_json FROM run WHERE id = ?", (run_id,)).fetchone()
        return json.loads(row["meta_json"]) if row else {}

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
                        facts_json, summary, confidence, raw_ref, payload_sha256, retrieved_at,
                        is_sensitive, is_simulated, license, valid_until, collector_version)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (evidence_id, run_id, party_id, draft.kind, draft.subject, draft.source,
                     draft.tool, draft.tool_version, canonical_json(draft.envelope()), draft.summary,
                     float(draft.confidence), draft.raw_ref, digest,
                     draft.retrieved_at or now_iso(), int(draft.is_sensitive), int(draft.is_simulated),
                     draft.license, draft.valid_until, draft.collector_version or draft.tool_version),
                )
                self._insert_citations(evidence_id, draft.citations)
                ids.append(evidence_id)
            self.audit(run_id, "agent:dd", "evidence.appended", "party", party_id,
                       after={"evidence_ids": ids})
        return ids

    def _insert_citations(self, evidence_id: str, citations: Sequence[Any]) -> int:
        """证据的引用片段；同 (evidence_id, sha256) 幂等。"""
        written = 0
        for citation in citations or []:
            digest = citation.resolved_sha()
            exists = self.db.execute(
                "SELECT 1 FROM citation WHERE evidence_id=? AND sha256=?", (evidence_id, digest)
            ).fetchone()
            if exists:
                continue
            self.db.execute(
                """INSERT INTO citation
                   (id, evidence_id, kind, source_uri, publisher, title, quote, locator_json,
                    language, retrieved_at, accessed_at, license, sha256, confidence, is_simulated)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (new_id("cit"), evidence_id, citation.kind, citation.source_uri,
                 citation.publisher, citation.title, citation.quote,
                 canonical_json(citation.locator or {}), citation.language,
                 citation.retrieved_at or now_iso(), citation.accessed_at or now_iso(),
                 citation.license, digest, citation.confidence, int(citation.is_simulated)),
            )
            written += 1
        return written

    def citations_for(self, evidence_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM citation WHERE evidence_id = ? ORDER BY retrieved_at", (evidence_id,)
        ).fetchall()
        return [dict(row) for row in rows]

    def evidence_provenance(self, party_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM v_evidence_provenance WHERE party_id = ? ORDER BY kind", (party_id,)
        ).fetchall()
        return [dict(row) for row in rows]

    # ---------------------------------------------------- 版本与可追溯性
    def register_component(
        self,
        *,
        kind: str,
        name: str,
        version: str,
        content_hash: str,
        config: dict[str, Any] | None = None,
        git_commit: str | None = None,
        notes: str | None = None,
        status: str = "active",
    ) -> str:
        """登记一个组件版本（规则/提示词/模型/采集器/解析器…），幂等。"""
        existing = self.db.execute(
            "SELECT id FROM component_version WHERE kind=? AND name=? AND version=? AND content_hash=?",
            (kind, name, version, content_hash),
        ).fetchone()
        if existing:
            return existing["id"]
        previous = self.db.execute(
            """SELECT id FROM component_version
                WHERE kind=? AND name=? AND status='active' AND effective_to IS NULL
                ORDER BY effective_from DESC LIMIT 1""",
            (kind, name),
        ).fetchone()
        component_id = new_id("cmp")
        with transaction(self.db):
            if previous:
                self.db.execute(
                    "UPDATE component_version SET effective_to=?, status='retired' WHERE id=?",
                    (now_iso(), previous["id"]),
                )
            self.db.execute(
                """INSERT INTO component_version
                   (id, kind, name, version, content_hash, git_commit, config_json,
                    supersedes_id, status, notes)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (component_id, kind, name, version, content_hash, git_commit,
                 canonical_json(config or {}), previous["id"] if previous else None, status, notes),
            )
            self.audit(None, "system", "component.registered", "component_version", component_id,
                       after={"kind": kind, "name": name, "version": version})
        return component_id

    def component_current(self, kind: str, name: str) -> dict[str, Any] | None:
        row = self.db.execute(
            """SELECT * FROM component_version
                WHERE kind=? AND name=? AND status='active' AND effective_to IS NULL
                ORDER BY effective_from DESC, rowid DESC LIMIT 1""",
            (kind, name),
        ).fetchone()
        return _row_to_dict(row)

    def component_history(self, kind: str, name: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            """SELECT id, version, content_hash, effective_from, effective_to, status, notes
                 FROM component_version WHERE kind=? AND name=?
                ORDER BY effective_from DESC, rowid DESC""",
            (kind, name),
        ).fetchall()
        return [dict(row) for row in rows]

    def record_agent_run(
        self,
        run_id: str,
        *,
        agent: str,
        agent_version: str | None = None,
        task_id: str | None = None,
        kind: str | None = None,
        model: str | None = None,
        model_params: dict[str, Any] | None = None,
        prompt_name: str | None = None,
        prompt_version: str | None = None,
        prompt_hash: str | None = None,
        input_hash: str | None = None,
        output_hash: str | None = None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        cost_usd: float | None = None,
        latency_ms: int | None = None,
        status: str = "ok",
        error: str | None = None,
    ) -> str:
        agent_run_id = new_id("agr")
        self.db.execute(
            """INSERT INTO agent_run
               (id, run_id, task_id, agent, agent_version, kind, model, model_params_json,
                prompt_name, prompt_version, prompt_hash, input_hash, output_hash,
                tokens_in, tokens_out, cost_usd, latency_ms, status, error)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (agent_run_id, run_id, task_id, agent, agent_version, kind, model,
             canonical_json(model_params or {}), prompt_name, prompt_version, prompt_hash,
             input_hash, output_hash, tokens_in, tokens_out, cost_usd, latency_ms, status, error),
        )
        return agent_run_id

    def record_match_candidates(
        self,
        run_id: str,
        *,
        query: str,
        party_id: str | None,
        candidates: list[dict[str, Any]],
        algorithm: str,
        algorithm_version: str = "1",
        threshold: float | None = None,
        chosen: dict[str, Any] | None = None,
        decision: str = "no_hit",
    ) -> str:
        match_id = new_id("mtc")
        self.db.execute(
            """INSERT INTO match_candidate
               (id, run_id, party_id, query, algorithm, algorithm_version, threshold,
                candidates_json, chosen_entity_id, chosen_list_id, chosen_score, decision)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (match_id, run_id, party_id, query, algorithm, algorithm_version, threshold,
             canonical_json(candidates[:20]), chosen.get("entity_id") if chosen else None,
             chosen.get("list_id") if chosen else None,
             chosen.get("match_score") if chosen else None, decision),
        )
        return match_id

    def decision_history(self, inquiry_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            """SELECT decision_version, verdict, risk_score, risk_band, rules_version,
                      engine_version, data_mode, evidence_snapshot_id,
                      supersedes_decision_id, change_reason, status, created_at
                 FROM decision WHERE inquiry_id = ?
                ORDER BY decision_version DESC, created_at DESC""",
            (inquiry_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def record_eval(
        self,
        *,
        component_kind: str,
        component_name: str,
        component_version: str,
        dataset: str,
        metric: str,
        value: float,
        n: int | None = None,
        run_id: str | None = None,
        notes: str | None = None,
    ) -> str:
        eval_id = new_id("evl")
        self.db.execute(
            """INSERT INTO eval_result
               (id, component_kind, component_name, component_version, dataset, metric, value, n, run_id, notes)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (eval_id, component_kind, component_name, component_version, dataset, metric,
             float(value), n, run_id, notes),
        )
        return eval_id


    # ------------------------------------------------------ 洞察（insight）
    def start_insight_run(
        self,
        *,
        kind: str,
        scope: str = "all",
        params: dict[str, Any] | None = None,
        playbook_version: str | None = None,
        engine_version: str | None = None,
        data_mode: str | None = None,
    ) -> str:
        insight_run_id = new_id("irun")
        self.db.execute(
            """INSERT INTO insight_run
               (id, kind, scope, params_json, playbook_version, engine_version, data_mode)
               VALUES (?,?,?,?,?,?,?)""",
            (insight_run_id, kind, scope, canonical_json(params or {}),
             playbook_version, engine_version, data_mode),
        )
        return insight_run_id

    def finish_insight_run(self, insight_run_id: str, *, status: str = "done",
                           stats: dict[str, Any] | None = None) -> None:
        self.db.execute(
            "UPDATE insight_run SET status=?, stats_json=?, finished_at=? WHERE id=?",
            (status, canonical_json(stats or {}), now_iso(), insight_run_id),
        )

    def save_insight(
        self,
        insight_run_id: str,
        *,
        kind: str,
        title: str,
        summary: str,
        dedupe_key: str,
        body_md: str | None = None,
        severity: str = "info",
        confidence: float | None = None,
        evidence_ids: list[str] | None = None,
        citation_ids: list[str] | None = None,
        metrics: dict[str, Any] | None = None,
        playbook_version: str | None = None,
        status: str = "draft",
        supersedes_id: str | None = None,
        version: int = 1,
    ) -> tuple[str, bool]:
        """写入洞察：dedupe_key 幂等；已存在返回 (existing_id, False)。"""
        existing = self.db.execute(
            "SELECT id FROM insight WHERE dedupe_key = ?", (dedupe_key,)
        ).fetchone()
        if existing:
            return existing["id"], False
        insight_id = new_id("ins")
        with transaction(self.db):
            self.db.execute(
                """INSERT INTO insight
                   (id, insight_run_id, kind, title, summary, body_md, severity, confidence,
                    dedupe_key, status, version, supersedes_id, evidence_ids_json,
                    citation_ids_json, metrics_json, playbook_version)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (insight_id, insight_run_id, kind, title, summary, body_md, severity, confidence,
                 dedupe_key, status, version, supersedes_id,
                 canonical_json(evidence_ids or []), canonical_json(citation_ids or []),
                 canonical_json(metrics or {}), playbook_version),
            )
            for evidence_id in dict.fromkeys(evidence_ids or []):
                self.db.execute(
                    "INSERT OR IGNORE INTO insight_evidence(insight_id, evidence_id) VALUES (?,?)",
                    (insight_id, evidence_id),
                )
            self.audit(None, "agent:insight", "insight.created", "insight", insight_id,
                       after={"kind": kind, "severity": severity, "dedupe_key": dedupe_key})
        return insight_id, True

    def publish_insight(self, insight_id: str) -> bool:
        cursor = self.db.execute(
            "UPDATE insight SET status='published', published_at=? WHERE id=? AND status='draft'",
            (now_iso(), insight_id),
        )
        return cursor.rowcount > 0

    def list_insights(self, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if status:
            rows = self.db.execute(
                "SELECT * FROM insight WHERE status=? ORDER BY created_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM insight ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def save_retrospective(
        self,
        *,
        scope: str,
        window_start: str | None,
        window_end: str | None,
        metrics: dict[str, Any],
        findings: list[dict[str, Any]],
        status: str = "draft",
    ) -> str:
        retrospective_id = new_id("retro")
        self.db.execute(
            """INSERT INTO retrospective
               (id, scope, window_start, window_end, metrics_json, findings_json, status)
               VALUES (?,?,?,?,?,?,?)""",
            (retrospective_id, scope, window_start, window_end,
             canonical_json(metrics), canonical_json(findings), status),
        )
        return retrospective_id

    def save_proposal(
        self,
        *,
        retrospective_id: str | None,
        target_kind: str,
        target_name: str,
        current_version: str | None,
        patch: dict[str, Any],
        rationale: str,
        status: str = "proposed",
    ) -> str:
        proposal_id = new_id("prop")
        self.db.execute(
            """INSERT INTO insight_proposal
               (id, retrospective_id, target_kind, target_name, current_version,
                proposed_patch_json, rationale, status)
               VALUES (?,?,?,?,?,?,?,?)""",
            (proposal_id, retrospective_id, target_kind, target_name, current_version,
             canonical_json(patch), rationale, status),
        )
        return proposal_id

    def mark_proposal(self, proposal_id: str, *, status: str,
                      applied_component_id: str | None = None,
                      applied_commit: str | None = None) -> None:
        self.db.execute(
            """UPDATE insight_proposal
                  SET status=?, applied_component_id=?, applied_commit=?, decided_at=?
                WHERE id=?""",
            (status, applied_component_id, applied_commit, now_iso(), proposal_id),
        )

    def schema_migrations(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM schema_migration ORDER BY version").fetchall()
        return [dict(row) for row in rows]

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
               (id, run_id, party_id, rules_version, engine_version, weights_hash, thresholds_hash,
                feature_version, code_commit, data_mode, evidence_snapshot_id, dimension_json,
                total_score, band, hard_stops_json, missing_json, evidence_ids_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (assessment_id, run_id, party_id, assessment.rules_version, assessment.engine_version,
             assessment.weights_hash, assessment.thresholds_hash, assessment.feature_version,
             assessment.code_commit, assessment.data_mode, snapshot_id,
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
        data_mode: str | None = None,
        change_reason: str | None = None,
    ) -> tuple[str, bool]:
        """原子写入 assessment + decision + audit；同一询盘自动递增 decision_version。"""
        existing = self.db.execute(
            """SELECT id FROM decision
               WHERE inquiry_id = ? AND rules_version = ? AND evidence_snapshot_id = ?""",
            (inquiry_id, decision.rules_version, snapshot_id),
        ).fetchone()
        if existing:
            return existing["id"], False
        decision_id = new_id("dec")
        previous = self.db.execute(
            """SELECT id, decision_version FROM decision WHERE inquiry_id = ?
                ORDER BY decision_version DESC, created_at DESC LIMIT 1""",
            (inquiry_id,),
        ).fetchone()
        version = int(previous["decision_version"]) + 1 if previous else 1
        if data_mode is None:
            meta_row = self.db.execute("SELECT meta_json FROM run WHERE id=?", (run_id,)).fetchone()
            data_mode = json.loads(meta_row["meta_json"]).get("data_mode", "fixture") if meta_row else "fixture"
        with transaction(self.db):
            if assessment is not None:
                self.save_assessment(run_id, party_id, snapshot_id, assessment)
            self.db.execute(
                """INSERT INTO decision
                   (id, run_id, inquiry_id, party_id, verdict, risk_score, risk_band,
                    evidence_snapshot_id, hard_stops_json, conditions_json, narrative_json,
                    missing_json, evidence_ids_json, rules_version, engine_version,
                    decision_version, supersedes_decision_id, change_reason, data_mode, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (decision_id, run_id, inquiry_id, party_id, decision.verdict, decision.risk_score,
                 decision.risk_band, snapshot_id, canonical_json(decision.hard_stops),
                 canonical_json(decision.conditions), canonical_json(decision.narrative),
                 canonical_json(decision.missing_evidence), canonical_json(decision.evidence_ids),
                 decision.rules_version, assessment.engine_version if assessment else None,
                 version, previous["id"] if previous else None, change_reason, data_mode,
                 decision.status),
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

    def upsert_sanctions(self, rows: Iterable[dict[str, Any]], *, list_id: str = "os",
                         dataset: str = "opensanctions") -> int:
        """写入采集器产出的制裁实体（OpenSanctions 等），幂等。"""
        batch: list[tuple[Any, ...]] = []
        written = 0
        for row in rows:
            name = (row.get("name") or "").strip()
            if not name:
                continue
            aliases = row.get("aliases") or []
            if isinstance(aliases, list):
                aliases = "; ".join(str(a) for a in aliases)
            countries = row.get("countries") or []
            if isinstance(countries, list):
                countries = "; ".join(str(c) for c in countries)
            batch.append((
                list_id, str(row.get("entity_id") or row.get("id") or ""),
                row.get("schema") or row.get("type"), name,
                _norm_name(name + " " + str(aliases).replace(";", " ")),
                str(aliases)[:2000], str(countries)[:200], row.get("dataset") or dataset,
            ))
            if len(batch) >= 2000:
                self.db.executemany(_SANCTIONS_UPSERT, batch)
                written += len(batch)
                batch.clear()
        if batch:
            self.db.executemany(_SANCTIONS_UPSERT, batch)
            written += len(batch)
        self.db.commit()
        return written

    def rebuild_sanctions_fts(self) -> int:
        self.db.execute("DELETE FROM sanctions_fts")
        self.db.execute(
            "INSERT INTO sanctions_fts(name, aliases, entity_id, list_id) "
            "SELECT name, COALESCE(aliases,''), entity_id, list_id FROM sanctions_entity"
        )
        self.db.commit()
        return int(self.db.execute("SELECT COUNT(*) FROM sanctions_fts").fetchone()[0])

    def sanctions_candidates_scored(self, name: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """候选召回 + 归一化相似度打分，返回 top-N（保留检索依据，供审计）。"""
        import difflib
        target = _norm_name(name)
        if not target:
            return []
        scored: list[dict[str, Any]] = []
        for row in self.sanctions_search(name, limit=limit):
            best_score = 0.0
            for alias in (row["name"], *(row.get("aliases") or "").split(";")):
                alias = _norm_name(alias)
                if len(alias) < 3:
                    continue
                score = difflib.SequenceMatcher(None, target, alias).ratio()
                if target in alias or alias in target:
                    score = max(score, 0.92)
                best_score = max(best_score, score)
            scored.append({**row, "match_score": round(best_score, 4)})
        scored.sort(key=lambda item: item["match_score"], reverse=True)
        return scored

    def sanctions_best_match(self, name: str, *, limit: int = 50) -> dict[str, Any] | None:
        """最高分候选；无候选返回 None。"""
        scored = self.sanctions_candidates_scored(name, limit=limit)
        if not scored:
            return None
        best = dict(scored[0])
        best["matched_name"] = best["name"]
        return best

    # ------------------------------------------------------ 采集器：贸易流水
    def upsert_trade_flow(self, rows: Iterable[dict[str, Any]], *, source: str,
                          raw_ref: str | None = None, fetched_at: str | None = None) -> int:
        """写入 Comtrade/Eurostat/海关导出记录，按业务键幂等。"""
        written = 0
        batch: list[tuple[Any, ...]] = []
        for row in rows:
            record = {
                "reporter": _iso(row.get("reporter")),
                "partner": _iso(row.get("partner")),
                "hs_code": str(row.get("hs_code") or "").strip() or None,
                "flow": str(row.get("flow") or "").upper() or None,
                "period": str(row.get("period") or "").strip() or None,
                "value": _number(row.get("value")),
                "currency": (row.get("currency") or "").upper() or None,
                "qty": _number(row.get("qty")),
                "qty_unit": row.get("qty_unit"),
            }
            if not record["hs_code"] and not record["value"]:
                continue
            key = f"tf_{sha256_hex([source, record])[:24]}"
            batch.append((
                key, source, record["reporter"], record["partner"], record["hs_code"],
                record["flow"], record["period"], record["value"], record["currency"],
                record["qty"], record["qty_unit"], canonical_json(row),
                fetched_at, raw_ref,
            ))
            if len(batch) >= 1000:
                written += self._insert_trade(batch)
                batch.clear()
        if batch:
            written += self._insert_trade(batch)
        self.db.commit()
        return written

    def _insert_trade(self, batch: list[tuple[Any, ...]]) -> int:
        before = self.db.total_changes
        self.db.executemany(
            """INSERT OR IGNORE INTO trade_flow
               (id, source, reporter, partner, hs_code, flow, period, value, currency,
                qty, qty_unit, extra_json, fetched_at, raw_ref)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            batch,
        )
        return self.db.total_changes - before

    def trade_flow_summary(self, partner: str | None, hs_code: str | None, *, years: int = 3) -> dict[str, Any] | None:
        """按目的国 + HS 汇总近 N 期贸易流水；返回可直接进 EvidenceDraft.facts 的字典。"""
        partner = _iso(partner)
        hs = (hs_code or "").strip()
        if not partner or not hs:
            return None
        rows = self.db.execute(
            """SELECT source, currency, period, value, flow
                 FROM trade_flow
                WHERE partner = ?
                  AND (hs_code = ? OR hs_code LIKE ? OR ? LIKE hs_code || '%')
                  AND value IS NOT NULL
                ORDER BY period DESC""",
            (partner, hs, f"{hs}%", hs),
        ).fetchall()
        if not rows:
            return None
        # 单一来源、单一币种，避免把 EUR/USD 混加
        groups: dict[tuple[str, str], list[Any]] = {}
        for row in rows:
            groups.setdefault((row["source"], row["currency"] or ""), []).append(row)
        source, currency = max(groups, key=lambda k: len(groups[k]))
        series = groups[(source, currency)][:years]
        values = [float(r["value"]) for r in series]
        trend = "flat"
        if len(values) >= 2:
            latest, prev = values[0], values[1]
            if prev and latest > prev * 1.1:
                trend = "up"
            elif prev and latest < prev * 0.9:
                trend = "down"
        return {
            "flow_3y": round(sum(values), 2),
            "latest_value": round(values[0], 2),
            "periods": len(values),
            "trend": trend,
            "hs_matches_product": True,
            "source": source,
            "currency": currency,
            "latest_period": series[0]["period"],
        }

    def trade_flow_rows(self) -> int:
        return int(self.db.execute("SELECT COUNT(*) FROM trade_flow").fetchone()[0])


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
