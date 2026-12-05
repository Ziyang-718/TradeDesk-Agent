#!/usr/bin/env python3
"""
从 Eurostat Comext（欧盟对外贸易明细数据库）获取按 申报国 × 伙伴国 × 商品(HS/CN8) × 流向 的数据，输出 JSON。

接口：https://ec.europa.eu/eurostat/api/comext/dissemination/statistics/1.0/data/{dataset}
     无需 API Key（已实测可用）。返回 JSON-stat 2.0，本脚本将其展开为扁平记录。
默认数据集 DS-045409 = "EU trade since 1988 by HS2-4-6 and CN8"。

维度说明
- reporter：欧盟成员国 ISO2（DE、FR、IT、NL…），EU27_2020 = 欧盟整体
- partner ：伙伴国 ISO2（CN、US、RU…）；注意希腊是 GR，英国是 GB
- product ：HS2/HS4/HS6 或 CN8 编码，如 85、8541、854140、85414300
- flow    ：1=进口 IMPORT，2=出口 EXPORT
- indicators：VALUE_IN_EUROS（欧元金额）、QUANTITY_IN_100KG（100kg）、SUPPLEMENTARY_QUANTITY
- freq    ：A=年度，M=月度（月度 time 写 2024-01 格式）
注意：Comext 接口不允许无过滤的整库下载，必须至少限定部分维度；一次请求数据量过大时会被拒绝，
请减少国家/商品/期数或用 --split-by 拆分。

示例
----
  python eurostat_comext_fetch.py --reporters DE,FR --partners CN --products 8541,8542 --flows 1,2 --time 2022,2023
  python eurostat_comext_fetch.py --reporters EU27_2020 --partners CN,US --products 8703 --freq M --time 2024-01,2024-02
  python eurostat_comext_fetch.py --reporters DE --partners CN --products 8541 --since 2018
"""
from __future__ import annotations

import argparse
import itertools
import sys

from common import build_url, http_get_json, now_iso, save_json, split_csv_arg

BASE = "https://ec.europa.eu/eurostat/api/comext/dissemination/statistics/1.0/data"


def decode_jsonstat(js: dict) -> list[dict]:
    """把 JSON-stat 2.0 数据集展开成扁平记录（行主序，最后一个维度变化最快）。"""
    ids: list[str] = js["id"]
    sizes: list[int] = js["size"]
    dims = js["dimension"]
    values = js.get("value", {})
    status = js.get("status", {}) or {}
    if isinstance(values, list):
        values = {str(i): v for i, v in enumerate(values) if v is not None}
    if isinstance(status, list):
        status = {str(i): v for i, v in enumerate(status) if v is not None}

    # 每个维度：按 index 排序的 (code, label) 列表
    cats: list[list[tuple[str, str]]] = []
    for d in ids:
        cat = dims[d]["category"]
        index = cat.get("index", {})
        labels = cat.get("label", {})
        if isinstance(index, list):
            ordered = index
        else:
            ordered = [k for k, _ in sorted(index.items(), key=lambda kv: kv[1])]
        if not ordered:  # 只有 label 的单值维度
            ordered = list(labels.keys())
        cats.append([(c, labels.get(c, c)) for c in ordered])

    # 步长
    strides = [1] * len(sizes)
    for i in range(len(sizes) - 2, -1, -1):
        strides[i] = strides[i + 1] * sizes[i + 1]

    records = []
    for key, val in values.items():
        flat = int(key)
        rec = {}
        for i, d in enumerate(ids):
            pos = (flat // strides[i]) % sizes[i]
            code, label = cats[i][pos]
            rec[d] = code
            if d not in ("time", "freq", "indicators"):
                rec[f"{d}_label"] = label
        rec["value"] = val
        if key in status:
            rec["status"] = status[key]
        records.append(rec)

    # 让输出稳定：按维度顺序排序
    order = {d: {c: i for i, (c, _) in enumerate(cats[n])} for n, d in enumerate(ids)}
    records.sort(key=lambda r: tuple(order[d][r[d]] for d in ids))
    return records


def pivot_indicators(records: list[dict]) -> list[dict]:
    """把多个 indicators 合并到同一行（value_in_euros、quantity_in_100kg ...）。"""
    merged: dict[tuple, dict] = {}
    for r in records:
        key = tuple((k, v) for k, v in r.items() if k not in ("indicators", "value", "status"))
        row = merged.setdefault(key, dict(key))
        row[r["indicators"].lower()] = r["value"]
    return list(merged.values())


def fetch(dataset: str, params: dict) -> list[dict]:
    url = build_url(f"{BASE}/{dataset}", params)
    print(f"[GET] {url}")
    js = http_get_json(url, timeout=180)
    if "error" in js:
        raise RuntimeError(f"Eurostat 返回错误: {js['error']}")
    return decode_jsonstat(js)


def main():
    ap = argparse.ArgumentParser(description="Eurostat Comext 贸易数据获取")
    ap.add_argument("--dataset", default="DS-045409")
    ap.add_argument("--reporters", required=True, help="欧盟申报国 ISO2，逗号分隔；EU27_2020=欧盟整体")
    ap.add_argument("--partners", required=True, help="伙伴国 ISO2，逗号分隔，如 CN,US")
    ap.add_argument("--products", required=True, help="HS2/4/6 或 CN8 编码，逗号分隔")
    ap.add_argument("--flows", default="1,2", help="1=进口 2=出口")
    ap.add_argument("--indicators", default="VALUE_IN_EUROS,QUANTITY_IN_100KG")
    ap.add_argument("--freq", choices=["A", "M"], default="A")
    ap.add_argument("--time", help="期数，逗号分隔：年度 2023；月度 2024-01")
    ap.add_argument("--since", help="起始期（sinceTimePeriod），与 --time 二选一")
    ap.add_argument("--split-by", choices=["none", "reporter", "product"], default="none",
                    help="按申报国或商品拆分请求，避免单次数据量过大")
    ap.add_argument("--long", action="store_true", help="保留长表（每个指标一行），默认合并为宽表")
    ap.add_argument("--out", help="输出 JSON 路径")
    args = ap.parse_args()

    if not args.time and not args.since:
        sys.exit("请提供 --time 或 --since")

    reporters = split_csv_arg(args.reporters)
    products = split_csv_arg(args.products)
    groups = {"none": [(reporters, products)],
              "reporter": [([r], products) for r in reporters],
              "product": [(reporters, [p]) for p in products]}[args.split_by]

    records: list[dict] = []
    for reps, prods in groups:
        params = {
            "format": "JSON", "lang": "en", "freq": args.freq,
            "reporter": reps, "partner": split_csv_arg(args.partners),
            "product": prods, "flow": split_csv_arg(args.flows),
            "indicators": split_csv_arg(args.indicators),
            "time": split_csv_arg(args.time) or None,
            "sinceTimePeriod": args.since,
        }
        records.extend(fetch(args.dataset, params))

    results = records if args.long else pivot_indicators(records)
    output = {
        "source": "Eurostat Comext",
        "dataset": args.dataset,
        "fetched_at": now_iso(),
        "query": vars(args),
        "units": {"value_in_euros": "EUR", "quantity_in_100kg": "100 kg"},
        "count": len(results),
        "results": results,
    }
    tag = f"{args.reporters.replace(',', '-')}_{args.partners.replace(',', '-')}_{args.products.replace(',', '-')}"
    save_json(output, args.out, f"eurostat_{tag[:120]}.json")
    print(f"共 {len(results)} 条")


if __name__ == "__main__":
    main()
