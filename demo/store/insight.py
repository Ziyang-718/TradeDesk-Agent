"""洞察、回溯与提案。（A 维护，Store 的 mixin 之一）。"""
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


class InsightMixin:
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
