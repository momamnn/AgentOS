"""Evidence intake, queries, review, pause and supplement nodes."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from purchase_os.observe.otel_observability import begin_task_trace, record_task_node
from purchase_os.procurement.evidence_summary import summarize_evidence_materials
from purchase_os.procurement.flow import (
    EVIDENCE_MISSING,
    EVIDENCE_READY,
    REQUIRED_EVIDENCE_SOURCES,
    ROUTE_TERMINATED,
    _audit,
    _checkpoint,
    _initial_bundle,
    _read_tool,
    _set_task,
    _tool_call,
    _tool_calls,
    _tool_record,
    _trace,
    _use_saved_trace,
    new_id,
)


async def accept_request(data: Any) -> dict[str, Any]:
    """保存本次申请和策略上下文。业务节点从收集证据开始。"""
    incoming = _initial_bundle(data)
    request = dict(incoming["request"])
    policy_context = dict(incoming["policy_context"])
    # 队列收单已经有任务号时沿用，避免再生成一套对不上的编号。
    task_id = str(incoming.get("task_id") or "").strip() or new_id("task")
    await data.async_set_state("request", request, emit=False)
    await data.async_set_state("policy_context", policy_context, emit=False)
    # 集成采购传入的补丁只提供身份和风险。证据仍由后面的查询写入。
    incoming_patch = incoming.get("business_patch")
    if isinstance(incoming_patch, dict):
        await data.async_set_state("incoming_patch", deepcopy(incoming_patch), emit=False)
    await data.async_set_state(
        "task",
        {
            "task_id": task_id,
            "goal": "handle purchase exception and prepare controlled ERP writeback",
            "requester": request["requester"],
            "tenant_id": request["tenant_id"],
            "status": "draft",
            "patch_id": None,
            "checkpoints": [],
        },
        emit=False,
    )
    await data.async_set_state(
        "session",
        {
            "session_id": new_id("session"),
            "tenant_id": request["tenant_id"],
            "user_id": request["requester"],
            "task_ids": [task_id],
        },
        emit=False,
    )
    await data.async_set_state("trace", [], emit=False)
    await data.async_set_state(
        "principal",
        str(data.get_resource("principal", "") or ""),
        emit=False,
    )
    opened = begin_task_trace(task_id, str(request["tenant_id"]), "purchase")
    await data.async_set_state("trace_id", opened["trace_id"], emit=False)
    await data.async_set_state("traceparent", opened["traceparent"], emit=False)
    await data.async_set_state("audit_events", [], emit=False)
    await data.async_set_state("checkpoints", [], emit=False)
    await data.async_set_state("tool_calls", [], emit=False)
    await data.async_set_state("approval_requests", [], emit=False)
    await data.async_set_state("cost_tags", [], emit=False)
    await data.async_set_state("writeback_attempts", 0, emit=False)
    return request

def _request_of(data: Any) -> dict[str, Any]:
    request = data.value
    if isinstance(request, dict) and "material_id" in request:
        return request
    stored = data.get_state("request")
    if isinstance(stored, dict):
        return stored
    raise RuntimeError("采购查询缺少申请")

def _missing_evidence_sources(evidence_refs: list[dict[str, Any]] | None) -> list[str]:
    """有非空摘要的来源才算具备。缺来源时不得起草变更单。"""
    present: set[str] = set()
    for item in evidence_refs or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("summary") or "").strip():
            present.add(str(item.get("source") or ""))
    return [source for source in REQUIRED_EVIDENCE_SOURCES if source not in present]

async def query_inventory(data: Any) -> dict[str, Any]:
    _use_saved_trace(data)
    request = _request_of(data)
    inventory = await _read_tool(
        data,
        data.require_resource("connector"),
        "inventory.query",
        str(request["material_id"]),
        "query_inventory",
        request,
    )
    summary = ""
    if not inventory.get("missing"):
        summary = (
            f"{inventory['material_id']} available={inventory['available']}, "
            f"reorder_point={inventory['reorder_point']}"
        )
    return {
        "evidence_id": new_id("ev_inventory"),
        "source": "erp_inventory",
        "summary": summary,
        "permission_tags": ["procurement", request["tenant_id"]],
    }

async def query_contract(data: Any) -> dict[str, Any]:
    _use_saved_trace(data)
    request = _request_of(data)
    return await _read_tool(
        data,
        data.require_resource("connector"),
        "contract.retrieve",
        f"{request['supplier_id']}/{request['material_id']}",
        "retrieve_contract",
        request,
    )

async def query_budget(data: Any) -> dict[str, Any]:
    _use_saved_trace(data)
    request = _request_of(data)
    budget = await _read_tool(
        data,
        data.require_resource("connector"),
        "budget.check",
        f"{request['material_id']}/{request['unit_price']}",
        "check_budget",
        request,
    )
    return {
        "evidence_id": new_id("ev_budget"),
        "source": "budget_service",
        "summary": (
            f"unit_price={budget['unit_price']}, budget_price={budget['budget_price']}, "
            f"over_budget={budget['over_budget']}"
        ),
        "permission_tags": ["finance", request["tenant_id"]],
    }

async def query_supplier_risk(data: Any) -> dict[str, Any]:
    _use_saved_trace(data)
    request = _request_of(data)
    risk = await _read_tool(
        data,
        data.require_resource("connector"),
        "supplier_risk.query",
        str(request["material_id"]),
        "supplier_risk",
        request,
    )
    return {
        "evidence_id": new_id("ev_supplier"),
        "source": "supplier_risk",
        "summary": f"supplier risk level={risk['level']}, score={risk['score']}",
        "permission_tags": ["procurement", request["tenant_id"]],
    }

async def _append_purchase_documents(
    data: Any,
    evidence_refs: list[dict[str, Any]],
    request: dict[str, Any],
) -> list[dict[str, Any]]:
    """四项必填证据齐备后，按物料号追加规格说明。没有命中也不构成缺证。"""
    _use_saved_trace(data)
    if any(item.get("source") == "document_platform" for item in evidence_refs):
        return evidence_refs
    found = await _read_tool(
        data,
        data.require_resource("connector"),
        "documents.search",
        str(request["material_id"]),
        "search_documents",
        request["material_id"],
        ["procurement", request["tenant_id"]],
    )
    documents = [item for item in found if isinstance(item, dict)] if isinstance(found, list) else []
    if documents:
        await _tool_call(
            data,
            "documents.search",
            request["material_id"],
            str(documents[0].get("summary") or ""),
            evidence_refs=documents,
        )
    return [*evidence_refs, *documents]

async def review_evidence(data: Any) -> None:
    """汇合四路证据。有缺口就暂停补证，此时不生成变更单。"""
    request = data.get_state("request")
    results = data.value if isinstance(data.value, dict) else {}
    evidence_refs = [
        results["query_inventory"],
        results["query_contract"],
        results["query_budget"],
        results["query_supplier_risk"],
    ]
    await _checkpoint(
        data,
        "collect_evidence",
        "Collected governed purchase evidence",
        status="running",
    )
    await _tool_calls(
        data,
        [
            _tool_record(
                data,
                "inventory.query",
                request["material_id"],
                evidence_refs[0]["summary"],
                evidence_refs=[evidence_refs[0]],
            ),
            _tool_record(
                data,
                "contract.retrieve",
                f"{request['supplier_id']}/{request['material_id']}",
                evidence_refs[1]["summary"],
                evidence_refs=[evidence_refs[1]],
            ),
            _tool_record(
                data,
                "budget.check",
                f"{request['material_id']}@{request['unit_price']}",
                evidence_refs[2]["summary"],
                evidence_refs=[evidence_refs[2]],
            ),
            _tool_record(
                data,
                "supplier.risk",
                request["supplier_id"],
                evidence_refs[3]["summary"],
                evidence_refs=[evidence_refs[3]],
            ),
        ],
    )
    missing = _missing_evidence_sources(evidence_refs)
    if not missing:
        evidence_refs = await _append_purchase_documents(data, evidence_refs, request)
    await data.async_set_state("evidence_refs", evidence_refs, emit=False)
    await data.async_set_state("missing_evidence_sources", missing, emit=False)
    if missing:
        await _trace(data, "collect_evidence", "incomplete")
        await _audit(data, "collect_evidence", request["request_id"], "evidence_missing")
        await data.async_emit(EVIDENCE_MISSING, missing)
        return
    await _trace(data, "collect_evidence", "ok")
    await _audit(data, "collect_evidence", request["request_id"], "ok")
    await data.async_emit(EVIDENCE_READY, evidence_refs)

def _evidence_interrupt_id(task_id: str) -> str:
    return f"evidence:{task_id}"

async def wait_for_evidence(data: Any) -> Any:
    """停住等待补证。变更单尚未生成。"""
    if data.get_state("business_patch", None):
        raise RuntimeError("证据未齐不得生成变更单")
    task = await _set_task(data, status="waiting_evidence")
    missing = data.get_state("missing_evidence_sources") or []
    await _checkpoint(data, "wait_for_evidence", "Waiting for supplementary evidence")
    await _trace(data, "wait_for_evidence", "waiting_evidence")
    return await data.async_pause_for(
        type="evidence",
        payload={
            "task_id": task["task_id"],
            "missing_evidence_sources": missing,
        },
        resume_to="next",
        interrupt_id=_evidence_interrupt_id(task["task_id"]),
    )

async def apply_supplement(data: Any) -> None:
    """把补证写回证据列表。仍然缺失则继续等待，齐了才允许起草。"""
    supplied = _resume_value(data)
    if isinstance(supplied, dict) and supplied.get("terminated") is True:
        await data.async_emit(ROUTE_TERMINATED, supplied)
        return
    if data.get_state("business_patch", None):
        raise RuntimeError("证据未齐不得生成变更单")
    summaries = {}
    if isinstance(supplied, dict):
        summaries = supplied.get("summaries") or {}
    evidence_refs = [dict(item) for item in data.get_state("evidence_refs") or []]
    for item in evidence_refs:
        text = summaries.get(item.get("source"))
        if isinstance(text, str) and text.strip():
            item["summary"] = text.strip()
    await data.async_set_state("evidence_refs", evidence_refs, emit=False)
    missing = _missing_evidence_sources(evidence_refs)
    if not missing:
        evidence_refs = await _append_purchase_documents(data, evidence_refs, data.get_state("request") or {})
    await data.async_set_state("evidence_refs", evidence_refs, emit=False)
    await data.async_set_state("missing_evidence_sources", missing, emit=False)
    if missing:
        await data.async_emit(EVIDENCE_MISSING, missing)
        return
    await data.async_emit(EVIDENCE_READY, evidence_refs)

async def summarize_purchase_evidence(data: Any) -> None:
    """四份证据已经齐备。按路由结果写采购证据摘要，并记下模型费用。"""
    evidence_refs = list(data.get_state("evidence_refs") or [])
    if _missing_evidence_sources(evidence_refs):
        raise RuntimeError("证据未齐不得调用采购摘要")
    request = data.get_state("request") or {}
    task = data.get_state("task") or {}
    adapter = data.get_resource("llm", None)
    record = await summarize_evidence_materials(
        evidence_refs,
        tenant_id=str(task.get("tenant_id") or request.get("tenant_id") or ""),
        task_id=str(task.get("task_id") or ""),
        adapter=adapter,
        traceparent=str(data.get_state("traceparent") or ""),
    )
    await data.async_set_state("evidence_summary", record, emit=False)
    await data.async_append_state("cost_tags", record["cost_tag"], emit=False)
    await _checkpoint(
        data,
        "summarize_purchase_evidence",
        "Summarized purchase evidence",
    )
    await _tool_call(
        data,
        "llm.purchase_evidence_summary",
        ",".join(REQUIRED_EVIDENCE_SOURCES),
        record.get("summary") or "",
        evidence_refs=evidence_refs,
        status="ok" if not record.get("error_type") else "error",
        error_type=record.get("error_type"),
    )
    await _trace(data, "summarize_purchase_evidence", record.get("route_status") or "ok")
    await _audit(
        data,
        "summarize_purchase_evidence",
        str(request.get("request_id") or task.get("task_id") or ""),
        str(record.get("route_status") or "ok"),
    )

def _resume_value(data: Any) -> Any:
    if getattr(data, "is_resume", False):
        resume = getattr(data, "resume", None)
        if resume is not None and hasattr(resume, "value"):
            return resume.value
    return data.value
