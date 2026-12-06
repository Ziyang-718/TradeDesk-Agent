#!/usr/bin/env python3
"""A 的后端 CLI：建库 / 灌案例 / 跑链路 / 查看结果。

用法:
    python -m demo.run --smoke                 # 只跑 1 个案例，验证管道
    python -m demo.run --all                   # 4 个案例全跑
    python -m demo.run --all --fresh           # 新库 + 4 案例
    python -m demo.run --all --json out.json   # 结果写文件
    python -m demo.run --serve                 # 跑完起看板（默认 8000）

脚本模式也可：`python demo/run.py --all`（会自动把 demo/ 加入 sys.path）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):  # 脚本模式
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from agents.reference import reference_agents  # type: ignore
    from seed import EXAMPLE_CASES, load_cases, seed_and_run  # type: ignore
    from sqlite_store import DEFAULT_DB, Store  # type: ignore
else:  # 包模式
    from .agents.reference import reference_agents
    from .seed import EXAMPLE_CASES, load_cases, seed_and_run
    from .sqlite_store import DEFAULT_DB, Store

ROOT = Path(__file__).resolve().parents[1]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TradeDesk demo backend runner")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite 路径（默认 demo/tradedesk.db）")
    parser.add_argument("--cases", type=Path, default=None, help="cases.json（缺省用 cases.example.json）")
    parser.add_argument("--all", action="store_true", help="跑全部案例")
    parser.add_argument("--smoke", action="store_true", help="只跑第一个案例")
    parser.add_argument("--case", action="append", default=None, help="按 case_id 跑（可重复）")
    parser.add_argument("--fresh", action="store_true", help="删除已有库后重建")
    parser.add_argument("--json", type=Path, default=None, help="把 summary 写到该文件")
    parser.add_argument("--serve", action="store_true", help="跑完后启动本地看板")
    parser.add_argument("--port", type=int, default=8000)
    return parser.parse_args(argv)


def select_cases(cases: list[dict], args: argparse.Namespace) -> list[dict]:
    if args.case:
        wanted = set(args.case)
        picked = [case for case in cases if case.get("case_id") in wanted]
        missing = wanted - {case.get("case_id") for case in picked}
        if missing:
            raise SystemExit(f"unknown case_id: {', '.join(sorted(missing))}")
        return picked
    if args.smoke:
        return cases[:1]
    if args.all:
        return cases
    raise SystemExit("必须指定 --all / --smoke / --case <id>")


def _rebuild_datasets(store) -> None:
    """--fresh 时从 demo/raw 重新灌入离线名单与静态表（审计追加不能删，所以整库重建）。"""
    raw = ROOT / "demo" / "raw"
    if not raw.exists():
        return
    try:
        from . import fetch_data  # type: ignore
    except ImportError:  # pragma: no cover
        import fetch_data  # type: ignore
    fetch_data.load_static(store.db)
    ofac = raw / "ofac_sdn.csv"
    os_file = raw / "os_sanctions.csv"
    if ofac.exists():
        fetch_data.meta(store.db, "ofac_sdn", fetch_data.OFAC_URL, fetch_data.load_ofac(store.db, ofac), ofac.stat().st_size)
    if os_file.exists():
        fetch_data.meta(store.db, "os_sanctions", fetch_data.OS_URL,
                        fetch_data.load_opensanctions(store.db, os_file), os_file.stat().st_size)
    fetch_data.rebuild_fts(store.db)

    # 采集器参考数据：把 data_scraping 的 JSON 输出一起恢复
    try:
        from . import ingest as ingest_mod  # type: ignore
    except ImportError:  # pragma: no cover
        import ingest as ingest_mod  # type: ignore
    parsed = 0
    if ingest_mod.DEFAULT_DIR.exists():
        for path in sorted(ingest_mod.DEFAULT_DIR.glob("*.json")):
            try:
                ingest_mod.ingest_file(store, path)
                parsed += 1
            except Exception as error:  # noqa: BLE001
                print(f"skip scrape {path.name}: {error}", file=sys.stderr)
    if parsed:
        print(f"restored {parsed} scrape output file(s)", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    db_path = Path(args.db)
    cases_path = args.cases or EXAMPLE_CASES
    if not args.cases and (ROOT / "demo" / "cases.json").exists():
        cases_path = ROOT / "demo" / "cases.json"
    cases = select_cases(load_cases(cases_path), args)

    if args.fresh and db_path.exists():
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(db_path) + suffix)
            if candidate.exists():
                candidate.unlink()
        print("fresh: database removed (audit ledger is append-only, so rebuild)", file=sys.stderr)

    with Store(db_path) as store:
        if args.fresh:
            _rebuild_datasets(store)
        summary = seed_and_run(store, cases, reference_agents())
        summary["db"] = str(db_path)
        summary["cases"] = [case.get("case_id") for case in cases]
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if args.json:
            Path(args.json).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.serve:
        try:
            from .dashboard_server import DashboardServer
        except ImportError:  # pragma: no cover
            from dashboard_server import DashboardServer  # type: ignore
        with DashboardServer(args.port, db_path) as server:
            print(f"Dashboard http://127.0.0.1:{server.server_port}/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    return 0 if summary["failures"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
