"""采集器输出 → SQLite 的接入测试（comtrade / eurostat / 海关 / OpenSanctions）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

DEMO = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).with_name("fixtures")
sys.path.insert(0, str(DEMO.parent))

from demo import ingest  # noqa: E402
from demo.sqlite_store import Store  # noqa: E402


@pytest.fixture()
def store(tmp_path):
    with Store(tmp_path / "ingest.db") as db:
        yield db


def test_comtrade_ingest_and_iso3_mapping(store):
    result = ingest.ingest_file(store, FIXTURES / "comtrade_sample.json")
    assert result["written"] == 4
    summary = store.trade_flow_summary("DE", "9405")
    assert summary is not None
    assert summary["source"] == "comtrade"
    assert summary["currency"] == "USD"
    assert summary["periods"] == 2
    assert summary["flow_3y"] == 2_200_000.0
    assert summary["trend"] == "up"  # 1.0M -> 1.2M
    assert summary["hs_matches_product"] is True


def test_comtrade_ingest_is_idempotent(store):
    ingest.ingest_file(store, FIXTURES / "comtrade_sample.json")
    again = ingest.ingest_file(store, FIXTURES / "comtrade_sample.json")
    assert again["written"] == 0
    assert store.trade_flow_rows() == 4


def test_china_customs_partner_mapping(store):
    payload = {
        "source": "中国海关统计数据在线查询平台 (stats.customs.gov.cn) 手工导出",
        "fetched_at": "2026-12-06T00:00:00+00:00",
        "results": [
            {"period": "2023", "flow": "出口", "hs_code": "9405", "partner_name": "德国",
             "value_usd": 900000, "qty1": 100},
        ],
    }
    path = FIXTURES / "china_customs_sample.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    try:
        result = ingest.ingest_file(store, path)
        assert result["source"] == "china_customs"
        summary = store.trade_flow_summary("DE", "9405")
        assert summary["source"] == "china_customs"
        assert summary["flow_3y"] == 900000.0
    finally:
        path.unlink(missing_ok=True)


def test_eurostat_flow_and_currency(store):
    payload = {
        "source": "Eurostat Comext",
        "fetched_at": "2026-12-06T00:00:00+00:00",
        "results": [
            {"reporter": "DE", "partner": "CN", "product": "9405", "flow": "1",
             "time": "2023", "value_in_euros": 700000, "quantity_in_100kg": 120},
        ],
    }
    path = FIXTURES / "eurostat_sample.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    try:
        ingest.ingest_file(store, path)
        summary = store.trade_flow_summary("CN", "9405")
        assert summary["source"] == "eurostat"
        assert summary["currency"] == "EUR"
    finally:
        path.unlink(missing_ok=True)


def test_opensanctions_ingest_and_match(store):
    result = ingest.ingest_file(store, FIXTURES / "opensanctions_sample.json")
    assert result["written"] == 2
    match = store.sanctions_best_match("ANGLO-CARIBBEAN CO., LTD.")
    assert match is not None
    assert match["match_score"] >= 0.9
    assert match["list_id"] == "os"
    assert store.sanctions_best_match("Totally Different Name Xyz") is None


def test_unknown_source_is_rejected(store):
    payload = {"source": "Mystery API", "results": []}
    path = FIXTURES / "unknown_sample.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    try:
        with pytest.raises(ValueError, match="无法识别"):
            ingest.ingest_file(store, path)
    finally:
        path.unlink(missing_ok=True)
