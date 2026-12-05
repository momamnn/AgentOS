"""采购应用的收单、补证和审批入口。"""

from __future__ import annotations

from typing import Any

from purchase_os.application.requests import purchase_approval, purchase_evidence, purchase_start
from purchase_os.identity import ensure_can_decide, ensure_can_evidence
from purchase_os.persistence.repositories import repositories


async def start_purchase(body: dict[str, Any], user_id: str) -> dict[str, Any]:
    """收下采购并入队。租户和发起人使用登录账号。"""
    request, connector, policy, patch = purchase_start(body)
    request["tenant_id"] = user_id
    request["requester"] = user_id
    policy["tenant_id"] = user_id
    policy["user_roles"] = ["buyer"]
    key = str(
        patch.get("idempotency_key")
        or f"purchase:{request.get('request_id')}:{request.get('material_id')}"
    )
    return repositories().tasks.accept_job(
        kind="purchase",
        material=str(request.get("material_id") or "unknown"),
        idempotency_key=key,
        user_id=user_id,
        body={"request": request, "connector": connector, "policy": policy, "patch": patch},
    )


async def submit_evidence(body: dict[str, Any], user_id: str) -> dict[str, Any]:
    """把补证结论写入任务。只有发起人或 admin 可以提交。"""
    task_id, summaries = purchase_evidence(body)
    waiting = repositories().snapshots.find_waiting_task(task_id, "purchase", user_id)
    ensure_can_evidence(waiting, user_id)
    return repositories().tasks.save_resume(
        task_id,
        {"type": "evidence", "summaries": summaries, "user_id": user_id},
    )


async def submit_purchase_approval(body: dict[str, Any], user_id: str) -> dict[str, Any]:
    """把采购审批结论写入任务。不能审批自己发起的。"""
    patch_id, decision = purchase_approval(body)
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
