"""Store 契约测试：幂等、不可变、快照、版本化决策、任务租约。"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from demo.contracts import EvidenceDraft, Requirement  # noqa: E402
from demo.sqlite_store import Store  # noqa: E402


@pytest.fixture()
def store(tmp_path):
    with Store(tmp_path / "t.db") as db:
        db.db.execute("INSERT INTO run(id, kind) VALUES ('run_x','test')")
        yield db


def draft(subject="acme.com", **facts):
    return EvidenceDraft(
        kind="domain_whois",
        subject=subject,
        source="rdap://test",
        tool="domain-intel",
        facts={"domain_age_days": 4200, **facts},
        summary="test",
        confidence=0.9,
    )


def make_inquiry(store, case_id="C1"):
    requirement = Requirement(case_id=case_id, buyer_name="ACME", amount_usd="8000")
    inquiry_id = store.upsert_inquiry("run_x", case_id, channel="email", raw_text="hi",
                                      requirement=requirement)
    party_id = store.upsert_party("run_x", display_name="ACME", email="a@acme.com")
    return inquiry_id, party_id


def test_initialize_sets_schema_version(store):
    assert store.user_version() == 6
    tables = {row[0] for row in store.db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"evidence_snapshot", "decision", "task", "audit_event"} <= tables


def test_evidence_is_idempotent(store):
    _, party_id = make_inquiry(store)
    first = store.append_evidence("run_x", party_id, [draft()])
    second = store.append_evidence("run_x", party_id, [draft()])
    assert first == second
    assert store.db.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 1


def test_evidence_cannot_be_updated(store):
    _, party_id = make_inquiry(store)
    evidence_id = store.append_evidence("run_x", party_id, [draft()])[0]
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        store.db.execute("UPDATE evidence SET summary='x' WHERE id=?", (evidence_id,))


def test_evidence_facts_reject_nested_dicts():
    with pytest.raises(ValueError, match="flat"):
        EvidenceDraft(kind="k", subject="s", source="src", tool="t", facts={"nested": {"a": 1}})


def test_snapshot_is_idempotent_and_ordered(store):
    _, party_id = make_inquiry(store)
    ids = store.append_evidence("run_x", party_id, [draft("a.com"), draft("b.com")])
    snap1 = store.freeze_snapshot("run_x", party_id, ids)
    snap2 = store.freeze_snapshot("run_x", party_id, list(reversed(ids)))
    assert snap1 == snap2
    assert [row["id"] for row in store.load_snapshot(snap1)] == sorted(ids)


def test_decision_versions_by_snapshot(store):
    inquiry_id, party_id = make_inquiry(store)
    from demo.contracts import DecisionDraft

    first_ids = store.append_evidence("run_x", party_id, [draft("a.com")])
    snap1 = store.freeze_snapshot("run_x", party_id, first_ids)
    decision = DecisionDraft(verdict="proceed", risk_score=5.0, risk_band="low",
                             rules_version="rules-test")
    id1, created1 = store.save_decision("run_x", inquiry_id=inquiry_id, party_id=party_id,
                                        snapshot_id=snap1, decision=decision)
    id1_again, created1_again = store.save_decision("run_x", inquiry_id=inquiry_id,
                                                    party_id=party_id, snapshot_id=snap1,
                                                    decision=decision)
    assert created1 and not created1_again and id1 == id1_again

    new_ids = store.append_evidence("run_x", party_id, [draft("c.com")])
    snap2 = store.freeze_snapshot("run_x", party_id, new_ids)
    id2, created2 = store.save_decision("run_x", inquiry_id=inquiry_id, party_id=party_id,
                                        snapshot_id=snap2, decision=decision)
    assert created2 and id2 != id1
    assert store.db.execute("SELECT COUNT(*) FROM decision").fetchone()[0] == 2
    assert store.latest_decision(inquiry_id)["id"] == id2


def test_task_claim_fail_and_dead(store):
    task_id = store.enqueue("run_x", kind="intake", agent="intake", payload={"a": 1},
                            max_attempts=1, task_id="tsk_fixed")
    claimed = store.claim("intake", lease_seconds=30)
    assert claimed and claimed["id"] == task_id and claimed["attempts"] == 1
    assert store.claim("intake", lease_seconds=30) is None  # 已被领取
    assert store.fail(task_id, "boom") == "dead"
    assert store.task_counts("run_x") == {"dead": 1}


def test_task_retry_requeues_with_backoff(store):
    task_id = store.enqueue("run_x", kind="intake", agent="intake", max_attempts=3)
    store.claim("intake", lease_seconds=30)
    assert store.fail(task_id, "transient", backoff_seconds=0) == "queued"
    assert store.claim("intake", lease_seconds=30)["attempts"] == 2


def test_audit_is_append_only(store):
    store.audit("run_x", "system", "test.event")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.db.execute("DELETE FROM audit_event")


def test_cache_roundtrip(store):
    assert store.cache_get("k") is None
    store.cache_put("k", tool="domain-intel", subject="a.com", body={"ok": True})
    assert store.cache_get("k")["body_json"] == '{"ok":true}'


def test_static_lookups(store):
    store.db.execute("INSERT INTO country_risk(country, level) VALUES ('CU','high')")
    store.db.execute("INSERT INTO free_email_domains(domain) VALUES ('gmail.com')")
    store.db.execute("INSERT INTO hs_category(hs_prefix, category, requires_inspection) VALUES ('8516','小家电',1)")
    assert store.country_risk_level("cu") == "high"
    assert store.country_risk_level(None) == "unknown"
    assert store.is_free_email("a@gmail.com") is True
    assert store.is_free_email("a@acme.com") is False
    assert store.hs_requires_inspection("8516.71") is True
