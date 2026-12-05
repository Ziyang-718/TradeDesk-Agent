#!/usr/bin/env python3
"""规则求值参考实现（C 可直接复用/改写）。

- 加载 risk_rules.v0.1.yaml
- context 是嵌套 dict；表达式里的 `a.b.c` 自动解析，缺失返回 None
- 结论优先级：分数映射 < verdict_floors < 硬停；HS-07 只封顶
- 任何表达式异常 → 该信号视为 unknown，记 warning，不计分

用法:
    python demo/rules_eval.py --selftest          # 4 个案例自检（应打印 PASS）
    python demo/rules_eval.py --json ctx.json     # 对任意 context 求值
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

RULES = Path(__file__).resolve().parent / "risk_rules.v0.1.yaml"

RANK = {"proceed": 0, "proceed_with_conditions": 1, "manual_review": 2, "decline": 3}
BY_RANK = {v: k for k, v in RANK.items()}


class NS:
    """点号访问的只读命名空间；缺失返回 None。"""

    __slots__ = ("_d",)

    def __init__(self, d: dict):
        self._d = d or {}

    def __getattr__(self, k: str) -> Any:
        if k.startswith("_"):
            raise AttributeError(k)
        v = self._d.get(k)
        return NS(v) if isinstance(v, dict) else v

    def __repr__(self) -> str:  # pragma: no cover
        return f"NS({self._d})"


SAFE_BUILTINS = {"len": len, "any": any, "all": all, "min": min, "max": max, "abs": abs, "float": float, "int": int}


def eval_expr(expr: str, ctx: dict) -> tuple[bool, str | None]:
    env = {k: (NS(v) if isinstance(v, dict) else v) for k, v in ctx.items()}
    try:
        return bool(eval(expr, {"__builtins__": SAFE_BUILTINS}, env)), None  # noqa: S307 (受限表达式)
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


def evaluate(rules: dict, ctx: dict) -> dict:
    warnings: list[str] = []
    dims = rules["dimensions"]
    weights = rules["weights"]

    # ---- 维度分 ----
    scores: dict[str, float | None] = {}
    detail: dict[str, list[dict]] = {}
    for dim, conf in dims.items():
        hits = []
        evaluable = False
        for sig in conf["signals"]:
            ok, err = eval_expr(sig["when"], ctx)
            if err:
                warnings.append(f"{dim}.{sig['id']}: {err}")
                continue
            if ok:
                hits.append({"id": sig["id"], "points": sig["points"], "explain": sig.get("explain", "")})
            evaluable = True
        scores[dim] = min(100.0, sum(h["points"] for h in hits)) if evaluable else None
        detail[dim] = hits

    present = {d: s for d, s in scores.items() if s is not None}
    total = None
    if present:
        total = round(sum(weights[d] * s for d, s in present.items()) / sum(weights[d] for d in present), 2)

    # ---- 分数 -> 结论 ----
    verdict = "manual_review"
    for step in rules["verdict_map"]:
        if total is not None and total < step["max_exclusive"]:
            verdict = step["verdict"]
            break

    # ---- 底线（最低结论档）----
    floors = []
    for fl in rules.get("verdict_floors", []):
        ok, err = eval_expr(fl["when"], ctx)
        if err:
            warnings.append(f"floor {fl['code']}: {err}")
        elif ok:
            floors.append(fl)
            if RANK[fl["min_verdict"]] > RANK[verdict]:
                verdict = fl["min_verdict"]

    # ---- 硬停 ----
    stops = []
    cap = None
    for hs in rules["hard_stops"]:
        ok, err = eval_expr(hs["when"], ctx)
        if err:
            warnings.append(f"{hs['id']}: {err}")
            continue
        if not ok:
            continue
        stops.append({"rule_id": hs["id"], "severity": hs["severity"], "message": hs["message"]})
        if hs.get("verdict") and RANK[hs["verdict"]] > RANK[verdict]:
            verdict = hs["verdict"]
        if hs.get("cap"):
            cap = min([cap, hs["cap"]] if cap else [hs["cap"]], key=lambda v: RANK[v])
    if cap and RANK[verdict] > RANK[cap]:
        verdict = cap

    # ---- 条件（proceed 不附加限制性条件，避免"放行却要求预付款"的自相矛盾）----
    conds = []
    band = band_of(total)
    ctx2 = dict(ctx, risk_band=band)
    if verdict != "proceed":
        for c in rules.get("conditions", []):
            ok, err = eval_expr(c["when"], ctx2)
            if err:
                warnings.append(f"condition {c['code']}: {err}")
            elif ok:
                conds.append({"code": c["code"], "text": c["text"]})

    return {
        "verdict": verdict,
        "risk_score": total,
        "risk_band": band,
        "dimension_scores": scores,
        "signals": detail,
        "hard_stops": stops,
        "floors": [f["code"] for f in floors],
        "conditions": conds,
        "warnings": warnings,
    }


def band_of(total: float | None) -> str:
    if total is None:
        return "unknown"
    if total < 25:
        return "low"
    if total < 50:
        return "medium"
    if total < 70:
        return "high"
    return "critical"


# ---------------------------------------------------------------- selftest
SELFTEST = {
    "C1_de_distributor": {
        "inquiry": {"amount_usd": 8000, "buyer_country": "DE"},
        "identity": {"lei_found": True, "entity_status": "ACTIVE", "entity_country": "DE",
                     "registry_checked": False, "registry_found": None,
                     "legal_name_domain_similarity": 0.72, "domain_age_days": 4200},
        "compliance": {"sanctions_match_score": 0.05, "country_risk": "low"},
        "contactability": {"has_mx": True, "has_corporate_mx": True, "is_free_email": False,
                           "is_disposable": False, "email_domain_matches_company": True},
        "financial": {"first_deal": True, "payment_terms": "TT", "amount_to_company_band_ratio": 0.4,
                      "bank_name_mismatch": False},
        "market": {"trade_flow_3y": 1, "trend": "flat", "hs_matches_product": True,
                   "requires_inspection": False},
        "missing_evidence": [],
    },
    "C2_fr_retailer": {
        "inquiry": {"amount_usd": 45000, "buyer_country": "FR"},
        "identity": {"lei_found": True, "entity_status": "ACTIVE", "entity_country": "FR",
                     "registry_checked": True, "registry_found": True,
                     "legal_name_domain_similarity": 0.9, "domain_age_days": 3000},
        "compliance": {"sanctions_match_score": 0.02, "country_risk": "low"},
        "contactability": {"has_mx": True, "has_corporate_mx": True, "is_free_email": False,
                           "is_disposable": False, "email_domain_matches_company": True},
        "financial": {"first_deal": True, "payment_terms": "NET30", "amount_to_company_band_ratio": 0.8,
                      "bank_name_mismatch": False},
        "market": {"trade_flow_3y": 1, "trend": "up", "hs_matches_product": True,
                   "requires_inspection": True},
        "missing_evidence": [],
    },
    "C3_new_domain": {
        "inquiry": {"amount_usd": 15000, "buyer_country": "US"},
        "identity": {"lei_found": False, "entity_status": None, "entity_country": None,
                     "registry_checked": True, "registry_found": False,
                     "legal_name_domain_similarity": 0.2, "domain_age_days": 45},
        "compliance": {"sanctions_match_score": 0.1, "country_risk": "low"},
        "contactability": {"has_mx": False, "has_corporate_mx": False, "is_free_email": True,
                           "is_disposable": False, "email_domain_matches_company": False},
        "financial": {"first_deal": True, "payment_terms": "50% deposit", "amount_to_company_band_ratio": 2.0,
                      "bank_name_mismatch": False},
        "market": {"trade_flow_3y": 1, "trend": "flat", "hs_matches_product": True,
                   "requires_inspection": True},
        "missing_evidence": ["company_registry"],
    },
    "C4_sanctions": {
        "inquiry": {"amount_usd": 12000, "buyer_country": "CU"},
        "identity": {"lei_found": False, "entity_status": None, "entity_country": "CU",
                     "registry_checked": False, "registry_found": None,
                     "legal_name_domain_similarity": 0.4, "domain_age_days": 90},
        "compliance": {"sanctions_match_score": 0.96, "country_risk": "high"},
        "contactability": {"has_mx": True, "has_corporate_mx": False, "is_free_email": False,
                           "is_disposable": False, "email_domain_matches_company": False},
        "financial": {"first_deal": True, "payment_terms": "TT", "amount_to_company_band_ratio": 1.0,
                      "bank_name_mismatch": False},
        "market": {"trade_flow_3y": 1, "trend": "down", "hs_matches_product": True,
                   "requires_inspection": False},
        "missing_evidence": [],
    },
}


def selftest() -> int:
    rules = yaml.safe_load(RULES.read_text(encoding="utf-8"))
    expected = rules.get("demo_expectations", {})
    ok = True
    for name, ctx in SELFTEST.items():
        r = evaluate(rules, ctx)
        exp = expected.get(name, {})
        good = True
        if "expected_verdict" in exp and r["verdict"] != exp["expected_verdict"]:
            good = False
        if "expected_hard_stops" in exp:
            got = [h["rule_id"] for h in r["hard_stops"]]
            if not set(exp["expected_hard_stops"]).issubset(set(got)):
                good = False
        if "expected_floors" in exp:
            if not set(exp["expected_floors"]).issubset(set(r["floors"])):
                good = False
        lo, hi = exp.get("expected_score_range", [0, 100])
        if r["risk_score"] is not None and not (lo <= r["risk_score"] <= hi):
            good = False
        ok &= good
        print(f"{'PASS' if good else 'FAIL'} {name}: verdict={r['verdict']} score={r['risk_score']} "
              f"band={r['risk_band']} stops={[h['rule_id'] for h in r['hard_stops']]} "
              f"floors={r['floors']} conds={[c['code'] for c in r['conditions']]}")
        if r["warnings"]:
            print(f"     warnings: {r['warnings']}")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--json", metavar="PATH", help="context JSON 文件")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if args.json:
        rules = yaml.safe_load(RULES.read_text(encoding="utf-8"))
        ctx = json.loads(Path(args.json).read_text(encoding="utf-8"))
        print(json.dumps(evaluate(rules, ctx), ensure_ascii=False, indent=2, default=str))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
