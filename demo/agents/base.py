"""Agent 基类（A 维护框架，B/C 实现具体 agent）。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Iterable

try:  # pragma: no cover
    from ..bus import Bus, Task
except ImportError:  # pragma: no cover
    from bus import Bus, Task  # type: ignore


class Agent(ABC):
    """一个 agent = 一个名字 + 一组处理的 task.kind。"""

    name: str = "agent"
    version: str = "0.1.0"
    kinds: tuple[str, ...] = ()

    @abstractmethod
    async def handle(self, task: Task, bus: Bus) -> dict[str, Any]:
        """处理任务并返回结构化结果；抛异常会被 runner 记为失败并按策略重试。"""

    def accepts(self, kind: str) -> bool:
        return kind in self.kinds

    async def on_start(self, bus: Bus) -> None:
        bus.log("agent.started")

    async def on_stop(self, bus: Bus) -> None:
        bus.log("agent.stopped")


def available_kinds(agents: Iterable[Agent]) -> dict[str, Agent]:
    mapping: dict[str, Agent] = {}
    for agent in agents:
        for kind in agent.kinds:
            if kind in mapping:
                raise ValueError(f"task kind {kind!r} registered by both {mapping[kind].name} and {agent.name}")
            mapping[kind] = agent
    return mapping
