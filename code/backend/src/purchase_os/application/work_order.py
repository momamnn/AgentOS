"""工单应用的收单和确认入口。"""

from __future__ import annotations

from typing import Any

from purchase_os.application.requests import work_order_approval, work_order_start
from purchase_os.identity import ensure_can_decide
from purchase_os.persistence.repositories import repositories


async def start_work_order(body: dict[str, Any], user_id: str) -> dict[str, Any]:
    """收下工单并入队。租户和发起人使用登录账号。"""
    order = work_order_start(body)
    order["tenant_id"] = user_id
    order["requester"] = user_id
    key = str(
        order.get("idempotency_key")
        or f"work-order:{order.get('equipment_id')}:{order.get('fault_description')}"
    )
    return repositories().tasks.accept_job(
        kind="work_order",
        material=str(order.get("equipment_id") or "unknown-equipment"),
        idempotency_key=key,
        user_id=user_id,
        body={"order": order},
    )


async def submit_work_order_approval(body: dict[str, Any], user_id: str) -> dict[str, Any]:
    """把工单确认结论写入任务。不能确认自己发起的。"""
    patch_id, decision = work_order_approval(body)
    waiting = repositories().snapshots.read_waiting(patch_id, user_id=user_id)
    ensure_can_decide(waiting, user_id)
    task_id = str(waiting.get("task_id") or "")
    if not task_id:
        raise ValueError("等待现场没有任务号")
    decision["approver"] = user_id
    return repositories().tasks.save_resume(
        task_id,
        {"type": "approval", "patch_id": patch_id, "decision": decision, "user_id": user_id},
    )
