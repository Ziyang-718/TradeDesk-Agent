"""元数据与版本化：引用、组件版本、决策版本、agent_run、匹配候选。"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

DEMO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEMO.parent))

from demo import fetch_data  # noqa: E402
from demo.agents.reference import reference_agents  # noqa: E402
from demo.contracts import (  # noqa: E402
    Assessment,
    CitationDraft,
    DecisionDraft,
    EvidenceDraft,
    Requirement,
)
from demo.seed import EXAMPLE_CASES, load_cases, seed_and_run  # noqa: E402
from demo.sqlite_store import Store  # noqa: E402


@pytest.fixture()
def store(tmp_path):
    with Store(tmp_path / "meta.db") as db:
        fetch_data.load_static(db.db)
        db.db.execute("INSERT INTO run(id, kind, meta_json) VALUES ('run_m','test','{\"data_mode\":\"live\"}')")
        yield db


def _inquiry(store, case_id="C1", snapshot_evidence=None):
    requirement = Requirement(case_id=case_id, buyer_name="ACME", amount_usd="8000")
    inquiry_id = store.upsert_inquiry("run_m", case_id, channel="email", raw_text="hi",
                                      requirement=requirement)
    party_id = store.upsert_party("run_m", display_name="ACME", email="a@acme.com")
    draft = EvidenceDraft(
        kind="domain_whois", subject="acme.com", source="rdap://rdap.org", tool="domain-intel",
        facts={"domain_age_days": 4200}, summary="注册于 2014 年",
        citations=[CitationDraft(
            kind="api_field", source_uri="https://rdap.org/domain/acme.com",
            quote='{"events":[{"eventAction":"registration","eventDate":"2014-01-01T00:00:00Z"}]}',
            locator={"json_pointer": "/events/0/eventDate"}, confidence=0.95,
        )],
    )
    ids = store.append_evidence("run_m", party_id, [draft])
    return inquiry_id, party_id, ids


def test_citation_roundtrip_and_immutability(store):
    _, _, ids = _inquiry(store)
    citations = store.citations_for(ids[0])
    assert len(citations) == 1
    assert citations[0]["quote"].startswith('{"events"')
    assert citations[0]["locator_json"] == '{"json_pointer":"/events/0/eventDate"}'
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        store.db.execute("UPDATE citation SET quote='tampered' WHERE evidence_id=?", (ids[0],))


def test_component_versions_supersede(store):
    first = store.register_component(kind="rules", name="risk_rules", version="rules-0.1.0",
                                     content_hash="aaa", notes="v1")
    again = store.register_component(kind="rules", name="risk_rules", version="rules-0.1.0",
                                     content_hash="aaa")
    assert first == again, "同一内容重复登记应幂等"
    second = store.register_component(kind="rules", name="risk_rules", version="rules-0.2.0",
                                      content_hash="bbb", notes="v2")
    assert second != first
    history = store.component_history("rules", "risk_rules")
    assert [row["version"] for row in history] == ["rules-0.2.0", "rules-0.1.0"]
    assert history[1]["effective_to"] is not None
    current = store.component_current("rules", "risk_rules")
    assert current["version"] == "rules-0.2.0"


def test_decision_versions_increment_on_new_snapshot(store):
    inquiry_id, party_id, ids = _inquiry(store)
    snap1 = store.freeze_snapshot("run_m", party_id, ids)
    decision = DecisionDraft(verdict="proceed", risk_score=5.0, risk_band="low",
                             rules_version="rules-0.1.0")
    assessment = Assessment(rules_version="rules-0.1.0", dimension_scores={"identity": 0},
                            total_score=5.0, band="low")
    d1, created1 = store.save_decision("run_m", inquiry_id=inquiry_id, party_id=party_id,
                                       snapshot_id=snap1, decision=decision, assessment=assessment,
                                       change_reason="first")
    assert created1

    extra = store.append_evidence("run_m", party_id, [EvidenceDraft(
        kind="dns_mx", subject="acme.com", source="dns://google", tool="email-verify",
        facts={"has_mx": True}, summary="有 MX")])
    snap2 = store.freeze_snapshot("run_m", party_id, extra)
    d2, created2 = store.save_decision("run_m", inquiry_id=inquiry_id, party_id=party_id,
                                       snapshot_id=snap2, decision=decision, assessment=assessment,
                                       change_reason="new evidence")
    assert created2 and d2 != d1

    history = store.decision_history(inquiry_id)
    assert [row["decision_version"] for row in history] == [2, 1]
    assert history[0]["supersedes_decision_id"] == d1
    assert history[0]["change_reason"] == "new evidence"
    assert history[0]["data_mode"] == "live"  # 来自 run.meta


def test_agent_run_and_match_candidates_recorded(store):
    store.upsert_sanctions([{"id": "NK-1", "name": "ANGLO-CARIBBEAN CO., LTD.", "schema": "Company", "countries": ["cu"]}])
    store.rebuild_sanctions_fts()
    cases = [c for c in load_cases(EXAMPLE_CASES) if c["case_id"] == "C4_sanctions"]
    summary = seed_and_run(store, cases, reference_agents())
    run_id = summary["run_id"]
    agents = {row["agent"] for row in store.db.execute(
        "SELECT agent FROM agent_run WHERE run_id=?", (run_id,))}
    assert {"intake", "dd", "decision"} <= agents
    versions = {row["agent_version"] for row in store.db.execute(
        "SELECT agent_version FROM agent_run WHERE run_id=?", (run_id,))}
    assert versions == {"0.1.0"}

    match = store.db.execute(
        "SELECT * FROM match_candidate WHERE run_id=?", (run_id,)).fetchone()
    assert match is not None
    assert match["decision"] == "auto_hit"
    assert match["chosen_score"] >= 0.8
    assert match["threshold"] == 0.8

    assessment = store.db.execute(
        "SELECT * FROM risk_assessment WHERE run_id=?", (run_id,)).fetchone()
    assert assessment["engine_version"]
    assert assessment["weights_hash"]
    assert assessment["data_mode"] in {"fixture", "live"}


def test_schema_migration_ledger(store):
    versions = [row["version"] for row in store.schema_migrations()]
    assert 5 in versions
