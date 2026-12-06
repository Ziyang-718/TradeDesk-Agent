"""示例 agent（A 提供的最小闭环，B/C 用真实实现替换同名 handler）。

这三个 handler 只依赖契约与 fixtures，不联网：
- IntakeAgent: case fixture -> inquiry + party + requirement
- DueDiligenceAgent: fixture 里的 mock_evidence -> evidence 落库 -> 冻结 snapshot
- DecisionAgent: snapshot -> 规则评估（rules_eval）-> assessment + decision

替换方式：保持 `name` / `kinds` / `handle()` 契约不变，改内部实现即可。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:  # pragma: no cover
    from ..bus import Bus, Task
    from ..contracts import Assessment, DecisionDraft, EvidenceDraft, Requirement
    from ..sqlite_store import Store
    from .base import Agent
except ImportError:  # pragma: no cover
    from bus import Bus, Task  # type: ignore
    from contracts import Assessment, DecisionDraft, EvidenceDraft, Requirement  # type: ignore
    from sqlite_store import Store  # type: ignore
    from agents.base import Agent  # type: ignore

ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = ROOT / "demo" / "risk_rules.v0.1.yaml"

REQUIRED_EVIDENCE = ("sanctions_screen", "domain_whois", "dns_mx")


def _latest_by_kind(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        kind = row["kind"]
        if kind not in latest or (row.get("retrieved_at") or "") >= (latest[kind].get("retrieved_at") or ""):
            latest[kind] = row
    return latest


def build_context(store: Store, requirement: Requirement, evidence_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """把 evidence facts 映射成规则引擎的嵌套 context（缺失即 None）。"""
    facts = {kind: row["envelope"]["facts"] for kind, row in _latest_by_kind(evidence_rows).items()}
    domain_facts = facts.get("domain_whois", {})
    mx_facts = facts.get("dns_mx", {})
    email_facts = facts.get("email_verify", {})
    registry_facts = facts.get("company_registry", {})
    sanctions_facts = facts.get("sanctions_screen", {})
    trade_facts = facts.get("trade_flow", {})

    amount = requirement.amount_decimal
    required = list(REQUIRED_EVIDENCE)
    if amount is not None and amount > 5000:
        required.append("company_registry")
    missing = [f"{_dimension_for(kind)}:{kind}" for kind in required if kind not in facts]
    missing += [f"{kind}:{field}" for kind, payload in facts.items()
                for field in (payload.get("missing_fields") or [])]

    return {
        "inquiry": {
            "amount_usd": float(amount) if amount is not None else None,
            "buyer_country": requirement.buyer_country,
            "payment_terms": requirement.payment_terms,
            "hs_code": requirement.hs_code,
        },
        "identity": {
            "lei_found": registry_facts.get("lei_found"),
            "entity_status": registry_facts.get("entity_status"),
            "entity_country": registry_facts.get("entity_country"),
            "registry_checked": registry_facts.get("registry_checked"),
            "registry_found": registry_facts.get("registry_found"),
            "legal_name_domain_similarity": registry_facts.get("legal_name_domain_similarity"),
            "domain_age_days": domain_facts.get("domain_age_days"),
        },
        "compliance": {
            "sanctions_match_score": sanctions_facts.get("match_score"),
            "country_risk": store.country_risk_level(requirement.buyer_country),
        },
        "contactability": {
            "has_mx": mx_facts.get("has_mx"),
            "has_corporate_mx": mx_facts.get("has_corporate_mx"),
            "is_free_email": email_facts.get("is_free_email"),
            "is_disposable": email_facts.get("is_disposable"),
            "email_domain_matches_company": email_facts.get("matches_company_domain"),
        },
        "financial": {
            "first_deal": True,
            "payment_terms": requirement.payment_terms,
            "amount_to_company_band_ratio": None,
            "bank_name_mismatch": False,
        },
        "market": {
            "trade_flow_3y": trade_facts.get("flow_3y"),
            "trend": trade_facts.get("trend"),
            "hs_matches_product": trade_facts.get("hs_matches_product"),
            "requires_inspection": store.hs_requires_inspection(requirement.hs_code),
        },
        "missing_evidence": missing,
    }


def _dimension_for(kind: str) -> str:
    return {
        "sanctions_screen": "compliance",
        "domain_whois": "identity",
        "dns_mx": "contactability",
        "company_registry": "identity",
        "email_verify": "contactability",
        "trade_flow": "market",
    }.get(kind, "other")


class IntakeAgent(Agent):
    name = "intake"
    kinds = ("intake",)

    async def handle(self, task: Task, bus: Bus) -> dict[str, Any]:
        case = task.payload.get("case") or {}
        requirement = Requirement.from_dict(task.payload.get("requirement") or case.get("requirement") or {})
        inquiry_id = bus.store.upsert_inquiry(
            bus.run_id, requirement.case_id,
            channel=case.get("channel", "email"),
            raw_text=case.get("raw_text", ""),
            received_at=case.get("received_at"),
            requirement=requirement,
            status="parsed",
        )
        party_id = bus.store.upsert_party(
            bus.run_id,
            display_name=requirement.buyer_name,
            email=requirement.buyer_email,
            domain=requirement.buyer_domain,
            country=requirement.buyer_country,
        )
        bus.log("requirement.extracted", detail={
            "case_id": requirement.case_id,
            "amount_usd": requirement.amount_usd,
            "hs_code": requirement.hs_code,
            "confidence": requirement.confidence,
        })
        bus.emit(to_agent="dd", kind="requirement_ready", payload={
            "case_id": requirement.case_id, "inquiry_id": inquiry_id,
            "party_id": party_id, "amount_usd": requirement.amount_usd,
        })
        bus.enqueue(kind="due_diligence", agent="dd", payload={
            "case_id": requirement.case_id,
            "inquiry_id": inquiry_id,
            "party_id": party_id,
            "requirement": requirement.to_dict(),
            "mock_evidence": case.get("mock_evidence") or task.payload.get("mock_evidence") or [],
        })
        return {"inquiry_id": inquiry_id, "party_id": party_id}


class DueDiligenceAgent(Agent):
    name = "dd"
    kinds = ("due_diligence",)

    async def handle(self, task: Task, bus: Bus) -> dict[str, Any]:
        case_id = task.payload["case_id"]
        party_id = task.payload["party_id"]
        drafts = [EvidenceDraft(**item) for item in task.payload.get("mock_evidence") or []]
        if not drafts:
            drafts = [EvidenceDraft(
                kind="website_content", subject=case_id, source="placeholder://no-collector",
                tool="reference", summary="B 的采集器尚未接入", facts={},
                missing_fields=[],
            )]
        evidence_ids = bus.store.append_evidence(bus.run_id, party_id, drafts)
        for evidence_id, draft in zip(evidence_ids, drafts):
            bus.store.record_tool_call(bus.run_id, tool=draft.tool, subject=draft.subject,
                                       status="ok", evidence_id=evidence_id)
        snapshot_id = bus.store.freeze_snapshot(bus.run_id, party_id, evidence_ids)
        bus.log("evidence.collected", detail={"count": len(evidence_ids), "snapshot_id": snapshot_id})
        bus.emit(to_agent="decision", kind="evidence_ready", payload={
            "case_id": case_id, "snapshot_id": snapshot_id, "evidence_count": len(evidence_ids),
        })
        bus.enqueue(kind="decision", agent="decision", payload={
            "case_id": case_id,
            "inquiry_id": task.payload["inquiry_id"],
            "party_id": party_id,
            "snapshot_id": snapshot_id,
        })
        return {"evidence_ids": evidence_ids, "snapshot_id": snapshot_id}


class DecisionAgent(Agent):
    name = "decision"
    kinds = ("decision",)

    def __init__(self, rules_path: Path = RULES_PATH) -> None:
        import yaml  # 延迟导入，保持 store 无依赖

        self.rules = yaml.safe_load(rules_path.read_text(encoding="utf-8"))

    async def handle(self, task: Task, bus: Bus) -> dict[str, Any]:
        try:  # 包内相对导入优先，脚本模式下退回顶层导入
            from .. import rules_eval
        except ImportError:  # pragma: no cover
            import rules_eval  # type: ignore

        inquiry = bus.store.get_inquiry(bus.run_id, task.payload["case_id"])
        if not inquiry:
            raise KeyError(f"unknown inquiry for case {task.payload['case_id']}")
        requirement = bus.store.inquiry_requirement(inquiry["id"])
        if requirement is None:
            raise ValueError("inquiry has no requirement")
        snapshot_id = task.payload["snapshot_id"]
        rows = bus.store.load_snapshot(snapshot_id)
        context = build_context(bus.store, requirement, rows)
        result = rules_eval.evaluate(self.rules, context)

        assessment = Assessment(
            rules_version=self.rules["version"],
            dimension_scores=result["dimension_scores"],
            total_score=result["risk_score"],
            band=result["risk_band"],
            hard_stops=result["hard_stops"],
            missing_evidence=context["missing_evidence"],
            evidence_ids=[row["id"] for row in rows],
        )
        decision = DecisionDraft(
            verdict=result["verdict"],
            risk_score=result["risk_score"],
            risk_band=result["risk_band"],
            rules_version=self.rules["version"],
            hard_stops=result["hard_stops"],
            conditions=result["conditions"],
            missing_evidence=context["missing_evidence"],
            evidence_ids=[row["id"] for row in rows],
            narrative=_narrative(requirement, result, context),
        )
        decision_id, created = bus.store.save_decision(
            bus.run_id,
            inquiry_id=inquiry["id"],
            party_id=task.payload["party_id"],
            snapshot_id=snapshot_id,
            decision=decision,
            assessment=assessment,
        )
        bus.store.set_inquiry_status(bus.run_id, task.payload["case_id"], "decided")
        bus.log("verdict.emitted", detail={
            "verdict": decision.verdict, "score": decision.risk_score,
            "hard_stops": [h["rule_id"] for h in decision.hard_stops],
            "conditions": [c["code"] for c in decision.conditions],
        })
        bus.emit(to_agent="*", kind="decision_ready", payload={
            "case_id": task.payload["case_id"], "decision_id": decision_id,
            "verdict": decision.verdict, "risk_score": decision.risk_score,
        })
        return {"decision_id": decision_id, "created": created, "verdict": decision.verdict}


def _narrative(requirement: Requirement, result: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    stops = [f"{h['rule_id']} {h['message']}" for h in result["hard_stops"]]
    points = stops[:3] or [
        f"风险分 {result['risk_score']}（{result['risk_band']}）",
        f"主体: {'已核验' if context['identity']['lei_found'] else '未核验'}",
        f"邮箱: {'企业邮箱' if not context['contactability']['is_free_email'] else '免费邮箱'}",
    ]
    return {
        "lang": "zh",
        "summary": f"{requirement.buyer_name or requirement.case_id}：{_verdict_text(result['verdict'])}",
        "key_points": points,
        "generated_by": "reference-agent",
    }


def _verdict_text(verdict: str) -> str:
    return {
        "proceed": "可正常推进",
        "proceed_with_conditions": "可推进，但需附加交易条件",
        "manual_review": "需人工复核后再决定",
        "decline": "命中硬停规则，建议拒绝",
    }.get(verdict, verdict)


def reference_agents() -> list[Agent]:
    return [IntakeAgent(), DueDiligenceAgent(), DecisionAgent()]


def load_case_file(path: str | Path) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data.get("cases", data if isinstance(data, list) else [])
