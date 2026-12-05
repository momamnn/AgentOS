"""统一持久化入口：任务、快照和助手存储都从这里取。

业务代码不直接构造 ``FileSnapshotStore``、``AssistantStore`` 或任务库；
默认实现延迟加载，测试可通过 ``set_repositories`` 替换整套实现。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from purchase_os.task_ports import TaskPort, set_task_ports, task_ports


class SnapshotRepository(Protocol):
    @property
    def snapshots(self) -> Path: ...

    @property
    def last_run_id(self) -> str | None: ...

    async def put_snapshot(
        self,
        run_id: str,
        state: dict[str, Any],
        *,
        step_id: str | None = None,
        expected_state_version: int | None = None,
    ) -> dict[str, Any]: ...

    async def get_snapshot(self, run_id: str) -> dict[str, Any] | None: ...

    def write_waiting(self, key: str, record: dict[str, Any]) -> Path: ...

    def write_facts(self, task_id: str, payload: dict[str, Any]) -> Path: ...

    def read_facts(self, task_id: str) -> dict[str, Any] | None: ...

    def list_waiting(
        self,
        user_id: str | None = None,
        tenant_id: str | None = None,
    ) -> list[dict[str, Any]]: ...

    def find_waiting_task(
        self,
        task_id: str,
        kind: str,
        user_id: str | None = None,
    ) -> dict[str, Any]: ...

    def read_waiting(self, key: str, user_id: str | None = None) -> dict[str, Any]: ...

    def delete_waiting(self, key: str, tenant_id: str | None = None) -> None: ...


class AssistantRepository(Protocol):
    @property
    def root(self) -> Path: ...

    @property
    def tasks(self) -> dict[str, dict[str, Any]]: ...

    @property
    def idempotency(self) -> dict[str, dict[str, str]]: ...

    def reload(self) -> None: ...

    def get(self, task_id: str) -> dict[str, Any] | None: ...

    def save(self, task: dict[str, Any], *, expected_version: int | None = None) -> None: ...

    def create(
        self,
        identity_payload: dict[str, Any],
        *,
        session_id: str | None = None,
    ) -> dict[str, Any]: ...

    def create_session(
        self,
        identity_payload: dict[str, Any],
        *,
        title: str = "",
    ) -> dict[str, Any]: ...

    def get_session(self, session_id: str) -> dict[str, Any] | None: ...

    def save_session(self, session: dict[str, Any]) -> None: ...

    def visible_sessions(self, user_id: str) -> list[dict[str, Any]]: ...

    def delete(self, task_id: str) -> None: ...

    def reset(self) -> None: ...

    def visible_to(self, user_id: str) -> list[dict[str, Any]]: ...

    def claim_idempotency(
        self,
        key: str,
        text: str,
        task_id: str,
    ) -> dict[str, str] | None: ...

    def find_idempotency(self, key: str, text: str) -> dict[str, str] | None: ...

    def session_lock(self, session_id: str): ...

    def active_task(self, session_id: str) -> dict[str, Any] | None: ...


@dataclass
class Repositories:
    tasks: TaskPort
    snapshots: SnapshotRepository
    assistant: AssistantRepository


_repositories: Repositories | None = None


def repositories() -> Repositories:
    """返回当前持久化实现；默认延迟创建文件/SQLite 版本。"""
    global _repositories
    if _repositories is None:
        from purchase_os.persistence.assistant_store import STORE
        from purchase_os.persistence.file_snapshot import FileSnapshotStore

        _repositories = Repositories(
            tasks=task_ports(),
            snapshots=FileSnapshotStore(),
            assistant=STORE,
        )
    return _repositories


def set_repositories(value: Repositories | None) -> None:
    """替换整套持久化实现；传 None 恢复默认。"""
    global _repositories
    _repositories = value
    set_task_ports(value.tasks if value is not None else None)
