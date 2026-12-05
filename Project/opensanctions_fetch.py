#!/usr/bin/env python3
"""
从 OpenSanctions 获取「国家 / 商品(关键词)」相关的贸易制裁数据，输出 JSON。

重要说明
--------
1. OpenSanctions 是「实体」制裁名单（公司、个人、船舶、飞机等），不是商品(HS 编码)管制清单。
   所谓"商品维度"在这里是通过关键词匹配实现的：在实体名称、别名、制裁理由文本里查找
   如 "semiconductor"、"petroleum"、"drone"、"芯片" 等词。若需要 HS 编码级别的出口管制/禁运商品清单，
   需另接 EU 2021/821 两用物项清单、EU 833/2014 附件、美国 EAR CCL 等，OpenSanctions 不覆盖。
2. 许可：OpenSanctions 数据采用 CC BY-NC 4.0，非商业使用免费；商业使用（包括公司内部业务系统）
   需要购买许可证：https://www.opensanctions.org/licensing/
3. 两种模式：
   - bulk（默认，无需 API Key）：下载公开批量文件 targets.simple.csv（sanctions 集合约 80MB），本地过滤。
   - api（需要 API Key）：调用 https://api.opensanctions.org/search/{dataset}，
     Key 通过环境变量 OPENSANCTIONS_API_KEY 提供。

示例
----
  # 所有涉及俄罗斯、伊朗的被制裁实体
  python opensanctions_fetch.py --countries ru,ir

  # 俄罗斯 + 商品关键词（半导体、石油）
  python opensanctions_fetch.py --countries ru --keywords semiconductor,microelectronic,petroleum,crude oil

  # 只看船舶
  python opensanctions_fetch.py --countries ru --schema Vessel

  # API 模式
  export OPENSANCTIONS_API_KEY=xxxx
  python opensanctions_fetch.py --mode api --countries cn --keywords drone --limit 200
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import Counter
from pathlib import Path

from common import (RAW_DIR, build_url, download_file, http_get_json, now_iso,
                    save_json, split_csv_arg)

DATA_BASE = "https://data.opensanctions.org/datasets/latest"
API_BASE = "https://api.opensanctions.org"
LICENSE_NOTE = ("OpenSanctions data is licensed CC BY-NC 4.0. "
                "Commercial use requires a license: https://www.opensanctions.org/licensing/")

LIST_FIELDS = ("aliases", "countries", "addresses", "identifiers", "sanctions",
               "phones", "emails", "program_ids", "dataset")

# targets.simple.csv 中，"sanctions" 字段可能很长，csv 模块默认上限 128KB 不够
csv.field_size_limit(min(sys.maxsize, 2**31 - 1))


# --------------------------------------------------------------------------- bulk
def resolve_bulk_csv_url(dataset: str) -> tuple[str, dict]:
    """读取数据集 index.json，找到 targets.simple.csv 的真实地址。"""
    index = http_get_json(f"{DATA_BASE}/{dataset}/index.json")
    for res in index.get("resources", []):
        if res.get("name") == "targets.simple.csv":
            meta = {
                "dataset": index.get("name"),
                "title": index.get("title"),
                "updated_at": index.get("updated_at"),
                "last_export": index.get("last_export"),
                "target_count": index.get("target_count"),
                "csv_url": res["url"],
                "csv_size_bytes": res.get("size"),
            }
            return res["url"], meta
    raise RuntimeError(f"数据集 {dataset} 的 index.json 中未找到 targets.simple.csv")


def split_multi(value: str) -> list[str]:
    return [x for x in value.split(";") if x] if value else []


def row_matches(row: dict, countries: set[str], keywords: list[str],
                schemas: set[str], programs: list[str], match_all: bool) -> list[str] | None:
    """返回命中的关键词列表；不满足过滤条件则返回 None。"""
    if schemas and row.get("schema") not in schemas:
        return None
    if countries:
        row_c = {c.lower() for c in split_multi(row.get("countries", ""))}
        if not row_c & countries:
            return None
    if programs:
        pid = row.get("program_ids", "").upper()
        if not any(p in pid for p in programs):
            return None
    hits: list[str] = []
    if keywords:
        haystack = " ".join((row.get("name", ""), row.get("aliases", ""),
                             row.get("sanctions", ""))).lower()
        hits = [k for k in keywords if k.lower() in haystack]
        if match_all and len(hits) != len(keywords):
            return None
        if not hits:
            return None
    return hits


def normalize_row(row: dict, hits: list[str]) -> dict:
    rec = {k: row.get(k, "") for k in ("id", "schema", "name", "birth_date",
                                       "first_seen", "last_seen", "last_change")}
    for k in LIST_FIELDS:
        rec[k] = split_multi(row.get(k, ""))
    # sanctions 字段内多条记录以 " - " 内部分隔，这里保持原文本
    rec["matched_keywords"] = hits
    rec["url"] = f"https://www.opensanctions.org/entities/{row.get('id')}/"
    return rec


def iter_csv(path: Path):
    with open(path, newline="", encoding="utf-8") as f:
        yield from csv.DictReader(f)


def run_bulk(args) -> dict:
    url, meta = resolve_bulk_csv_url(args.dataset)
    cache = RAW_DIR / f"opensanctions_{args.dataset}_targets.simple.csv"
    download_file(url, cache, max_age_hours=args.cache_hours)

    countries = {c.lower() for c in split_csv_arg(args.countries)}
    keywords = split_csv_arg(args.keywords)
    schemas = set(split_csv_arg(args.schema))
    programs = [p.upper() for p in split_csv_arg(args.programs)]

    results, scanned = [], 0
    for row in iter_csv(cache):
        scanned += 1
        hits = row_matches(row, countries, keywords, schemas, programs, args.match_all)
        if hits is None:
            continue
        results.append(normalize_row(row, hits))
        if args.limit and len(results) >= args.limit:
            break
    return {"source_meta": meta, "scanned_rows": scanned, "results": results}


# --------------------------------------------------------------------------- api
def run_api(args) -> dict:
    key = os.environ.get("OPENSANCTIONS_API_KEY")
    if not key:
        sys.exit("API 模式需要环境变量 OPENSANCTIONS_API_KEY（或改用默认的 --mode bulk）")
    headers = {"Authorization": f"ApiKey {key}"}
    keywords = split_csv_arg(args.keywords)
    q = " OR ".join(f'"{k}"' if " " in k else k for k in keywords) if keywords else ""
    page_size = min(args.limit or 500, 500)
    params = {
        "q": q or None,
        "countries": [c.lower() for c in split_csv_arg(args.countries)] or None,
        "schema": (split_csv_arg(args.schema) or [None])[0],
        "topics": args.topics or None,
        "limit": page_size,
    }
    results, offset, total = [], 0, None
    while True:
        params["offset"] = offset
        data = http_get_json(build_url(f"{API_BASE}/search/{args.dataset}", params), headers=headers)
        total = data.get("total", {}).get("value") if isinstance(data.get("total"), dict) else data.get("total")
        batch = data.get("results", [])
        for ent in batch:
            props = ent.get("properties", {})
            results.append({
                "id": ent.get("id"),
                "schema": ent.get("schema"),
                "name": ent.get("caption"),
                "aliases": props.get("alias", []),
                "countries": props.get("country", []) + props.get("jurisdiction", []),
                "program_ids": props.get("programId", []),
                "topics": props.get("topics", []),
                "sector": props.get("sector", []),
                "datasets": ent.get("datasets", []),
                "first_seen": ent.get("first_seen"),
                "last_change": ent.get("last_change"),
                "url": f"https://www.opensanctions.org/entities/{ent.get('id')}/",
            })
        offset += len(batch)
        if not batch or (args.limit and len(results) >= args.limit) or (total and offset >= total):
            break
        if offset >= 10000:  # 搜索接口的分页上限
            print("[warn] 搜索结果超过 10000 条，已截断；请缩小条件或改用 bulk 模式", file=sys.stderr)
            break
    return {"source_meta": {"api": API_BASE, "dataset": args.dataset, "total": total,
                            "facets": data.get("facets")}, "results": results[: args.limit or None]}


# --------------------------------------------------------------------------- main
def summarize(results: list[dict]) -> dict:
    by_country, by_program, by_schema = Counter(), Counter(), Counter()
    for r in results:
        by_schema[r.get("schema")] += 1
        for c in r.get("countries", []):
            by_country[c] += 1
        for p in r.get("program_ids", []):
            by_program[p] += 1
    return {"count": len(results), "by_schema": dict(by_schema.most_common()),
            "by_country": dict(by_country.most_common(50)),
            "by_program": dict(by_program.most_common(50))}


def main():
    ap = argparse.ArgumentParser(description="OpenSanctions 贸易制裁数据获取（按国家/商品关键词）")
    ap.add_argument("--mode", choices=["bulk", "api"], default="bulk")
    ap.add_argument("--dataset", default="sanctions",
                    help="数据集或集合名，如 sanctions(默认)、default、us_ofac_sdn、eu_fsf、us_trade_csl")
    ap.add_argument("--countries", help="ISO2 国家代码，逗号分隔，如 ru,ir,kp,cn")
    ap.add_argument("--keywords", help="商品/行业关键词，逗号分隔，如 semiconductor,petroleum,drone")
    ap.add_argument("--match-all", action="store_true", help="要求所有关键词都命中（默认任一命中即可）")
    ap.add_argument("--schema", help="实体类型，如 Company,Organization,Person,Vessel,Airplane")
    ap.add_argument("--programs", help="制裁项目 ID 片段，如 EU-RUS,US-IRAN（bulk 模式）")
    ap.add_argument("--topics", help="API 模式下的 topic 过滤，如 sanction、export.control")
    ap.add_argument("--limit", type=int, default=0, help="最多返回条数，0 表示不限")
    ap.add_argument("--cache-hours", type=float, default=24, help="批量文件缓存有效期(小时)")
    ap.add_argument("--out", help="输出 JSON 路径，默认 data/output/opensanctions_<...>.json")
    args = ap.parse_args()

    payload = run_bulk(args) if args.mode == "bulk" else run_api(args)
    output = {
        "source": "OpenSanctions",
        "license": LICENSE_NOTE,
        "fetched_at": now_iso(),
        "query": {k: v for k, v in vars(args).items() if k not in ("out", "cache_hours")},
        "summary": summarize(payload["results"]),
        **payload,
    }
    tag = "_".join(filter(None, [args.dataset, (args.countries or "").replace(",", "-")])) or "all"
    save_json(output, args.out, f"opensanctions_{tag}.json")
    print(f"共 {len(payload['results'])} 条")


if __name__ == "__main__":
    main()
