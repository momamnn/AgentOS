"""任务端口的 SQLite 适配器：业务侧不直接 import 本模块。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from purchase_os.tasks.api import (
    accept_job,
    find_job,
    list_jobs,
    query,
    record_outcome,
    save_resume,
)
from purchase_os.tasks.database import DEFAULT_DB, enqueue


class TasksAdapter:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self._db_path = str(db_path or DEFAULT_DB)

    @property
    def default_db(self) -> str:
        return self._db_path

    def query(self, task_id: str) -> dict[str, Any]:
        return query(self._db_path, task_id)

    def find_job(self, task_id: str) -> dict[str, Any]:
        return find_job(self._db_path, task_id)

    def list_jobs(self) -> list[dict[str, Any]]:
        return list_jobs(self._db_path)

    def accept_job(
        self,
        *,
        kind: str,
        material: str,
        idempotency_key: str,
        user_id: str,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        return accept_job(
            self._db_path,
            kind=kind,
            material=material,
            idempotency_key=idempotency_key,
            user_id=user_id,
            body=body,
        )

    def save_resume(self, task_id: str, resume: dict[str, Any]) -> dict[str, Any]:
        return save_resume(self._db_path, task_id, resume)

    def enqueue(self, task_id: str) -> None:
        enqueue(self._db_path, task_id)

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
    ) -> dict[str, Any]:
        return record_outcome(
            str(db_path or self._db_path),
            task_id,
            material,
            status,
            approval,
            record_id,
            reason,
        )
