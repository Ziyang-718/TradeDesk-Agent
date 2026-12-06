"""跨模块数据契约（A 维护）。B/C 只依赖这里，不直接拼 SQL。

设计约束（见 docs/13-abc-parallel-work-plan.md）：
- facts 用稳定 envelope：schema_version / facts / field_sources / missing_fields
- 缺失字段写进 missing_fields 或 null，绝不伪装成 0 / false
- 金额用 Decimal 字符串 + currency，禁止 float
- 证据哈希只依赖规范化内容，保证同一输入同一 hash（幂等）
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

SCALAR = (str, int, float, bool, type(None))


def now_iso() -> str:
    """UTC ISO-8601，毫秒精度，与 schema 默认值同构。"""
    current = datetime.now(timezone.utc)
    return current.strftime("%Y-%m-%dT%H:%M:%S.") + f"{current.microsecond // 1000:03d}Z"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def sha256_hex(value: Any) -> str:
    payload = value if isinstance(value, str) else canonical_json(value)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Requirement:
    """询盘抽取结果。字段名与看板 / 规则层保持一致。"""

    case_id: str
    buyer_name: str | None = None
    buyer_email: str | None = None
    buyer_domain: str | None = None
    buyer_country: str | None = None          # ISO2
    amount_usd: str | None = None             # Decimal 字符串
    currency: str = "USD"
    hs_code: str | None = None
    product: str | None = None
    qty: float | None = None
    incoterms: str | None = None
    payment_terms: str | None = None
    confidence: float = 0.0
    language: str = "en"

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "buyer_name": self.buyer_name,
            "buyer_email": self.buyer_email,
            "buyer_domain": self.buyer_domain,
            "buyer_country": self.buyer_country,
            "amount_usd": self.amount_usd,
            "currency": self.currency,
            "hs_code": self.hs_code,
            "product": self.product,
            "qty": self.qty,
            "incoterms": self.incoterms,
            "payment_terms": self.payment_terms,
            "confidence": self.confidence,
            "language": self.language,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Requirement":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})

    @property
    def amount_decimal(self) -> Decimal | None:
        if self.amount_usd in (None, ""):
            return None
        return Decimal(str(self.amount_usd))



@dataclass(frozen=True)
class CitationDraft:
    """一条引用：结论要能回到原文那一段，而不只是回一个 URL。"""

    kind: str                      # api_field | web_page | list_row | document | manual
    source_uri: str
    quote: str | None = None       # 原文片段
    publisher: str | None = None
    title: str | None = None
    locator: dict[str, Any] = field(default_factory=dict)  # json_pointer / page / line / cell
    language: str | None = None
    retrieved_at: str | None = None
    accessed_at: str | None = None
    license: str | None = None
    confidence: float | None = None
    is_simulated: bool = False

    def __post_init__(self) -> None:
        if not self.kind or not self.source_uri:
            raise ValueError("citation requires kind / source_uri")

    def resolved_sha(self) -> str:
        return sha256_hex({"uri": self.source_uri, "quote": self.quote, "locator": self.locator})

@dataclass(frozen=True)
class EvidenceDraft:
    """采集器返回的单条证据（B 产出）。落库前不接触数据库。"""

    kind: str
    subject: str
    source: str
    tool: str
    facts: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    confidence: float = 0.0
    tool_version: str = "0.1.0"
    raw_ref: str | None = None
    payload_sha256: str | None = None
    retrieved_at: str | None = None
    is_sensitive: bool = False
    is_simulated: bool = False   # fixture 合成数据，禁止当作审计证据
    schema_version: str | None = None
    field_sources: dict[str, str] = field(default_factory=dict)
    missing_fields: list[str] = field(default_factory=list)
    citations: list[CitationDraft] = field(default_factory=list)
    license: str | None = None
    valid_until: str | None = None
    collector_version: str | None = None

    def __post_init__(self) -> None:
        if not self.kind or not self.subject or not self.tool:
            raise ValueError("evidence requires kind / subject / tool")
        for key, value in self.facts.items():
            if isinstance(value, dict):
                raise ValueError(f"facts must be flat, got nested dict at {key!r}")
            if isinstance(value, (list, tuple)):
                for item in value:
                    if isinstance(item, dict) or not isinstance(item, SCALAR):
                        raise ValueError(f"facts list at {key!r} must hold scalars")
            elif not isinstance(value, SCALAR):
                raise ValueError(f"facts value at {key!r} must be scalar, got {type(value).__name__}")
        for key in self.missing_fields:
            if key not in self.facts:
                raise ValueError(f"missing_fields entry {key!r} must also exist as null fact")

    @property
    def resolved_schema_version(self) -> str:
        return self.schema_version or f"evidence.{self.kind}.v1"

    def envelope(self) -> dict[str, Any]:
        return {
            "schema_version": self.resolved_schema_version,
            "facts": dict(self.facts),
            "field_sources": dict(self.field_sources),
            "missing_fields": list(self.missing_fields),
        }

    def resolved_hash(self) -> str:
        """幂等键：同一 subject/kind + 同一 envelope → 同一 hash。"""
        return self.payload_sha256 or sha256_hex({"kind": self.kind, "subject": self.subject, "envelope": self.envelope()})


@dataclass(frozen=True)
class Assessment:
    """C 的规则评估候选（A 负责落库）。"""

    rules_version: str
    dimension_scores: dict[str, float | None]
    total_score: float | None
    band: str
    engine_version: str | None = None
    weights_hash: str | None = None
    thresholds_hash: str | None = None
    feature_version: str | None = None
    code_commit: str | None = None
    data_mode: str = 'fixture'
    hard_stops: list[dict[str, Any]] = field(default_factory=list)
    missing_evidence: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rules_version": self.rules_version,
            "dimension_scores": self.dimension_scores,
            "total_score": self.total_score,
            "band": self.band,
            "hard_stops": self.hard_stops,
            "missing_evidence": self.missing_evidence,
            "evidence_ids": self.evidence_ids,
        }


@dataclass(frozen=True)
class DecisionDraft:
    """机器结论。verdict 只能由 rules 包产生，A 负责持久化。"""

    verdict: str
    risk_score: float | None
    risk_band: str
    rules_version: str
    hard_stops: list[dict[str, Any]] = field(default_factory=list)
    conditions: list[dict[str, Any]] = field(default_factory=list)
    missing_evidence: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    narrative: dict[str, Any] = field(default_factory=dict)
    status: str = "auto_proposed"

    VERDICTS = ("proceed", "proceed_with_conditions", "manual_review", "decline")

    def __post_init__(self) -> None:
        if self.verdict not in self.VERDICTS:
            raise ValueError(f"unknown verdict {self.verdict!r}")


CASE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def validate_case_id(case_id: str) -> str:
    if not CASE_ID_RE.match(case_id or ""):
        raise ValueError(f"invalid case_id {case_id!r}")
    return case_id
