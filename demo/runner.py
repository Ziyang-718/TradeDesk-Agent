"""调度器：单进程把 task 队列跑空（A 维护）。

为什么不是多进程：SQLite 单机 WAL 仍是单写者，demo 先做单一调度器；
多 agent 的协作靠 task/message 表表达，进程模型随时可替换成独立 worker。
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Iterable

try:  # pragma: no cover
    from .agents.base import Agent
    from .bus import Bus, Task
    from .contracts import sha256_hex
    from .sqlite_store import Store
except ImportError:  # pragma: no cover
    from agents.base import Agent  # type: ignore
    from bus import Bus, Task  # type: ignore
    from contracts import sha256_hex  # type: ignore
    from sqlite_store import Store  # type: ignore


class Runner:
    def __init__(
        self,
        store: Store,
        agents: Iterable[Agent],
        *,
        lease_seconds: int = 60,
        poll_seconds: float = 0.02,
        idle_timeout: float = 1.0,
        max_tasks: int = 500,
    ) -> None:
        self.store = store
        self.agents = list(agents)
        self.by_kind = {kind: agent for agent in self.agents for kind in agent.kinds}
        self.lease_seconds = lease_seconds
        self.poll_seconds = poll_seconds
        self.idle_timeout = idle_timeout
        self.max_tasks = max_tasks

    async def run(self, run_id: str) -> dict[str, Any]:
        self.store.reclaim_expired()
        for agent in self.agents:
            await agent.on_start(Bus(self.store, agent=agent.name, run_id=run_id,
                                     lease_seconds=self.lease_seconds))
        processed = 0
        failures = 0
        idle_since: float | None = None
        while processed < self.max_tasks:
            task_row = self.store.claim_any(lease_seconds=self.lease_seconds)
            if task_row is None:
                counts = self.store.task_counts(run_id)
                if counts.get("queued", 0) + counts.get("leased", 0) == 0:
                    if idle_since is None:
                        idle_since = time.monotonic()
                    elif time.monotonic() - idle_since >= self.idle_timeout:
                        break
                await asyncio.sleep(self.poll_seconds)
                continue
            idle_since = None
            task = Task.from_row(task_row)
            agent = self.by_kind.get(task.kind)
            if agent is None:
                self.store.fail(task.id, f"no handler for task kind {task.kind!r}")
                failures += 1
                continue
            bus = Bus(self.store, agent=agent.name, run_id=run_id, lease_seconds=self.lease_seconds)
            started = time.monotonic()
            try:
                result = await agent.handle(task, bus)
            except Exception as error:  # noqa: BLE001 - 单任务失败不应终止整个 run
                bus.fail(task, f"{type(error).__name__}: {error}")
                self.store.record_agent_run(
                    run_id, agent=agent.name, agent_version=agent.version, task_id=task.id,
                    kind=task.kind, status="error", error=f"{type(error).__name__}: {error}"[:500],
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
                failures += 1
            else:
                self.store.record_agent_run(
                    run_id, agent=agent.name, agent_version=agent.version, task_id=task.id,
                    kind=task.kind, status="ok",
                    input_hash=sha256_hex(task.payload or {}),
                    output_hash=sha256_hex(result or {}),
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
                bus.complete(task, result)
            processed += 1
        for agent in self.agents:
            await agent.on_stop(Bus(self.store, agent=agent.name, run_id=run_id,
                                    lease_seconds=self.lease_seconds))
        return {
            "run_id": run_id,
            "processed": processed,
            "failures": failures,
            "tasks": self.store.task_counts(run_id),
            **self.store.verdict_summary(run_id),
        }

    def run_sync(self, run_id: str) -> dict[str, Any]:
        return asyncio.run(self.run(run_id))
