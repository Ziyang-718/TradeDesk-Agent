"""询盘与交易对手。（A 维护，Store 的 mixin 之一）。"""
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


class InquiryMixin:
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
