#!/usr/bin/env python3
"""TradeDesk Insight v0.1 —— 读库 → 生成洞察 → 写回库；支持刷新数据、回溯与 playbook 迭代。

设计纪律（参考 skills/skill-forge）：
- 框架优先：playbook 是唯一策略源，代码只执行 playbook；
- 确定性可验收：所有输出都落库，可 SQL 复核；不把"跑成功"当"有效"；
- 自进化必须留真实 Git SHA；提交失败就报错，不伪称已版本化；
- 不可用/不确定的事情显式声明（例如没有 LLM 时只生成确定性洞察）。

命令：
    python skills/tradedesk-insight/scripts/insight.py doctor
    ... snapshot [--json]
    ... refresh --targets trade,sanctions [--dry-run]
    ... generate --scope all [--kinds ...] [--publish] [--dry-run]
    ... publish --run-id <irun_...>
    ... retrospect [--days 30] [--auto-propose]
    ... evolve --proposal <prop_...> [--dry-run]
    ... status
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parents[1]
DEFAULT_PLAYBOOK = SKILL_DIR / "assets" / "playbook.json"
VERSION_FILE = SKILL_DIR / "VERSION"


# --------------------------------------------------------------------- 基础
def find_repo_root(start: Path) -> Path:
    for candidate in [start, *start.parents]:
        if (candidate / "demo" / "sqlite_store.py").exists():
            return candidate
    raise SystemExit("找不到仓库根目录（需要 demo/sqlite_store.py）")


ROOT = find_repo_root(SKILL_DIR)
sys.path.insert(0, str(ROOT))

SHARED_CANDIDATES = (SKILL_DIR.parent / "_shared", SKILL_DIR.parent.parent / "_shared")
SHARED_DIR = next((path for path in SHARED_CANDIDATES if (path / "skill_cli.py").exists()), None)
if SHARED_DIR is None:
    raise SystemExit(
        "缺少 skills/_shared/skill_cli.py；请连同 _shared 一起安装："
        "python skills/install.py install tradedesk-insight"
    )
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

from skill_cli import (  # noqa: E402
    EXIT_ENV,
    EXIT_OK,
    emit,
    module_available,
    setup_stdio,
    skill_version,
    stdout_encoding_state,
    temp_dir_writable,
)


def load_playbook(path: Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else DEFAULT_PLAYBOOK
    if not target.exists():
        raise SystemExit(f"playbook 不存在：{target}")
    return json.loads(target.read_text(encoding="utf-8"))


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def sha256(value: Any) -> str:
    payload = value if isinstance(value, str) else canonical(value)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None = None) -> str:
    return (dt or now_utc()).strftime("%Y-%m-%dT%H:%M:%SZ")


def import_store():
    from demo import sqlite_store  # noqa: PLC0415
    return sqlite_store


def open_store(db: Path):
    sqlite_store = import_store()
    return sqlite_store.Store(db)


def db_path(args) -> Path:
    return Path(args.db) if getattr(args, "db", None) else ROOT / "demo" / "tradedesk.db"


# --------------------------------------------------------------------- doctor
def cmd_doctor(args) -> int:
    db = db_path(args)
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str = "", blocking: bool = True) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail, "blocking": blocking})

    check("python", sys.version_info >= (3, 11), sys.version.split()[0])
    check("repo_root", (ROOT / "demo" / "sqlite_store.py").exists(), str(ROOT))
    encoding_ok, encoding_detail = stdout_encoding_state()
    check("stdout_encoding", encoding_ok, encoding_detail)
    temp_ok, temp_detail = temp_dir_writable()
    check("temp_writable", temp_ok, temp_detail)
    playbook_path = Path(args.playbook) if getattr(args, "playbook", None) else DEFAULT_PLAYBOOK
    check("playbook", playbook_path.exists(), str(playbook_path))
    if playbook_path.exists():
        try:
            json.loads(playbook_path.read_text(encoding="utf-8"))
            check("playbook_json", True, "valid JSON")
        except (OSError, json.JSONDecodeError) as exc:
            check("playbook_json", False, str(exc))
    check("test_runner", module_available("unittest"), "unittest (stdlib)")
    check("pytest", module_available("pytest"), "optional; tests use unittest", blocking=False)
    check("version_file", VERSION_FILE.exists(), str(VERSION_FILE), blocking=False)
    check("db_exists", db.exists(), str(db))
    if db.exists():
        conn = sqlite3.connect(db)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            check("schema_version", version >= 6, f"user_version={version} (need >=6)")
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
            for table in ("insight", "insight_run", "insight_proposal", "retrospective"):
                check(f"table:{table}", table in names)
        finally:
            conn.close()
    check("data_scraping", (ROOT / "data_scraping").exists(), str(ROOT / "data_scraping"), blocking=False)
    git = shutil.which("git")
    check("git", bool(git), git or "not found", blocking=False)
    if git:
        status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                                capture_output=True, text=True)
        dirty = len([line for line in status.stdout.splitlines() if line.strip()])
        check("git_clean", dirty == 0, f"{dirty} changed path(s)", blocking=False)
        author = subprocess.run(["git", "config", "user.email"], cwd=ROOT,
                                capture_output=True, text=True)
        check("git_author", bool(author.stdout.strip()), author.stdout.strip() or "missing", blocking=False)

    blocking_fail = [c for c in checks if c["blocking"] and not c["ok"]]
    warnings = [c for c in checks if not c["blocking"] and not c["ok"]]
    status = "blocked" if blocking_fail else ("ready_with_warnings" if warnings else "ready")
    exit_code = EXIT_ENV if blocking_fail else EXIT_OK

    if getattr(args, "json", False):
        emit({
            "skill": "tradedesk-insight",
            "version": skill_version(SKILL_DIR),
            "status": status,
            "checks": checks,
            "exit_code": exit_code,
        })
        return exit_code

    for c in checks:
        mark = "OK " if c["ok"] else ("FAIL" if c["blocking"] else "WARN")
        print(f"[{mark}] {c['check']:18} {c['detail']}")
    if blocking_fail:
        print(f"\n{len(blocking_fail)} blocking issue(s); fix before running generate/evolve.")
    elif warnings:
        print(f"\nready (with {len(warnings)} warning(s))")
    else:
        print("\nready")
    return exit_code


# ------------------------------------------------------------------- snapshot
def collect_snapshot(db: Path) -> dict[str, Any]:
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        def one(sql: str, params: tuple = ()) -> Any:
            return conn.execute(sql, params).fetchone()[0]

        snapshot = {
            "db": str(db),
            "db_bytes": db.stat().st_size,
            "schema_version": conn.execute("PRAGMA user_version").fetchone()[0],
            "generated_at": iso(),
            "tables": {},
            "reference": {
                "sanctions": [dict(r) for r in conn.execute(
                    "SELECT list_id, COUNT(*) n FROM sanctions_entity GROUP BY list_id")],
                "sanctions_snapshot": [dict(r) for r in conn.execute(
                    "SELECT name, snapshot_date, rows FROM dataset_meta ORDER BY loaded_at DESC LIMIT 5")],
                "trade_flow": [dict(r) for r in conn.execute(
                    "SELECT source, COUNT(*) n FROM trade_flow GROUP BY source")],
            },
            "business": {
                "inquiries": one("SELECT COUNT(*) FROM inquiry"),
                "decisions": one("SELECT COUNT(*) FROM decision"),
                "verdicts": [dict(r) for r in conn.execute(
                    "SELECT verdict, COUNT(*) n FROM decision GROUP BY verdict")],
                "evidence": one("SELECT COUNT(*) FROM evidence"),
                "fixture_evidence": one("SELECT COUNT(*) FROM evidence WHERE is_simulated=1"),
                "citations": one("SELECT COUNT(*) FROM citation"),
                "published_insights": one("SELECT COUNT(*) FROM insight WHERE status='published'"),
            },
        }
        for table in ("inquiry", "evidence", "citation", "decision", "insight", "trade_flow"):
            snapshot["tables"][table] = one(f"SELECT COUNT(*) FROM {table}")
        return snapshot
    finally:
        conn.close()


def cmd_snapshot(args) -> int:
    snapshot = collect_snapshot(db_path(args))
    text = json.dumps(snapshot, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


# -------------------------------------------------------------------- refresh
def run_cmd(cmd: list[str], cwd: Path, dry_run: bool) -> dict[str, Any]:
    printable = " ".join(cmd)
    if dry_run:
        print(f"[dry-run] (cwd={cwd}) {printable}")
        return {"cmd": printable, "dry_run": True, "returncode": 0}
    print(f"[run] (cwd={cwd}) {printable}")
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr[-2000:], file=sys.stderr)
    return {"cmd": printable, "returncode": result.returncode,
            "stdout_tail": result.stdout[-1000:], "stderr_tail": result.stderr[-1000:]}


def cmd_refresh(args) -> int:
    playbook = load_playbook(args.playbook)
    defaults = playbook.get("refresh", {}).get("defaults", {})
    targets = [t.strip() for t in args.targets.split(",") if t.strip()]
    unknown = set(targets) - {"trade", "sanctions"}
    if unknown:
        raise SystemExit(f"unknown refresh target: {sorted(unknown)}")

    workdir = ROOT / "data_scraping"
    py = sys.executable
    commands: list[tuple[list[str], Path]] = []

    if "trade" in targets:
        cfg = defaults.get("trade", {})
        commands.append(([
            py, str(workdir / "comtrade_fetch.py"),
            "--reporters", cfg.get("reporters", "CHN"),
            "--partners", cfg.get("partners", "DE,FR,US,CU"),
            "--hs", cfg.get("hs", "9405,3924,8516"),
            "--flows", cfg.get("flows", "X"),
            "--periods", cfg.get("periods", "2023"),
            "--batch-periods", str(cfg.get("batch_periods", 1)),
        ], workdir))

    if "sanctions" in targets:
        cfg = defaults.get("sanctions", {})
        cmd = [py, str(workdir / "opensanctions_fetch.py"),
               "--mode", cfg.get("mode", "bulk"), "--limit", str(cfg.get("limit", 5000))]
        if cfg.get("countries"):
            cmd += ["--countries", cfg["countries"]]
        commands.append((cmd, workdir))

    if not commands:
        print("no refresh command selected")
        return 1

    results = [run_cmd(cmd, cwd, args.dry_run) for cmd, cwd in commands]
    if args.dry_run:
        print("\n[dry-run] skip ingest and DB writes")
        return 0
    if any(r["returncode"] != 0 for r in results):
        print("采集失败，未执行 ingest（避免把旧数据当新数据）", file=sys.stderr)
        return 1

    ingest = run_cmd([py, "-m", "demo.ingest", "--dir", str(workdir / "data" / "output")],
                     cwd=ROOT, dry_run=False)
    results.append(ingest)

    with open_store(db_path(args)) as store:
        run_id = store.start_run("refresh", meta={"targets": targets, "source": "tradedesk-insight"})
        store.finish_run(run_id, "done" if ingest["returncode"] == 0 else "failed")
        store.audit(run_id, "agent:insight", "data.refreshed", "run", run_id,
                    after={"targets": targets, "commands": [r["cmd"] for r in results]})
    print(json.dumps({"targets": targets, "results": results}, ensure_ascii=False, indent=2))
    return 0 if ingest["returncode"] == 0 else 1


# ------------------------------------------------------------------- insights
def latest_decisions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT i.case_id, d.verdict, d.risk_score, d.risk_band, d.hard_stops_json,
                  d.missing_json, d.evidence_ids_json, d.party_id, d.data_mode, d.created_at
             FROM inquiry i
             JOIN decision d ON d.id = (
                  SELECT d2.id FROM decision d2 WHERE d2.inquiry_id = i.id
                   ORDER BY d2.decision_version DESC, d2.created_at DESC LIMIT 1)"""
    ).fetchall()


def evidence_ids_of(rows: list[sqlite3.Row]) -> list[str]:
    ids: list[str] = []
    for row in rows:
        ids.extend(json.loads(row["evidence_ids_json"] or "[]"))
    return list(dict.fromkeys(ids))


def citations_of(conn: sqlite3.Connection, evidence_ids: list[str]) -> list[str]:
    if not evidence_ids:
        return []
    placeholders = ",".join("?" * len(evidence_ids))
    return [r[0] for r in conn.execute(
        f"SELECT id FROM citation WHERE evidence_id IN ({placeholders})", evidence_ids)]


def build_insights(db: Path, playbook: dict[str, Any], scope: str,
                   kinds: list[str] | None) -> list[dict[str, Any]]:
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        rows = latest_decisions(conn)
        if scope.startswith("case:"):
            case_id = scope.split(":", 1)[1]
            rows = [r for r in rows if r["case_id"] == case_id]
        if not rows:
            return []
        enabled = playbook.get("insight_kinds", {})
        wanted = kinds or [k for k, v in enabled.items() if v.get("enabled", True)]
        results: list[dict[str, Any]] = []
        thresholds = playbook.get("thresholds", {})
        required = playbook.get("required_evidence_kinds", [])

        verdict_counts: dict[str, int] = {}
        for row in rows:
            verdict_counts[row["verdict"]] = verdict_counts.get(row["verdict"], 0) + 1
        total = len(rows)

        if "risk_concentration" in wanted:
            attention = verdict_counts.get("manual_review", 0) + verdict_counts.get("decline", 0)
            rate = attention / total
            severity = "high" if rate >= 0.5 else "medium" if rate >= 0.25 else "info"
            flagged = [r for r in rows if r["verdict"] in {"manual_review", "decline"}]
            evidence_ids = evidence_ids_of(flagged)
            scores = [r["risk_score"] for r in rows if r["risk_score"] is not None]
            metrics = {
                "cases": total, "verdicts": verdict_counts,
                "attention_rate": round(rate, 4),
                "avg_score": round(sum(scores) / len(scores), 2) if scores else None,
                "hard_stops": sorted({h["rule_id"] for r in flagged
                                      for h in json.loads(r["hard_stops_json"] or "[]")}),
            }
            results.append({
                "kind": "risk_concentration",
                "title": f"风险集中度：{attention}/{total} 个案例需要人工介入",
                "summary": (f"{total} 个案例中 {attention} 个落在 manual_review/decline，"
                            f"占比 {rate:.0%}；平均风险分 "
                            f"{metrics['avg_score'] if metrics['avg_score'] is not None else 'n/a'}。"),
                "body_md": ("### 触发原因\n"
                            + ("\n".join(f"- `{h}`" for h in metrics["hard_stops"]) or "- 无硬停")
                            + "\n\n### 建议\n按命中规则排优先级，先处理含 sanctions/新域名信号的案例。"),
                "severity": severity,
                "confidence": 0.9 if total >= thresholds.get("min_decisions_for_insight", 1) else 0.5,
                "evidence_ids": evidence_ids,
                "metrics": metrics,
            })

        if "coverage_gap" in wanted:
            missing_by_kind: dict[str, int] = {}
            per_case: list[dict[str, Any]] = []
            for row in rows:
                missing = json.loads(row["missing_json"] or "[]")
                for item in missing:
                    kind = item.split(":", 1)[-1] if ":" in item else item
                    missing_by_kind[kind] = missing_by_kind.get(kind, 0) + 1
                present = {r["kind"] for r in conn.execute(
                    "SELECT DISTINCT kind FROM evidence WHERE party_id = ?", (row["party_id"],))}
                gaps = [k for k in required if k not in present]
                if gaps:
                    per_case.append({"case": row["case_id"], "missing": gaps})
            fixture = conn.execute("SELECT COUNT(*) FROM evidence WHERE is_simulated=1").fetchone()[0]
            total_evidence = conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] or 1
            coverage = 1 - (len(per_case) / total) if total else 1
            metrics = {
                "cases": total,
                "cases_with_gaps": len(per_case),
                "coverage_ratio": round(coverage, 4),
                "missing_by_kind": missing_by_kind,
                "fixture_ratio": round(fixture / total_evidence, 4),
                "gaps": per_case,
            }
            severity = "high" if coverage < thresholds.get("evidence_coverage_warn", 0.8) else "info"
            evidence_ids = evidence_ids_of(rows)
            results.append({
                "kind": "coverage_gap",
                "title": f"证据覆盖：{total - len(per_case)}/{total} 个案例证据齐全",
                "summary": (f"覆盖率 {coverage:.0%}，缺失类型 {missing_by_kind or '无'}；"
                            f"fixture 证据占比 {metrics['fixture_ratio']:.0%}。"),
                "body_md": ("### 缺口\n"
                            + ("\n".join(f"- {g['case']}: 缺 {', '.join(g['missing'])}"
                                         for g in per_case) or "- 无")
                            + "\n\n### 注意\nfixture 证据不可当作已核验，发布前应标注 data_mode。"),
                "severity": severity,
                "confidence": 0.85,
                "evidence_ids": evidence_ids,
                "metrics": metrics,
            })

        if "market_trend" in wanted:
            rows_tf = conn.execute(
                """SELECT partner, hs_code, period, value, source, currency
                     FROM trade_flow WHERE value IS NOT NULL
                    ORDER BY partner, hs_code, period DESC""").fetchall()
            grouped: dict[tuple[str, str], list[sqlite3.Row]] = {}
            for row in rows_tf:
                grouped.setdefault((row["partner"], row["hs_code"]), []).append(row)
            trends = []
            for (partner, hs), series in grouped.items():
                if len(series) < 2:
                    continue
                latest, prev = series[0], series[1]
                if not prev["value"]:
                    continue
                change = (latest["value"] - prev["value"]) / prev["value"]
                trends.append({"partner": partner, "hs": hs, "latest": latest["value"],
                               "period": latest["period"], "change": round(change, 4),
                               "source": latest["source"], "currency": latest["currency"]})
            trends.sort(key=lambda t: t["change"])
            if trends:
                metrics = {"pairs": len(trends), "top_declines": trends[:3], "top_growth": trends[-3:][::-1]}
                results.append({
                    "kind": "market_trend",
                    "title": f"市场趋势：{len(trends)} 组（国别×HS）有连续两年数据",
                    "summary": "；".join(
                        f"{t['partner']}/{t['hs']} {t['change']:+.0%}" for t in trends[:3]) or "无显著变化",
                    "body_md": "### 下滑\n"
                               + ("\n".join(f"- {t['partner']}/{t['hs']} {t['change']:+.1%} "
                                            f"({t['period']}, {t['currency']})" for t in trends[:3]) or "- 无")
                               + "\n\n### 增长\n"
                               + ("\n".join(f"- {t['partner']}/{t['hs']} {t['change']:+.1%}" for t in trends[-3:][::-1]) or "- 无"),
                    "severity": "medium" if trends[0]["change"] <= -0.2 else "info",
                    "confidence": 0.8,
                    "evidence_ids": [],
                    "metrics": metrics,
                })

        if "ops_health" in wanted:
            stale_days = int(thresholds.get("stale_evidence_days", 90))
            cutoff = iso(now_utc() - timedelta(days=stale_days))
            stale = conn.execute(
                "SELECT COUNT(*) FROM evidence WHERE retrieved_at < ?", (cutoff,)).fetchone()[0]
            errors = conn.execute(
                "SELECT COUNT(*) FROM tool_call WHERE status IN ('error','degraded')").fetchone()[0]
            artifacts = conn.execute("SELECT COUNT(*) FROM artifact").fetchone()[0]
            cache = conn.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
            metrics = {"stale_evidence": stale, "tool_errors": errors,
                       "artifacts": artifacts, "cache_entries": cache,
                       "stale_days": stale_days}
            severity = "medium" if stale or errors else "info"
            results.append({
                "kind": "ops_health",
                "title": f"运行健康：{stale} 条证据超过 {stale_days} 天，{errors} 次工具异常",
                "summary": f"artifact 表 {artifacts} 行，cache {cache} 行；过期证据需复检后再用于决策。",
                "body_md": "### 检查项\n"
                           f"- 过期证据：{stale}\n- 工具失败/降级：{errors}\n"
                           f"- 原始载荷入库：{artifacts}\n- 缓存条目：{cache}",
                "severity": severity,
                "confidence": 0.95,
                "evidence_ids": [],
                "metrics": metrics,
            })

        return results
    finally:
        conn.close()


def cmd_generate(args) -> int:
    playbook = load_playbook(args.playbook)
    db = db_path(args)
    kinds = [k.strip() for k in args.kinds.split(",")] if args.kinds else None
    insights = build_insights(db, playbook, args.scope, kinds)
    playbook_version = str(playbook["version"])
    engine_version = str(playbook.get("engine_version", "1.0.0"))

    if args.dry_run:
        print(json.dumps({"dry_run": True, "insights": insights}, ensure_ascii=False, indent=2))
        return 0
    if not insights:
        print("没有可用数据，0 条洞察")
        return 0

    with open_store(db) as store:
        run_meta = store.run_meta  # 仅用于类型提示
        data_mode = "fixture"
        latest_run = store.db.execute("SELECT meta_json FROM run ORDER BY started_at DESC LIMIT 1").fetchone()
        if latest_run:
            data_mode = json.loads(latest_run["meta_json"]).get("data_mode", "fixture")
        run_id = store.start_insight_run(kind="generate", scope=args.scope,
                                         params={"kinds": kinds or "all"},
                                         playbook_version=playbook_version,
                                         engine_version=engine_version,
                                         data_mode=data_mode)
        created, skipped = 0, 0
        ids: list[str] = []
        for item in insights:
            fingerprint = {"scope": args.scope, "kind": item["kind"], "metrics": item["metrics"]}
            dedupe_key = sha256(fingerprint)[:40]
            evidence_ids = item.get("evidence_ids") or []
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            try:
                citation_ids = citations_of(conn, evidence_ids)
            finally:
                conn.close()
            insight_id, is_new = store.save_insight(
                run_id, kind=item["kind"], title=item["title"], summary=item["summary"],
                dedupe_key=dedupe_key, body_md=item.get("body_md"),
                severity=item.get("severity", "info"), confidence=item.get("confidence"),
                evidence_ids=evidence_ids, citation_ids=citation_ids,
                metrics=item["metrics"], playbook_version=playbook_version,
            )
            ids.append(insight_id)
            if is_new:
                created += 1
                if args.publish:
                    store.publish_insight(insight_id)
            else:
                skipped += 1
        store.finish_insight_run(run_id, status="done",
                                 stats={"created": created, "skipped": skipped,
                                        "published": created if args.publish else 0})
        print(json.dumps({"insight_run_id": run_id, "created": created, "skipped": skipped,
                          "published": created if args.publish else 0,
                          "insights": insights and [i["kind"] for i in insights]},
                         ensure_ascii=False, indent=2))
    return 0


def cmd_publish(args) -> int:
    with open_store(db_path(args)) as store:
        rows = store.db.execute(
            "SELECT id FROM insight WHERE insight_run_id=? AND status='draft'",
            (args.run_id,)).fetchall()
        published = sum(1 for row in rows if store.publish_insight(row["id"]))
    print(json.dumps({"run_id": args.run_id, "published": published}, ensure_ascii=False))
    return 0


# ----------------------------------------------------------------- retrospect
def cmd_retrospect(args) -> int:
    playbook = load_playbook(args.playbook)
    db = db_path(args)
    days = args.days or int(playbook.get("retrospect", {}).get("window_days", 30))
    start = now_utc() - timedelta(days=days)
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        window_rows = conn.execute(
            "SELECT * FROM decision WHERE created_at >= ?", (iso(start),)).fetchall()
        rows = latest_decisions(conn)
        if window_rows:
            case_ids = {r["inquiry_id"] for r in window_rows}
            rows = [r for r in rows if r["case_id"] in {
                q["case_id"] for q in conn.execute("SELECT id, case_id FROM inquiry") if q["id"] in case_ids}]
        total = len(rows)
        verdicts: dict[str, int] = {}
        for row in rows:
            verdicts[row["verdict"]] = verdicts.get(row["verdict"], 0) + 1
        attention = verdicts.get("manual_review", 0) + verdicts.get("decline", 0)
        manual_rate = attention / total if total else 0.0
        fixture = conn.execute("SELECT COUNT(*) FROM evidence WHERE is_simulated=1").fetchone()[0]
        evidence_total = conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] or 1
        fixture_ratio = fixture / evidence_total
        missing_by_kind: dict[str, int] = {}
        for row in rows:
            for item in json.loads(row["missing_json"] or "[]"):
                kind = item.split(":", 1)[-1] if ":" in item else item
                missing_by_kind[kind] = missing_by_kind.get(kind, 0) + 1
        stale_days = int(playbook.get("thresholds", {}).get("stale_evidence_days", 90))
        stale = conn.execute("SELECT COUNT(*) FROM evidence WHERE retrieved_at < ?",
                             (iso(now_utc() - timedelta(days=stale_days)),)).fetchone()[0]
        published = conn.execute("SELECT COUNT(*) FROM insight WHERE status='published'").fetchone()[0]
        metrics = {
            "window_days": days, "cases": total, "verdicts": verdicts,
            "manual_review_rate": round(manual_rate, 4),
            "avg_score": round(sum(r["risk_score"] for r in rows if r["risk_score"] is not None)
                               / max(1, sum(1 for r in rows if r["risk_score"] is not None)), 2),
            "fixture_ratio": round(fixture_ratio, 4),
            "missing_by_kind": missing_by_kind,
            "stale_evidence": stale,
            "published_insights": published,
        }
        findings: list[dict[str, Any]] = []
        thresholds = playbook.get("thresholds", {})
        if total >= playbook.get("retrospect", {}).get("min_sample", 2):
            if missing_by_kind:
                findings.append({"id": "coverage_gap", "severity": "high",
                                 "detail": f"证据缺失类型：{missing_by_kind}"})
            if manual_rate > thresholds.get("manual_review_rate_warn", 0.35):
                findings.append({"id": "manual_review_high", "severity": "medium",
                                 "detail": f"人工介入率 {manual_rate:.0%} 超过阈值"})
            if fixture_ratio > thresholds.get("fixture_ratio_warn", 0.5):
                findings.append({"id": "fixture_dominant", "severity": "high",
                                 "detail": f"fixture 证据占比 {fixture_ratio:.0%}"})
            if stale:
                findings.append({"id": "stale_evidence", "severity": "medium",
                                 "detail": f"{stale} 条证据超过 {stale_days} 天"})
    finally:
        conn.close()

    with open_store(db) as store:
        retrospective_id = store.save_retrospective(
            scope=args.scope, window_start=iso(start), window_end=iso(),
            metrics=metrics, findings=findings)
        proposals: list[dict[str, Any]] = []
        if args.auto_propose:
            if "missing_by_kind" in metrics and metrics["missing_by_kind"]:
                patch = {"required_evidence_kinds": sorted(set(
                    playbook.get("required_evidence_kinds", [])) | set(metrics["missing_by_kind"]))}
                proposals.append({"target_kind": "playbook", "target_name": "required_evidence_kinds",
                                  "patch": patch,
                                  "rationale": f"历史上缺失 {list(metrics['missing_by_kind'])}，加入必填"})
            if metrics["fixture_ratio"] > thresholds.get("fixture_ratio_warn", 0.5):
                patch = {"data_policy": {"require_live_for_publish": True}}
                proposals.append({"target_kind": "playbook", "target_name": "data_policy",
                                  "patch": patch,
                                  "rationale": "fixture 占比过高，发布前要求 live 数据"})
            if metrics["stale_evidence"]:
                patch = {"thresholds": {"stale_evidence_days": max(30, stale_days // 2)}}
                proposals.append({"target_kind": "playbook", "target_name": "stale_evidence_days",
                                  "patch": patch, "rationale": "证据过期，缩短复检周期"})
            for item in proposals:
                proposal_id = store.save_proposal(
                    retrospective_id=retrospective_id, target_kind=item["target_kind"],
                    target_name=item["target_name"],
                    current_version=str(playbook.get("version")), patch=item["patch"],
                    rationale=item["rationale"])
                item["proposal_id"] = proposal_id
        print(json.dumps({"retrospective_id": retrospective_id, "metrics": metrics,
                          "findings": findings, "proposals": proposals},
                         ensure_ascii=False, indent=2))
    return 0


# --------------------------------------------------------------------- evolve
def git(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *cmd], cwd=ROOT, capture_output=True, text=True)


def bump_version(version: str, kind: str = "patch") -> str:
    major, minor, patch = (int(x) for x in version.split("."))
    if kind == "major":
        return f"{major + 1}.0.0"
    if kind == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def deep_merge(base: dict, patch: dict) -> dict:
    result = json.loads(json.dumps(base))
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def cmd_evolve(args) -> int:
    db = db_path(args)
    with open_store(db) as store:
        row = store.db.execute("SELECT * FROM insight_proposal WHERE id=?", (args.proposal,)).fetchone()
        if not row:
            print(f"proposal 不存在：{args.proposal}", file=sys.stderr)
            return 1
        if row["status"] not in ("proposed", "accepted"):
            print(f"proposal 状态为 {row['status']}，不能应用", file=sys.stderr)
            return 1
        if row["target_kind"] != "playbook":
            print(f"target_kind={row['target_kind']} 需要人工处理（v0.1 只自动应用 playbook 补丁）",
                  file=sys.stderr)
            return 1
        patch = json.loads(row["proposed_patch_json"])

    playbook_path = DEFAULT_PLAYBOOK
    playbook = load_playbook(playbook_path)
    new_version = bump_version(str(playbook["version"]), "patch")
    updated = deep_merge(playbook, patch)
    updated["version"] = new_version
    engine_hash = sha256((SKILL_DIR / "scripts" / "insight.py").read_text(encoding="utf-8"))[:12]
    updated["engine_version"] = engine_hash

    plan = {"proposal": args.proposal, "target": row["target_name"],
            "from_version": playbook["version"], "to_version": new_version,
            "patch": patch, "playbook": str(playbook_path)}
    if args.dry_run:
        print(json.dumps({"dry_run": True, **plan}, ensure_ascii=False, indent=2))
        return 0

    if not shutil.which("git"):
        print("git 不可用，拒绝应用（不能留下可追溯的版本）", file=sys.stderr)
        return 1
    status = git(["status", "--porcelain", "--", "skills/tradedesk-insight"])
    if status.stdout.strip():
        print("skill 目录存在未提交改动，先提交再 evolve：\n" + status.stdout, file=sys.stderr)
        return 1

    archive = SKILL_DIR / "assets" / "archive"
    archive.mkdir(parents=True, exist_ok=True)
    shutil.copy2(playbook_path, archive / f"playbook.v{playbook['version']}.json")
    playbook_path.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    check_cmd = updated.get("evolution", {}).get("check", "python -m pytest skills/tradedesk-insight/tests -q")
    print(f"[check] {check_cmd}")
    check = subprocess.run(check_cmd, cwd=ROOT, shell=True, capture_output=True, text=True)
    if check.returncode != 0:
        playbook_path.write_text(json.dumps(playbook, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("回归测试失败，已回滚 playbook；proposal 保持 proposed", file=sys.stderr)
        print(check.stdout[-2000:], file=sys.stderr)
        return 1

    with open_store(db) as store:
        component_id = store.register_component(
            kind="playbook", name="tradedesk-insight", version=new_version,
            content_hash=sha256(json.dumps(updated, ensure_ascii=False, sort_keys=True)),
            config=updated, notes=f"evolved from {playbook['version']} via {args.proposal}")
        VERSION_FILE.write_text(new_version + "\n", encoding="utf-8")
        changelog = SKILL_DIR / "CHANGELOG.md"
        entry = (f"\n## [{new_version}] - {iso()}\n\n"
                 f"- evolve: {row['target_name']} ← {args.proposal}\n"
                 f"- patch: `{canonical(patch)}`\n- rationale: {row['rationale']}\n")
        changelog.write_text(changelog.read_text(encoding="utf-8").rstrip() + "\n" + entry, encoding="utf-8")

    paths = ["skills/tradedesk-insight/assets", "skills/tradedesk-insight/VERSION",
             "skills/tradedesk-insight/CHANGELOG.md"]
    git(["add", "--", *paths])
    staged = git(["diff", "--cached", "--name-only"])
    if not staged.stdout.strip():
        print("没有可提交的变更（可能 patch 无实际变化）", file=sys.stderr)
        return 1
    message = args.message or f"evolve(tradedesk-insight): {row['target_name']} -> v{new_version}"
    commit = git(["commit", "-m", message, "--only", "--", *paths])
    if commit.returncode != 0:
        print("git commit 失败：\n" + commit.stderr, file=sys.stderr)
        return 1
    sha = git(["rev-parse", "HEAD"]).stdout.strip()
    with open_store(db) as store:
        store.mark_proposal(args.proposal, status="applied",
                            applied_component_id=component_id, applied_commit=sha)
    print(json.dumps({"applied": args.proposal, "version": new_version,
                      "commit": sha, "component_id": component_id}, ensure_ascii=False, indent=2))
    return 0


# --------------------------------------------------------------------- status
def cmd_status(args) -> int:
    db = db_path(args)
    with open_store(db) as store:
        runs = [dict(r) for r in store.db.execute(
            "SELECT id, kind, scope, status, playbook_version, started_at, finished_at "
            "FROM insight_run ORDER BY started_at DESC LIMIT 5")]
        insights = [dict(r) for r in store.db.execute(
            "SELECT id, kind, severity, status, version, title FROM insight "
            "ORDER BY created_at DESC LIMIT 10")]
        proposals = [dict(r) for r in store.db.execute(
            "SELECT id, target_name, status, rationale FROM insight_proposal "
            "ORDER BY created_at DESC LIMIT 10")]
    print(json.dumps({"runs": runs, "insights": insights, "proposals": proposals},
                     ensure_ascii=False, indent=2))
    return 0


# ----------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    setup_stdio()
    parser = argparse.ArgumentParser(description="TradeDesk Insight v0.1")
    parser.add_argument("--db", help="SQLite 路径（默认 demo/tradedesk.db）")
    parser.add_argument("--playbook", help="playbook JSON 路径")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor", help="环境与库检查")
    p.add_argument("--json", action="store_true", help="机器可读输出")

    p = sub.add_parser("snapshot", help="导出数据快照（只读）")
    p.add_argument("--out")

    p = sub.add_parser("refresh", help="调用爬虫刷新数据并 ingest")
    p.add_argument("--targets", default="trade,sanctions")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("generate", help="生成洞察并写库")
    p.add_argument("--scope", default="all")
    p.add_argument("--kinds")
    p.add_argument("--publish", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("publish", help="发布某次运行的草稿")
    p.add_argument("--run-id", required=True)

    p = sub.add_parser("retrospect", help="回溯历史并产出提案")
    p.add_argument("--scope", default="all")
    p.add_argument("--days", type=int)
    p.add_argument("--auto-propose", action="store_true")

    p = sub.add_parser("evolve", help="应用 proposal 并 git 提交")
    p.add_argument("--proposal", required=True)
    p.add_argument("--message")
    p.add_argument("--dry-run", action="store_true")

    sub.add_parser("status", help="查看最近运行/洞察/提案")

    args = parser.parse_args(argv)
    handlers = {
        "doctor": cmd_doctor, "snapshot": cmd_snapshot, "refresh": cmd_refresh,
        "generate": cmd_generate, "publish": cmd_publish, "retrospect": cmd_retrospect,
        "evolve": cmd_evolve, "status": cmd_status,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
