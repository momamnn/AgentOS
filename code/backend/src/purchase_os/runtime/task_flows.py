"""采购和工单共用的队列步骤。具体业务仍在各自的 service。

每个步骤都带上本次队列使用的任务库路径，记账写回同一个库。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from purchase_os.procurement.service import (
    resume_purchase,
    resume_purchase_evidence,
    run_purchase,
    terminate_purchase,
)
from purchase_os.work_orders.service import resume_work_order, run_work_order, terminate_work_order


Start = Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]]
Resume = Callable[[dict[str, Any], dict[str, Any], str], Awaitable[dict[str, Any]]]
Stop = Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class FlowBinding:
    """一种任务在队列里的三步：开工、按人工结论恢复、终止。"""

    start: Start
    resume: Resume
    stop: Stop


async def _start_purchase(job: dict[str, Any], db_path: str) -> dict[str, Any]:
    body = job["body"]
    return await run_purchase(
        body["request"],
        body.get("connector") or {},
        body["policy"],
        body["patch"],
        user_id=str(job["user_id"]),
        task_id=str(job["task_id"]),
        db_path=db_path,
    )


def _actor(job: dict[str, Any], resume: dict[str, Any] | None = None) -> str:
    """人工结论里的用户才是这次操作的人。开工仍用任务发起人。"""
    if isinstance(resume, dict) and resume.get("user_id"):
        return str(resume["user_id"])
    return str(job["user_id"])


async def _resume_purchase(
    job: dict[str, Any],
    resume: dict[str, Any],
    db_path: str,
) -> dict[str, Any]:
    user_id = _actor(job, resume)
    kind = resume.get("type")
    if kind == "evidence":
        return await resume_purchase_evidence(
            str(job["task_id"]),
            dict(resume.get("summaries") or {}),
            user_id=user_id,
            db_path=db_path,
        )
    if kind == "approval":
        return await resume_purchase(
            str(resume["patch_id"]),
            dict(resume["decision"]),
            user_id=user_id,
            db_path=db_path,
        )
    raise ValueError("无法恢复的任务结论")


async def _stop_purchase(job: dict[str, Any], db_path: str) -> dict[str, Any]:
    return await terminate_purchase(
        str(job["task_id"]),
        user_id=_actor(job, job.get("resume")),
        db_path=db_path,
    )


async def _start_work_order(job: dict[str, Any], db_path: str) -> dict[str, Any]:
    return await run_work_order(
        job["body"]["order"],
        user_id=str(job["user_id"]),
        task_id=str(job["task_id"]),
        db_path=db_path,
    )


async def _resume_work_order(
    job: dict[str, Any],
    resume: dict[str, Any],
    db_path: str,
) -> dict[str, Any]:
    if resume.get("type") != "approval":
        raise ValueError("无法恢复的任务结论")
    return await resume_work_order(
        str(resume["patch_id"]),
        dict(resume["decision"]),
        user_id=_actor(job, resume),
        db_path=db_path,
    )


async def _stop_work_order(job: dict[str, Any], db_path: str) -> dict[str, Any]:
    return await terminate_work_order(
        str(job["task_id"]),
        user_id=_actor(job, job.get("resume")),
        db_path=db_path,
    )


FLOWS: dict[str, FlowBinding] = {
    "purchase": FlowBinding(_start_purchase, _resume_purchase, _stop_purchase),
    "work_order": FlowBinding(_start_work_order, _resume_work_order, _stop_work_order),
}


def flow_for(kind: str) -> FlowBinding:
    """按任务种类取出同一套开工、恢复和终止。"""
    found = FLOWS.get(kind)
    if found is None:
        raise ValueError("未知任务种类")
    return found
