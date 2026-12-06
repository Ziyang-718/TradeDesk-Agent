"""参考数据：制裁、贸易流水、静态表查询。（A 维护，Store 的 mixin 之一）。"""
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


class ReferenceMixin:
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
