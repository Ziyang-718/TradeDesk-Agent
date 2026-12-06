"""看板 API 的只读查询测试（不启动 HTTP 服务）。"""
from __future__ import annotations

import sys
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

DEMO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEMO.parent))

from demo import dashboard_server  # noqa: E402
from demo.contracts import CitationDraft, DecisionDraft, EvidenceDraft, Requirement  # noqa: E402
from demo.sqlite_store import Store  # noqa: E402


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "api.db"
    with Store(path) as store:
        store.db.execute(
            "INSERT INTO run(id, kind, meta_json) VALUES ('run_api','test','{\"data_mode\":\"fixture\"}')"
        )
        requirement = Requirement(case_id="C9", buyer_name="API BUYER", amount_usd="1000")
        inquiry = store.upsert_inquiry("run_api", "C9", channel="email", raw_text="hi",
                                       requirement=requirement)
        party = store.upsert_party("run_api", display_name="API BUYER", domain="api-buyer.com")
        evidence_id = store.append_evidence("run_api", party, [EvidenceDraft(
            kind="domain_whois", subject="api-buyer.com", source="fixture://rdap", tool="domain-intel",
            facts={"domain_age_days": 10}, summary="fixture", is_simulated=True,
            citations=[CitationDraft(kind="api_field", source_uri="rdap://x", quote="quote-1",
                                      is_simulated=True)],
        )])[0]
        citation_id = store.citations_for(evidence_id)[0]["id"]
        snapshot = store.freeze_snapshot("run_api", party, [evidence_id])
        store.save_decision(
            "run_api", inquiry_id=inquiry, party_id=party, snapshot_id=snapshot,
            decision=DecisionDraft(verdict="manual_review", risk_score=70.0, risk_band="high",
                                   rules_version="rules-test", evidence_ids=[evidence_id]),
        )
        run_id = store.start_insight_run(kind="generate", scope="all", playbook_version="0.1.0")
        published, _ = store.save_insight(
            run_id, kind="risk_concentration", title="风险集中", summary="summary",
            dedupe_key="dedupe-pub", severity="high", confidence=0.9,
            evidence_ids=[evidence_id], citation_ids=[citation_id], metrics={"cases": 1},
        )
        store.publish_insight(published)
        store.save_insight(run_id, kind="coverage_gap", title="覆盖缺口", summary="summary2",
                           dedupe_key="dedupe-draft", severity="medium")
        store.finish_insight_run(run_id)
    return path


def test_insights_default_lists_published_only(db):
    result = dashboard_server.query_insights(db, "")
    assert result["total"] == 1
    assert result["items"][0]["kind"] == "risk_concentration"
    assert result["items"][0]["metrics"] == {"cases": 1}


def test_insights_status_all_and_filters(db):
    assert dashboard_server.query_insights(db, "status=all")["total"] == 2
    assert dashboard_server.query_insights(db, "kind=coverage_gap&status=all")["total"] == 1
    assert dashboard_server.query_insights(db, "severity=high")["total"] == 1
    with pytest.raises(ValueError):
        dashboard_server.query_insights(db, "status=bogus")


def test_insight_detail_returns_evidence_and_citations(db):
    insight_id = dashboard_server.query_insights(db, "")["items"][0]["id"]
    detail = dashboard_server.query_insight_detail(db, insight_id)
    assert detail["insight"]["id"] == insight_id
    assert detail["insight"]["metrics"] == {"cases": 1}
    assert len(detail["evidence"]) == 1
    assert detail["citations"][0]["quote"] == "quote-1"


def test_insight_detail_rejects_bad_or_missing_id(db):
    with pytest.raises(ValueError):
        dashboard_server.query_insight_detail(db, "ev_not_insight")
    with pytest.raises(KeyError):
        dashboard_server.query_insight_detail(db, "ins_missing000")


def test_evidence_detail_returns_envelope_and_citations(db):
    evidence_id = dashboard_server.query_insight_detail(
        db, dashboard_server.query_insights(db, "")["items"][0]["id"])["evidence"][0]["id"]
    detail = dashboard_server.query_evidence(db, evidence_id)
    assert detail["evidence"]["envelope"]["facts"]["domain_age_days"] == 10
    assert detail["citations"][0]["source_uri"] == "rdap://x"


def test_evidence_rejects_bad_prefix(db):
    with pytest.raises(ValueError):
        dashboard_server.query_evidence(db, "ins_wrongprefix")


def test_sensitive_evidence_is_hidden_from_direct_and_insight_details(db):
    with Store(db) as store:
        party = store.db.execute("SELECT id FROM party").fetchone()[0]
        evidence_id = store.append_evidence("run_api", party, [EvidenceDraft(
            kind="contact", subject="sensitive", source="fixture://private", tool="fixture",
            facts={"example": "private"}, is_sensitive=True,
            citations=[CitationDraft(kind="api_field", source_uri="fixture://private", quote="private")],
        )])[0]
        citation_id = store.citations_for(evidence_id)[0]["id"]
        insight_run = store.start_insight_run(kind="generate")
        insight_id, _ = store.save_insight(
            insight_run, kind="coverage_gap", title="Example", summary="Example",
            dedupe_key="sensitive", evidence_ids=[evidence_id], citation_ids=[citation_id],
        )
    with pytest.raises(KeyError):
        dashboard_server.query_evidence(db, evidence_id)
    detail = dashboard_server.query_insight_detail(db, insight_id)
    assert detail["evidence"] == []
    assert detail["citations"] == []


def test_inquiry_preserves_provenance_and_uses_exact_component_identity(db):
    with Store(db) as store:
        for kind, name in [("rules", "risk_rules"), ("rules", "other"), ("model", "risk_rules")]:
            store.db.execute(
                """INSERT INTO component_version(id, kind, name, version, content_hash, effective_from)
                   VALUES (?, ?, ?, 'rules-test', 'test', '2000-01-01T00:00:00Z')""",
                (f"{kind}-{name}", kind, name),
            )
            store.record_eval(component_kind=kind, component_name=name, component_version="rules-test",
                              dataset="test", metric="accuracy", value=1)
    item = dashboard_server.query_inquiries(db, "")["items"][0]
    assert item["dataMode"] == "fixture"
    assert item["citations"][0]["isSimulated"] == 1
    assert item["citations"][0]["citations"][0]["isSimulated"] == 1
    assert [(row["kind"], row["name"]) for row in item["componentVersions"]] == [("rules", "risk_rules")]
    assert [(row["component_kind"], row["component_name"]) for row in item["evalResults"]] == [("rules", "risk_rules")]
    xlsx = dashboard_server.export_xlsx([item])
    with ZipFile(BytesIO(xlsx)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml")
    cells = list(ElementTree.fromstring(sheet).itertext())
    assert "fixture" in cells
    assert any('"isSimulated":1' in cell for cell in cells)


@pytest.mark.parametrize("timestamp, expected", [
    ("2026-12-05T15:59:59.999Z", 0),
    ("2026-12-05T16:00:00Z", 1),
    ("2026-12-06T15:59:59.999Z", 1),
    ("2026-12-06T16:00:00.000Z", 0),
])
def test_export_timestamp_window_is_half_open(db, timestamp, expected):
    with Store(db) as store:
        store.db.execute("UPDATE inquiry SET received_at = ?", (timestamp,))
    result = dashboard_server.query_inquiries(
        db, "from_at=2026-12-05T16%3A00%3A00Z&to_at=2026-12-06T16%3A00%3A00Z&export=xlsx",
        allow_export=True,
    )
    assert len(result["exportRows"]) == expected
