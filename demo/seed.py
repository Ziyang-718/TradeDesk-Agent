"""把 fixture 案例灌进 SQLite 并（可选）跑完整条链路。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:  # pragma: no cover
    from .bus import stable_task_id
    from .contracts import Requirement, validate_case_id
    from .runner import Runner
    from .sqlite_store import Store
except ImportError:  # pragma: no cover
    from bus import stable_task_id  # type: ignore
    from contracts import Requirement, validate_case_id  # type: ignore
    from runner import Runner  # type: ignore
    from sqlite_store import Store  # type: ignore

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = ROOT / "demo" / "cases.json"
EXAMPLE_CASES = ROOT / "demo" / "cases.example.json"


def load_cases(path: str | Path | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path else (DEFAULT_CASES if DEFAULT_CASES.exists() else EXAMPLE_CASES)
    if not target.exists():
        raise FileNotFoundError(f"cases file not found: {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    cases = data.get("cases", data) if isinstance(data, dict) else data
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"no cases in {target}")
    return cases


def seed(store: Store, cases: list[dict[str, Any]], *, run_id: str | None = None,
         kind: str = "demo") -> tuple[str, list[str]]:
    """创建 run + 每个 case 一个 intake 任务，返回 (run_id, task_ids)。"""
    run_id = run_id or store.start_run(
        kind=kind,
        meta={
            "cases": [c.get("case_id") for c in cases],
            "data_mode": "fixture" if any(c.get("mock_evidence") for c in cases) else "live",
        },
    )
    task_ids: list[str] = []
    for case in cases:
        case_id = validate_case_id(case.get("case_id") or "")
        requirement = Requirement.from_dict({**case.get("requirement", {}), "case_id": case_id})
        task_id = store.enqueue(
            run_id,
            kind="intake",
            agent="intake",
            payload={"case": case, "requirement": requirement.to_dict()},
            priority=int(case.get("priority") or 0),
            task_id=stable_task_id(run_id, "intake", case_id),
        )
        task_ids.append(task_id)
    return run_id, task_ids


def seed_and_run(store: Store, cases: list[dict[str, Any]], agents, *,
                 run_id: str | None = None) -> dict[str, Any]:
    run_id, _ = seed(store, cases, run_id=run_id)
    runner = Runner(store, agents)
    summary = runner.run_sync(run_id)
    store.finish_run(run_id, "done" if summary["failures"] == 0 else "partial")
    return summary
