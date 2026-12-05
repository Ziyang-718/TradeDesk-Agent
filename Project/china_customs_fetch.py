#!/usr/bin/env python3
"""
中国海关统计数据（海关总署 统计数据在线查询平台 http://stats.customs.gov.cn/）→ JSON。

现实限制（请先读）
----------------
- 该平台没有公开 API。首页和查询接口都有 JS 反爬挑战（实测直接请求返回 HTTP 412，
  需要浏览器执行 JS 生成 cookie 后才能访问），且查询需要填写验证码。
  因此本脚本不做自动爬取（绕过验证码/反爬既不稳定，也可能违反网站使用条款）。
- 推荐流程：
  1) 在浏览器打开 http://stats.customs.gov.cn/ → 「数据查询」，选择 进出口/商品编码/贸易伙伴/年月 等，
     查询后点击「下载」导出 CSV 或 Excel；
  2) 用本脚本 parse 模式把导出的文件统一转换为 JSON；
- 自动化替代：用 comtrade 模式从 UN Comtrade 拉取「中国作为申报国」的数据（数据来源同为中国海关，
  但只有 HS6 及以上、年度/月度，金额为美元，发布有滞后）。

用法
----
  # 1. 检测平台是否可直接访问（通常会提示 412 反爬）
  python china_customs_fetch.py probe

  # 2. 解析手工导出的文件（可多个，支持 .csv/.xlsx/.xls）
  python china_customs_fetch.py parse data/raw/customs_export_2024.csv data/raw/another.xlsx

  # 3. 用 UN Comtrade 拉取中国申报数据作为替代
  python china_customs_fetch.py comtrade --partners USA,DEU --hs 8541,8542 --flows X --periods 2023
"""
from __future__ import annotations

import argparse
import csv
import io
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from common import BASE_DIR, USER_AGENT, now_iso, save_json

PORTAL = "http://stats.customs.gov.cn/"

# 导出文件中常见的列名 → 统一字段名（平台不同查询类型的列名略有差异，按需补充）
HEADER_ALIASES = {
    "period": ["数据年月", "年月", "日期", "时间", "统计年月"],
    "flow": ["进出口", "贸易方向", "进出口标志"],
    "hs_code": ["商品编码", "hs编码", "海关编码", "税号"],
    "hs_name": ["商品名称", "商品"],
    "partner_code": ["贸易伙伴编码", "国别编码", "国家编码", "国别(地区)编码"],
    "partner_name": ["贸易伙伴名称", "贸易伙伴", "国别(地区)", "国家(地区)", "国别"],
    "trade_mode_code": ["贸易方式编码"],
    "trade_mode": ["贸易方式名称", "贸易方式"],
    "region_code": ["注册地编码", "收发货人注册地编码", "境内目的地/货源地编码"],
    "region": ["注册地名称", "收发货人注册地", "境内目的地/货源地"],
    "qty1": ["第一数量"],
    "unit1": ["第一计量单位"],
    "qty2": ["第二数量"],
    "unit2": ["第二计量单位"],
    "value_cny": ["人民币", "金额(人民币)", "人民币(元)", "金额（人民币）"],
    "value_usd": ["美元", "金额(美元)", "美元(元)", "金额（美元）"],
}
NUMERIC = {"qty1", "qty2", "value_cny", "value_usd"}


# --------------------------------------------------------------------------- probe
def probe() -> dict:
    req = urllib.request.Request(PORTAL, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            status, note = r.status, "可直接访问（但数据查询仍需验证码，请走手工导出 + parse）"
    except urllib.error.HTTPError as e:
        status = e.code
        note = ("HTTP 412：网站启用了 JS 反爬挑战，脚本无法直接请求。请在浏览器手工查询导出后用 parse 模式。"
                if e.code == 412 else f"HTTP {e.code}")
    except Exception as e:  # noqa: BLE001
        status, note = None, f"无法连接：{e}"
    result = {"portal": PORTAL, "checked_at": now_iso(), "http_status": status, "note": note}
    print(result)
    return result


# --------------------------------------------------------------------------- parse
def _norm_header(h: str) -> str:
    return re.sub(r"\s+", "", str(h or "")).lower()


def map_headers(headers: list[str]) -> dict[int, str]:
    lookup = {_norm_header(a): field for field, aliases in HEADER_ALIASES.items() for a in aliases}
    mapping = {}
    for i, h in enumerate(headers):
        n = _norm_header(h)
        if n in lookup:
            mapping[i] = lookup[n]
        else:  # 模糊匹配：包含关系
            for alias, field in lookup.items():
                if alias and alias in n and field not in mapping.values():
                    mapping[i] = field
                    break
    return mapping


def to_number(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return v
    s = str(v).replace(",", "").replace("，", "").strip()
    if s in ("", "-", "--"):
        return None
    try:
        f = float(s)
        return int(f) if f.is_integer() else f
    except ValueError:
        return s


def read_table(path: Path) -> list[list]:
    suf = path.suffix.lower()
    if suf == ".csv" or suf == ".txt":
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "gb18030"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError(f"无法识别编码: {path}")
        return [row for row in csv.reader(io.StringIO(text))]
    if suf == ".xlsx":
        try:
            import openpyxl  # type: ignore
        except ImportError:
            sys.exit("解析 .xlsx 需要 openpyxl：pip install openpyxl")
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        return [list(r) for r in wb.active.iter_rows(values_only=True)]
    if suf == ".xls":
        try:
            import xlrd  # type: ignore
        except ImportError:
            sys.exit("解析 .xls 需要 xlrd：pip install xlrd（或在 Excel 中另存为 .xlsx/.csv）")
        sh = xlrd.open_workbook(str(path)).sheet_by_index(0)
        return [sh.row_values(i) for i in range(sh.nrows)]
    raise ValueError(f"不支持的文件类型: {path}")


def find_header_row(rows: list[list]) -> int:
    """导出文件顶部可能有标题/说明行，找到第一行能匹配到 ≥2 个已知列名的作为表头。"""
    for i, row in enumerate(rows[:30]):
        if len(map_headers([str(c) if c is not None else "" for c in row])) >= 2:
            return i
    return 0


def parse_file(path: Path) -> list[dict]:
    rows = read_table(path)
    if not rows:
        return []
    h = find_header_row(rows)
    headers = [str(c).strip() if c is not None else "" for c in rows[h]]
    mapping = map_headers(headers)
    out = []
    for row in rows[h + 1:]:
        if not row or all(c in (None, "") for c in row):
            continue
        rec, extra = {}, {}
        for i, cell in enumerate(row):
            if i >= len(headers):
                continue
            field = mapping.get(i)
            if field:
                rec[field] = to_number(cell) if field in NUMERIC else (str(cell).strip() if cell is not None else None)
            elif headers[i]:
                extra[headers[i]] = cell
        if rec.get("hs_code") and str(rec["hs_code"]).startswith(("合计", "总计")):
            continue
        if extra:
            rec["extra"] = extra
        rec["source_file"] = path.name
        out.append(rec)
    print(f"[parse] {path.name}: 表头第 {h + 1} 行，识别列 {sorted(set(mapping.values()))}，{len(out)} 条")
    unmapped = [hd for i, hd in enumerate(headers) if hd and i not in mapping]
    if unmapped:
        print(f"         未识别的列（保存在 extra 中，可在 HEADER_ALIASES 补充）：{unmapped}")
    return out


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="中国海关统计数据 → JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("probe", help="检测平台是否可直接访问")
    p.add_argument("--out")

    p = sub.add_parser("parse", help="解析从平台手工导出的 CSV/Excel 文件")
    p.add_argument("files", nargs="+")
    p.add_argument("--out")

    p = sub.add_parser("comtrade", help="用 UN Comtrade 获取中国申报的数据（自动化替代）")
    p.add_argument("--partners", default="0")
    p.add_argument("--hs", default="TOTAL")
    p.add_argument("--flows", default="M,X")
    p.add_argument("--periods", required=True)
    p.add_argument("--freq", choices=["A", "M"], default="A")
    p.add_argument("--out")
    args = ap.parse_args()

    if args.cmd == "probe":
        save_json(probe(), args.out, "china_customs_probe.json")
    elif args.cmd == "parse":
        results = []
        for f in args.files:
            results.extend(parse_file(Path(f)))
        save_json({
            "source": "中国海关统计数据在线查询平台 (stats.customs.gov.cn) 手工导出",
            "fetched_at": now_iso(),
            "files": [Path(f).name for f in args.files],
            "units": {"value_cny": "人民币元", "value_usd": "美元"},
            "count": len(results),
            "results": results,
        }, args.out, "china_customs_parsed.json")
    else:
        cmd = [sys.executable, str(BASE_DIR / "comtrade_fetch.py"), "--reporters", "CHN",
               "--partners", args.partners, "--hs", args.hs, "--flows", args.flows,
               "--periods", args.periods, "--freq", args.freq]
        if args.out:
            cmd += ["--out", args.out]
        sys.exit(subprocess.call(cmd))


if __name__ == "__main__":
    main()
