"""组件版本、agent_run、匹配候选、评测。（A 维护，Store 的 mixin 之一）。"""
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


class VersionMixin:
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
