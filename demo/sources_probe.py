#!/usr/bin/env python3
"""Demo 数据源连通性探测（只用标准库，不联网失败也能给出清晰原因）。

用法:
    python demo/sources_probe.py                  # 探测关键源
    python demo/sources_probe.py --all            # 含可选/已知不稳定源
    python demo/sources_probe.py --json out.json  # 机器可读
    python demo/sources_probe.py --domain foo.com # 快速看域名年龄（挑 C3 用）

退出码: 0 全部关键源可用; 1 有硬依赖失败; 2 仅可选源失败
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

UA = {"User-Agent": "TradeDeskDemo/0.1 (+source-probe)", "Accept": "application/json,text/csv,*/*"}
CTX = ssl.create_default_context()

# 扩展候选（--extended）：B 采集器的备选源，仍全部免 key
EXTENDED = [
    ("sec_edgar", "https://www.sec.gov/files/company_tickers.json", False, "json", "GET", None,
     {"User-Agent": "TradeDeskDemo research contact@example.com"}),
    ("gdelt_media", "https://api.gdeltproject.org/api/v2/doc/doc?query=%22trade%20fraud%22&mode=artlist&format=json&maxrecords=2", False, "json", "GET", None, None),
    ("eu_sanctions", "https://webgate.ec.europa.eu/fsd/fsf/public/files/csvFullSanctionsList_1_1/content?token=dG9rZW4tMjAxNw", False, "csv", "GET", None, None),
    ("un_sanctions", "https://scsanctions.un.org/resources/xml/en/consolidated.xml", False, "text", "GET", None, None),
    ("cloudflare_doh", "https://cloudflare-dns.com/dns-query?name=siemens.com&type=MX", False, "json", "GET", None,
     {"Accept": "application/dns-json"}),
    ("certspotter", "https://api.certspotter.com/v1/issuances?domain=example.com&include_subdomains=true&expand=dns_names", False, "json", "GET", None, None),
]
# name, url, required(硬依赖), expect(json|csv|text), method, body, headers
PROBES = [
    ("gleif", "https://api.gleif.org/api/v1/lei-records?filter%5Bentity.legalName%5D=Siemens&page%5Bsize%5D=1", True, "json", "GET", None, None),
    ("rdap", "https://rdap.org/domain/siemens.com", True, "json", "GET", None, None),
    ("dns_mx", "https://dns.google/resolve?name=siemens.com&type=MX", True, "json", "GET", None, None),
    ("vies", "https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number", True, "json", "POST",
     json.dumps({"countryCode": "DE", "vatNumber": "811128135"}).encode(), {"Content-Type": "application/json"}),
    ("fr_entreprises", "https://recherche-entreprises.api.gouv.fr/search?q=carrefour&per_page=1", True, "json", "GET", None, None),
    ("ofac_sdn", "https://www.treasury.gov/ofac/downloads/sdn.csv", True, "csv", "GET", None, None),
    ("comtrade", "https://comtradeapi.un.org/public/v1/preview/C/A/HS?reporterCode=156&period=2023&partnerCode=0&cmdCode=9405&flowCode=X", True, "json", "GET", None, None),
    ("wayback", "http://web.archive.org/cdx/search/cdx?url=siemens.com&limit=1&output=json", False, "json", "GET", None, None),
    ("openfoodfacts", "https://world.openfoodfacts.org/api/v2/product/3017620422003.json", False, "json", "GET", None, None),
    ("opensanctions", "https://data.opensanctions.org/datasets/latest/sanctions/targets.simple.csv", False, "csv", "HEAD", None, None),
    # 已知不可依赖，默认不测；--all 时用于留证
    ("crtsh", "https://crt.sh/?q=siemens.com&output=json", False, "text", "GET", None, None),
    ("disify", "https://www.disify.com/api/email/test@gmail.com", False, "json", "GET", None, None),
]


def probe(item, timeout=30, retries=2):
    name, url, required, kind, method, body, headers = item
    h = dict(UA)
    h.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    t0 = time.time()
    attempt = 0
    while True:
        attempt += 1
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
                raw = r.read(2_000_000) if kind == "json" else r.read(4000)
                ms = int((time.time() - t0) * 1000)
                status = r.status
                clen = r.headers.get("Content-Length")
                ok = 200 <= status < 300
                detail = ""
                if ok and kind == "json":
                    try:
                        json.loads(raw.decode("utf-8", "replace"))
                        detail = "json ok"
                    except json.JSONDecodeError:
                        # 大响应可能被 read 上限截断，只要前缀合法就认为结构可用
                        if raw.lstrip()[:1] in (b"{", b"["):
                            detail = "json prefix ok (truncated read)"
                        else:
                            ok, detail = False, "not json"
                elif ok and kind == "csv":
                    detail = (raw.split(b"\n", 1)[0][:80] or b"").decode("utf-8", "replace")
                return {
                    "name": name, "required": required, "ok": ok, "status": status, "latency_ms": ms,
                    "bytes": len(raw), "content_length": clen, "detail": detail, "error": None,
                    "attempts": attempt,
                }
        except urllib.error.HTTPError as e:
            retryable = e.code in (429, 500, 502, 503, 504)
            if retryable and attempt <= retries:
                time.sleep(2.0)
                continue
            body_txt = ""
            try:
                body_txt = e.read(200).decode("utf-8", "replace").replace("\n", " ")
            except Exception:
                pass
            return {
                "name": name, "required": required, "ok": False, "status": e.code,
                "latency_ms": int((time.time() - t0) * 1000), "bytes": 0, "content_length": None,
                "detail": "", "error": f"HTTP {e.code} {body_txt[:120]}", "attempts": attempt,
            }
        except Exception as e:  # noqa: BLE001
            if attempt <= retries and isinstance(e, TimeoutError):
                continue
            return {
                "name": name, "required": required, "ok": False, "status": None,
                "latency_ms": int((time.time() - t0) * 1000), "bytes": 0, "content_length": None,
                "detail": "", "error": f"{type(e).__name__}: {e}", "attempts": attempt,
            }


def domain_card(domain: str) -> int:
    """快速看一个域名的年龄/MX，用于挑选 C3（新域名）案例。"""
    print(f"\n== domain: {domain}")
    reg_date, dns_answers = None, []
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://rdap.org/domain/{domain}", headers=UA), timeout=25, context=CTX) as r:
            d = json.loads(r.read().decode())
        for ev in d.get("events", []):
            if ev.get("eventAction") == "registration":
                reg_date = ev["eventDate"]
        print(f"  registration: {reg_date}  status: {d.get('status')}")
    except Exception as e:  # noqa: BLE001
        print(f"  rdap failed: {type(e).__name__}: {e}")
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://dns.google/resolve?name={domain}&type=MX", headers=UA), timeout=20, context=CTX) as r:
            d = json.loads(r.read().decode())
        dns_answers = [a.get("data", "") if isinstance(a, dict) else str(a) for a in d.get("Answer", [])]
        print(f"  MX: {dns_answers or 'NONE'}  (Status={d.get('Status')})")
    except Exception as e:  # noqa: BLE001
        print(f"  dns failed: {type(e).__name__}: {e}")
    if reg_date:
        dt = datetime.fromisoformat(reg_date.replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - dt).days
        flag = "NEW (<180d, 适合 C3)" if age < 180 else "OK"
        print(f"  age_days: {age}  -> {flag}")
        return 0
    return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="包含已知不稳定源")
    ap.add_argument("--extended", action="store_true", help="追加 B 的备选采集源")
    ap.add_argument("--json", metavar="PATH", help="结果写入 JSON")
    ap.add_argument("--domain", metavar="DOMAIN", help="额外探测一个域名")
    ap.add_argument("--timeout", type=int, default=30)
    args = ap.parse_args()

    items = [p for p in PROBES if args.all or p[0] not in ("crtsh", "disify")]
    if args.extended:
        items = items + EXTENDED
    print(f"probe {len(items)} sources @ {datetime.now().astimezone().isoformat(timespec='seconds')}")
    results = []
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(probe, it, args.timeout): it[0] for it in items}
        for f in cf.as_completed(futs):
            results.append(f.result())
    results.sort(key=lambda r: (not r["required"], r["name"]))

    print(f"\n{'source':<16}{'req':<5}{'ok':<4}{'status':<7}{'ms':>7}  detail")
    print("-" * 96)
    for r in results:
        mark = "OK" if r["ok"] else "FAIL"
        req = "yes" if r["required"] else "-"
        extra = r["detail"] if r["ok"] else (r["error"] or "")[:60]
        print(f"{r['name']:<16}{req:<5}{mark:<4}{str(r['status']):<7}{r['latency_ms']:>7}  {extra}")

    if args.json:
        payload = {
            "probed_at": datetime.now(timezone.utc).isoformat(),
            "results": results,
        }
        out = Path(args.json)
        if out.parent and not out.parent.exists():
            out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        print(f"\nwrote {out}")

    if args.domain:
        domain_card(args.domain)

    hard_fail = [r["name"] for r in results if r["required"] and not r["ok"]]
    soft_fail = [r["name"] for r in results if not r["required"] and not r["ok"]]
    print()
    if hard_fail:
        print(f"HARD FAIL: {', '.join(hard_fail)}  -> 检查网络出口/代理，或用 --replay 缓存演示")
        return 1
    if soft_fail:
        print(f"soft fail (可忽略): {', '.join(soft_fail)}")
        return 2
    print("all good")
    return 0


if __name__ == "__main__":
    sys.exit(main())
