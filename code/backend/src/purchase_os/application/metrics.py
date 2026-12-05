"""任务冲突指标门面。"""

from __future__ import annotations

from typing import Any

from purchase_os.identity.accounts import role_of
from purchase_os.persistence.task_conflict_metrics import TaskConflictMetrics


def _store() -> TaskConflictMetrics:
    return TaskConflictMetrics()


def record_operation() -> None:
    _store().increment("operations")


def record_retry() -> None:
    _store().increment("retries")


def record_conflict_409() -> None:
    _store().increment("conflicts_409")


def record_final_failure() -> None:
    _store().increment("final_failures")


def conflict_snapshot(user_id: str) -> dict[str, Any]:
    if role_of(user_id) != "admin":
        raise PermissionError("只有管理员可以查看冲突指标")
    return _store().snapshot()


def conflict_alerts(user_id: str, limit: int = 30) -> dict[str, Any]:
    if role_of(user_id) != "admin":
        raise PermissionError("只有管理员可以查看冲突告警")
    return {"items": _store().alerts(limit)}
