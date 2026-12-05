"""采购异常处理的 TriggerFlow。证据不足先补证，策略拒绝单独阻断。"""

from __future__ import annotations

import inspect
from copy import deepcopy
from dataclasses import dataclass
from time import time
from typing import Any
from uuid import uuid4

from agently import TriggerFlow

from purchase_os.application.dependencies import business_ports
from purchase_os.application.ports import SnapshotRepository
from purchase_os.identity.permissions import SERVICE_PRINCIPAL

from purchase_os.observe.otel_observability import (
    activate_traceparent,
    begin_task_trace,
    current_traceparent,
    record_task_node,
)
from purchase_os.observe.tool_audit import (
    append_tool_denial,
    build_tool_call,
    record_tool_call,
    record_tool_calls,
    record_tool_denial,
)
from purchase_os.procurement.evidence_summary import summarize_evidence_materials

from purchase_os.connectors.errors import ConnectorError
from .policy import evaluate_patch_policy
from purchase_os.contract.risk import risk_level as unit_price_risk_level


# 超时最多尝试 2 次。第 2 次仍超时就进入补偿，不再在节点内部循环。
MAX_WRITE_ATTEMPTS = 2
RETRYABLE_ERRORS = ("timeout",)

ROUTE_DENIED = "RouteDenied"
ROUTE_BLOCKED = "RouteBlocked"
ROUTE_APPROVAL = "RouteApproval"
ROUTE_WRITE = "RouteWrite"
APPROVAL_REJECTED = "ApprovalRejected"
APPROVAL_GRANTED = "ApprovalGranted"
EVIDENCE_MISSING = "EvidenceMissing"
EVIDENCE_READY = "EvidenceReady"
ROUTE_TERMINATED = "RouteTerminated"
WRITE_SUCCEEDED = "WriteSucceeded"
WRITE_RETRY = "WriteRetry"
WRITE_COMPENSATE = "WriteCompensate"
REQUIRED_EVIDENCE_SOURCES = (
    "erp_inventory",
    "contract_repository",
    "budget_service",
    "supplier_risk",
)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


@dataclass
class PurchaseSession:
    """一次采购执行，以及它用来保留现场的快照和连接器。"""

    execution: Any
    connector: Any
    snapshot_store: SnapshotRepository


def can_retry(error_type: str | None, attempts: int) -> bool:
    return error_type in RETRYABLE_ERRORS and attempts < MAX_WRITE_ATTEMPTS


def _use_saved_trace(data: Any) -> None:
    """暂停恢复后，先把快照里的 traceparent 放回当前上下文。"""
    activate_traceparent(str(data.get_state("traceparent") or ""))


async def _connector_call(connector: Any, method_name: str, *args: Any, **kwargs: Any) -> Any:
    """同步桩和 MCP 连接器都能调用。调用前带上当前任务轨迹。"""
    parent = current_traceparent()
    if parent and hasattr(connector, "bind_traceparent"):
        connector.bind_traceparent(parent)
    outcome = getattr(connector, method_name)(*args, **kwargs)
    if inspect.isawaitable(outcome):
        return await outcome
    return outcome


async def _read_tool(
    data: Any,
    connector: Any,
    tool_id: str,
    input_summary: str,
    method_name: str,
    *args: Any,
    **kwargs: Any,
) -> Any:
    """读工具调用；权限拒绝时记录 ToolCall 和拒绝审计。"""
    try:
        return await _connector_call(connector, method_name, *args, **kwargs)
    except ConnectorError as exc:
        if exc.error_type == "permission_denied":
            task_id = str((data.get_state("task") or {}).get("task_id") or "")
            await record_tool_denial(
                data,
                task_id=task_id,
                principal=str(data.get_state("principal") or ""),
                actor=str((data.get_state("task") or {}).get("requester") or ""),
                tool_id=tool_id,
                input_summary=input_summary,
            )
        raise


def _initial_bundle(data: Any) -> dict[str, Any]:
    for candidate in (getattr(data, "value", None), getattr(data, "input", None)):
        if isinstance(candidate, dict) and "request" in candidate:
            return candidate
    raise RuntimeError("采购流程缺少初始申请")


async def _set_task(data: Any, **fields: Any) -> dict[str, Any]:
    task = dict(data.get_state("task"))
    task.update(fields)
    await data.async_set_state("task", task, emit=False)
    return task


async def _set_patch(data: Any, **fields: Any) -> dict[str, Any]:
    patch = dict(data.get_state("business_patch"))
    patch.update(fields)
    await data.async_set_state("business_patch", patch, emit=False)
    return patch


async def _trace(
    data: Any,
    node: str,
    status: str,
    error_type: str | None = None,
) -> None:
    task = data.get_state("task") or {}
    parent = str(data.get_state("traceparent") or "")
    activate_traceparent(parent)
    span_id = record_task_node(
        parent,
        str(task.get("task_id") or ""),
        node,
        status,
        error_type,
    )
    await data.async_append_state(
        "trace",
        {
            "span_id": span_id,
            "trace_id": data.get_state("trace_id") or "",
            "node": node,
            "status": status,
            "error_type": error_type,
        },
        emit=False,
    )


async def _audit(data: Any, action: str, resource: str, decision: str) -> None:
    task = data.get_state("task")
    await data.async_append_state(
        "audit_events",
        {
            "event_id": new_id("audit"),
            "task_id": task["task_id"],
            "actor": task["requester"],
            "principal": str(data.get_state("principal") or ""),
            "action": action,
            "resource": resource,
            "decision": decision,
        },
        emit=False,
    )


async def _checkpoint(data: Any, step: str, summary: str, **task_fields: Any) -> None:
    """任务字段和检查点名单一次写入，同时仍追加一条检查点记录。"""
    task = dict(data.get_state("task"))
    task.update(task_fields)
    checkpoints = list(task.get("checkpoints", []))
    checkpoints.append(step)
    task["checkpoints"] = checkpoints
    await data.async_set_state("task", task, emit=False)
    await data.async_append_state(
        "checkpoints",
        {
            "checkpoint_id": new_id("checkpoint"),
            "task_id": task["task_id"],
            "step": step,
            "state_summary": summary,
            "timestamp": time(),
        },
        emit=False,
    )


def _tool_record(
    data: Any,
    tool_id: str,
    input_summary: str,
    output_summary: str,
    *,
    risk_level: str = "low",
    status: str = "ok",
    evidence_refs: list[dict] | None = None,
    error_type: str | None = None,
) -> dict[str, Any]:
    task = data.get_state("task")
    return build_tool_call(
        task_id=str(task["task_id"]),
        principal=str(data.get_state("principal") or ""),
        tool_id=tool_id,
        input_summary=input_summary,
        output_summary=output_summary,
        risk_level=risk_level,
        status=status,
        evidence_refs=evidence_refs,
        error_type=error_type,
    )


async def _tool_call(
    data: Any,
    tool_id: str,
    input_summary: str,
    output_summary: str,
    *,
    risk_level: str = "low",
    status: str = "ok",
    evidence_refs: list[dict] | None = None,
    error_type: str | None = None,
) -> None:
    task = data.get_state("task")
    await record_tool_call(
        data,
        task_id=str(task["task_id"]),
        principal=str(data.get_state("principal") or ""),
        tool_id=tool_id,
        input_summary=input_summary,
        output_summary=output_summary,
        risk_level=risk_level,
        status=status,
        evidence_refs=evidence_refs,
        error_type=error_type,
    )


async def _tool_calls(data: Any, records: list[dict[str, Any]]) -> None:
    """同一节点里的多条工具调用一次写入，顺序与逐条追加相同。"""
    await record_tool_calls(data, records)


def build_purchase_flow() -> TriggerFlow:
    flow = TriggerFlow()
    from purchase_os.procurement.nodes import (
        accept_request,
        query_inventory,
        query_contract,
        query_budget,
        query_supplier_risk,
        review_evidence,
        wait_for_evidence,
        apply_supplement,
        summarize_purchase_evidence,
        draft_business_patch,
        policy_check,
        request_approval,
        apply_approval,
        write_back_erp,
        compensate,
        finish_denied,
        finish_terminated,
        finish_blocked,
        record_audit,
    )
    write_back = flow.chunk("write_back_erp")(write_back_erp)
    
    (
        flow.to(accept_request)
        .batch(
            ("query_inventory", query_inventory),
            ("query_contract", query_contract),
            ("query_budget", query_budget),
            ("query_supplier_risk", query_supplier_risk),
            concurrency=4,
        )
        .to(review_evidence)
    )
    flow.when(EVIDENCE_MISSING).to(wait_for_evidence).to(apply_supplement)
    # 证据齐了先写采购摘要，再起草变更单。缺证不会进入这一步。
    flow.when(EVIDENCE_READY).to(summarize_purchase_evidence).to(draft_business_patch).to(policy_check)
    flow.when(ROUTE_BLOCKED).to(finish_blocked)
    flow.when(ROUTE_TERMINATED).to(finish_terminated)
    flow.when(ROUTE_APPROVAL).to(request_approval).to(apply_approval)
    flow.when(ROUTE_WRITE).to(write_back)
    flow.when(APPROVAL_REJECTED).to(finish_denied)
    flow.when(APPROVAL_GRANTED).to(write_back)
    # 超时回边：再次进入同一次写入，而不是在写入节点里自行循环。
    flow.when(WRITE_RETRY).to(write_back)
    flow.when(WRITE_SUCCEEDED).to(record_audit)
    flow.when(WRITE_COMPENSATE).to(compensate)
    return flow


def _runtime_resources(
    connector: Any,
    snapshot_store: SnapshotRepository,
    principal: str = SERVICE_PRINCIPAL,
) -> dict[str, Any]:
    return {
        "connector": connector,
        "snapshot_store": snapshot_store,
        "principal": principal,
    }


async def open_purchase(
    request: dict[str, Any],
    *,
    connector: Any | None = None,
    policy_context: dict[str, Any],
    snapshot_store: SnapshotRepository | None = None,
    business_patch: dict[str, Any] | None = None,
    policy_evaluator: Any | None = None,
    task_id: str | None = None,
    principal: str = SERVICE_PRINCIPAL,
) -> PurchaseSession:
    """启动采购编排。需要审批时停住，并把现场写入快照。

    business_patch 和 policy_evaluator 只给集成采购使用。
    不传时仍按申请起草补丁，并用宿主策略分流。
    传入 task_id 时沿用该编号，否则由受理节点自行生成。
    """
    request = dict(request)
    policy_context = dict(policy_context)
    connector = connector or business_ports().local_connector()
    snapshot_store = snapshot_store or business_ports().snapshots
    resources = _runtime_resources(connector, snapshot_store, principal)
    if policy_evaluator is not None:
        resources = {**resources, "policy": policy_evaluator}
    payload: dict[str, Any] = {"request": request, "policy_context": policy_context}
    inherited = str(task_id or "").strip()
    if inherited:
        payload["task_id"] = inherited
    if business_patch is not None:
        payload["business_patch"] = business_patch
    purchase_flow = build_purchase_flow()
    execution = purchase_flow.create_execution(
        auto_close=False,
        record_store=False,
        runtime_resources=resources,
    )
    await execution.async_start(payload)
    return PurchaseSession(execution, connector, snapshot_store)


async def resume_evidence(session: PurchaseSession, summaries: dict[str, str]) -> Any:
    from purchase_os.procurement.nodes import _evidence_interrupt_id
    """用补证摘要继续。同一个任务的补证号再次提交不会再生成第二张变更单。"""
    task = session.execution.result.get_state("task") or {}
    if not task.get("task_id"):
        raise RuntimeError("采购现场里没有任务编号")
    if session.execution.result.get_state("business_patch"):
        raise RuntimeError("证据未齐不得生成变更单")
    return await session.execution.async_continue_with(
        _evidence_interrupt_id(task["task_id"]),
        {"summaries": summaries},
        resume_request_id=f"evidence-supplement:{task['task_id']}",
    )


async def resume_approval(session: PurchaseSession, decision: dict[str, Any]) -> Any:
    from purchase_os.procurement.nodes import _approval_interrupt_id
    """用审批号作为恢复号继续执行。同一个审批号再次提交不会再往下走。"""
    approval_id = decision.get("approval_id")
    if not approval_id:
        raise ValueError("审批恢复值必须包含 approval_id")
    patch = session.execution.result.get_state("business_patch") or {}
    if not patch.get("patch_id"):
        raise RuntimeError("采购现场里没有补丁编号")
    return await session.execution.async_continue_with(
        _approval_interrupt_id(patch["patch_id"]),
        decision,
        resume_request_id=f"approval-decision:{approval_id}",
    )


async def run_purchase_once(
    request: dict[str, Any],
    *,
    connector: Any | None = None,
    policy_context: dict[str, Any],
) -> dict[str, Any]:
    """一次性跑完。需要审批时先暂停，再立刻用连接器里的模拟结论继续。"""
    session = await open_purchase(
        request,
        connector=connector,
        policy_context=policy_context,
    )
    if session.execution.is_waiting():
        pending = session.execution.get_pending_interrupts()
        print(pending)
        interrupt = next(iter(pending.values()))
        if interrupt.get("type") == "approval":
            patch = session.execution.result.get_state("business_patch")
            await resume_approval(session, session.connector.request_approval(patch))
    snapshot = await session.execution.async_close()
    if not isinstance(snapshot, dict):
        raise RuntimeError("采购流程没有返回现场快照")
    return snapshot


def summarize(state: dict[str, Any]) -> dict[str, Any]:
    patch = state.get("business_patch") or {}
    decision = state.get("policy_decision") or {}
    result = state.get("writeback_result") or {}
    return {
        "task_status": (state.get("task") or {}).get("status"),
        "policy_decision": decision.get("decision"),
        "policy_reason": decision.get("reason"),
        "block_reason": state.get("block_reason"),
        "patch_status": patch.get("status"),
        "idempotency_key": patch.get("idempotency_key"),
        "write_idempotency_key": state.get("write_idempotency_key"),
        "patch_created": bool(patch.get("patch_id")),
        "risk_level": patch.get("risk_level"),
        "approval_required": patch.get("approval_required"),
        "writeback_attempts": state.get("writeback_attempts", 0),
        "writeback_created": result.get("created"),
        "writeback_message": result.get("message"),
        "compensation_state": state.get("compensation_state"),
        "last_error_type": state.get("last_error_type"),
        "trace_nodes": [item["node"] for item in state.get("trace", [])],
        "tool_calls": [item["tool_id"] for item in state.get("tool_calls", [])],
        "evidence_summary": (state.get("evidence_summary") or {}).get("summary"),
        "llm_alias": (state.get("evidence_summary") or {}).get("alias"),
        "llm_route_status": (state.get("evidence_summary") or {}).get("route_status"),
    }
