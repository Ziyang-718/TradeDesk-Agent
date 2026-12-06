import json
from collections import defaultdict
from pathlib import Path
from typing import Dict, List

#Alternative: only for text file:
#from sentence_transformers import SentenceTransformer

# def split_into_chunk(doc_file: str) -> List[str]:
#   with open(doc_file, 'r', encoding="utf-8") as file:
#     content = file.read()

#   return [
#     chunk.strip()
#     for chunk in content.split('\n')
#     if chunk.strip() and re.search(r'\w', chunk)
#   ]


def split_into_chunk(doc_file: str) -> List[Dict]:
    # docling 改为用到时才导入：只处理 JSON 数据时不需要安装 docling
    from docling.document_converter import DocumentConverter
    from docling.chunking import HybridChunker

    doc = DocumentConverter().convert(doc_file).document
    chunker = HybridChunker()

    chunks = []
    for chunk in chunker.chunk(dl_doc=doc):

        # if "<!--" in chunk.text:
        #     continue

        headings = chunk.meta.headings or []
        breadcrumb = "->".join([Path(doc_file).stem] + headings)
        page = chunk.meta.doc_items[0].prov[0].page_no if chunk.meta.doc_items[0].prov else None
        chunks.append({
            "text": f"[{breadcrumb}] {chunk.text}",
            "content": chunk.text,
            "metadata": {"source": doc_file, "breadcrumb": breadcrumb, "page": page},
        })
    return chunks

#Test
# chunk = split_into_chunk('')
# for i, v in enumerate(chunk):
#   print(f'[{i}]: {v}\n')


# =====================================================================
# 结构化数据（data_scraping/data/output/*.json）：一条记录 = 一个块
# 返回格式和 split_into_chunk 一样：{"id", "text", "content", "metadata"}
# 另外多一个 "collection" 字段，告诉 pipeline 存到哪个集合
# =====================================================================

SANCTION_TEXT_LIMIT = 1500  # 制裁理由超过这个字数就切成多段（bge-m3 支持长文本，这里主要为了检索精度）


def _as_list(v) -> List[str]:
    if v is None or v == "":
        return []
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v if x not in (None, "")]
    return [x for x in str(v).split(";") if x]


def _fmt_money(v, currency: str) -> str:
    if v is None:
        return "无数据"
    v = float(v)
    unit = {"USD": "美元", "EUR": "欧元", "CNY": "元"}.get(currency, currency)
    if abs(v) >= 1e8:
        return f"{v / 1e8:.2f}亿{unit}"
    if abs(v) >= 1e4:
        return f"{v / 1e4:.1f}万{unit}"
    return f"{v:.0f}{unit}"


# --------------------------------------------------------------------- OpenSanctions
def sanctions_to_chunks(payload: Dict, source_file: str) -> List[Dict]:
    chunks = []
    for r in payload.get("results", []):
        entity_id = r.get("id")
        name = r.get("name") or ""
        aliases = _as_list(r.get("aliases"))
        countries = [c.lower() for c in _as_list(r.get("countries"))]
        programs = _as_list(r.get("program_ids"))
        datasets = _as_list(r.get("dataset") or r.get("datasets"))
        reasons = " ".join(_as_list(r.get("sanctions")))

        header = (f"[制裁实体] {name}（{r.get('schema', '')}）"
                  f"｜别名：{', '.join(aliases[:20]) or '无'}"
                  f"｜国家：{', '.join(countries) or '未知'}"
                  f"｜制裁项目：{', '.join(programs) or '未知'}")
        extra = []
        if r.get("sector"):
            extra.append("行业：" + ", ".join(_as_list(r.get("sector"))))
        if r.get("addresses"):
            extra.append("地址：" + "; ".join(_as_list(r.get("addresses"))[:3]))
        if extra:
            header += "｜" + "｜".join(extra)

        # 制裁理由可能很长：切成几段，每段都带上 header，检索到任意一段都知道是哪个实体
        parts = [reasons[i:i + SANCTION_TEXT_LIMIT] for i in range(0, len(reasons), SANCTION_TEXT_LIMIT)] or [""]
        metadata = {
            "source": source_file, "dataset": "opensanctions", "entity_id": entity_id,
            "schema": r.get("schema"), "name": name, "aliases": aliases[:50],
            "countries": countries, "program_ids": programs, "datasets": datasets,
            "first_seen": r.get("first_seen"), "last_change": r.get("last_change"), "url": r.get("url"),
        }
        # 每个国家一个布尔字段，方便过滤：where={"c_ru": True}
        metadata.update({f"c_{c}": True for c in countries})
        for n, part in enumerate(parts):
            content = f"制裁理由：{part}" if part else ""
            chunks.append({
                "id": f"os:{entity_id}:{n}",
                "collection": "sanctions",
                "text": f"{header}｜{content}" if content else header,
                "content": content or header,
                "metadata": {**metadata, "part": n, "parts": len(parts)},
            })
    return chunks


# --------------------------------------------------------------------- 贸易数据（统一字段）
FLOW_ZH = {"import": "进口", "export": "出口", "re-import": "复进口", "re-export": "复出口"}
COMTRADE_FLOW = {"M": "import", "X": "export", "RM": "re-import", "RX": "re-export"}
EUROSTAT_FLOW = {"1": "import", "2": "export"}


def _trade_row(dataset, reporter, reporter_name, partner, partner_name, flow, hs_code, hs_desc,
               period, value, currency, qty=None, unit=None, net_kg=None, source_file=""):
    period = str(period)
    year = int(period[:4]) if period[:4].isdigit() else None
    month = None
    p = period.replace("-", "").replace("M", "")
    if len(p) == 6 and p.isdigit() and p[4:] != "52":
        month = int(p[4:])
    hs_code = str(hs_code or "")
    return {
        "source": source_file, "dataset": dataset,
        "reporter": reporter, "reporter_name": reporter_name or reporter,
        "partner": partner, "partner_name": partner_name or partner,
        "flow": flow, "hs_code": hs_code, "hs_desc": hs_desc or "",
        "hs2": hs_code[:2] if hs_code[:2].isdigit() else None,
        "hs4": hs_code[:4] if len(hs_code) >= 4 and hs_code[:4].isdigit() else None,
        "period": period, "year": year, "month": month,
        "value": float(value) if value is not None else None, "currency": currency,
        "qty": float(qty) if qty not in (None, "") else None, "unit": unit,
        "net_kg": float(net_kg) if net_kg not in (None, "") else None,
    }


def _trade_text(m: Dict, label: str) -> str:
    when = f"{m['year']}年{m['month']}月" if m.get("month") else f"{m['year'] or m['period']}年"
    s = (f"[{label}] {when} {m['reporter_name']}({m['reporter']}) {FLOW_ZH.get(m['flow'], m['flow'])}"
         f"{'自' if m['flow'] in ('import', 're-import') else '至'} {m['partner_name']}({m['partner']})｜"
         f"HS {m['hs_code']} {m['hs_desc']}｜金额：{_fmt_money(m['value'], m['currency'])}")
    if m.get("net_kg"):
        s += f"｜净重：{m['net_kg']:,.0f} kg"
    if m.get("qty") and m.get("unit"):
        s += f"｜数量：{m['qty']:,.0f} {m['unit']}"
    return s


def comtrade_to_rows(payload: Dict, source_file: str) -> List[Dict]:
    rows = []
    for r in payload.get("results", []):
        rows.append(_trade_row(
            "comtrade", r.get("reporterISO"), r.get("reporterDesc"), r.get("partnerISO"), r.get("partnerDesc"),
            COMTRADE_FLOW.get(r.get("flowCode"), r.get("flowCode")), r.get("cmdCode"), r.get("cmdDesc"),
            r.get("period"), r.get("primaryValue"), "USD", qty=r.get("qty"), unit=r.get("qtyUnitAbbr"),
            net_kg=r.get("netWgt"), source_file=source_file))
    return rows


def eurostat_to_rows(payload: Dict, source_file: str) -> List[Dict]:
    results = payload.get("results", [])
    if results and "indicators" in results[0]:  # --long 长表：先合并成宽表
        merged = {}
        for r in results:
            key = tuple((k, v) for k, v in r.items() if k not in ("indicators", "value", "status"))
            merged.setdefault(key, dict(key))[r["indicators"].lower()] = r.get("value")
        results = list(merged.values())
    rows = []
    for r in results:
        q100 = r.get("quantity_in_100kg")
        rows.append(_trade_row(
            "eurostat", r.get("reporter"), r.get("reporter_label"), r.get("partner"), r.get("partner_label"),
            EUROSTAT_FLOW.get(str(r.get("flow")), r.get("flow")), r.get("product"), r.get("product_label"),
            r.get("time"), r.get("value_in_euros"), "EUR",
            net_kg=float(q100) * 100 if q100 is not None else None, source_file=source_file))
    return rows


TRADE_LABEL = {"comtrade": "UN Comtrade", "eurostat": "Eurostat Comext"}


def trade_rows_to_chunks(rows: List[Dict]) -> List[Dict]:
    chunks = []
    for m in rows:
        cid = f"{m['dataset']}:{m['reporter']}-{m['partner']}-{m['flow']}-{m['hs_code']}-{m['period']}"
        text = _trade_text(m, TRADE_LABEL[m["dataset"]])
        chunks.append({"id": cid, "collection": "trade", "text": text, "content": text,
                       "metadata": {**m, "kind": "record"}})
    return chunks


def trade_summary_chunks(rows: List[Dict]) -> List[Dict]:
    """汇总块：同一 申报国+伙伴国+流向+HS 的多年数据合成一段，回答“趋势/同比”类问题。"""
    groups = defaultdict(list)
    for m in rows:
        if m.get("month"):  # 汇总只用年度数据
            continue
        groups[(m["dataset"], m["reporter"], m["partner"], m["flow"], m["hs_code"])].append(m)
    chunks = []
    for (dataset, rep, par, flow, hs), items in groups.items():
        items = sorted((x for x in items if x["year"]), key=lambda x: x["year"])
        if len(items) < 2:
            continue
        cur = items[0]["currency"]
        parts, prev = [], None
        for x in items:
            s = f"{x['year']}年 {_fmt_money(x['value'], cur)}"
            if prev and prev.get("value") and x.get("value") is not None:
                s += f"（同比 {(x['value'] / prev['value'] - 1) * 100:+.1f}%）"
            parts.append(s)
            prev = x
        first = items[0]
        text = (f"[{TRADE_LABEL[dataset]} 多年汇总] {first['reporter_name']}({rep}) "
                f"{FLOW_ZH.get(flow, flow)}{'自' if flow in ('import', 're-import') else '至'} "
                f"{first['partner_name']}({par})｜HS {hs} {first['hs_desc']}｜"
                f"{items[0]['year']}–{items[-1]['year']}：" + "；".join(parts))
        meta = {k: first[k] for k in ("source", "dataset", "reporter", "reporter_name", "partner",
                                      "partner_name", "flow", "hs_code", "hs_desc", "hs2", "hs4", "currency")}
        meta.update({"kind": "summary", "year_from": items[0]["year"], "year_to": items[-1]["year"]})
        chunks.append({"id": f"{dataset}:sum:{rep}-{par}-{flow}-{hs}", "collection": "trade",
                       "text": text, "content": text, "metadata": meta})
    return chunks


def split_json_records(json_file: str, with_summary: bool = True) -> List[Dict]:
    """读取 data_scraping 输出的 JSON，按 source 字段分别切片。"""
    with open(json_file, encoding="utf-8") as f:
        payload = json.load(f)
    source = payload.get("source", "")
    name = Path(json_file).name
    if source == "OpenSanctions":
        return sanctions_to_chunks(payload, name)
    if source == "UN Comtrade":
        rows = comtrade_to_rows(payload, name)
    elif source == "Eurostat Comext":
        rows = eurostat_to_rows(payload, name)
    else:
        print(f"[skip] {name}: 不支持的数据源 {source!r}")
        return []
    chunks = trade_rows_to_chunks(rows)
    if with_summary:
        chunks += trade_summary_chunks(rows)
    return chunks
