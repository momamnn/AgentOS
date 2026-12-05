"""一次采购。校验通过后，同一张补丁完成编排、授权、回写、记账和观测。"""

from __future__ import annotations

from typing import Any

from purchase_os.identity import acting_user, ensure_can_decide, ensure_can_evidence, ensure_can_cancel
from purchase_os.connectors.errors import error_text
from purchase_os.contract.contracts import build_validation_result
from purchase_os.contract.promote import promote_business_patch
from purchase_os.domain.models import (
    BusinessPatch,
    EvidenceRef,
    PolicyDecision,
    TaskRun,
    WriteBackResult,
    to_plain,
)
from purchase_os.observe.scenario import run_observation
from purchase_os.application.dependencies import business_ports
from purchase_os.application.ports import BusinessPorts
from purchase_os.application.ports import SnapshotRepository
from purchase_os.procurement.flow import (
    PurchaseSession,
    open_purchase,
    resume_approval,
    resume_evidence,
)
from purchase_os.procurement.risk import approval_reason
from purchase_os.policy_opa.policy_flow import PolicyContext, evaluate_patch_policy

_TASK_STATUSES = {
    "created",
    "running",
    "waiting_approval",
    "denied",
    "compensating",
    "failed",
    "cancelled",
    "completed",
}


def _same_purchase(request: dict[str, Any], patch: dict[str, Any]) -> bool:
    """申请和补丁的物料、供应商、数量、单价必须是同一笔。"""
    change = patch.get("proposed_change")
    if not isinstance(change, dict):
        return False
    try:
        return (
            change.get("material_id") == request.get("material_id")
            and change.get("supplier_id") == request.get("supplier_id")
            and change.get("quantity") == request.get("quantity")
            and float(change.get("unit_price")) == float(request.get("unit_price"))
        )
    except (TypeError, ValueError):
        return False


def _mismatch_result(patch: dict[str, Any]) -> dict[str, Any]:
    return {
        "contract": {
            "status": "semantic_invalid",
            "patch_id": patch.get("patch_id"),
            "issues": [{"code": "request_patch_mismatch", "field": "proposed_change"}],
        }
    }


def _evidence_from_patch(patch: dict[str, Any]) -> list[EvidenceRef]:
    return [
        EvidenceRef(
            evidence_id=item["evidence_id"],
            source=item.get("source") or item.get("source_type") or "",
            summary=item.get("summary") or "",
            permission_tags=list(item.get("permission_tags") or []),
            uri=item.get("uri"),
        )
        for item in patch.get("evidence_refs") or []
        if isinstance(item, dict)
    ]


def evaluate_flow_policy(task: dict[str, Any], patch: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """把编排现场转成 OPA 输入。结论在回写前给出，并原样返回给流程分流。"""
    evidence = _evidence_from_patch(patch)
    status = task.get("status")
    task_run = TaskRun(
        task_id=task["task_id"],
        goal=task["goal"],
        requester=task["requester"],
        tenant_id=task["tenant_id"],
        status=status if status in _TASK_STATUSES else "running",
        patch_id=patch["patch_id"],
    )
    business_patch = BusinessPatch(
        patch_id=patch["patch_id"],
        target_system=patch["target_system"],
        target_object=patch["target_object"],
        operation=patch.get("operation") or "create",
        proposed_change=dict(patch["proposed_change"]),
        evidence_refs=evidence,
        risk_level=patch["risk_level"],
        idempotency_key=patch["idempotency_key"],
        approval_required=bool(patch["approval_required"]),
        status=patch.get("status") or "draft",
        approval_token=patch.get("approval_token"),
        created_by_agent=patch.get("created_by_agent"),
    )
    decision = evaluate_patch_policy(
        task_run,
        business_patch,
        PolicyContext(
            user_roles=list(context["user_roles"]),
            tenant_id=context["tenant_id"],
            allowed_systems=list(context["allowed_systems"]),
        ),
    )
    return to_plain(decision)


def _observation_objects(
    snapshot: dict[str, Any],
    promoted: dict[str, Any],
) -> tuple[TaskRun, BusinessPatch, PolicyDecision | None, WriteBackResult | None]:
    """用流程现场组装观测对象。证据未齐时退回契约补丁，不另造一笔采购。"""
    task_state = snapshot["task"]
    patch_state = snapshot.get("business_patch") or promoted
    decision_state = snapshot.get("policy_decision") or {}
    write_state = snapshot.get("writeback_result") or {}
    task = TaskRun(
        task_id=task_state["task_id"],
        goal=task_state["goal"],
        requester=task_state["requester"],
        tenant_id=task_state["tenant_id"],
        status=task_state.get("status") or "running",
        patch_id=patch_state.get("patch_id"),
    )
    patch = BusinessPatch(
        patch_id=patch_state["patch_id"],
        target_system=patch_state["target_system"],
        target_object=patch_state["target_object"],
        operation=patch_state.get("operation") or "create",
        proposed_change=dict(patch_state["proposed_change"]),
        evidence_refs=_evidence_from_patch(patch_state),
        risk_level=patch_state["risk_level"],
        idempotency_key=patch_state["idempotency_key"],
        approval_required=bool(patch_state["approval_required"]),
        status=patch_state.get("status") or "draft",
        approval_id=patch_state.get("approval_id"),
        approval_token=patch_state.get("approval_token"),
        created_by_agent=patch_state.get("created_by_agent"),
    )
    decision = None
    if decision_state.get("decision_id") and decision_state.get("decision"):
        decision = PolicyDecision(
            decision_id=decision_state["decision_id"],
            decision=decision_state["decision"],
            reason=decision_state.get("reason") or "",
            approval_required=bool(decision_state.get("approval_required")),
            approver_role=decision_state.get("approver_role"),
            expires_at=decision_state.get("expires_at"),
        )
    writeback = None
    if write_state.get("write_id"):
        writeback = WriteBackResult(
            write_id=write_state["write_id"],
            target_system=write_state["target_system"],
            target_object=write_state["target_object"],
            idempotency_key=write_state["idempotency_key"],
            created=bool(write_state.get("created")),
            message=write_state.get("message") or "",
            written_at=write_state.get("written_at"),
        )
    return task, patch, decision, writeback


def _db_path(db_path: str | None, ports: BusinessPorts) -> str:
    """这次记账要写的任务库。队列把路径传进来；不传时用端口默认库。"""
    return str(db_path or ports.tasks.default_db)


def _task_facts(snapshot: dict[str, Any]) -> dict[str, Any]:
    """收出审批、写回和策略事实。快照在恢复后不会更新，这份单独写。"""
    task = snapshot.get("task") or {}
    request = snapshot.get("request") or {}
    patch = snapshot.get("business_patch") or {}
    quantity = request.get("quantity")
    price = request.get("unit_price")
    amount = None
    if isinstance(quantity, (int, float)) and isinstance(price, (int, float)):
        amount = round(float(quantity) * float(price), 2)
    evidence = [
        {
            "source": item.get("source"),
            "summary": str(item.get("summary") or "")[:4000],
        }
        for item in snapshot.get("evidence_refs") or []
        if isinstance(item, dict)
    ]
    return {
        "task_id": task.get("task_id"),
        "request_id": request.get("request_id"),
        "idempotency_key": patch.get("idempotency_key"),
        "material_id": request.get("material_id"),
        "supplier_id": request.get("supplier_id"),
        "quantity": quantity,
        "unit_price": price,
        "amount": amount,
        "evidence": evidence,
        "evidence_summary": snapshot.get("evidence_summary"),
        "cost_tags": list(snapshot.get("cost_tags") or []),
        "trace_id": snapshot.get("trace_id"),
        "checkpoints": list(snapshot.get("checkpoints") or []),
        "approval": _latest_approval(snapshot.get("approval_requests")),
        "writeback": _writeback_facts(
            snapshot.get("writeback_result"),
            snapshot.get("writeback_attempts", 0),
        ),
        "policy": _policy_facts(snapshot.get("policy_decision")),
    }


def _latest_approval(requests: Any) -> dict[str, Any] | None:
    if not isinstance(requests, list) or not requests:
        return None
    latest = requests[-1]
    if not isinstance(latest, dict):
        return None
    return {
        key: latest.get(key)
        for key in (
            "status",
            "approver_role",
            "requested_at",
            "decided_at",
            "decided_by",
            "reason",
        )
    }


def _writeback_facts(writeback: Any, attempts: Any) -> dict[str, Any] | None:
    if not isinstance(writeback, dict) or not writeback.get("write_id"):
        return None
    return {
        "write_id": writeback.get("write_id"),
        "created": writeback.get("created"),
        "written_at": writeback.get("written_at"),
        "attempts": attempts or 0,
    }


def _policy_facts(decision: Any) -> dict[str, Any] | None:
    if not isinstance(decision, dict):
        return None
    return {
        key: decision.get(key)
        for key in ("decision", "reason", "approver_role", "decision_id")
    }


def _reason_of(snapshot: dict[str, Any], approval_status: str) -> str | None:
    """把流程现场收成一句给人看的原因。完成的采购不保留旧原因。"""
    task = snapshot.get("task") or {}
    status = task.get("status")
    decision = snapshot.get("policy_decision") or {}
    if approval_status == "rejected":
        return "审批拒绝"
    if status == "waiting_evidence":
        missing = snapshot.get("missing_evidence_sources") or []
        return "缺证：" + "、".join(str(item) for item in missing) if missing else "等待补证"
    if status == "waiting_approval":
        return approval_reason(snapshot.get("business_patch") or {}, decision) or "等待审批"
    if status == "denied":
        return str(snapshot.get("block_reason") or decision.get("reason") or "策略拒绝")
    if status in {"failed", "compensating"}:
        return error_text(snapshot.get("last_error_type"), "回写失败，转人工接管")
    if status == "cancelled":
        return str(snapshot.get("cancel_reason") or "人工终止")
    return None


def _persist(
    snapshot: dict[str, Any],
    request: dict[str, Any],
    approval_status: str,
    db_path: str | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    ports = ports or business_ports()
    """按流程状态记账。等待审批与缺证留下原状态；补偿记为失败，不写成审批拒绝。"""
    task = snapshot["task"]
    ports.snapshots.write_facts(str(task.get("task_id") or ""), _task_facts(snapshot))
    status = task.get("status")
    writeback = snapshot.get("writeback_result") or {}
    write_id = writeback.get("write_id")
    approval = None
    if approval_status == "approved":
        approval = "approved"
    elif approval_status == "rejected":
        approval = "rejected"
    if status == "completed":
        record_status = "completed"
        record_id = write_id
        if writeback.get("created") is False and write_id:
            # 幂等命中：这次没有新开单据，收据仍指向原单，但标出是重放。
            record_id = f"{write_id}:replay"
    elif status == "waiting_evidence":
        record_status = "waiting_evidence"
        record_id = None
    elif status == "waiting_approval":
        record_status = "waiting_approval"
        record_id = None
    elif status == "denied":
        record_status = "denied"
        record_id = None
    elif status == "cancelled":
        record_status = "cancelled"
        record_id = None
    elif status in {"failed", "compensating"}:
        record_status = "failed"
        record_id = None
    else:
        raise RuntimeError(f"无法记账的采购状态: {status}")
    return ports.tasks.record_outcome(
        task["task_id"],
        request["material_id"],
        record_status,
        approval=approval,
        record_id=record_id,
        reason=_reason_of(snapshot, approval_status),
        db_path=_db_path(db_path, ports),
    )


def _result(
    snapshot: dict[str, Any],
    promoted: dict[str, Any],
    validation: dict[str, Any],
    approval_status: str,
    recorded: dict[str, Any],
    observation: dict[str, Any],
) -> dict[str, Any]:
    task = snapshot.get("task") or {}
    patch = snapshot.get("business_patch") or {}
    decision = snapshot.get("policy_decision") or {}
    writeback = snapshot.get("writeback_result") or {}
    return {
        "task_id": task.get("task_id"),
        "patch_id": patch.get("patch_id") or promoted.get("patch_id"),
        "idempotency_key": patch.get("idempotency_key") or promoted.get("idempotency_key"),
        "contract_status": validation["status"],
        "task_status": task.get("status"),
        "patch_status": patch.get("status") or "not_drafted",
        "policy_decision": decision.get("decision"),
        "policy_reason": decision.get("reason"),
        "decision_id": decision.get("decision_id"),
        "approval_required": decision.get("approval_required"),
        "approval_status": approval_status,
        "writeback_created": writeback.get("created"),
        "writeback_attempts": snapshot.get("writeback_attempts", 0),
        "write_id": writeback.get("write_id"),
        "task_record_status": recorded["status"],
        "task_record_reason": recorded.get("reason"),
        "record_id": recorded.get("record_id"),
        "trace_id": snapshot.get("trace_id") or observation["otel"]["trace_id"],
        "policy": decision or None,
        "llm": _llm_view(snapshot.get("evidence_summary")),
    }


async def _snapshot(execution: Any, *, cancel_pending: bool) -> dict[str, Any]:
    if cancel_pending:
        snapshot = await execution.async_close(pending_interrupts="cancel")
    else:
        snapshot = await execution.async_close()
    if not isinstance(snapshot, dict):
        raise RuntimeError("采购流程没有返回现场快照")
    return snapshot


async def _finish(
    snapshot: dict[str, Any],
    request: dict[str, Any],
    promoted: dict[str, Any],
    validation: dict[str, Any],
    approval_status: str,
    db_path: str | None,
    ports: BusinessPorts,
) -> dict[str, Any]:
    recorded = _persist(snapshot, request, approval_status, db_path, ports)
    task, patch, decision, writeback = _observation_objects(snapshot, promoted)
    observation = run_observation(
        task,
        patch,
        decision,
        writeback,
        executed=True,
        traceparent=str(snapshot.get("traceparent") or ""),
    )
    return _result(snapshot, promoted, validation, approval_status, recorded, observation)


async def run_purchase(
    request: dict[str, Any],
    connector: dict[str, Any],
    policy: dict[str, Any],
    patch: dict[str, Any],
    user_id: str = "admin",
    task_id: str | None = None,
    db_path: str | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    """完成同一笔采购。需要审批或缺证时把现场写入文件并返回，不在本次调用里假装审批结束。"""
    ports = ports or business_ports()
    validation = build_validation_result(patch)
    if validation["status"] == "invalid":
        return {"contract": validation}
    if not _same_purchase(request, patch):
        return _mismatch_result(patch)
    if validation["status"] != "semantic_valid":
        return {"contract": validation}

    promoted, store = _init_purchase_resources(patch, ports)
    tenant_id = str(request.get("tenant_id") or "")
    actor = acting_user(user_id)
    async with ports.connector(
            connector,
            user_id=actor,
            tenant_id=tenant_id,
            principal=ports.principal,
        ) as mcp:
        session = await open_purchase(
            request,
            connector=mcp,
            policy_context=policy,
            snapshot_store=store,
            business_patch=promoted,
            policy_evaluator=evaluate_flow_policy,
            task_id=task_id,
            principal=ports.principal,
        )
        execution = session.execution
        if execution.is_waiting():
            return _waiting_purchase(
                session, connector, validation, promoted, actor, tenant_id, db_path, ports
            )
        snapshot = await _snapshot(execution, cancel_pending=False)
    return await _finish(snapshot, request, promoted, validation, "not_requested", db_path, ports)


def _init_purchase_resources(
    patch: dict[str, Any],
    ports: BusinessPorts,
) -> tuple[dict[str, Any], SnapshotRepository]:
    """初始化本轮一定要用的补丁和文件账本。客户端由随后的 open_mcp 连到后台服务。"""
    return to_plain(promote_business_patch(patch)), ports.snapshots


def _waiting_purchase(
    session: PurchaseSession,
    connector: dict[str, Any],
    validation: dict[str, Any],
    promoted: dict[str, Any],
    user_id: str,
    tenant_id: str,
    db_path: str | None,
    ports: BusinessPorts,
) -> dict[str, Any]:
    """把暂停索引写成文件。调用方以后用补丁号或任务号恢复。"""
    execution = session.execution
    pending = execution.get_pending_interrupts()
    interrupt_id, interrupt = next(iter(pending.items()))
    task = execution.result.get_state("task") or {}
    flow_patch = execution.result.get_state("business_patch") or {}
    interrupt_type = interrupt.get("type")
    interrupt_payload = interrupt.get("payload") if isinstance(interrupt, dict) else {}
    if not isinstance(interrupt_payload, dict):
        interrupt_payload = {}
    missing_sources = list(interrupt_payload.get("missing_evidence_sources") or [])
    evidence_refs = execution.result.get_state("evidence_refs") or []
    key = flow_patch.get("patch_id") or f"evidence-{task.get('task_id')}"
    record = {
        "kind": "purchase",
        "run_id": session.snapshot_store.last_run_id,
        "interrupt_id": interrupt_id,
        "interrupt_type": interrupt_type,
        "task_id": task.get("task_id"),
        "patch_id": flow_patch.get("patch_id") or promoted.get("patch_id"),
        "idempotency_key": flow_patch.get("idempotency_key") or promoted.get("idempotency_key"),
        "connector": connector,
        "request_id": (execution.result.get_state("request") or {}).get("request_id"),
        "user_id": user_id,
        "tenant_id": tenant_id,
        "missing_evidence_sources": missing_sources,
    }
    path = session.snapshot_store.write_waiting(str(key), record)
    session.snapshot_store.write_facts(
        str(task.get("task_id") or ""),
        _task_facts(
            {
                "task": task,
                "approval_requests": execution.result.get_state("approval_requests"),
                "writeback_result": execution.result.get_state("writeback_result"),
                "writeback_attempts": execution.result.get_state("writeback_attempts", 0),
                "policy_decision": execution.result.get_state("policy_decision"),
            }
        ),
    )
    if interrupt_type == "evidence":
        waiting_reason = (
            "缺证：" + "、".join(str(item) for item in missing_sources)
            if missing_sources
            else "等待补证"
        )
    else:
        decision = execution.result.get_state("policy_decision") or {}
        waiting_reason = approval_reason(flow_patch or {}, decision) or "等待审批"
    _persist_waiting(
        task,
        execution.result.get_state("request") or {"material_id": "unknown"},
        db_path,
        waiting_reason,
        ports,
    )
    return {
        "waiting": interrupt_type,
        "contract_status": validation["status"],
        "task_id": task.get("task_id"),
        "task_status": task.get("status"),
        "task_record_reason": waiting_reason,
        "patch_id": record["patch_id"],
        "patch_status": flow_patch.get("status") or "not_drafted",
        "idempotency_key": record["idempotency_key"],
        "policy_decision": (execution.result.get_state("policy_decision") or {}).get("decision"),
        "approval_status": "not_requested",
        "write_id": None,
        "record_id": None,
        "task_record_status": task.get("status"),
        "run_id": record["run_id"],
        "interrupt_id": interrupt_id,
        "waiting_path": str(path),
        "trace_id": None,
        "missing_evidence_sources": missing_sources,
        "evidence": [
            {"source": item.get("source"), "summary": item.get("summary") or ""}
            for item in evidence_refs
            if isinstance(item, dict)
        ],
        "llm": _llm_view(execution.result.get_state("evidence_summary", None)),
    }


def _llm_view(record: Any) -> dict[str, Any] | None:
    """把采购摘要调用记录收成调用方能直接看的结果。"""
    if not isinstance(record, dict):
        return None
    return {
        "summary": record.get("summary") or "",
        "source": record.get("source"),
        "called": record.get("called"),
        "alias": record.get("alias"),
        "profile": record.get("profile"),
        "version": record.get("version"),
        "upstream_model": record.get("upstream_model"),
        "adapter_version": record.get("adapter_version"),
        "route_status": record.get("route_status"),
        "estimated_cost": record.get("estimated_cost"),
        "actual_cost": record.get("actual_cost"),
        "quality_degraded": record.get("quality_degraded"),
    }


def _persist_waiting(
    task: dict[str, Any],
    request: dict[str, Any],
    db_path: str | None,
    reason: str | None,
    ports: BusinessPorts,
) -> None:
    if not task.get("task_id"):
        return
    status = task.get("status")
    if status not in {"waiting_approval", "waiting_evidence"}:
        return
    ports.tasks.record_outcome(
        task["task_id"],
        str(request.get("material_id") or "unknown-equipment"),
        status,
        reason=reason,
        db_path=_db_path(db_path, ports),
    )


async def resume_purchase_evidence(
    task_id: str,
    summaries: dict[str, str],
    user_id: str = "admin",
    db_path: str | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    """从缺证现场继续。摘要补齐后可能改成等待审批，或直接结束。"""
    ports = ports or business_ports()
    store = ports.snapshots
    actor = acting_user(user_id)
    evidence_key = f"evidence-{task_id}"
    waiting = store.read_waiting(evidence_key, user_id=actor)
    ensure_can_evidence(waiting, actor)
    if waiting.get("interrupt_type") != "evidence":
        raise RuntimeError("该现场不是在等待补证")
    saved = await store.get_snapshot(str(waiting["run_id"]))
    if saved is None:
        raise RuntimeError("找不到采购快照文件")
    connector = waiting.get("connector") or {}
    tenant_id = str(waiting.get("tenant_id") or "")
    async with ports.connector(
            connector,
            user_id=actor,
            tenant_id=tenant_id,
            principal=ports.principal,
        ) as mcp:
        execution = build_loaded_execution(saved, mcp, store, ports.principal)
        await execution.async_load(
            saved,
            runtime_resources={
                "connector": mcp,
                "snapshot_store": store,
                "policy": evaluate_flow_policy,
            },
        )
        session = PurchaseSession(execution, mcp, store)
        await resume_evidence(session, summaries)
        if execution.is_waiting():
            promoted = execution.result.get_state("business_patch") or {}
            result = _waiting_purchase(
                session,
                connector,
                {"status": "semantic_valid"},
                promoted,
                actor,
                tenant_id,
                db_path,
                ports,
            )
        else:
            snapshot = await _snapshot(execution, cancel_pending=False)
            promoted = snapshot.get("business_patch") or {}
            result = await _finish(
                snapshot,
                snapshot.get("request") or {"material_id": "unknown"},
                promoted,
                {"status": "semantic_valid"},
                "not_requested",
                db_path,
                ports,
            )
    if result.get("waiting") != "evidence":
        store.delete_waiting(evidence_key, tenant_id=tenant_id)
    return result


def _waiting_lookup_key(waiting: dict[str, Any], task_id: str) -> str:
    if waiting.get("interrupt_type") == "evidence":
        return f"evidence-{task_id}"
    return str(waiting.get("patch_id") or task_id)


async def terminate_purchase(
    task_id: str,
    user_id: str = "admin",
    db_path: str | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    """终止还停着的采购。任务库记为取消，不回写。"""
    ports = ports or business_ports()
    store = ports.snapshots
    actor = acting_user(user_id)
    waiting = store.find_waiting_task(task_id, "purchase", actor)
    ensure_can_cancel(waiting, actor)
    saved = await store.get_snapshot(str(waiting["run_id"]))
    if saved is None:
        raise RuntimeError("找不到采购快照文件")
    if (saved.get("writeback_result") or {}).get("write_id"):
        raise RuntimeError("已经回写的流程不能终止")
    connector = waiting.get("connector") or {}
    tenant_id = str(waiting.get("tenant_id") or "")
    async with ports.connector(
            connector,
            user_id=actor,
            tenant_id=tenant_id,
            principal=ports.principal,
        ) as mcp:
        execution = build_loaded_execution(saved, mcp, store, ports.principal)
        await execution.async_load(
            saved,
            runtime_resources={
                "connector": mcp,
                "snapshot_store": store,
                "policy": evaluate_flow_policy,
            },
        )
        await execution.async_continue_with(
            str(waiting["interrupt_id"]),
            {"terminated": True},
            resume_request_id=f"terminate:{task_id}",
        )
        if execution.is_waiting():
            raise RuntimeError("终止后流程仍在等待")
        snapshot = await _snapshot(execution, cancel_pending=False)
    store.delete_waiting(_waiting_lookup_key(waiting, task_id), tenant_id=tenant_id)
    request = snapshot.get("request") or {"material_id": "unknown"}
    promoted = snapshot.get("business_patch") or {}
    if promoted.get("patch_id"):
        return await _finish(
            snapshot,
            request,
            promoted,
            {"status": "semantic_valid"},
            "not_requested",
            db_path,
            ports,
        )
    recorded = ports.tasks.record_outcome(
        str((snapshot.get("task") or {}).get("task_id") or task_id),
        str(request.get("material_id") or "unknown"),
        "cancelled",
        reason=str(snapshot.get("cancel_reason") or "人工终止"),
        db_path=_db_path(db_path, ports),
    )
    task = snapshot.get("task") or {}
    return {
        "task_id": task.get("task_id"),
        "task_status": "cancelled",
        "task_record_status": recorded["status"],
        "patch_id": None,
        "patch_status": "not_drafted",
        "waiting": None,
        "write_id": None,
        "record_id": None,
        "approval_status": "not_requested",
        "cancel_reason": snapshot.get("cancel_reason") or "人工终止",
    }


async def resume_purchase(
    patch_id: str,
    decision: dict[str, Any],
    user_id: str = "admin",
    db_path: str | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    """从文件装回暂停的采购，并用外部给出的审批结论继续。"""
    ports = ports or business_ports()
    store = ports.snapshots
    # 账本先建好，再按暂停现场里的开关连接后台服务。
    actor = acting_user(user_id)
    waiting = store.read_waiting(patch_id, user_id=actor)
    ensure_can_decide(waiting, actor)
    if waiting.get("interrupt_type") != "approval":
        raise RuntimeError("该现场不是在等待审批")
    saved = await store.get_snapshot(str(waiting["run_id"]))
    if saved is None:
        raise RuntimeError("找不到采购快照文件")
    connector = waiting.get("connector") or {}
    async with ports.connector(
        connector,
        user_id=actor,
        tenant_id=str(waiting.get("tenant_id") or ""),
        principal=ports.principal,
    ) as mcp:
        execution = build_loaded_execution(saved, mcp, store, ports.principal)
        await execution.async_load(
            saved,
            runtime_resources={
                "connector": mcp,
                "snapshot_store": store,
                "policy": evaluate_flow_policy,
            },
        )
        session = PurchaseSession(execution, mcp, store)
        await resume_approval(session, decision)
        snapshot = await _snapshot(execution, cancel_pending=False)
    store.delete_waiting(patch_id, tenant_id=str(waiting.get("tenant_id") or ""))
    approval_status = "approved" if decision.get("approved") else "rejected"
    promoted = snapshot.get("business_patch") or {}
    return await _finish(
        snapshot,
        snapshot.get("request") or {"material_id": "unknown"},
        promoted,
        {"status": "semantic_valid"},
        approval_status,
        db_path,
        ports,
    )


def build_loaded_execution(
    saved: dict[str, Any],
    connector: Any,
    store: SnapshotRepository,
    principal: str = "",
) -> Any:
    from purchase_os.procurement.flow import build_purchase_flow

    resources = {
        "connector": connector,
        "snapshot_store": store,
        "policy": evaluate_flow_policy,
        "principal": principal,
    }
    execution = build_purchase_flow().create_execution(
        auto_close=False,
        record_store=False,
        runtime_resources=resources,
    )
    return execution


async def run_all_purchases(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """运行已经读成 JSON 的采购组合。读文件失败的组合只保留错误。"""
    results: list[dict[str, Any]] = []
    for case in cases:
        if "error" in case:
            results.append(case)
            continue
        request, connector, policy, patch = case["inputs"]
        case["result"] = await run_purchase(request, connector, policy, patch)
        results.append(case)
    return results

