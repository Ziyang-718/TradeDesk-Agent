#!/usr/bin/env python3
"""
从 UN Comtrade 获取按 国家 × 商品(HS) × 流向 × 年/月 的贸易数据，输出 JSON。

两种接入方式（自动选择）：
- 无 Key：公开预览接口 https://comtradeapi.un.org/public/v1/preview/...
          每次最多返回 500 条，适合小查询（已实测可用）。
- 有 Key：设置环境变量 COMTRADE_API_KEY（在 https://comtradedeveloper.un.org 免费注册 comtrade-v1 产品），
          走 https://comtradeapi.un.org/data/v1/get/...，每次最多 100,000 条，免费额度约 500 次/天。

国家可以写 ISO3（CHN/USA/DEU）或 Comtrade 数字代码（156/842/276），脚本会自动转换。
"0" 表示 World（全部伙伴汇总）。

示例
----
  # 中国 2023 年对美国、德国出口 HS 8541/8542
  python comtrade_fetch.py --reporters CHN --partners USA,DEU --hs 8541,8542 --flows X --periods 2023

  # 月度数据
  python comtrade_fetch.py --reporters CHN --partners USA --hs 8542 --flows M,X --freq M --periods 202401,202402,202403

  # 中国作为申报国的数据（可作为中国海关统计平台的替代来源）
  python comtrade_fetch.py --reporters CHN --partners 0 --hs 85 --flows X --periods 2022,2023
"""
from __future__ import annotations

import argparse
import os
import sys

from common import build_url, http_get_json, now_iso, save_json, split_csv_arg

BASE = "https://comtradeapi.un.org"
REF_REPORTERS = f"{BASE}/files/v1/app/reference/Reporters.json"
REF_PARTNERS = f"{BASE}/files/v1/app/reference/partnerAreas.json"
PREVIEW_MAX = 500

KEEP_FIELDS = [
    "freqCode", "period", "refYear", "refMonth",
    "reporterCode", "reporterISO", "reporterDesc",
    "partnerCode", "partnerISO", "partnerDesc",
    "flowCode", "flowDesc", "classificationCode", "cmdCode", "cmdDesc",
    "customsCode", "motCode", "qtyUnitAbbr", "qty", "netWgt", "grossWgt",
    "cifvalue", "fobvalue", "primaryValue", "isReported", "isAggregate",
]

_ref_cache: dict[str, dict[str, int]] = {}


def _active_iso_map(rows: list[dict], code_key: str, iso3_key: str, iso2_key: str) -> dict[str, int]:
    """ISO -> 代码。同一 ISO 可能对应多个代码（如美国 840/842、法国 250/251），
    跳过已失效(entryExpiredDate)和分组条目，取生效日期最新的那一个。"""
    best: dict[str, tuple[str, int]] = {}
    for r in rows:
        code = r.get(code_key)
        if code is None or r.get("isGroup") or r.get("entryExpiredDate"):
            continue
        eff = r.get("entryEffectiveDate") or ""
        for k in (iso3_key, iso2_key):
            iso = (r.get(k) or "").upper()
            if iso and (iso not in best or eff > best[iso][0]):
                best[iso] = (eff, int(code))
    return {iso: code for iso, (_, code) in best.items()}


def _iso_map() -> dict[str, int]:
    """优先使用 Reporters.json 的代码（这是数据里实际使用的代码，如美国=842），
    再用 partnerAreas.json 补充 Reporters 里没有的地区。"""
    if "map" in _ref_cache:
        return _ref_cache["map"]
    partners = _active_iso_map(http_get_json(REF_PARTNERS).get("results", []),
                               "PartnerCode", "PartnerCodeIsoAlpha3", "PartnerCodeIsoAlpha2")
    reporters = _active_iso_map(http_get_json(REF_REPORTERS).get("results", []),
                                "reporterCode", "reporterCodeIsoAlpha3", "reporterCodeIsoAlpha2")
    m = {**partners, **reporters}
    _ref_cache["map"] = m
    return m


def to_codes(values: list[str], kind: str) -> list[str]:
    """ISO2/ISO3 -> Comtrade 数字代码；数字原样返回。"""
    out = []
    ref = _iso_map() if any(not v.isdigit() for v in values) else {}
    for v in values:
        if v.isdigit():
            out.append(v)
        elif v.upper() in ref:
            out.append(str(ref[v.upper()]))
        else:
            sys.exit(f"无法识别的{kind}国家代码: {v}（可直接填 Comtrade 数字代码，如美国 842、中国 156）")
    print(f"[codes] {kind}: {dict(zip(values, out))}")
    return out


def fetch(type_code: str, freq: str, cl: str, params: dict, api_key: str | None) -> list[dict]:
    if api_key:
        url = build_url(f"{BASE}/data/v1/get/{type_code}/{freq}/{cl}", params)
        headers = {"Ocp-Apim-Subscription-Key": api_key}
    else:
        url = build_url(f"{BASE}/public/v1/preview/{type_code}/{freq}/{cl}", params)
        headers = None
    print(f"[GET] {url}")
    data = http_get_json(url, headers=headers)
    if data.get("error"):
        raise RuntimeError(f"Comtrade 返回错误: {data['error']}")
    rows = data.get("data") or []
    if not api_key and len(rows) >= PREVIEW_MAX:
        print(f"[warn] 预览接口达到 {PREVIEW_MAX} 条上限，结果可能被截断；"
              f"请拆分查询或设置 COMTRADE_API_KEY", file=sys.stderr)
    return rows


def main():
    ap = argparse.ArgumentParser(description="UN Comtrade 贸易数据获取")
    ap.add_argument("--reporters", required=True, help="申报国，ISO3 或数字代码，逗号分隔，如 CHN,USA")
    ap.add_argument("--partners", default="0", help="贸易伙伴，逗号分隔；0=World（默认）")
    ap.add_argument("--hs", default="TOTAL", help="HS 编码，逗号分隔，如 8541,8542；TOTAL=全部商品")
    ap.add_argument("--flows", default="M,X", help="M=进口 X=出口 RM=复进口 RX=复出口")
    ap.add_argument("--periods", required=True, help="年份(2023)或年月(202401)，逗号分隔")
    ap.add_argument("--freq", choices=["A", "M"], default="A", help="A=年度 M=月度")
    ap.add_argument("--classification", default="HS", help="HS(默认)/H6/H5/S4 等")
    ap.add_argument("--type", dest="type_code", choices=["C", "S"], default="C", help="C=货物 S=服务")
    ap.add_argument("--batch-periods", type=int, default=0,
                    help="每次请求的期数（拆分查询以绕开 500 条上限），0=不拆分")
    ap.add_argument("--out", help="输出 JSON 路径")
    args = ap.parse_args()

    api_key = os.environ.get("COMTRADE_API_KEY")
    reporters = to_codes(split_csv_arg(args.reporters), "reporter")
    partners = to_codes(split_csv_arg(args.partners), "partner")
    periods = split_csv_arg(args.periods)
    batches = ([periods[i:i + args.batch_periods] for i in range(0, len(periods), args.batch_periods)]
               if args.batch_periods else [periods])

    rows: list[dict] = []
    for per in batches:
        params = {
            "reporterCode": ",".join(reporters),
            "partnerCode": ",".join(partners),
            "partner2Code": 0,          # 只取伙伴2=World，避免重复
            "cmdCode": ",".join(split_csv_arg(args.hs)),
            "flowCode": ",".join(split_csv_arg(args.flows)),
            "period": ",".join(per),
            "customsCode": "C00",       # 全部海关程序汇总
            "motCode": 0,               # 全部运输方式汇总
            "includeDesc": "true",
        }
        rows.extend(fetch(args.type_code, args.freq, args.classification, params, api_key))

    records = [{k: r.get(k) for k in KEEP_FIELDS} for r in rows]
    if not records:
        print("[提示] 返回 0 条。常见原因：该国该年数据尚未发布（通常滞后 1 年以上）；"
              "国家代码不对（美国=842 而不是 840）；HS 编码写错；或流向写错(M/X)。", file=sys.stderr)
    output = {
        "source": "UN Comtrade",
        "endpoint": "data/v1/get (API key)" if api_key else "public/v1/preview (no key, max 500 rows/call)",
        "fetched_at": now_iso(),
        "query": {**vars(args), "reporterCodes": reporters, "partnerCodes": partners},
        "value_unit": "USD (primaryValue)",
        "count": len(records),
        "results": records,
    }
    tag = f"{args.reporters.replace(',', '-')}_{args.hs.replace(',', '-')}_{args.periods.replace(',', '-')}"
    save_json(output, args.out, f"comtrade_{tag[:120]}.json")
    print(f"共 {len(records)} 条")


if __name__ == "__main__":
    main()
