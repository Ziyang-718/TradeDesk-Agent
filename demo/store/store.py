"""Store 组合入口：按领域 mixin 拼装，方法签名与拆分前一致。"""
from __future__ import annotations

from .base import CoreStore
from .decision import DecisionMixin
from .evidence import EvidenceMixin
from .inquiry import InquiryMixin
from .insight import InsightMixin
from .reference import ReferenceMixin
from .tasks import TaskQueueMixin
from .versions import VersionMixin


class Store(
    InquiryMixin,
    EvidenceMixin,
    DecisionMixin,
    TaskQueueMixin,
    VersionMixin,
    InsightMixin,
    ReferenceMixin,
    CoreStore,
):
    """SQLite 单写入口；领域方法见各 mixin。"""


__all__ = ["Store"]
