"""Approval request, pause, resume and decision nodes."""

from __future__ import annotations

from time import time
from typing import Any

from purchase_os.identity.approval import issue_approval_token
from purchase_os.procurement.flow import (
    APPROVAL_GRANTED,
    APPROVAL_REJECTED,
    ROUTE_TERMINATED,
    _audit,
    _checkpoint,
    _set_patch,
    _set_task,
    _tool_call,
    _trace,
    new_id,
)

from .evidence import _resume_value


def _approval_request_id(patch_id: str) -> str:
    return f"approval_req:{patch_id}"

def _approval_interrupt_id(patch_id: str) -> str:
    return f"approval:{patch_id}"

async def _update_approval(data: Any, approval_request_id: str, **fields: Any) -> None:
    """按同一次审批号更新记录，不追加第二条。"""
    requests = [dict(item) for item in data.get_state("approval_requests", [])]
    for item in requests:
        if item.get("approval_request_id") == approval_request_id:
            item.update(fields)
            await data.async_set_state("approval_requests", requests, emit=False)
            return
    raise RuntimeError("找不到等待中的审批请求")

async def request_approval(data: Any) -> Any:
    """登记审批并暂停。现场由暂停时的快照保留，恢复值交给下一节点。"""
    await _checkpoint(data, "request_approval", "Waiting for human approval")
    patch = data.get_state("business_patch")
    task = data.get_state("task")
    approval_request_id = _approval_request_id(patch["patch_id"])
    await data.async_append_state(
        "approval_requests",
        {
            "approval_request_id": approval_request_id,
            "patch_id": patch["patch_id"],
            "requester": task["requester"],
            "approver_role": "procurement_manager",
            "status": "requested",
            "reason": "",
            "approval_token": None,
            "requested_at": time(),
            "decided_at": None,
            "decided_by": None,
        },
        emit=False,
    )
    await _tool_call(
        data,
        "oa.approval.request",
        patch["patch_id"],
        "waiting",
        risk_level="medium",
        evidence_refs=patch["evidence_refs"],
    )
    await _trace(data, "request_approval", "waiting_approval")
    await _audit(data, "request_approval", patch["patch_id"], "waiting_approval")
    return await data.async_pause_for(
        type="approval",
        payload={
            "task_id": task["task_id"],
            "patch_id": patch["patch_id"],
            "approval_request_id": approval_request_id,
            "idempotency_key": patch["idempotency_key"],
        },
        resume_to="next",
        interrupt_id=_approval_interrupt_id(patch["patch_id"]),
    )

async def apply_approval(data: Any) -> None:
    """承接恢复值。同一条审批请求只更新一次，然后按结果分流。"""
    decision = _resume_value(data)
    if isinstance(decision, dict) and decision.get("terminated") is True:
        if data.get_state("writeback_result"):
            raise RuntimeError("已经回写的流程不能终止")
        await data.async_emit(ROUTE_TERMINATED, decision)
        return
    if not isinstance(decision, dict) or not isinstance(decision.get("approved"), bool):
        raise ValueError("审批恢复值必须包含 approved 布尔值")
    if not decision.get("approval_id"):
        raise ValueError("审批恢复值必须包含 approval_id")
    patch = data.get_state("business_patch")
    approval_request_id = _approval_request_id(patch["patch_id"])
    if decision["approved"]:
        task = data.get_state("task") or {}
        token = issue_approval_token(
            str(decision["approval_id"]),
            str(patch["patch_id"]),
            str(task.get("tenant_id") or ""),
        )
        await _set_patch(
            data,
            approval_id=decision["approval_id"],
            approval_token=token,
            status="approved",
        )
        await _update_approval(
            data,
            approval_request_id,
            status="approved",
            reason=decision.get("reason", ""),
            approval_token=token,
            decided_at=time(),
            decided_by=str(decision.get("approver") or ""),
        )
        await _set_task(data, status="running")
        outcome = "approved"
        route = APPROVAL_GRANTED
    else:
        await _set_patch(
            data,
            approval_id=decision["approval_id"],
            status="rejected",
        )
        await _update_approval(
            data,
            approval_request_id,
            status="rejected",
            reason=decision.get("reason", ""),
            decided_at=time(),
            decided_by=str(decision.get("approver") or ""),
        )
        await _set_task(data, status="denied")
        outcome = "rejected"
        route = APPROVAL_REJECTED
    await _audit(data, "request_approval", patch["patch_id"], outcome)
    await data.async_emit(route, outcome)
