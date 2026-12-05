"""一次设备工单。跑完流程后记账，并在已有补丁时做观测。"""

from __future__ import annotations

from typing import Any

from purchase_os.domain.models import (
    BusinessPatch,
    EvidenceRef,
    PolicyDecision,
    TaskRun,
    WriteBackResult,
)
from purchase_os.identity import acting_user, ensure_can_cancel, ensure_can_decide
from purchase_os.connectors.errors import error_text
from purchase_os.observe.scenario import run_observation
from purchase_os.application.dependencies import business_ports
from purchase_os.application.ports import BusinessPorts
from purchase_os.application.ports import SnapshotRepository
from purchase_os.work_orders.flow import execute_work_order, resume_work_approval

_TASK_STATUSES = {
    "created",
    "running",
    "waiting_approval",
    "blocked",
    "denied",
    "compensating",
    "failed",
    "cancelled",
    "completed",
}


def _evidence(patch: dict[str, Any]) -> list[EvidenceRef]:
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


def _db_path(db_path: str | None, ports: BusinessPorts) -> str:
    """这次记账要写的任务库。队列把路径传进来；不传时用端口默认库。"""
    return str(db_path or ports.tasks.default_db)


_BLOCK_TEXT = {
    "need_more_info": "信息不足，需补充后重提",
    "expert_review_required": "资料过期，需专家复核",
}


def _reason_of(snapshot: dict[str, Any]) -> str | None:
    """把工单现场收成一句给人看的原因。正常完成时不保留旧原因。"""
    task = snapshot.get("task") or {}
    status = task.get("status")
    if status == "blocked":
        code = str(snapshot.get("block_reason") or "")
        return _BLOCK_TEXT.get(code, code or "不能继续")
    if status == "denied":
        return "人工确认被拒绝"
    if status == "waiting_approval":
        return "等待人工确认"
    if status == "failed":
        return error_text(snapshot.get("last_error_type"), "CRM 回写失败，转人工接管")
    if status == "cancelled":
        return "人工终止"
    if status == "completed" and snapshot.get("feedback_warning"):
        return f"收尾告警：{snapshot['feedback_warning']}"
    return None


def _work_order_facts(snapshot: dict[str, Any]) -> dict[str, Any]:
    """收出工单的审批和写回事实。快照恢复后不更新，这份单独写。"""
    task = snapshot.get("task") or {}
    status = str(snapshot.get("approval_status") or "not_requested")
    approval = None
    if status in {"approved", "rejected", "requested"}:
        approval = {
            "status": status,
            "approver_role": "service_manager",
            "requested_at": snapshot.get("approval_requested_at"),
            "decided_at": snapshot.get("approval_decided_at"),
            "decided_by": snapshot.get("approval_decided_by"),
            "reason": snapshot.get("approval_reason") or "",
        }
    writeback = snapshot.get("writeback_result") or {}
    write_facts = None
    if isinstance(writeback, dict) and writeback.get("write_id"):
        write_facts = {
            "write_id": writeback.get("write_id"),
            "created": writeback.get("created"),
            "written_at": writeback.get("written_at"),
            "attempts": snapshot.get("writeback_attempts", 0),
        }
    return {
        "task_id": task.get("task_id"),
        "work_order_id": (
            (snapshot.get("work_order_patch") or {}).get("proposed_change") or {}
        ).get("work_order_id"),
        "approval": approval,
        "writeback": write_facts,
        "policy": None,
    }


def _persist(snapshot: dict[str, Any], db_path: str | None = None, ports: BusinessPorts | None = None) -> dict[str, Any]:
    ports = ports or business_ports()
    """按工单终态记账。重放命中原工单时，收据编号加上 replay，避免和第一次冲突。"""
    task = snapshot["task"]
    ports.snapshots.write_facts(str(task.get("task_id") or ""), _work_order_facts(snapshot))
    status = task.get("status")
    writeback = snapshot.get("writeback_result") or {}
    write_id = writeback.get("write_id")
    approval = snapshot.get("approval_status")
    approval_value = approval if approval in {"approved", "rejected"} else None
    record_id = None
    if status == "completed":
        record_status = "completed"
        record_id = write_id
        if writeback.get("created") is False and write_id:
            record_id = f"{write_id}:replay"
    elif status == "waiting_approval":
        record_status = "waiting_approval"
    elif status == "blocked":
        record_status = "blocked"
    elif status == "denied":
        record_status = "denied"
    elif status == "cancelled":
        record_status = "cancelled"
    elif status == "failed":
        record_status = "failed"
    else:
        raise RuntimeError(f"无法记账的设备工单状态: {status}")
    material = str(snapshot.get("equipment_id") or "").strip() or "unknown-equipment"
    return ports.tasks.record_outcome(
        task["task_id"],
        material,
        record_status,
        approval=approval_value,
        record_id=record_id,
        reason=_reason_of(snapshot),
        db_path=_db_path(db_path, ports),
    )


def _confirmation(snapshot: dict[str, Any], task_id: str) -> PolicyDecision | None:
    """把已经做出的人工确认记成允许或拒绝。还没确认时不写策略结论。"""
    status = snapshot.get("approval_status")
    if status == "approved":
        return PolicyDecision(
            decision_id=f"policy_{task_id}",
            decision="allow",
            reason="service manager confirmed the work order",
            approval_required=False,
            approver_role="service_manager",
        )
    if status == "rejected":
        return PolicyDecision(
            decision_id=f"policy_{task_id}",
            decision="deny",
            reason="service manager rejected the work order",
            approval_required=False,
            approver_role="service_manager",
        )
    return None


def _observe(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """有工单补丁时记录这次确认和回写。信息不足或知识过期时还没有补丁。"""
    patch_state = snapshot.get("work_order_patch")
    task_state = snapshot.get("task") or {}
    if not isinstance(patch_state, dict) or not patch_state.get("patch_id"):
        return None
    status = task_state.get("status") or "running"
    if status not in _TASK_STATUSES:
        status = "running"
    task = TaskRun(
        task_id=task_state["task_id"],
        goal=task_state["goal"],
        requester=task_state["requester"],
        tenant_id=task_state["tenant_id"],
        status=status,
        patch_id=patch_state["patch_id"],
    )
    patch = BusinessPatch(
        patch_id=patch_state["patch_id"],
        target_system=patch_state["target_system"],
        target_object=patch_state["target_object"],
        operation=patch_state.get("operation") or "create",
        proposed_change=dict(patch_state["proposed_change"]),
        evidence_refs=_evidence(patch_state),
        risk_level=patch_state["risk_level"],
        idempotency_key=patch_state["idempotency_key"],
        approval_required=bool(patch_state["approval_required"]),
        status=patch_state.get("status") or "draft",
        approval_token=patch_state.get("approval_token"),
        created_by_agent=patch_state.get("created_by_agent"),
    )
    decision = _confirmation(snapshot, task.task_id)
    write_state = snapshot.get("writeback_result") or {}
    writeback = None
    if write_state.get("write_id"):
        writeback = WriteBackResult(
            write_id=write_state["write_id"],
            target_system=write_state["target_system"],
            target_object=write_state["target_object"],
            idempotency_key=write_state["idempotency_key"],
            created=bool(write_state.get("created")),
            message=write_state.get("message") or "",
        )
    return run_observation(
        task,
        patch,
        decision,
        writeback,
        executed=True,
        traceparent=str(snapshot.get("traceparent") or ""),
    )


def _view(
    snapshot: dict[str, Any],
    recorded: dict[str, Any],
    observation: dict[str, Any] | None,
) -> dict[str, Any]:
    task = snapshot.get("task") or {}
    patch = snapshot.get("work_order_patch") or {}
    writeback = snapshot.get("writeback_result") or {}
    return {
        "input_type": "work_order",
        "task_id": task.get("task_id"),
        "task_status": task.get("status"),
        "equipment_id": snapshot.get("equipment_id"),
        "patch_id": patch.get("patch_id"),
        "patch_status": patch.get("status") or "not_drafted",
        "idempotency_key": patch.get("idempotency_key"),
        "approval_status": snapshot.get("approval_status") or "not_requested",
        "knowledge_issue": snapshot.get("knowledge_issue"),
        "block_reason": snapshot.get("block_reason"),
        "feedback_warning": snapshot.get("feedback_warning"),
        "spare_parts": snapshot.get("spare_parts") or [],
        "writeback_created": writeback.get("created"),
        "writeback_attempts": snapshot.get("writeback_attempts", 0),
        "write_id": writeback.get("write_id"),
        "knowledge_update_candidate": snapshot.get("knowledge_update_candidate"),
        "task_record_status": recorded["status"],
        "task_record_reason": recorded.get("reason"),
        "record_id": recorded.get("record_id"),
        "trace_id": snapshot.get("trace_id")
        or (None if observation is None else observation["otel"]["trace_id"]),
        "trace_nodes": [item["node"] for item in snapshot.get("trace") or []],
        "tool_calls": snapshot.get("tool_calls") or [],
        "eval_results": snapshot.get("eval_results") or [],
    }


async def run_work_order(
    order: dict[str, Any],
    connector: Any | None = None,
    user_id: str = "admin",
    task_id: str | None = None,
    db_path: str | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    """跑到确认暂停就把现场写入文件。replay 在同一次 MCP 连接里连续恢复两次。"""
    ports = ports or business_ports()
    store = _init_work_order_store(ports)
    actor = acting_user(user_id)
    tenant_id = str(order.get("tenant_id") or "")
    if connector is None:
        async with ports.connector(
            order,
            user_id=actor,
            tenant_id=tenant_id,
            principal=ports.principal,
        ) as mcp:
            return await _run_with_connector(
                order, mcp, store, actor, tenant_id, task_id, db_path, ports
            )
    return await _run_with_connector(order, connector, store, actor, tenant_id, task_id, db_path, ports)


async def _run_with_connector(
    order: dict[str, Any],
    connector: Any,
    store: SnapshotRepository,
    user_id: str = "admin",
    tenant_id: str = "",
    task_id: str | None = None,
    db_path: str | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    ports = ports or business_ports()
    outcome = await execute_work_order(order, connector, store, task_id, ports.principal)
    if not isinstance(outcome, dict):
        if order.get("replay"):
            outcome = await _resume_open(outcome, _approval_decision(order), store, db_path, ports)
            second = await execute_work_order(order, connector, store, task_id, ports.principal)
            if not isinstance(second, dict):
                second = await _resume_open(second, _approval_decision(order), store, db_path, ports)
            return second
        return _waiting_work_order(outcome, order, store, user_id, tenant_id, db_path, ports)
    recorded = _persist(outcome, db_path, ports)
    observation = _observe(outcome)
    return _view(outcome, recorded, observation)


def _approval_decision(order: dict[str, Any]) -> dict[str, Any]:
    approved = not bool(order.get("reject_approval", False))
    return {
        "approval_id": "oa_replay",
        "approved": approved,
        "approver": "service_manager",
        "reason": "approved" if approved else "budget owner rejected",
    }


async def _resume_open(
    execution: Any,
    decision: dict[str, Any],
    store: SnapshotRepository,
    db_path: str | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    ports = ports or business_ports()
    await resume_work_approval(execution, decision)
    snapshot = await execution.async_close()
    if not isinstance(snapshot, dict):
        raise RuntimeError("设备工单没有返回现场快照")
    patch_id = (snapshot.get("work_order_patch") or {}).get("patch_id")
    if patch_id:
        store.delete_waiting(str(patch_id))
    recorded = _persist(snapshot, db_path, ports)
    observation = _observe(snapshot)
    return _view(snapshot, recorded, observation)


def _waiting_work_order(
    execution: Any,
    order: dict[str, Any],
    store: SnapshotRepository,
    user_id: str = "admin",
    tenant_id: str = "",
    db_path: str | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    ports = ports or business_ports()
    pending = execution.get_pending_interrupts()
    interrupt_id, interrupt = next(iter(pending.items()))
    task = execution.result.get_state("task") or {}
    patch = execution.result.get_state("work_order_patch") or {}
    key = str(patch.get("patch_id") or task.get("task_id"))
    path = store.write_waiting(
        key,
        {
            "kind": "work_order",
            "run_id": store.last_run_id,
            "interrupt_id": interrupt_id,
            "interrupt_type": interrupt.get("type"),
            "patch_id": patch.get("patch_id"),
            "task_id": task.get("task_id"),
            "idempotency_key": patch.get("idempotency_key"),
            "connector": order,
            "user_id": user_id,
            "tenant_id": tenant_id or str(order.get("tenant_id") or ""),
        },
    )
    if task.get("task_id") and task.get("status") in {"waiting_approval", "waiting_evidence"}:
        ports.tasks.record_outcome(
            task["task_id"],
            str(execution.result.get_state("equipment_id") or "unknown-equipment"),
            task["status"],
            reason="等待人工确认",
            db_path=_db_path(db_path, ports),
        )
    store.write_facts(
        str(task.get("task_id") or ""),
        _work_order_facts(
            {
                "task": task,
                "approval_status": "requested",
                "approval_requested_at": execution.result.get_state("approval_requested_at"),
                "writeback_result": execution.result.get_state("writeback_result"),
                "writeback_attempts": execution.result.get_state("writeback_attempts", 0),
            }
        ),
    )
    return {
        "waiting": interrupt.get("type"),
        "input_type": "work_order",
        "task_id": task.get("task_id"),
        "task_status": task.get("status"),
        "task_record_status": task.get("status"),
        "task_record_reason": "等待人工确认",
        "patch_id": patch.get("patch_id"),
        "patch_status": patch.get("status") or "not_drafted",
        "idempotency_key": patch.get("idempotency_key"),
        "approval_status": "not_requested",
        "write_id": None,
        "record_id": None,
        "trace_id": None,
        "run_id": store.last_run_id,
        "interrupt_id": interrupt_id,
        "waiting_path": str(path),
        "spare_parts": execution.result.get_state("spare_parts") or [],
        "knowledge_issue": execution.result.get_state("knowledge_issue"),
        "tool_calls": execution.result.get_state("tool_calls") or [],
        "eval_results": [],
    }


def _init_work_order_store(ports: BusinessPorts) -> SnapshotRepository:
    """初始化本轮文件账本。客户端由随后的 open_mcp 连到后台服务。"""
    return ports.snapshots


async def terminate_work_order(
    task_id: str,
    user_id: str = "admin",
    db_path: str | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    """终止还停着的工单。任务库记为取消，不创建 CRM 工单。"""
    ports = ports or business_ports()
    store = _init_work_order_store(ports)
    actor = acting_user(user_id)
    waiting = store.find_waiting_task(task_id, "work_order", actor)
    ensure_can_cancel(waiting, actor)
    saved = await store.get_snapshot(str(waiting["run_id"]))
    if saved is None:
        raise RuntimeError("找不到工单快照文件")
    if (saved.get("writeback_result") or {}).get("write_id"):
        raise RuntimeError("已经回写的流程不能终止")
    async with ports.connector(
        waiting.get("connector") or {},
        user_id=actor,
        tenant_id=str(waiting.get("tenant_id") or ""),
        principal=ports.principal,
    ) as mcp:
        execution = execute_loaded_work_order(saved, mcp, store, ports.principal)
        await execution.async_load(
            saved,
            runtime_resources={"connector": mcp, "snapshot_store": store},
        )
        await execution.async_continue_with(
            str(waiting["interrupt_id"]),
            {"terminated": True},
            resume_request_id=f"terminate:{task_id}",
        )
        if execution.is_waiting():
            raise RuntimeError("终止后流程仍在等待")
        snapshot = await execution.async_close()
    store.delete_waiting(
        str(waiting.get("patch_id") or task_id),
        tenant_id=str(waiting.get("tenant_id") or ""),
    )
    if not isinstance(snapshot, dict):
        raise RuntimeError("设备工单没有返回现场快照")
    recorded = _persist(snapshot, db_path, ports)
    observation = _observe(snapshot)
    return _view(snapshot, recorded, observation)


async def resume_work_order(
    patch_id: str,
    decision: dict[str, Any],
    user_id: str = "admin",
    db_path: str | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    """从文件装回暂停的工单，并用审批结论继续到回写或拒绝。"""
    ports = ports or business_ports()
    store = _init_work_order_store(ports)
    actor = acting_user(user_id)
    waiting = store.read_waiting(patch_id, user_id=actor)
    ensure_can_decide(waiting, actor)
    saved = await store.get_snapshot(str(waiting["run_id"]))
    if saved is None:
        raise RuntimeError("找不到工单快照文件")
    async with ports.connector(
        waiting.get("connector") or {},
        user_id=actor,
        tenant_id=str(waiting.get("tenant_id") or ""),
        principal=ports.principal,
    ) as mcp:
        execution = execute_loaded_work_order(saved, mcp, store, ports.principal)
        await execution.async_load(
            saved,
            runtime_resources={"connector": mcp, "snapshot_store": store},
        )
        await resume_work_approval(execution, decision)
        snapshot = await execution.async_close()
    store.delete_waiting(patch_id, tenant_id=str(waiting.get("tenant_id") or ""))
    if not isinstance(snapshot, dict):
        raise RuntimeError("设备工单没有返回现场快照")
    recorded = _persist(snapshot, db_path, ports)
    observation = _observe(snapshot)
    return _view(snapshot, recorded, observation)


def execute_loaded_work_order(
    saved: dict[str, Any],
    connector: Any,
    store: SnapshotRepository,
    principal: str = "",
) -> Any:
    del saved
    from purchase_os.work_orders.flow import build_work_order_flow

    return build_work_order_flow().create_execution(
        auto_close=False,
        record_store=False,
        runtime_resources={
            "connector": connector,
            "snapshot_store": store,
            "principal": principal,
        },
    )


async def run_all_work_orders(orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按文件名运行全部设备工单。读文件失败的项只保留错误。"""
    results: list[dict[str, Any]] = []
    for item in orders:
        if "error" in item:
            results.append(item)
            continue
        item["result"] = await run_work_order(item["order"])
        results.append(item)
    return results
