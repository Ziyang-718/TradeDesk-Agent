"""端到端：4 个案例跑通 reference agent，结论与看板数据一致。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

DEMO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEMO.parent))

from demo import fetch_data  # noqa: E402
from demo.agents.base import Agent  # noqa: E402
from demo.agents.reference import reference_agents  # noqa: E402
from demo.bus import Bus, Task  # noqa: E402
from demo.seed import EXAMPLE_CASES, load_cases, seed, seed_and_run  # noqa: E402
from demo.sqlite_store import Store  # noqa: E402


@pytest.fixture()
def store(tmp_path):
    with Store(tmp_path / "e2e.db") as db:
        fetch_data.load_static(db.db)  # 国家风险 / 免费邮箱 / HS 品类
        yield db


def test_four_cases_end_to_end(store):
    cases = load_cases(EXAMPLE_CASES)
    assert len(cases) == 4
    summary = seed_and_run(store, cases, reference_agents())

    assert summary["failures"] == 0
    assert summary["processed"] == 12  # 4 case × (intake + dd + decision)
    assert summary["decisions"] == 4
    assert summary["verdicts"] == {
        "proceed": 1, "proceed_with_conditions": 1,
        "manual_review": 1, "decline": 1,
    }

    verdicts = {}
    for case in cases:
        inquiry = store.get_inquiry(summary["run_id"], case["case_id"])
        decision = store.latest_decision(inquiry["id"])
        verdicts[case["case_id"]] = decision["verdict"]
        assert decision["verdict"] == case["expected"]["verdict"]
        if case["expected"].get("hard_stops"):
            stops = {json.loads(row)["rule_id"]
                     for row in [json.dumps(h) for h in
                                 json.loads(decision["hard_stops_json"])]}
            assert set(case["expected"]["hard_stops"]) <= stops
    assert len(set(verdicts.values())) == 4


def test_c3_reports_missing_evidence(store):
    cases = [case for case in load_cases(EXAMPLE_CASES) if case["case_id"] == "C3_new_domain"]
    summary = seed_and_run(store, cases, reference_agents())
    inquiry = store.get_inquiry(summary["run_id"], "C3_new_domain")
    decision = store.latest_decision(inquiry["id"])
    assert decision["verdict"] == "manual_review"
    assert "identity:company_registry" in json.loads(decision["missing_json"])


def test_evidence_is_linked_to_snapshot_and_decision(store):
    summary = seed_and_run(store, load_cases(EXAMPLE_CASES), reference_agents())
    inquiry = store.get_inquiry(summary["run_id"], "C4_sanctions")
    decision = store.latest_decision(inquiry["id"])
    snapshot_id = decision["evidence_snapshot_id"]
    assert snapshot_id.startswith("snap_")
    rows = store.load_snapshot(snapshot_id)
    assert rows and all(row["party_id"] == decision["party_id"] for row in rows)
    assert set(json.loads(decision["evidence_ids_json"])) == {row["id"] for row in rows}


def test_agent_failure_is_retried_then_dead(store):
    class Broken(Agent):
        name = "broken"
        kinds = ("intake",)

        async def handle(self, task: Task, bus: Bus):
            raise RuntimeError("upstream down")

    run_id, _ = seed(store, load_cases(EXAMPLE_CASES)[:1])
    from demo.runner import Runner

    Runner(store, [Broken()], idle_timeout=0.2).run_sync(run_id)
    counts = store.task_counts(run_id)
    assert counts.get("dead") == 1
    failed = store.db.execute("SELECT error FROM task WHERE status='dead'").fetchone()
    assert "upstream down" in failed["error"]


def test_agent_log_and_messages_written(store):
    summary = seed_and_run(store, load_cases(EXAMPLE_CASES)[:1], reference_agents())
    run_id = summary["run_id"]
    events = {row["event"] for row in store.db.execute(
        "SELECT event FROM agent_log WHERE run_id=?", (run_id,))}
    assert {"requirement.extracted", "evidence.collected", "verdict.emitted"} <= events
    kinds = {row["kind"] for row in store.db.execute(
        "SELECT kind FROM message WHERE run_id=?", (run_id,))}
    assert {"requirement_ready", "evidence_ready", "decision_ready"} <= kinds


FIXTURES = Path(__file__).with_name("fixtures")


def test_trade_flow_evidence_comes_from_ingested_db(store):
    from demo import ingest

    ingest.ingest_file(store, FIXTURES / "comtrade_sample.json")
    cases = [c for c in load_cases(EXAMPLE_CASES) if c["case_id"] == "C1_de_distributor"]
    summary = seed_and_run(store, cases, reference_agents())
    inquiry = store.get_inquiry(summary["run_id"], "C1_de_distributor")
    decision = store.latest_decision(inquiry["id"])
    evidence = store.list_evidence(decision["party_id"])
    trade = [row for row in evidence if row["kind"] == "trade_flow"]
    assert len(trade) == 1
    assert trade[0]["source"].startswith("sqlite://trade_flow")
    facts = trade[0]["envelope"]["facts"]
    assert facts["flow_3y"] == 2_200_000.0
    assert facts["trend"] == "up"


def test_sanctions_hit_comes_from_ingested_db(store):
    from demo import ingest

    ingest.ingest_file(store, FIXTURES / "opensanctions_sample.json")
    cases = [c for c in load_cases(EXAMPLE_CASES) if c["case_id"] == "C4_sanctions"]
    summary = seed_and_run(store, cases, reference_agents())
    inquiry = store.get_inquiry(summary["run_id"], "C4_sanctions")
    decision = store.latest_decision(inquiry["id"])
    assert decision["verdict"] == "decline"
    hits = [row for row in store.list_evidence(decision["party_id"])
            if row["kind"] == "sanctions_screen"]
    assert any(row["source"].startswith("sqlite://sanctions_entity") for row in hits)
    db_hit = next(row for row in hits if row["source"].startswith("sqlite://sanctions_entity"))
    assert db_hit["envelope"]["facts"]["match_score"] >= 0.9


def test_fixture_evidence_is_flagged_simulated(store):
    """合成证据必须显式标记，不能被当成抓取结果。"""
    from demo import ingest

    ingest.ingest_file(store, FIXTURES / "comtrade_sample.json")  # 有真实参考数据，trade_flow 才不是 fixture
    summary = seed_and_run(store, load_cases(EXAMPLE_CASES)[:1], reference_agents())
    inquiry = store.get_inquiry(summary["run_id"], "C1_de_distributor")
    decision = store.latest_decision(inquiry["id"])
    rows = store.list_evidence(decision["party_id"])
    fixture_kinds = {"domain_whois", "dns_mx", "email_verify", "company_registry", "sanctions_screen"}
    for row in rows:
        if row["kind"] in fixture_kinds:
            assert row["is_simulated"] == 1, row["kind"]
            assert row["source"].startswith("fixture://"), row["source"]
        else:
            assert row["is_simulated"] == 0, row["kind"]
    run_meta = store.db.execute(
        "SELECT meta_json FROM run WHERE id = ?", (summary["run_id"],)).fetchone()[0]
    assert json.loads(run_meta)["data_mode"] == "fixture"
