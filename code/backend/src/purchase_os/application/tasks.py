"""任务查看、归属和终止的应用入口。"""

from __future__ import annotations

from typing import Any

from purchase_os.application.requests import terminate_task
from purchase_os.identity import can_view_decided, ensure_can_cancel
from purchase_os.persistence.repositories import repositories


def owned(user_id: str, task_id: str) -> dict[str, Any]:
    job = repositories().tasks.find_job(task_id)
    waiting = None
    try:
        waiting = repositories().snapshots.find_waiting_task(task_id, str(job["kind"]), user_id)
    except KeyError:
        waiting = None
    if waiting is None and not can_view_decided(user_id, str(job["user_id"]), job.get("decided_by")):
        raise KeyError("任务不存在")
    return job


def waiting_for_cancel(task_id: str, user_id: str) -> dict[str, Any]:
    store = repositories().snapshots
    for kind in ("purchase", "work_order"):
        try:
            return store.find_waiting_task(task_id, kind, user_id)
        except KeyError:
            continue
    raise KeyError("没有等待中的现场")


async def cancel_task(body: dict[str, Any], user_id: str) -> dict[str, Any]:
    """记下终止结论并入队。admin 可取消，其他人只能取消自己的。"""
    task_id = terminate_task(body)
    waiting = waiting_for_cancel(task_id, user_id)
    ensure_can_cancel(waiting, user_id)
    return repositories().tasks.save_resume(
        task_id,
        {"type": "terminated", "user_id": user_id},
    )


def task_view(user_id: str, task_id: str) -> dict[str, Any]:
    owned(user_id, task_id)
    return repositories().tasks.query(task_id)
