"""ERP writeback, compensation and terminal nodes."""

from __future__ import annotations

from time import time
from typing import Any

from purchase_os.connectors.errors import ConnectorError
from purchase_os.observe.tool_audit import append_tool_denial
from purchase_os.procurement.flow import (
    WRITE_COMPENSATE,
    WRITE_RETRY,
    WRITE_SUCCEEDED,
    _audit,
    _checkpoint,
    _connector_call,
    _set_patch,
    _set_task,
    _tool_call,
    _trace,
    _use_saved_trace,
    can_retry,
)


async def write_back_erp(data: Any) -> None:
    """执行一次 ERP 写入。超时回边复用同一个幂等键，冲突不覆盖已有单据。"""
    _use_saved_trace(data)
    patch = data.get_state("business_patch") or {}
    if patch.get("status") == "rejected":
        raise RuntimeError("审批拒绝后不得写 ERP")
    existing = data.get_state("writeback_result", None)
    if isinstance(existing, dict) and existing.get("write_id"):
        await data.async_emit(WRITE_SUCCEEDED, existing)
        return
    idempotency_key = patch.get("idempotency_key")
    remembered = data.get_state("write_idempotency_key", None)
    if remembered is None:
        await data.async_set_state("write_idempotency_key", idempotency_key, emit=False)
    elif remembered != idempotency_key:
        raise RuntimeError("重试必须复用同一个 idempotency_key")
    await _checkpoint(data, "write_back_erp", "Attempted ERP write-back")
    patch = await _set_patch(data, status="writing")
    attempts = data.get_state("writeback_attempts", 0) + 1
    await data.async_set_state("writeback_attempts", attempts, emit=False)
    try:
        result = await _connector_call(
            data.require_resource("connector"),
            "write_back_erp",
            patch,
            tenant_id=str((data.get_state("task") or {}).get("tenant_id") or ""),
        )
    except ConnectorError as exc:
        await data.async_set_state("last_error", str(exc), emit=False)
        await data.async_set_state("last_error_type", exc.error_type, emit=False)
        await data.async_set_state("retryable_error", exc.retryable, emit=False)
        if exc.error_type == "permission_denied":
            await append_tool_denial(
                data,
                task_id=str((data.get_state("task") or {}).get("task_id") or ""),
                principal=str(data.get_state("principal") or ""),
                actor=str((data.get_state("task") or {}).get("requester") or ""),
                tool_id="erp.purchase.write",
                error_type=exc.error_type,
            )
        await _tool_call(
            data,
            "erp.purchase.write",
            patch["idempotency_key"],
            str(exc),
            risk_level=patch["risk_level"],
            status="error",
            evidence_refs=patch["evidence_refs"],
            error_type=exc.error_type,
        )
        await _trace(data, "write_back_erp", "error", exc.error_type)
        await _audit(data, "write_back_erp", patch["patch_id"], exc.error_type)
        if exc.retryable and can_retry(exc.error_type, attempts):
            await data.async_emit(WRITE_RETRY, exc.error_type)
        else:
            await data.async_emit(WRITE_COMPENSATE, exc.error_type)
        return
    await data.async_set_state("writeback_result", {**result, "written_at": time()}, emit=False)
    await data.async_set_state("last_error", "", emit=False)
    await data.async_set_state("retryable_error", False, emit=False)
    await _set_patch(data, status="written")
    await _set_task(data, status="completed")
    await _tool_call(
        data,
        "erp.purchase.write",
        patch["idempotency_key"],
        result["message"],
        risk_level=patch["risk_level"],
        evidence_refs=patch["evidence_refs"],
    )
    await _trace(data, "write_back_erp", "ok")
    await _audit(data, "write_back_erp", patch["patch_id"], "written")
    await data.async_emit(WRITE_SUCCEEDED, result)

async def compensate(data: Any) -> None:
    """补偿只标记人工接管，不自动冲销 ERP。"""
    await _checkpoint(
        data,
        "compensate",
        "Entered human takeover compensation",
        status="compensating",
    )
    patch = await _set_patch(data, status="compensating")
    await data.async_set_state("compensation_state", "human_takeover_required", emit=False)
    error_type = data.get_state("last_error_type")
    await _trace(data, "compensate", "human_takeover_required", error_type)
    await _audit(data, "compensate", patch["patch_id"], "human_takeover_required")
    await _set_task(data, status="failed")
    await _set_patch(data, status="failed")

async def finish_denied(data: Any) -> None:
    """审批拒绝的终点。不得留下 ERP 回写结果。"""
    if data.get_state("writeback_result"):
        raise RuntimeError("审批拒绝后不得继续写 ERP")
    await _checkpoint(data, "finish_denied", "Finished denied task")
    await _trace(data, "finish_denied", "denied")

async def finish_terminated(data: Any) -> None:
    """人工终止。任务记为取消，不调用回写。"""
    if data.get_state("writeback_result"):
        raise RuntimeError("已经回写的流程不能终止")
    await _set_task(data, status="cancelled")
    await data.async_set_state("cancel_reason", "人工终止", emit=False)
    await _checkpoint(data, "finish_terminated", "Cancelled by operator")
    await _trace(data, "finish_terminated", "cancelled")
    task = data.get_state("task") or {}
    patch = data.get_state("business_patch") or {}
    await _audit(
        data,
        "finish_terminated",
        str(patch.get("patch_id") or task.get("task_id") or ""),
        "cancelled",
    )

async def finish_blocked(data: Any) -> None:
    """策略拒绝的终点。保留阻断原因，不写 ERP。"""
    if data.get_state("writeback_result"):
        raise RuntimeError("策略拒绝后不得写 ERP")
    reason = data.get_state("block_reason") or (data.get_state("policy_decision") or {}).get("reason")
    if not reason:
        raise RuntimeError("阻断结束必须保留拒绝原因")
    await data.async_set_state("block_reason", reason, emit=False)
    await _checkpoint(data, "finish_blocked", "Finished blocked task")
    await _trace(data, "finish_blocked", "blocked")
    await _audit(data, "finish_blocked", data.get_state("task")["task_id"], reason)

async def record_audit(data: Any) -> None:
    await _checkpoint(data, "record_audit", "Recorded final audit summary")
    await _trace(data, "record_audit", "ok")
