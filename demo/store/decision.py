"""评估、决策与版本链。（A 维护，Store 的 mixin 之一）。"""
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


class DecisionMixin:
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
