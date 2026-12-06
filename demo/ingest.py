#!/usr/bin/env python3
"""把 data_scraping/ 的输出 JSON 灌进 SQLite（A 维护的入口）。

B 的采集器只负责「拿数据、写 JSON」，本模块负责：
- 识别来源（OpenSanctions / UN Comtrade / Eurostat / 中国海关导出）
- 归一化成 sanctions_entity 或 trade_flow 的业务键
- 幂等写入（重复导入不产生重复行）

用法:
    python -m demo.ingest --dir data_scraping/data/output
    python -m demo.ingest --file a.json --file b.json
    python -m demo.ingest --dir ... --db demo/tradedesk.db --rebuild-fts
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:  # pragma: no cover
    from .sqlite_store import DEFAULT_DB, Store, now_iso
except ImportError:  # pragma: no cover
    from sqlite_store import DEFAULT_DB, Store, now_iso  # type: ignore

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = ROOT / "data_scraping" / "data" / "output"

# 海关导出里的国别中文名 → ISO2（按需补充；未识别时保留原名，不参与 ISO 匹配）
CN_COUNTRY = {
    "美国": "US", "德国": "DE", "法国": "FR", "英国": "GB", "意大利": "IT", "西班牙": "ES",
    "荷兰": "NL", "波兰": "PL", "日本": "JP", "韩国": "KR", "新加坡": "SG", "印度": "IN",
    "俄罗斯": "RU", "巴西": "BR", "墨西哥": "MX", "加拿大": "CA", "澳大利亚": "AU",
    "阿联酋": "AE", "沙特阿拉伯": "SA", "土耳其": "TR", "越南": "VN", "泰国": "TH",
    "马来西亚": "MY", "印度尼西亚": "ID", "菲律宾": "PH", "南非": "ZA", "埃及": "EG",
    "尼日利亚": "NG", "巴基斯坦": "PK", "孟加拉国": "BD", "阿根廷": "AR", "智利": "CL",
}

FLOW_MAP = {"1": "M", "2": "X", "IMPORT": "M", "EXPORT": "X", "进口": "M", "出口": "X"}

# Comtrade/Eurostat 用 ISO3，业务侧统一 ISO2（常用贸易伙伴，按需补充）
ISO3_TO_ISO2 = {
    "CHN": "CN", "USA": "US", "DEU": "DE", "FRA": "FR", "GBR": "GB", "ITA": "IT",
    "ESP": "ES", "NLD": "NL", "POL": "PL", "JPN": "JP", "KOR": "KR", "SGP": "SG",
    "IND": "IN", "RUS": "RU", "BRA": "BR", "MEX": "MX", "CAN": "CA", "AUS": "AU",
    "ARE": "AE", "SAU": "SA", "TUR": "TR", "VNM": "VN", "THA": "TH", "MYS": "MY",
    "IDN": "ID", "PHL": "PH", "ZAF": "ZA", "EGY": "EG", "NGA": "NG", "PAK": "PK",
    "BGD": "BD", "ARG": "AR", "CHL": "CL", "COL": "CO", "PER": "PE", "CUB": "CU",
    "IRN": "IR", "IRQ": "IQ", "ISR": "IL", "SWE": "SE", "NOR": "NO", "DNK": "DK",
    "FIN": "FI", "AUT": "AT", "CHE": "CH", "BEL": "BE", "IRL": "IE", "PRT": "PT",
    "GRC": "GR", "CZE": "CZ", "HUN": "HU", "ROU": "RO", "BGR": "BG", "HRV": "HR",
    "SVK": "SK", "SVN": "SI", "LTU": "LT", "LVA": "LV", "EST": "EE", "UKR": "UA",
    "BLR": "BY", "KAZ": "KZ", "UZB": "UZ", "AZE": "AZ", "MAR": "MA", "DZA": "DZ",
    "TUN": "TN", "LBY": "LY", "SDN": "SD", "ETH": "ET", "KEN": "KE", "TZA": "TZ",
    "GHA": "GH", "CIV": "CI", "CMR": "CM", "AGO": "AO", "MOZ": "MZ", "ZWE": "ZW",
    "BWA": "BW", "NAM": "NA", "MDG": "MG", "MUS": "MU", "LKA": "LK", "NPL": "NP",
    "MMR": "MM", "KHM": "KH", "LAO": "LA", "MNG": "MN", "NZL": "NZ", "FJI": "FJ",
    "DOM": "DO", "GTM": "GT", "HND": "HN", "SLV": "SV", "CRI": "CR", "PAN": "PA",
    "ECU": "EC", "VEN": "VE", "BOL": "BO", "PRY": "PY", "URY": "UY", "SRB": "RS",
}


def _pick(row: dict, *keys: str) -> Any:
    for key in keys:
        if row.get(key) not in (None, ""):
            return row[key]
    return None


def _iso_country(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if text in CN_COUNTRY:
        return CN_COUNTRY[text]
    upper = text.upper()
    if upper.isdigit():
        # 数字代码：只处理 demo 用到的几个，其余保留
        return {"156": "CN", "842": "US", "276": "DE", "251": "FR", "192": "CU"}.get(upper)
    return ISO3_TO_ISO2.get(upper, upper)


def ingest_comtrade(store: Store, payload: dict, raw_ref: str) -> dict[str, Any]:
    rows = []
    for item in payload.get("results") or []:
        rows.append({
            "reporter": _iso_country(_pick(item, "reporterISO", "reporterCode", "reporterDesc")),
            "partner": _iso_country(_pick(item, "partnerISO", "partnerCode", "partnerDesc")),
            "hs_code": _pick(item, "cmdCode", "cmdDesc"),
            "flow": str(_pick(item, "flowCode", "flowDesc") or "").upper(),
            "period": _pick(item, "period", "refYear"),
            "value": _pick(item, "primaryValue", "fobvalue", "cifvalue"),
            "currency": "USD",
            "qty": _pick(item, "qty", "netWgt"),
            "qty_unit": _pick(item, "qtyUnitAbbr"),
        })
    written = store.upsert_trade_flow(rows, source="comtrade", raw_ref=raw_ref,
                                      fetched_at=payload.get("fetched_at"))
    return {"source": "comtrade", "rows": len(rows), "written": written}


def ingest_eurostat(store: Store, payload: dict, raw_ref: str) -> dict[str, Any]:
    rows = []
    for item in payload.get("results") or []:
        flow = str(_pick(item, "flow", "flow_label") or "")
        rows.append({
            "reporter": _iso_country(_pick(item, "reporter", "reporter_label")),
            "partner": _iso_country(_pick(item, "partner", "partner_label")),
            "hs_code": _pick(item, "product", "product_label"),
            "flow": FLOW_MAP.get(flow.upper(), flow.upper()[:1]),
            "period": _pick(item, "time", "period"),
            "value": _pick(item, "value_in_euros", "value"),
            "currency": "EUR",
            "qty": _pick(item, "quantity_in_100kg"),
            "qty_unit": "100kg",
        })
    written = store.upsert_trade_flow(rows, source="eurostat", raw_ref=raw_ref,
                                      fetched_at=payload.get("fetched_at"))
    return {"source": "eurostat", "rows": len(rows), "written": written}


def ingest_china_customs(store: Store, payload: dict, raw_ref: str) -> dict[str, Any]:
    rows = []
    for item in payload.get("results") or []:
        partner = _iso_country(_pick(item, "partner_code", "partner_name"))
        flow = FLOW_MAP.get(str(_pick(item, "flow") or "").strip(), None)
        rows.append({
            "reporter": "CN",
            "partner": partner,
            "hs_code": _pick(item, "hs_code"),
            "flow": flow,
            "period": _pick(item, "period"),
            "value": _pick(item, "value_usd", "value_cny"),
            "currency": "USD" if _pick(item, "value_usd") is not None else "CNY",
            "qty": _pick(item, "qty1", "qty2"),
            "qty_unit": _pick(item, "unit1", "unit2"),
        })
    written = store.upsert_trade_flow(rows, source="china_customs", raw_ref=raw_ref,
                                      fetched_at=payload.get("fetched_at"))
    return {"source": "china_customs", "rows": len(rows), "written": written}


def ingest_sanctions(store: Store, payload: dict, raw_ref: str) -> dict[str, Any]:
    entities = payload.get("results") or []
    written = store.upsert_sanctions(entities, list_id="os", dataset="opensanctions")
    fts = store.rebuild_sanctions_fts()
    store.db.execute(
        """INSERT OR REPLACE INTO dataset_meta(name, source_url, snapshot_date, rows, bytes, loaded_at)
           VALUES (?,?,?,?,?,?)""",
        ("os_scrape", payload.get("source"), now_iso()[:10], written,
         Path(raw_ref).stat().st_size if Path(raw_ref).exists() else 0, now_iso()),
    )
    store.db.commit()
    return {"source": "opensanctions", "rows": len(entities), "written": written, "fts": fts}


INGESTORS = {
    "OpenSanctions": ingest_sanctions,
    "UN Comtrade": ingest_comtrade,
    "Eurostat Comext": ingest_eurostat,
}


def detect(path: Path) -> tuple[str, dict, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    source = str(payload.get("source") or "")
    if source.startswith("中国海关"):
        return "china_customs", payload, ingest_china_customs
    ingestor = INGESTORS.get(source)
    if ingestor is None:
        raise ValueError(f"无法识别的来源 {source!r}（{path.name}）")
    return source, payload, ingestor


def ingest_file(store: Store, path: Path) -> dict[str, Any]:
    source, payload, ingestor = detect(path)
    result = ingestor(store, payload, raw_ref=str(path))
    store.db.execute(
        """INSERT OR REPLACE INTO dataset_meta(name, source_url, snapshot_date, rows, bytes, loaded_at)
           VALUES (?,?,?,?,?,?)""",
        (f"scrape_{source}_{path.stem}"[:120], str(path), now_iso()[:10],
         result.get("rows") or 0, path.stat().st_size, now_iso()),
    )
    store.db.commit()
    result["file"] = path.name
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把 data_scraping 的 JSON 输出灌进 SQLite")
    ap.add_argument("--dir", type=Path, default=DEFAULT_DIR, help="扫描目录下的 *.json")
    ap.add_argument("--file", action="append", default=None, help="指定文件（可重复）")
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--rebuild-fts", action="store_true", help="导入后重建制裁全文索引")
    args = ap.parse_args(argv)

    targets: list[Path] = [Path(p) for p in args.file] if args.file else []
    if not targets:
        if not args.dir.exists():
            print(f"目录不存在：{args.dir}（先运行 data_scraping 里的采集脚本）", file=sys.stderr)
            return 1
        targets = sorted(p for p in args.dir.glob("*.json") if p.is_file())
    if not targets:
        print(f"{args.dir} 下没有 JSON 输出", file=sys.stderr)
        return 1

    with Store(args.db) as store:
        total = 0
        for path in targets:
            try:
                result = ingest_file(store, path)
            except Exception as error:  # noqa: BLE001 - 单个文件失败不阻断其余
                print(f"skip {path.name}: {error}", file=sys.stderr)
                continue
            total += int(result.get("written") or 0)
            print(json.dumps(result, ensure_ascii=False))
        if args.rebuild_fts:
            print(f"fts rows: {store.rebuild_sanctions_fts()}")
        print(f"db={args.db} written={total} trade_flow={store.trade_flow_rows()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
