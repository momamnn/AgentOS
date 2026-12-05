"""业务侧使用的任务端口。

业务模块只依赖这里的 Protocol；具体 SQLite 实现在 ``tasks.adapters``。
运行时需要替换实现时调用 ``set_task_ports``，默认实现会延迟加载。
"""

from __future__ import annotations

from typing import Any, Protocol


class TaskPort(Protocol):
    @property
    def default_db(self) -> str: ...

    def query(self, task_id: str) -> dict[str, Any]: ...

    def find_job(self, task_id: str) -> dict[str, Any]: ...

    def list_jobs(self) -> list[dict[str, Any]]: ...

    def accept_job(
        self,
        *,
        kind: str,
        material: str,
        idempotency_key: str,
        user_id: str,
        body: dict[str, Any],
    ) -> dict[str, Any]: ...

    def save_resume(self, task_id: str, resume: dict[str, Any]) -> dict[str, Any]: ...

    def enqueue(self, task_id: str) -> None: ...

    def record_outcome(
        self,
        task_id: str,
        material: str,
        status: str,
        approval: str | None = None,
        record_id: str | None = None,
        reason: str | None = None,
        *,
        db_path: str | None = None,
    ) -> dict[str, Any]: ...


_ports: TaskPort | None = None


def set_task_ports(port: TaskPort | None) -> None:
    """由测试或启动装配替换任务实现；传 None 恢复默认。"""
    global _ports
    _ports = port


def task_ports() -> TaskPort:
    """返回当前任务端口；默认延迟创建 SQLite 适配器。"""
    global _ports
    if _ports is None:
        from purchase_os.tasks.adapters import TasksAdapter

        _ports = TasksAdapter()
    return _ports
