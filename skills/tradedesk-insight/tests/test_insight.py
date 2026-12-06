"""tradedesk-insight v0.1 确定性验收（离线，不联网，仅标准库 unittest）。"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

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


def run_insight(argv: list[str]) -> int:
    """Run the CLI while keeping test output clean."""
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        return insight.main(argv)


class InsightTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.db = Path(self._tmp.name) / "t.db"
        self._seed()

    def _seed(self) -> None:
        with Store(self.db) as store:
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
                party = store.upsert_party(
                    "run_s", display_name=buyer,
                    domain=buyer.lower().replace(" ", "-") + ".com")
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
                    assessment=Assessment(rules_version="rules-test",
                                          dimension_scores={"identity": score},
                                          total_score=score, band=band, evidence_ids=eids),
                    change_reason="fixture",
                )
            store.upsert_trade_flow([
                {"partner": "DE", "hs_code": "9405", "period": "2022", "value": 1000,
                 "currency": "USD", "reporter": "CN", "flow": "X"},
                {"partner": "DE", "hs_code": "9405", "period": "2023", "value": 700,
                 "currency": "USD", "reporter": "CN", "flow": "X"},
            ], source="comtrade")

    def test_doctor_detects_schema(self) -> None:
        self.assertEqual(run_insight(["--db", str(self.db), "doctor"]), 0)

    def test_doctor_json_is_machine_readable(self) -> None:
        self.assertEqual(run_insight(["--db", str(self.db), "doctor", "--json"]), 0)

    def test_snapshot_counts(self) -> None:
        snap = insight.collect_snapshot(self.db)
        self.assertGreaterEqual(snap["schema_version"], 6)
        self.assertEqual(snap["tables"]["inquiry"], 2)
        self.assertEqual(snap["business"]["evidence"], 2)
        self.assertEqual(snap["business"]["fixture_evidence"], 2)

    def test_build_insights(self) -> None:
        playbook = insight.load_playbook()
        items = insight.build_insights(self.db, playbook, "all", None)
        kinds = {item["kind"] for item in items}
        self.assertEqual(kinds, {"risk_concentration", "coverage_gap", "market_trend", "ops_health"})
        risk = next(i for i in items if i["kind"] == "risk_concentration")
        self.assertEqual(risk["metrics"]["cases"], 2)
        self.assertEqual(risk["metrics"]["attention_rate"], 0.5)
        self.assertEqual(risk["severity"], "high")
        self.assertTrue(risk["evidence_ids"], "风险洞察必须带证据")

        coverage = next(i for i in items if i["kind"] == "coverage_gap")
        self.assertEqual(coverage["metrics"]["cases_with_gaps"], 2)  # required kinds 只有 domain_whois 存在
        self.assertEqual(coverage["metrics"]["fixture_ratio"], 1.0)

    def test_generate_dedupes(self) -> None:
        self.assertEqual(run_insight(["--db", str(self.db), "generate", "--scope", "all"]), 0)
        with Store(self.db) as store:
            first = store.db.execute("SELECT COUNT(*) FROM insight").fetchone()[0]
            self.assertEqual(first, 4)
        self.assertEqual(run_insight(["--db", str(self.db), "generate", "--scope", "all"]), 0)
        with Store(self.db) as store:
            again = store.db.execute("SELECT COUNT(*) FROM insight").fetchone()[0]
            self.assertEqual(again, first, "同数据不应产生重复洞察")

    def test_publish(self) -> None:
        run_insight(["--db", str(self.db), "generate", "--scope", "all"])
        with Store(self.db) as store:
            run_id = store.db.execute(
                "SELECT id FROM insight_run ORDER BY started_at DESC LIMIT 1").fetchone()["id"]
        self.assertEqual(
            run_insight(["--db", str(self.db), "publish", "--run-id", run_id]), 0)
        with Store(self.db) as store:
            published = store.db.execute(
                "SELECT COUNT(*) FROM insight WHERE status='published'").fetchone()[0]
        self.assertEqual(published, 4)

    def test_retrospect_produces_findings(self) -> None:
        self.assertEqual(run_insight(["--db", str(self.db), "retrospect", "--days", "30"]), 0)
        with Store(self.db) as store:
            row = store.db.execute(
                "SELECT * FROM retrospective ORDER BY created_at DESC LIMIT 1").fetchone()
        metrics = json.loads(row["metrics_json"])
        findings = json.loads(row["findings_json"])
        self.assertEqual(metrics["cases"], 2)
        self.assertEqual(metrics["fixture_ratio"], 1.0)
        self.assertTrue(any(f["id"] == "fixture_dominant" for f in findings))

    def test_proposal_for_fixture(self) -> None:
        self.assertEqual(run_insight(["--db", str(self.db), "retrospect", "--auto-propose"]), 0)
        with Store(self.db) as store:
            proposals = store.db.execute("SELECT * FROM insight_proposal").fetchall()
        self.assertTrue(proposals, "fixture 占比高应产出 proposal")
        targets = {p["target_name"] for p in proposals}
        self.assertIn("data_policy", targets)

    def test_evolve_dry_run_does_not_touch_playbook(self) -> None:
        playbook_path = SKILL / "assets" / "playbook.json"
        before = playbook_path.read_text(encoding="utf-8")
        with Store(self.db) as store:
            proposal_id = store.save_proposal(
                retrospective_id=None, target_kind="playbook", target_name="thresholds",
                current_version="0.1.0", patch={"thresholds": {"fixture_ratio_warn": 0.9}},
                rationale="test")
        self.assertEqual(
            run_insight(["--db", str(self.db), "evolve", "--proposal", proposal_id, "--dry-run"]), 0)
        self.assertEqual(playbook_path.read_text(encoding="utf-8"), before)

    def test_bump_version(self) -> None:
        self.assertEqual(insight.bump_version("0.1.0", "patch"), "0.1.1")
        self.assertEqual(insight.bump_version("0.1.0", "minor"), "0.2.0")
        self.assertEqual(insight.bump_version("0.1.9", "major"), "1.0.0")

    def test_scope_filter(self) -> None:
        playbook = insight.load_playbook()
        items = insight.build_insights(self.db, playbook, "case:C1", None)
        risk = next(i for i in items if i["kind"] == "risk_concentration")
        self.assertEqual(risk["metrics"]["cases"], 1)


if __name__ == "__main__":
    unittest.main()
