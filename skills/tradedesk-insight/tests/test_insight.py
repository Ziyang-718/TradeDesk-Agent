"""tradedesk-insight v0.1 确定性验收（离线，不联网）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
SKILL = REPO / "skills" / "tradedesk-insight"
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(SKILL / "scripts"))

import insight  # noqa: E402
from demo.contracts import (  # noqa: E402
    Assessment,
    CitationDraft,
    DecisionDraft,
    EvidenceDraft,
    Requirement,
)
from demo.sqlite_store import Store  # noqa: E402


@pytest.fixture()
def env(tmp_path):
    db = tmp_path / "t.db"
    with Store(db) as store:
        store.db.execute(
            "INSERT INTO run(id, kind, meta_json) VALUES ('run_s','test','{\"data_mode\":\"fixture\"}')"
        )
        cases = [
            ("C1", "proceed", 5.0, "low", [], "ACME GMBH"),
            ("C2", "manual_review", 62.0, "high", ["identity:company_registry"], "NEW DOMAIN LTD"),
        ]
        for case_id, verdict, score, band, missing, buyer in cases:
            requirement = Requirement(case_id=case_id, buyer_name=buyer,
                                      buyer_country="DE", amount_usd="8000")
            inquiry = store.upsert_inquiry("run_s", case_id, channel="email",
                                           raw_text="hi", requirement=requirement)
            party = store.upsert_party("run_s", display_name=buyer, domain=buyer.lower().replace(" ", "-") + ".com")
            draft = EvidenceDraft(
                kind="domain_whois", subject=buyer, source="fixture://rdap", tool="domain-intel",
                facts={"domain_age_days": 4000 if case_id == "C1" else 30},
                summary="fixture 证据", is_simulated=True,
                citations=[CitationDraft(kind="api_field", source_uri="rdap://example",
                                          quote="fixture quote", is_simulated=True)],
            )
            eids = store.append_evidence("run_s", party, [draft])
            snapshot = store.freeze_snapshot("run_s", party, eids)
            store.save_decision(
                "run_s", inquiry_id=inquiry, party_id=party, snapshot_id=snapshot,
                decision=DecisionDraft(verdict=verdict, risk_score=score, risk_band=band,
                                       rules_version="rules-test", missing_evidence=missing,
                                       evidence_ids=eids),
                assessment=Assessment(rules_version="rules-test", dimension_scores={"identity": score},
                                      total_score=score, band=band, evidence_ids=eids),
                change_reason="fixture",
            )
        store.upsert_trade_flow([
            {"partner": "DE", "hs_code": "9405", "period": "2022", "value": 1000, "currency": "USD",
             "reporter": "CN", "flow": "X"},
            {"partner": "DE", "hs_code": "9405", "period": "2023", "value": 700, "currency": "USD",
             "reporter": "CN", "flow": "X"},
        ], source="comtrade")
    return db


def test_doctor_detects_schema(env):
    assert insight.main(["--db", str(env), "doctor"]) == 0


def test_snapshot_counts(env):
    snap = insight.collect_snapshot(env)
    assert snap["schema_version"] >= 6
    assert snap["tables"]["inquiry"] == 2
    assert snap["business"]["evidence"] == 2
    assert snap["business"]["fixture_evidence"] == 2


def test_build_insights(env):
    playbook = insight.load_playbook()
    items = insight.build_insights(env, playbook, "all", None)
    kinds = {item["kind"] for item in items}
    assert kinds == {"risk_concentration", "coverage_gap", "market_trend", "ops_health"}
    risk = next(i for i in items if i["kind"] == "risk_concentration")
    assert risk["metrics"]["cases"] == 2
    assert risk["metrics"]["attention_rate"] == 0.5
    assert risk["severity"] == "high"
    assert risk["evidence_ids"], "风险洞察必须带证据"

    coverage = next(i for i in items if i["kind"] == "coverage_gap")
    assert coverage["metrics"]["cases_with_gaps"] == 2  # required kinds 只有 domain_whois 存在
    assert coverage["metrics"]["fixture_ratio"] == 1.0


def test_generate_dedupes(env):
    assert insight.main(["--db", str(env), "generate", "--scope", "all"]) == 0
    with Store(env) as store:
        first = store.db.execute("SELECT COUNT(*) FROM insight").fetchone()[0]
        assert first == 4
    assert insight.main(["--db", str(env), "generate", "--scope", "all"]) == 0
    with Store(env) as store:
        again = store.db.execute("SELECT COUNT(*) FROM insight").fetchone()[0]
        assert again == first, "同数据不应产生重复洞察"


def test_publish(env):
    insight.main(["--db", str(env), "generate", "--scope", "all"])
    with Store(env) as store:
        run_id = store.db.execute(
            "SELECT id FROM insight_run ORDER BY started_at DESC LIMIT 1").fetchone()["id"]
    assert insight.main(["--db", str(env), "publish", "--run-id", run_id]) == 0
    with Store(env) as store:
        published = store.db.execute(
            "SELECT COUNT(*) FROM insight WHERE status='published'").fetchone()[0]
    assert published == 4


def test_retrospect_produces_findings(env):
    assert insight.main(["--db", str(env), "retrospect", "--days", "30"]) == 0
    with Store(env) as store:
        row = store.db.execute("SELECT * FROM retrospective ORDER BY created_at DESC LIMIT 1").fetchone()
    metrics = json.loads(row["metrics_json"])
    findings = json.loads(row["findings_json"])
    assert metrics["cases"] == 2
    assert metrics["fixture_ratio"] == 1.0
    assert any(f["id"] == "fixture_dominant" for f in findings)


def test_proposal_for_fixture(env):
    assert insight.main(["--db", str(env), "retrospect", "--auto-propose"]) == 0
    with Store(env) as store:
        proposals = store.db.execute("SELECT * FROM insight_proposal").fetchall()
    assert proposals, "fixture 占比高应产出 proposal"
    targets = {p["target_name"] for p in proposals}
    assert "data_policy" in targets


def test_evolve_dry_run_does_not_touch_playbook(env):
    playbook_path = SKILL / "assets" / "playbook.json"
    before = playbook_path.read_text(encoding="utf-8")
    with Store(env) as store:
        proposal_id = store.save_proposal(
            retrospective_id=None, target_kind="playbook", target_name="thresholds",
            current_version="0.1.0", patch={"thresholds": {"fixture_ratio_warn": 0.9}},
            rationale="test")
    assert insight.main(["--db", str(env), "evolve", "--proposal", proposal_id, "--dry-run"]) == 0
    assert playbook_path.read_text(encoding="utf-8") == before


def test_bump_version():
    assert insight.bump_version("0.1.0", "patch") == "0.1.1"
    assert insight.bump_version("0.1.0", "minor") == "0.2.0"
    assert insight.bump_version("0.1.9", "major") == "1.0.0"


def test_scope_filter(env):
    playbook = insight.load_playbook()
    items = insight.build_insights(env, playbook, "case:C1", None)
    risk = next(i for i in items if i["kind"] == "risk_concentration")
    assert risk["metrics"]["cases"] == 1
