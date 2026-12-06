"""Agent 侧的任务总线（B/C 只用这里，不碰 SQL）。

约定：
- 每个 agent 只领取自己的任务：`bus.claim()`（按 agent 名匹配，`any` 为广播）
- 处理成功 `bus.complete(task, result)`；失败 `bus.fail(task, error)`，
  Store 会按 attempts/max_attempts 决定重排队还是置为 dead
- 跨 agent 通知用 `bus.emit()`，写 message 表供看板/排查使用
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

try:  # pragma: no cover
    from .contracts import canonical_json
    from .sqlite_store import Store, new_id
except ImportError:  # pragma: no cover
    from contracts import canonical_json  # type: ignore
    from sqlite_store import Store, new_id  # type: ignore


@dataclass
class Task:
    id: str
    kind: str
    agent: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    run_id: str

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Task":
        return cls(
            id=row["id"],
            kind=row["kind"],
            agent=row["agent"],
            payload=row.get("payload") or {},
            attempts=int(row.get("attempts") or 0),
            max_attempts=int(row.get("max_attempts") or 3),
            run_id=row["run_id"],
        )


class Bus:
    """一个 agent 在一个 run 里的视图。"""

    def __init__(self, store: Store, *, agent: str, run_id: str, lease_seconds: int = 60) -> None:
        self.store = store
        self.agent = agent
        self.run_id = run_id
        self.lease_seconds = lease_seconds

    # 任务
    def claim(self) -> Task | None:
        row = self.store.claim(self.agent, lease_seconds=self.lease_seconds)
        return Task.from_row(row) if row else None

    def complete(self, task: Task, result: dict[str, Any] | None = None) -> None:
        self.store.complete(task.id, result)
        self.store.log_agent(self.run_id, self.agent, "task.done",
                             detail={"task_id": task.id, "kind": task.kind, "result": result or {}})

    def fail(self, task: Task, error: str) -> str:
        state = self.store.fail(task.id, error)
        self.store.log_agent(self.run_id, self.agent, "task.failed", level="error",
                             detail={"task_id": task.id, "kind": task.kind,
                                     "error": error[:500], "next": state,
                                     "attempts": task.attempts})
        return state

    def heartbeat(self, task: Task) -> None:
        self.store.heartbeat(task.id, lease_seconds=self.lease_seconds)

    def enqueue(
        self,
        *,
        kind: str,
        agent: str,
        payload: dict[str, Any] | None = None,
        priority: int = 0,
        task_id: str | None = None,
    ) -> str:
        return self.store.enqueue(self.run_id, kind=kind, agent=agent, payload=payload,
                                  priority=priority, task_id=task_id)

    # 消息 / 日志
    def emit(self, *, to_agent: str, kind: str, payload: dict[str, Any] | None = None,
             correlation_id: str | None = None) -> str:
        return self.store.emit_message(self.run_id, from_agent=self.agent, to_agent=to_agent,
                                       kind=kind, payload=payload,
                                       correlation_id=correlation_id)

    def log(self, event: str, *, detail: dict[str, Any] | None = None, level: str = "info") -> None:
        self.store.log_agent(self.run_id, self.agent, event, level=level, detail=detail)

    # 常用查询
    def inquiry(self, case_id: str) -> dict[str, Any] | None:
        return self.store.get_inquiry(self.run_id, case_id)

    def evidence(self, party_id: str) -> list[dict[str, Any]]:
        return self.store.list_evidence(party_id)


def stable_task_id(run_id: str, kind: str, subject: str) -> str:
    """同一 run 内同一 kind+subject 只入队一次（重放/重试幂等）。"""
    import hashlib
    digest = hashlib.sha256(canonical_json([run_id, kind, subject]).encode()).hexdigest()[:16]
    return f"tsk_{digest}"
