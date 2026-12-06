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
    from ..contracts import (Assessment, CitationDraft, DecisionDraft, EvidenceDraft,
                             Requirement, sha256_hex)
    from ..sqlite_store import Store
    from .base import Agent
except ImportError:  # pragma: no cover
    from bus import Bus, Task  # type: ignore
    from contracts import (Assessment, CitationDraft, DecisionDraft, EvidenceDraft,  # type: ignore
                          Requirement, sha256_hex)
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
        requirement = Requirement.from_dict(task.payload.get("requirement") or {})
        drafts: list[EvidenceDraft] = []
        for item in task.payload.get("mock_evidence") or []:
            item = dict(item)
            item["is_simulated"] = True  # fixture：不是真实抓取，禁止当作审计证据
            original_source = str(item.get("source") or "unknown")
            if not original_source.startswith("fixture://"):
                item["source"] = f"fixture://{original_source}"
            item.setdefault("citations", [CitationDraft(
                kind="list_row" if item.get("kind") == "sanctions_screen" else "api_field",
                source_uri=original_source,
                quote=item.get("summary") or "",
                title=item.get("kind"),
                locator={"fixture": True, "subject": item.get("subject")},
                retrieved_at="2026-12-06T00:00:00Z",
                is_simulated=True,
                confidence=item.get("confidence"),
            )])
            drafts.append(EvidenceDraft(**item))

        # 采集器 → DB → 证据：有库内数据时优先用库，缺数据才回落到 fixture
        trade = bus.store.trade_flow_summary(requirement.buyer_country, requirement.hs_code)
        if trade:
            drafts = [d for d in drafts if d.kind != "trade_flow"]
            drafts.append(EvidenceDraft(
                kind="trade_flow",
                subject=f"{requirement.buyer_country}:{requirement.hs_code}",
                source=f"sqlite://trade_flow?source={trade['source']}",
                tool="trade-flow-db",
                summary=(f"{trade['source']}：{requirement.buyer_country} 近 {trade['periods']} 期"
                         f"{trade['currency']} {trade['flow_3y']:,.0f}，趋势 {trade['trend']}"),
                confidence=0.9,
                facts={key: trade[key] for key in
                       ("flow_3y", "trend", "hs_matches_product", "periods", "currency")},
                field_sources={"flow_3y": f"trade_flow.{trade['source']}"},
                license="UN Comtrade public" if trade["source"] == "comtrade" else "Eurostat",
                citations=[CitationDraft(
                    kind="list_row",
                    source_uri=f"sqlite://trade_flow?source={trade['source']}",
                    quote=(f"{trade['latest_period']} {trade['currency']} {trade['latest_value']:,.0f}"
                           f"（近 {trade['periods']} 期合计 {trade['flow_3y']:,.0f}）"),
                    title=f"trade_flow {trade['source']}",
                    locator={"table": "trade_flow", "partner": requirement.buyer_country,
                             "hs": requirement.hs_code, "source": trade["source"]},
                    license="UN Comtrade public" if trade["source"] == "comtrade" else "Eurostat",
                )],
            ))

        if requirement.buyer_name:
            scored = bus.store.sanctions_candidates_scored(requirement.buyer_name)
            match = dict(scored[0]) if scored else None
            if match:
                match["matched_name"] = match.get("name")
            if match and match["match_score"] >= 0.8:
                drafts = [d for d in drafts if d.kind != "sanctions_screen"]
                drafts.append(EvidenceDraft(
                    kind="sanctions_screen",
                    subject=requirement.buyer_name,
                    source=f"sqlite://sanctions_entity?list={match['list_id']}",
                    tool="sanctions-db",
                    summary=f"命中 {match['list_id']} 名单：{match['matched_name']}"
                            f"（匹配分 {match['match_score']}）",
                    confidence=min(0.99, match["match_score"]),
                    facts={"match_score": match["match_score"], "matched_list": match["list_id"],
                           "matched_name": match["matched_name"], "matched_entity_id": match["entity_id"]},
                    license="OFAC public domain",
                    citations=[CitationDraft(
                        kind="list_row",
                        source_uri=f"sqlite://sanctions_entity?list={match['list_id']}&id={match['entity_id']}",
                        quote=str(match["name"]),
                        publisher=match["list_id"],
                        title=f"{match['list_id']} 名单条目",
                        locator={"table": "sanctions_entity", "list_id": match["list_id"],
                                 "entity_id": match["entity_id"]},
                        license="OFAC public domain",
                        confidence=match["match_score"],
                    )],
                ))
            bus.store.record_match_candidates(
                bus.run_id, query=requirement.buyer_name, party_id=party_id,
                candidates=[{"name": c["name"], "list_id": c["list_id"],
                             "entity_id": c["entity_id"], "score": c["match_score"]}
                            for c in scored[:5]],
                algorithm="fts5+difflib", algorithm_version="1", threshold=0.8,
                chosen=match if (match and match["match_score"] >= 0.8) else None,
                decision="auto_hit" if (match and match["match_score"] >= 0.8) else "no_hit",
            )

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

        self.rules_path = Path(rules_path)
        self.rules_text = self.rules_path.read_text(encoding="utf-8")
        self.rules = yaml.safe_load(self.rules_text)
        self.rules_hash = sha256_hex(self.rules_text)
        try:  # 引擎实现版本 = rules_eval.py 的内容哈希
            from .. import rules_eval
            self.engine_hash = sha256_hex(Path(rules_eval.__file__).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            self.engine_hash = "unknown"
        self.engine_version = self.engine_hash[:12]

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
        data_mode = str(bus.store.run_meta(bus.run_id).get("data_mode") or "fixture")

        # 组件版本登记：规则、引擎、agent 各一行；内容变化会产生新版本
        bus.store.register_component(
            kind="rules", name="risk_rules", version=str(self.rules["version"]),
            content_hash=self.rules_hash, notes="risk_rules.v0.1.yaml",
        )
        bus.store.register_component(
            kind="engine", name="rules_eval", version=self.engine_version,
            content_hash=self.engine_hash, notes="demo/rules_eval.py",
        )
        bus.store.register_component(
            kind="agent", name=self.name, version=self.version,
            content_hash=sha256_hex({"agent": self.name, "version": self.version}),
            notes="reference decision agent",
        )

        assessment = Assessment(
            rules_version=self.rules["version"],
            engine_version=self.engine_version,
            weights_hash=sha256_hex(self.rules.get("weights") or {}),
            thresholds_hash=sha256_hex(self.rules.get("thresholds") or {}),
            feature_version="ctx-v1",
            data_mode=data_mode,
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
            data_mode=data_mode,
            change_reason=f"rules={self.rules['version']} engine={self.engine_version} snapshot={snapshot_id[:12]}",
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
