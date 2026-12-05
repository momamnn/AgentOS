"""设备工单的 TriggerFlow。信息不足或知识过期时不起草，确认后才写 CRM。"""

from __future__ import annotations

import inspect
from time import time
from typing import Any
from uuid import uuid4

from agently import TriggerFlow

from purchase_os.observe.evaluations import (
    evaluate_audit_coverage,
    evaluate_business_patch,
    evaluate_trace_coverage,
)
from purchase_os.domain.models import (
    AuditEvent,
    BusinessPatch,
    EvidenceRef,
    TaskRun,
    TraceSpan,
    to_plain,
)
from purchase_os.connectors.errors import ConnectorError
from purchase_os.identity.approval import issue_approval_token
from purchase_os.identity.permissions import SERVICE_PRINCIPAL
from purchase_os.observe.otel_observability import (
    activate_traceparent,
    begin_task_trace,
    current_traceparent,
    record_task_node,
)
from purchase_os.observe.tool_audit import record_tool_call, record_tool_denial
from purchase_os.application.gate_facts import work_order_gate_facts

from .diagnosis import diagnose
from .knowledge import fault_query_terms
from .patch import draft_work_order_patch


INFO_MISSING = "InfoMissing"
INFO_READY = "InfoReady"
KNOWLEDGE_STALE = "KnowledgeStale"
KNOWLEDGE_READY = "KnowledgeReady"
APPROVAL_REJECTED = "ApprovalRejected"
APPROVAL_GRANTED = "ApprovalGranted"
WRITE_RETRY = "WriteRetry"
WRITE_SUCCEEDED = "WriteSucceeded"
WRITE_COMPENSATE = "WriteCompensate"
FEEDBACK_RETRY = "FeedbackRetry"
ROUTE_TERMINATED = "RouteTerminated"
MAX_WRITE_ATTEMPTS = 2


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


def _bundle(data: Any) -> dict[str, Any]:
    for candidate in (getattr(data, "value", None), getattr(data, "input", None)):
        if isinstance(candidate, dict) and "fault_description" in candidate:
            return candidate
    raise RuntimeError("设备工单缺少故障描述")


def _can_retry(error_type: str | None, attempts: int) -> bool:
    return error_type == "timeout" and attempts < MAX_WRITE_ATTEMPTS


def _use_saved_trace(data: Any) -> None:
    """暂停恢复后，先把快照里的 traceparent 放回当前上下文。"""
    activate_traceparent(str(data.get_state("traceparent") or ""))


async def _connector_call(connector: Any, method_name: str, *args: Any, **kwargs: Any) -> Any:
    parent = current_traceparent()
    if parent and hasattr(connector, "bind_traceparent"):
        connector.bind_traceparent(parent)
    outcome = getattr(connector, method_name)(*args, **kwargs)
    if inspect.isawaitable(outcome):
        return await outcome
    return outcome


def _tool_summary(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("summary", "message", "write_id", "work_order_id"):
            text = str(value.get(key) or "").strip()
            if text:
                return text
        for key in ("items", "citations", "parts"):
            items = value.get(key)
            if isinstance(items, list):
                return f"{len(items)} items"
        return str(value)[:200]
    if isinstance(value, list):
        return f"{len(value)} items"
    return str(value or "")[:200]


async def _call_tool(
    data: Any,
    connector: Any,
    tool_id: str,
    input_summary: str,
    method_name: str,
    *args: Any,
    risk_level: str = "low",
    **kwargs: Any,
) -> Any:
    """调用工具并记录一次 ToolCall；异常记录后继续抛出。"""
    task_id = str((data.get_state("task") or {}).get("task_id") or "")
    try:
        result = await _connector_call(connector, method_name, *args, **kwargs)
    except ConnectorError as exc:
        if exc.error_type == "permission_denied":
            await record_tool_denial(
                data,
                task_id=task_id,
                principal=str(data.get_state("principal") or ""),
                actor=str((data.get_state("task") or {}).get("requester") or ""),
                tool_id=tool_id,
                input_summary=input_summary,
                risk_level=risk_level,
                error_type=exc.error_type,
            )
        else:
            await record_tool_call(
                data,
                task_id=task_id,
                principal=str(data.get_state("principal") or ""),
                tool_id=tool_id,
                input_summary=input_summary,
                risk_level=risk_level,
                status="error",
                error_type=exc.error_type,
            )
        raise
    except Exception as exc:
        await record_tool_call(
            data,
            task_id=task_id,
            principal=str(data.get_state("principal") or ""),
            tool_id=tool_id,
            input_summary=input_summary,
            risk_level=risk_level,
            status="error",
            error_type=type(exc).__name__,
        )
        raise
    await record_tool_call(
        data,
        task_id=task_id,
        principal=str(data.get_state("principal") or ""),
        tool_id=tool_id,
        input_summary=input_summary,
        output_summary=_tool_summary(result),
        risk_level=risk_level,
    )
    return result


async def _set_task(data: Any, **fields: Any) -> dict[str, Any]:
    task = dict(data.get_state("task"))
    task.update(fields)
    await data.async_set_state("task", task, emit=False)
    return task


async def _trace(data: Any, node: str, status: str, error_type: str | None = None) -> None:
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
            "task_id": task.get("task_id"),
            "node": node,
            "status": status,
            "error_type": error_type,
            "timestamp": time(),
        },
        emit=False,
    )


async def _audit(data: Any, action: str, resource: str, decision: str) -> None:
    task = data.get_state("task")
    await data.async_append_state(
        "audit_events",
        {
            "event_id": _new_id("audit"),
            "task_id": task["task_id"],
            "actor": task["requester"],
            "principal": str(data.get_state("principal") or ""),
            "action": action,
            "resource": resource,
            "decision": decision,
        },
        emit=False,
    )


def _diagnosis(description: str) -> str:
    text = description.lower()
    if "shutdown" in text or "e42" in text:
        return "intermittent shutdown, likely spindle cooling drift"
    return "general equipment fault, requires service triage"


async def classify_fault(data: Any) -> None:
    """判断描述和设备号是否足够。诊断摘要无论是否足够都会先写下。"""
    incoming = _bundle(data)
    description = str(incoming.get("fault_description") or "")
    equipment_id = str(incoming.get("equipment_id") or "")
    # 队列收单已经有任务号时沿用，避免再生成一套对不上的编号。
    task_id = str(incoming.get("task_id") or "").strip() or _new_id("task")
    await data.async_set_state("fault_description", description, emit=False)
    await data.async_set_state("equipment_id", equipment_id, emit=False)
    await data.async_set_state(
        "task",
        {
            "task_id": task_id,
            "goal": "diagnose equipment fault and prepare governed work order",
            "requester": incoming.get("requester") or "service_engineer_001",
            "tenant_id": incoming.get("tenant_id") or "hy-equipment",
            "status": "running",
            "patch_id": None,
        },
        emit=False,
    )
    await data.async_set_state("trace", [], emit=False)
    await data.async_set_state(
        "principal",
        str(data.get_resource("principal", "") or ""),
        emit=False,
    )
    opened = begin_task_trace(
        task_id,
        str(incoming.get("tenant_id") or "hy-equipment"),
        "work_order",
    )
    await data.async_set_state("trace_id", opened["trace_id"], emit=False)
    await data.async_set_state("traceparent", opened["traceparent"], emit=False)
    await data.async_set_state("audit_events", [], emit=False)
    await data.async_set_state("tool_calls", [], emit=False)
    await data.async_set_state("writeback_attempts", 0, emit=False)
    await data.async_set_state("approval_status", "not_requested", emit=False)
    await data.async_set_state("cost_tags", [], emit=False)
    need_more = not equipment_id or len(description) < 8
    await data.async_set_state("need_more_info", need_more, emit=False)
    await data.async_set_state("diagnosis_summary", _diagnosis(description), emit=False)
    await _trace(data, "classify_fault", "ok")
    await _audit(data, "classify_fault", equipment_id or "unknown_equipment", "ok")
    if need_more:
        await data.async_emit(INFO_MISSING, equipment_id)
        return
    await data.async_emit(INFO_READY, equipment_id)


async def finish_waiting(data: Any) -> None:
    """现场信息不够，不起草工单，记为无法继续。"""
    await data.async_set_state("block_reason", "need_more_info", emit=False)
    await _set_task(data, status="blocked")
    await _trace(data, "ask_for_more_info_or_continue", "need_more_info")
    await _audit(data, "ask_for_more_info_or_continue", data.get_state("task")["task_id"], "need_more_info")
    await _trace(data, "finish_waiting", "need_more_info")


async def _document_citations(
    data: Any,
    connector: Any,
    description: str,
    user_tags: list[str],
) -> list[dict[str, Any]]:
    """经 MCP 按故障词检索文稿。同一切片被多个词命中时只保留一次。"""
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for term in fault_query_terms(description):
        payload = await _call_tool(
            data,
            connector,
            "documents.search",
            term,
            "search_documents",
            term,
            user_tags,
        )
        items = payload if isinstance(payload, list) else []
        for item in items:
            if not isinstance(item, dict):
                continue
            key = (str(item.get("uri") or ""), str(item.get("summary") or ""))
            if key in seen:
                continue
            seen.add(key)
            found.append(item)
    return found


def _stale_manual_summary(citations: list[dict[str, Any]]) -> str:
    """旧手册闸门仍由调用方决定。打开时优先使用检索到的 v2025.11 摘要。"""
    fallback = (
        "manual://HY-CNC-900/v2025.11 is older than approved "
        "v2026.04; expert review required before work-order drafting."
    )
    for item in citations:
        version = str(item.get("version") or "")
        uri = str(item.get("uri") or "")
        if version != "v2025.11" and "v2025.11" not in uri:
            continue
        summary = str(item.get("summary") or "").strip()
        if summary:
            return summary
    return fallback


async def retrieve_knowledge(data: Any) -> None:
    """读取档案、维修历史，并经 MCP 按故障描述检索允许引用的文稿。

    文稿里即使出现旧版本，也不在这里拦截。过期手册仍只由连接器开关追加。
    """
    _use_saved_trace(data)
    connector = data.require_resource("connector")
    equipment_id = data.get_state("equipment_id")
    task = data.get_state("task")
    citations = await _document_citations(
        data,
        connector,
        str(data.get_state("fault_description") or ""),
        ["service", "spares", task["tenant_id"]],
    )
    evidence = [
        await _call_tool(
            data,
            connector,
            "equipment.profile",
            equipment_id,
            "query_equipment_profile",
            equipment_id,
        ),
        await _call_tool(
            data,
            connector,
            "equipment.history",
            equipment_id,
            "retrieve_repair_history",
            equipment_id,
        ),
        *citations,
    ]
    stale = bool(connector.controls.force_stale_knowledge)
    if stale:
        evidence.append(
            {
                "evidence_id": _new_id("ev_doc_stale"),
                "source": "document_platform",
                "summary": _stale_manual_summary(citations),
                "permission_tags": ["service", "hy-equipment"],
                "uri": "manual://HY-CNC-900/v2025.11",
            }
        )
        await data.async_set_state("knowledge_issue", "stale_manual_version", emit=False)
    await data.async_set_state("evidence_refs", evidence, emit=False)
    if stale:
        await _trace(data, "retrieve_equipment_knowledge", "stale_knowledge", "stale_knowledge")
        await _audit(data, "retrieve_equipment_knowledge", equipment_id, "stale_knowledge")
        await data.async_emit(KNOWLEDGE_STALE, evidence)
        return
    await _trace(data, "retrieve_equipment_knowledge", "ok")
    await _audit(data, "retrieve_equipment_knowledge", equipment_id, "ok")
    await data.async_emit(KNOWLEDGE_READY, evidence)


async def finish_stale(data: Any) -> None:
    """旧手册拦截起草，记为无法继续。"""
    await data.async_set_state("block_reason", "expert_review_required", emit=False)
    task = await _set_task(data, status="blocked")
    await _trace(data, "finish_stale_knowledge", "expert_review_required")
    await _audit(data, "finish_stale_knowledge", task["task_id"], "expert_review_required")
    await data.async_set_state(
        "eval_results",
        [
            {
                "name": "stale_knowledge_blocks_writeback",
                "passed": True,
                "reason": "stale manual evidence blocked work-order drafting",
            }
        ],
        emit=False,
    )


async def summarize_diagnosis(data: Any) -> None:
    """起草前把故障描述和资料收成一句诊断摘要。模型不可用时保留宿主摘要。"""
    _use_saved_trace(data)
    task = data.get_state("task") or {}
    record = await diagnose(
        str(data.get_state("fault_description") or ""),
        list(data.get_state("evidence_refs") or []),
        tenant_id=str(task.get("tenant_id") or ""),
        task_id=str(task.get("task_id") or ""),
        fallback=str(data.get_state("diagnosis_summary") or ""),
        traceparent=str(data.get_state("traceparent") or ""),
        gate_facts=work_order_gate_facts(
            {
                "knowledge_issue": data.get_state("knowledge_issue"),
                "need_more_info": data.get_state("need_more_info"),
                "block_reason": data.get_state("block_reason"),
            }
        ),
    )
    await data.async_set_state("diagnosis_summary", record["summary"], emit=False)
    await data.async_set_state("diagnosis", record, emit=False)
    if record.get("cost_tag"):
        await data.async_append_state("cost_tags", record["cost_tag"], emit=False)
    await _trace(data, "summarize_diagnosis", "ok" if record["called"] else "host")


async def draft_patch(data: Any) -> None:
    """证据可用后才生成 CRM 工单补丁。"""
    _use_saved_trace(data)
    connector = data.require_resource("connector")
    diagnosis = data.get_state("diagnosis_summary")
    spare_parts = await _call_tool(
        data,
        connector,
        "spare_parts.query",
        diagnosis,
        "query_spare_parts",
        diagnosis,
    )
    task = data.get_state("task") or {}
    patch = draft_work_order_patch(
        data.get_state("equipment_id"),
        diagnosis,
        data.get_state("evidence_refs") or [],
        spare_parts,
        str(task.get("requester") or task.get("tenant_id") or "unknown"),
    )
    await data.async_set_state("work_order_patch", patch, emit=False)
    await data.async_set_state("spare_parts", spare_parts, emit=False)
    await _set_task(data, patch_id=patch["patch_id"])
    await _trace(data, "draft_work_order_patch", "ok")
    await _audit(data, "draft_work_order_patch", patch["patch_id"], "draft")


async def human_confirm(data: Any) -> Any:
    """登记服务确认并暂停。结论由恢复值带入，不在这个节点里调用审批工具。"""
    patch = dict(data.get_state("work_order_patch"))
    task = await _set_task(data, status="waiting_approval")
    await data.async_set_state("approval_requested_at", time(), emit=False)
    await _trace(data, "human_confirm", "waiting_approval")
    await _audit(data, "human_confirm", patch["patch_id"], "waiting_approval")
    return await data.async_pause_for(
        type="approval",
        payload={
            "task_id": task["task_id"],
            "patch_id": patch["patch_id"],
            "idempotency_key": patch["idempotency_key"],
        },
        resume_to="next",
        interrupt_id=f"approval:{patch['patch_id']}",
    )


async def apply_work_approval(data: Any) -> None:
    """恢复值里的 approved 决定是否创建工单。拒绝不得调用 CRM。"""
    decision = data.value
    if getattr(data, "is_resume", False):
        resume = getattr(data, "resume", None)
        if resume is not None and hasattr(resume, "value"):
            decision = resume.value
    if isinstance(decision, dict) and decision.get("terminated") is True:
        if data.get_state("writeback_result"):
            raise RuntimeError("已经回写的流程不能终止")
        await data.async_emit(ROUTE_TERMINATED, decision)
        return
    if not isinstance(decision, dict) or not isinstance(decision.get("approved"), bool):
        raise ValueError("审批恢复值必须包含 approved 布尔值")
    if not decision.get("approval_id"):
        raise ValueError("审批恢复值必须包含 approval_id")
    patch = dict(data.get_state("work_order_patch"))
    if decision["approved"]:
        task = data.get_state("task") or {}
        patch["approval_id"] = decision["approval_id"]
        patch["approval_token"] = issue_approval_token(
            str(decision["approval_id"]),
            str(patch["patch_id"]),
            str(task.get("tenant_id") or ""),
        )
        patch["status"] = "approved"
        await data.async_set_state("work_order_patch", patch, emit=False)
        await data.async_set_state("approval_status", "approved", emit=False)
        await data.async_set_state("approval_decided_at", time(), emit=False)
        await data.async_set_state("approval_decided_by", str(decision.get("approver") or ""), emit=False)
        await data.async_set_state("approval_reason", str(decision.get("reason") or ""), emit=False)
        await _set_task(data, status="running")
        await _audit(data, "human_confirm", patch["patch_id"], "approved")
        await data.async_emit(APPROVAL_GRANTED, decision)
        return
    patch["approval_id"] = decision["approval_id"]
    patch["status"] = "rejected"
    await data.async_set_state("work_order_patch", patch, emit=False)
    await data.async_set_state("approval_status", "rejected", emit=False)
    await data.async_set_state("approval_decided_at", time(), emit=False)
    await data.async_set_state("approval_decided_by", str(decision.get("approver") or ""), emit=False)
    await data.async_set_state("approval_reason", str(decision.get("reason") or ""), emit=False)
    await _set_task(data, status="denied")
    await _audit(data, "human_confirm", patch["patch_id"], "rejected")
    await data.async_emit(APPROVAL_REJECTED, decision)


async def finish_denied(data: Any) -> None:
    await _trace(data, "finish_denied", "denied")


async def finish_terminated(data: Any) -> None:
    """人工终止。任务记为取消，不创建工单。"""
    if data.get_state("writeback_result"):
        raise RuntimeError("已经回写的流程不能终止")
    task = await _set_task(data, status="cancelled")
    patch = data.get_state("work_order_patch") or {}
    await _trace(data, "finish_terminated", "cancelled")
    await _audit(data, "finish_terminated", str(patch.get("patch_id") or task.get("task_id") or ""), "cancelled")


async def create_work_order(data: Any) -> None:
    """按同一幂等键创建工单。超时再试一次，硬失败进入人工接管。"""
    _use_saved_trace(data)
    connector = data.require_resource("connector")
    patch = dict(data.get_state("work_order_patch"))
    if patch.get("status") == "rejected":
        raise RuntimeError("审批拒绝后不得创建工单")
    patch["status"] = "writing"
    await data.async_set_state("work_order_patch", patch, emit=False)
    attempts = data.get_state("writeback_attempts", 0) + 1
    await data.async_set_state("writeback_attempts", attempts, emit=False)
    try:
        result = await _call_tool(
            data,
            connector,
            "crm.work_order.create",
            str(patch.get("idempotency_key") or patch.get("patch_id") or ""),
            "create_work_order",
            patch,
            risk_level="high",
            tenant_id=str((data.get_state("task") or {}).get("tenant_id") or ""),
        )
    except ConnectorError as exc:
        await data.async_set_state("last_error_type", exc.error_type, emit=False)
        await _trace(data, "create_work_order", "error", exc.error_type)
        await _audit(data, "create_work_order", patch["patch_id"], exc.error_type)
        if exc.retryable and _can_retry(exc.error_type, attempts):
            await data.async_emit(WRITE_RETRY, exc.error_type)
        else:
            await data.async_emit(WRITE_COMPENSATE, exc.error_type)
        return
    patch["status"] = "written"
    await data.async_set_state("work_order_patch", patch, emit=False)
    await data.async_set_state("writeback_result", {**result, "written_at": time()}, emit=False)
    await _set_task(data, status="running")
    await _trace(data, "create_work_order", "ok")
    await _audit(data, "create_work_order", patch["patch_id"], "written")
    await data.async_emit(WRITE_SUCCEEDED, result)


async def collect_feedback(data: Any) -> None:
    """回写成功后记录现场反馈，并形成知识更新候选。

    反馈失败只重试这一步。工单已经写成，不再调用创建。
    """
    _use_saved_trace(data)
    connector = data.require_resource("connector")
    result = data.get_state("writeback_result")
    attempts = int(data.get_state("feedback_attempts", 0) or 0) + 1
    await data.async_set_state("feedback_attempts", attempts, emit=False)
    try:
        feedback = await _call_tool(
            data,
            connector,
            "crm.feedback.record",
            result["write_id"],
            "record_field_feedback",
            result["write_id"],
            "Field engineer cleaned spindle fan and replaced coolant filter; E42 cleared.",
        )
    except ConnectorError as exc:
        await data.async_set_state("last_error_type", exc.error_type, emit=False)
        await _trace(data, "collect_feedback", "error", exc.error_type)
        await _audit(data, "collect_feedback", result["write_id"], exc.error_type)
        if exc.retryable and _can_retry(exc.error_type, attempts):
            await data.async_emit(FEEDBACK_RETRY, exc.error_type)
            return
        await data.async_set_state("feedback_warning", exc.error_type or "feedback_failed", emit=False)
        task = await _set_task(data, status="completed")
        await data.async_set_state("eval_results", _success_evals(data, task), emit=False)
        return
    await data.async_set_state(
        "knowledge_update_candidate",
        {
            "artifact_type": "knowledge_update_candidate",
            "title": "Field feedback for spindle cooling fault",
            "data": {
                "work_order_id": result["write_id"],
                "candidate_update": feedback["summary"],
            },
        },
        emit=False,
    )
    task = await _set_task(data, status="completed")
    await _trace(data, "collect_feedback", "ok")
    await _audit(data, "collect_feedback", result["write_id"], "knowledge_candidate")
    await data.async_set_state("eval_results", _success_evals(data, task), emit=False)


async def compensate(data: Any) -> None:
    """CRM 硬失败只标记人工接管，不自动冲销。"""
    patch = dict(data.get_state("work_order_patch"))
    patch["status"] = "failed"
    await data.async_set_state("work_order_patch", patch, emit=False)
    await data.async_set_state("compensation_state", "human_takeover_required", emit=False)
    task = await _set_task(data, status="failed")
    await _trace(data, "compensate", "human_takeover_required", data.get_state("last_error_type"))
    await _audit(data, "compensate", patch["patch_id"], "human_takeover_required")
    await data.async_set_state("eval_results", _failure_evals(data, task), emit=False)


def _span(item: dict[str, Any]) -> TraceSpan:
    return TraceSpan(
        span_id=item["span_id"],
        task_id=item["task_id"],
        node=item["node"],
        status=item["status"],
        error_type=item.get("error_type"),
    )


def _event(item: dict[str, Any]) -> AuditEvent:
    return AuditEvent(
        event_id=item["event_id"],
        task_id=item["task_id"],
        actor=item["actor"],
        action=item["action"],
        resource=item["resource"],
        decision=item["decision"],
    )


def _patch_model(data: Any, task: dict[str, Any]) -> BusinessPatch:
    patch = data.get_state("work_order_patch")
    evidence = [
        EvidenceRef(
            evidence_id=item["evidence_id"],
            source=item.get("source") or "",
            summary=item.get("summary") or "",
            permission_tags=list(item.get("permission_tags") or []),
            uri=item.get("uri"),
        )
        for item in patch.get("evidence_refs") or []
    ]
    return BusinessPatch(
        patch_id=patch["patch_id"],
        target_system=patch["target_system"],
        target_object=patch["target_object"],
        operation=patch.get("operation") or "create",
        proposed_change=dict(patch["proposed_change"]),
        evidence_refs=evidence,
        risk_level=patch["risk_level"],
        idempotency_key=patch["idempotency_key"],
        approval_required=bool(patch["approval_required"]),
        status=patch["status"],
        created_by_agent=patch.get("created_by_agent"),
    )


def _task_model(task: dict[str, Any]) -> TaskRun:
    return TaskRun(
        task_id=task["task_id"],
        goal=task["goal"],
        requester=task["requester"],
        tenant_id=task["tenant_id"],
        status="completed" if task["status"] == "completed" else "failed",
        patch_id=task.get("patch_id"),
    )


def _success_evals(data: Any, task: dict[str, Any]) -> list[dict[str, Any]]:
    spans = [_span(item) for item in data.get_state("trace") or []]
    events = [_event(item) for item in data.get_state("audit_events") or []]
    task_model = _task_model(task)
    results = evaluate_business_patch(_patch_model(data, task), task=task_model)
    results.append(
        evaluate_trace_coverage(
            spans,
            [
                "classify_fault",
                "retrieve_equipment_knowledge",
                "draft_work_order_patch",
                "create_work_order",
                "collect_feedback",
            ],
            task_id=task["task_id"],
        )
    )
    results.append(
        evaluate_audit_coverage(
            events,
            ["draft_work_order_patch", "create_work_order", "collect_feedback"],
            task_id=task["task_id"],
        )
    )
    return to_plain(results)


def _failure_evals(data: Any, task: dict[str, Any]) -> list[dict[str, Any]]:
    spans = [_span(item) for item in data.get_state("trace") or []]
    events = [_event(item) for item in data.get_state("audit_events") or []]
    task_model = _task_model(task)
    results = evaluate_business_patch(_patch_model(data, task), task=task_model)
    results.append(
        evaluate_trace_coverage(
            spans,
            ["classify_fault", "draft_work_order_patch", "create_work_order", "compensate"],
            task_id=task["task_id"],
        )
    )
    results.append(
        evaluate_audit_coverage(
            events,
            ["draft_work_order_patch", "create_work_order", "compensate"],
            task_id=task["task_id"],
        )
    )
    return to_plain(results)


def build_work_order_flow() -> TriggerFlow:
    flow = TriggerFlow()
    create = flow.chunk("create_work_order")(create_work_order)
    feedback = flow.chunk("collect_feedback")(collect_feedback)
    flow.to(classify_fault)
    flow.when(INFO_MISSING).to(finish_waiting)
    flow.when(INFO_READY).to(retrieve_knowledge)
    flow.when(KNOWLEDGE_STALE).to(finish_stale)
    flow.when(KNOWLEDGE_READY).to(summarize_diagnosis).to(draft_patch).to(human_confirm).to(apply_work_approval)
    flow.when(APPROVAL_REJECTED).to(finish_denied)
    flow.when(ROUTE_TERMINATED).to(finish_terminated)
    flow.when(APPROVAL_GRANTED).to(create)
    flow.when(WRITE_RETRY).to(create)
    flow.when(WRITE_SUCCEEDED).to(feedback)
    flow.when(FEEDBACK_RETRY).to(feedback)
    flow.when(WRITE_COMPENSATE).to(compensate)
    return flow


async def execute_work_order(
    order: dict[str, Any],
    connector: Any,
    snapshot_store: Any | None = None,
    task_id: str | None = None,
    principal: str = SERVICE_PRINCIPAL,
) -> Any:
    """启动工单流程。暂停时返回仍在等待的执行，由调用方把现场留在文件里。"""
    from purchase_os.application.dependencies import business_ports

    store = snapshot_store or business_ports().snapshots
    execution = build_work_order_flow().create_execution(
        auto_close=False,
        record_store=False,
        runtime_resources={
            "connector": connector,
            "snapshot_store": store,
            "principal": principal,
        },
    )
    payload = dict(order)
    inherited = str(task_id or "").strip()
    if inherited:
        payload["task_id"] = inherited
    await execution.async_start(payload)
    if execution.is_waiting():
        return execution
    snapshot = await execution.async_close()
    if not isinstance(snapshot, dict):
        raise RuntimeError("设备工单没有返回现场快照")
    return snapshot


async def resume_work_approval(execution: Any, decision: dict[str, Any]) -> None:
    """用审批号恢复工单。同一个 approval_id 不会再次往下走。"""
    patch = execution.result.get_state("work_order_patch") or {}
    approval_id = decision.get("approval_id")
    if not approval_id:
        raise ValueError("审批恢复值必须包含 approval_id")
    if not patch.get("patch_id"):
        raise RuntimeError("工单现场里没有补丁编号")
    await execution.async_continue_with(
        f"approval:{patch['patch_id']}",
        decision,
        resume_request_id=f"approval-decision:{approval_id}",
    )
