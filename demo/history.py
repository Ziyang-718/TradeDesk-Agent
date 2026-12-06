#!/usr/bin/env python3
"""版本与引用检索 CLI：回答"这个结论是哪版规则/采集器算出来的、引用了哪段原文"。

用法:
    python -m demo.history --case C1_de_distributor
    python -m demo.history --case C1 --citations
    python -m demo.history --components
    python -m demo.history --migrations
    python -m demo.history --matches --case C4_sanctions
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

try:  # pragma: no cover
    from .sqlite_store import DEFAULT_DB, Store
except ImportError:  # pragma: no cover
    from sqlite_store import DEFAULT_DB, Store  # type: ignore


def show_case(store: Store, case_id: str, *, citations: bool, matches: bool) -> None:
    run = store.db.execute(
        "SELECT id FROM run ORDER BY started_at DESC LIMIT 1").fetchone()
    if not run:
        print("还没有任何 run，先跑 python -m demo.run --all")
        return
    inquiry = store.get_inquiry(run["id"], case_id)
    if not inquiry:
        print(f"找不到 case {case_id}")
        return
    print(f"== {case_id} 决策历史 ==")
    for row in store.decision_history(inquiry["id"]):
        print(f"  v{row['decision_version']}  {row['verdict']:24} score={row['risk_score']} "
              f"rules={row['rules_version']} engine={row['engine_version']}")
        print(f"      data_mode={row['data_mode']}  supersedes={row['supersedes_decision_id']}")
        print(f"      snapshot={row['evidence_snapshot_id']}")
        print(f"      reason={row['change_reason']}")
    decision = store.latest_decision(inquiry["id"])
    if not decision:
        return
    if citations:
        print("\n== 证据与引用 ==")
        for prov in store.evidence_provenance(decision["party_id"]):
            print(f"  [{prov['kind']}] {prov['subject']}  tool={prov['tool']}@{prov['tool_version']}")
            print(f"      source={prov['source']}  simulated={prov['is_simulated']}  "
                  f"citations={prov['citations']}")
            for citation in store.citations_for(prov["id"]):
                print(f"      · {citation['kind']}: {citation['source_uri']}")
                print(f"        quote: {(citation['quote'] or '')[:100]}")
                print(f"        locator: {citation['locator_json']}")
    if matches:
        print("\n== 实体匹配候选 ==")
        rows = store.db.execute(
            "SELECT * FROM match_candidate WHERE party_id=? ORDER BY created_at",
            (decision["party_id"],),
        ).fetchall()
        for row in rows:
            print(f"  query={row['query']!r} decision={row['decision']} threshold={row['threshold']}")
            for cand in json.loads(row["candidates_json"])[:3]:
                print(f"      {cand.get('score')}  {cand.get('list_id')}  {cand.get('name')}")


def show_components(store: Store) -> None:
    print("== 当前生效的组件版本 ==")
    for row in store.db.execute("SELECT * FROM v_component_current ORDER BY kind, name"):
        print(f"  {row['kind']:10} {row['name']:16} {row['version']:22} "
              f"hash={row['content_hash'][:12]} since={row['effective_from']}")


def show_migrations(store: Store) -> None:
    print("== schema 迁移台账 ==")
    for row in store.schema_migrations():
        print(f"  v{row['version']}  {row['name']:32} {row['applied_at']}  by {row['applied_by']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="版本/引用/匹配检索")
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--case", help="case_id")
    ap.add_argument("--citations", action="store_true", help="展开证据引用")
    ap.add_argument("--matches", action="store_true", help="展开实体匹配候选")
    ap.add_argument("--components", action="store_true", help="列出组件版本")
    ap.add_argument("--migrations", action="store_true", help="列出迁移台账")
    args = ap.parse_args(argv)

    with Store(args.db) as store:
        if args.components:
            show_components(store)
        if args.migrations:
            show_migrations(store)
        if args.case:
            show_case(store, args.case, citations=args.citations or True, matches=args.matches)
        if not (args.components or args.migrations or args.case):
            ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
