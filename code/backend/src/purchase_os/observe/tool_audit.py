"""跨业务共用的工具调用记录。"""

from __future__ import annotations

from typing import Any
from uuid import uuid4


def build_tool_call(
    *,
    task_id: str,
    tool_id: str,
    input_summary: str,
    principal: str = "",
    output_summary: str = "",
    decision_facts: dict[str, Any] | None = None,
    risk_level: str = "low",
    status: str = "ok",
    evidence_refs: list[dict[str, Any]] | None = None,
    error_type: str | None = None,
) -> dict[str, Any]:
    """生成统一形状的 ToolCall 记录。"""
    return {
        "tool_call_id": f"tool_call_{uuid4().hex[:12]}",
        "task_id": str(task_id or ""),
        "principal": str(principal or ""),
        "tool_id": str(tool_id or ""),
        "input_summary": str(input_summary or ""),
        "output_summary": str(output_summary or ""),
        "decision_facts": dict(decision_facts or {}),
        "risk_level": str(risk_level or "low"),
        "status": str(status or "ok"),
        "evidence_refs": list(evidence_refs or []),
        "error_type": error_type,
    }


def build_tool_denial(
    *,
    task_id: str,
    tool_id: str,
    principal: str,
    actor: str = "",
    error_type: str = "permission_denied",
) -> dict[str, Any]:
    """生成一条明确的工具拒绝审计事件。"""
    return {
        "event_id": f"audit_{uuid4().hex[:12]}",
        "task_id": str(task_id or ""),
        "actor": str(actor or ""),
        "principal": str(principal or ""),
        "action": "tool.deny",
        "resource": str(tool_id or ""),
        "decision": str(error_type or "permission_denied"),
    }


async def record_tool_call(
    data: Any,
    *,
    task_id: str,
    tool_id: str,
    input_summary: str,
    principal: str = "",
    output_summary: str = "",
    decision_facts: dict[str, Any] | None = None,
    risk_level: str = "low",
    status: str = "ok",
    evidence_refs: list[dict[str, Any]] | None = None,
    error_type: str | None = None,
) -> dict[str, Any]:
    """把一条工具调用追加到流程状态。"""
    record = build_tool_call(
        task_id=task_id,
        tool_id=tool_id,
        input_summary=input_summary,
        principal=principal,
        output_summary=output_summary,
        decision_facts=decision_facts,
        risk_level=risk_level,
        status=status,
        evidence_refs=evidence_refs,
        error_type=error_type,
    )
    await data.async_append_state("tool_calls", record, emit=False)
    return record


async def append_tool_denial(
    data: Any,
    *,
    task_id: str,
    tool_id: str,
    principal: str,
    actor: str = "",
    error_type: str = "permission_denied",
) -> dict[str, Any]:
    """只追加工具拒绝审计事件。"""
    event = build_tool_denial(
        task_id=task_id,
        tool_id=tool_id,
        principal=principal,
        actor=actor,
        error_type=error_type,
    )
    await data.async_append_state("audit_events", event, emit=False)
    return event


async def record_tool_denial(
    data: Any,
    *,
    task_id: str,
    tool_id: str,
    input_summary: str,
    principal: str,
    actor: str = "",
    risk_level: str = "low",
    error_type: str = "permission_denied",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """记录失败工具调用，并追加明确的拒绝审计事件。"""
    call = await record_tool_call(
        data,
        task_id=task_id,
        principal=principal,
        tool_id=tool_id,
        input_summary=input_summary,
        risk_level=risk_level,
        status="error",
        error_type=error_type,
    )
    event = await append_tool_denial(
        data,
        task_id=task_id,
        tool_id=tool_id,
        principal=principal,
        actor=actor,
        error_type=error_type,
    )
    return call, event


async def record_tool_calls(data: Any, records: list[dict[str, Any]]) -> None:
    """同一节点批量追加，保持调用顺序。"""
    if not records:
        return
    current = list(data.get_state("tool_calls") or [])
    current.extend(records)
    await data.async_set_state("tool_calls", current, emit=False)
