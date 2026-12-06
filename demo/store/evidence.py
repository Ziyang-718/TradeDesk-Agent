"""证据、引用与快照。（A 维护，Store 的 mixin 之一）。"""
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


class EvidenceMixin:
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
