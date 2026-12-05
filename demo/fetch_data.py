#!/usr/bin/env python3
"""预取离线数据 + 初始化 SQLite（演示当天 09:30 跑，约 1-2 分钟）。

用法:
    python demo/fetch_data.py                  # 名单 + 静态表 + 建库
    python demo/fetch_data.py --only ofac      # 只下 OFAC (5.8MB)，最快
    python demo/fetch_data.py --no-download    # 只用已有文件重建库
"""
from __future__ import annotations

import argparse
import csv
import re
import sqlite3
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

OFAC_URL = "https://www.treasury.gov/ofac/downloads/sdn.csv"
OS_URL = "https://data.opensanctions.org/datasets/latest/sanctions/targets.simple.csv"
UA = {"User-Agent": "TradeDeskDemo/0.1 (+dataset-prefetch)"}

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / "demo.db"
DATA = ROOT / "data"
RAW = ROOT / "raw"

PUNCT = re.compile(r"[^\w\s]+", re.UNICODE)


def norm(name: str) -> str:
    """名称归一：小写、去标点、压空白。用于匹配与 FTS。"""
    s = PUNCT.sub(" ", (name or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def download(url: str, dest: Path, min_bytes: int = 1024) -> tuple[int, bool]:
    """返回 (bytes, skipped)。已有且大小合理则跳过。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size >= min_bytes:
        return dest.stat().st_size, True
    tmp = dest.with_suffix(dest.suffix + ".part")
    t0 = time.time()
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as r:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        with open(tmp, "wb") as fh:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
                got += len(chunk)
                if total:
                    pct = got * 100 // total
                    if pct % 10 == 0:
                        print(f"\r  {dest.name}: {got/1e6:.1f}/{total/1e6:.1f} MB ({pct}%)", end="", flush=True)
    tmp.replace(dest)
    print(f"\r  {dest.name}: {got/1e6:.1f} MB in {time.time()-t0:.1f}s" + " " * 20)
    if got < min_bytes:
        raise RuntimeError(f"{dest.name} too small ({got} bytes)")
    return got, False


def init_db(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db)
    conn.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    conn.commit()
    return conn


def load_static(conn: sqlite3.Connection) -> None:
    free = DATA / "free_email_domains.txt"
    disp = DATA / "disposable_domains.txt"
    cr = DATA / "country_risk.csv"
    hs = DATA / "hs_category.csv"

    if free.exists():
        rows = [((ln.strip().lower(),)) for ln in free.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
        conn.executemany("INSERT OR REPLACE INTO free_email_domains(domain) VALUES (?)", rows)
    if disp.exists():
        rows = [((ln.strip().lower(),)) for ln in disp.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
        conn.executemany("INSERT OR REPLACE INTO disposable_domains(domain) VALUES (?)", rows)
    if cr.exists():
        rows = [(r["country"], r["level"], r.get("note")) for r in csv.DictReader(cr.read_text(encoding="utf-8").splitlines())]
        conn.executemany("INSERT OR REPLACE INTO country_risk(country, level, note) VALUES (?,?,?)", rows)
    if hs.exists():
        rows = [(r["hs_prefix"], r["category"], int(r.get("requires_inspection") or 0)) for r in csv.DictReader(hs.read_text(encoding="utf-8").splitlines())]
        conn.executemany("INSERT OR REPLACE INTO hs_category(hs_prefix, category, requires_inspection) VALUES (?,?,?)", rows)
    conn.commit()


def load_ofac(conn: sqlite3.Connection, path: Path) -> int:
    """OFAC sdn.csv 无表头: ent_num, SDN_Name, SDN_Type, Program, ..., Remarks(第12列)。"""
    rows = []
    seen = 0
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as fh:
        for rec in csv.reader(fh):
            if len(rec) < 4:
                continue
            ent_num, name, typ, program = rec[0], rec[1], rec[2], rec[3]
            remarks = rec[11] if len(rec) > 11 else ""
            rows.append(("ofac", ent_num, typ, name, norm(name), "", "", "ofac_sdn"))
            if remarks.strip() and remarks.strip() != "-0- ":
                pass  # 备注不入库，避免体积膨胀；需要时查原始文件
            seen += 1
            if len(rows) >= 5000:
                conn.executemany(
                    "INSERT OR REPLACE INTO sanctions_entity(list_id,entity_id,schema,name,name_norm,aliases,countries,dataset) VALUES (?,?,?,?,?,?,?,?)",
                    rows,
                )
                rows.clear()
    if rows:
        conn.executemany(
            "INSERT OR REPLACE INTO sanctions_entity(list_id,entity_id,schema,name,name_norm,aliases,countries,dataset) VALUES (?,?,?,?,?,?,?,?)",
            rows,
        )
    conn.commit()
    return seen


def load_opensanctions(conn: sqlite3.Connection, path: Path) -> int:
    """targets.simple.csv 有表头: id,schema,name,aliases,..."""
    rows = []
    n = 0
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        for rec in csv.DictReader(fh):
            name = (rec.get("name") or "").strip()
            if not name:
                continue
            aliases = (rec.get("aliases") or "").strip()
            rows.append((
                "os", rec.get("id") or "", rec.get("schema") or "", name,
                norm(name + " " + aliases.replace(";", " ")), aliases[:2000],
                (rec.get("countries") or "")[:200], (rec.get("dataset") or "")[:64],
            ))
            n += 1
            if len(rows) >= 5000:
                conn.executemany(
                    "INSERT OR REPLACE INTO sanctions_entity(list_id,entity_id,schema,name,name_norm,aliases,countries,dataset) VALUES (?,?,?,?,?,?,?,?)",
                    rows,
                )
                rows.clear()
    if rows:
        conn.executemany(
            "INSERT OR REPLACE INTO sanctions_entity(list_id,entity_id,schema,name,name_norm,aliases,countries,dataset) VALUES (?,?,?,?,?,?,?,?)",
            rows,
        )
    conn.commit()
    return n


def rebuild_fts(conn: sqlite3.Connection) -> int:
    conn.execute("DELETE FROM sanctions_fts")
    conn.execute(
        "INSERT INTO sanctions_fts(name, aliases, entity_id, list_id) "
        "SELECT name, COALESCE(aliases,''), entity_id, list_id FROM sanctions_entity"
    )
    conn.commit()
    return conn.execute("SELECT COUNT(*) FROM sanctions_fts").fetchone()[0]


def meta(conn: sqlite3.Connection, name: str, url: str, rows: int, size: int) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO dataset_meta(name,source_url,snapshot_date,rows,bytes) VALUES (?,?,?,?,?)",
        (name, url, date.today().isoformat(), rows, size),
    )
    conn.commit()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--only", choices=["all", "ofac", "opensanctions"], default="all")
    ap.add_argument("--no-download", action="store_true")
    args = ap.parse_args()

    db = Path(args.db)
    RAW.mkdir(parents=True, exist_ok=True)
    print(f"db: {db}")
    conn = init_db(db)
    load_static(conn)
    print("static tables loaded")

    ofac_path = RAW / "ofac_sdn.csv"
    os_path = RAW / "os_sanctions.csv"

    if not args.no_download:
        if args.only in ("all", "ofac"):
            try:
                size, skipped = download(OFAC_URL, ofac_path, 1_000_000)
                print(f"  ofac: {'cached' if skipped else 'downloaded'}")
            except Exception as e:  # noqa: BLE001
                print(f"  ofac download failed: {e}")
        if args.only in ("all", "opensanctions"):
            try:
                size, skipped = download(OS_URL, os_path, 10_000_000)
                print(f"  opensanctions: {'cached' if skipped else 'downloaded'}")
            except Exception as e:  # noqa: BLE001
                print(f"  opensanctions download failed: {e}")

    if ofac_path.exists():
        n = load_ofac(conn, ofac_path)
        meta(conn, "ofac_sdn", OFAC_URL, n, ofac_path.stat().st_size)
        print(f"ofac loaded: {n} rows")
    if os_path.exists():
        n = load_opensanctions(conn, os_path)
        meta(conn, "os_sanctions", OS_URL, n, os_path.stat().st_size)
        print(f"opensanctions loaded: {n} rows")

    total = rebuild_fts(conn)
    print(f"fts rebuilt: {total} rows")
    for row in conn.execute("SELECT list_id, COUNT(*) FROM sanctions_entity GROUP BY list_id"):
        print(f"  {row[0]}: {row[1]}")
    print("done")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
