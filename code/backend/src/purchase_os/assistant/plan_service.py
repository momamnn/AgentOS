"""v2 助手计划服务：启动、恢复、取消和对外视图。"""

from __future__ import annotations

from time import time
from typing import Any

from purchase_os.assistant.identity import AssistantIdentity
from purchase_os.assistant.context import refresh_context
from purchase_os.assistant.model import LiveSlotModel
from purchase_os.application.memory import attach_memories, auto_remember, recall_memories
from purchase_os.assistant.plan import LivePlanner, Planner
from purchase_os.assistant.plan_flow import build_assistant_flow
from purchase_os.assistant.react import LiveReactModel
from purchase_os.application.dependencies import business_ports
from purchase_os.application.ports import BusinessPorts
from purchase_os.application.ports import SnapshotRepository
from purchase_os.settings import settings


def _identity_payload(identity: AssistantIdentity) -> dict[str, Any]:
    return {
        "tenant_id": identity.tenant_id,
        "user_id": identity.user_id,
        "roles": list(identity.roles),
        "allowed_systems": list(identity.allowed_systems),
    }


def _remembered(identity: AssistantIdentity, text: str) -> list[dict[str, Any]]:
    found = settings().assistant
    return recall_memories(
        identity.user_id,
        identity.tenant_id,
        text,
        limit=found.memory_top_k,
        vector=found.memory_vector_enabled,
    )


def _owned(task_id: str, user_id: str, ports: BusinessPorts) -> dict[str, Any]:
    task = ports.assistant.get(task_id)
    if task is None:
        raise ValueError("任务不存在")
    owner = str((task.get("identity") or {}).get("user_id") or "")
    if user_id != "admin" and owner != user_id:
        raise ValueError("任务不存在")
    return task


_PURCHASE_LABELS = {
    "created": "排队中",
    "running": "处理中",
    "waiting_approval": "等待审批",
    "waiting_evidence": "等待补证",
    "completed": "已完成",
    "denied": "已拒绝",
    "blocked": "已阻断",
    "failed": "失败",
    "cancelled": "已取消",
}
_TERMINAL_FAILURES = {"denied", "blocked", "failed", "cancelled"}
_ACT_LABELS = {
    "confirm": "确认采购单",
    "submit": "提交采购单",
    "revise": "修改采购单",
    "cancel": "取消",
}


def refresh_plan(task: dict[str, Any], ports: BusinessPorts | None = None) -> dict[str, Any]:
    ports = ports or business_ports()
    """把已提交采购的任务状态回写到 goal 和计划。"""
    plan = task.get("plan") or {}
    if task.get("schema_version") != 2 or not plan:
        return task
    changed = False
    for goal in plan.get("goals") or []:
        purchase_task_id = str(goal.get("purchase_task_id") or "")
        if not purchase_task_id or str(goal.get("status")) in {
            "compensated",
            "manual",
            "cancelled",
            "skipped",
        }:
            continue
        try:
            current = ports.tasks.query(purchase_task_id)
        except Exception:
            continue
        status = str(current.get("status") or "")
        reason = str(current.get("reason") or "")
        label = _PURCHASE_LABELS.get(status, status)
        if goal.get("purchase_status") != status or goal.get("purchase_reason") != reason:
            goal["purchase_status"] = status
            goal["purchase_reason"] = reason
            changed = True
        if status == "completed" and goal.get("status") != "completed":
            goal["status"] = "completed"
            goal["reply"] = "采购已完成。"
            changed = True
        elif status in _TERMINAL_FAILURES and goal.get("status") != "failed":
            goal["status"] = "failed"
            goal["error"] = reason or label
            goal["reply"] = f"采购{label}。"
            changed = True
        elif status in {"waiting_approval", "waiting_evidence"}:
            goal["reply"] = f"采购{label}。"
            changed = True

    if str(task.get("status")) not in {"waiting", "ready"}:
        goals = plan.get("goals") or []
        purchase_goals = [goal for goal in goals if goal.get("purchase_task_id")]
        if purchase_goals:
            failed = any(str(goal.get("status")) == "failed" for goal in purchase_goals)
            completed = any(
                str(goal.get("status")) == "completed" for goal in purchase_goals
            )
            submitted = any(
                str(goal.get("status")) == "submitted" for goal in purchase_goals
            )
            if failed:
                task["status"] = (
                    "partial"
                    if str(plan.get("mode")) == "best_effort" and completed
                    else "failed"
                )
                plan["stage"] = "partial" if task["status"] == "partial" else "failed"
            elif submitted:
                task["status"] = "submitted"
                plan["stage"] = "purchasing"
            elif all(str(goal.get("status")) == "completed" for goal in purchase_goals):
                task["status"] = "completed"
                plan["stage"] = "completed"
            changed = True
    if changed:
        task["plan"] = plan
        ports.assistant.save(task)
    return task


def refresh_all(user_id: str, ports: BusinessPorts | None = None) -> None:
    ports = ports or business_ports()
    for task in ports.assistant.visible_to(user_id):
        refresh_plan(task, ports)


def _append_user(task: dict[str, Any], text: Any) -> None:
    """按钮动作也记成用户消息，重新打开对话时能看到。"""
    value = str(text or "").strip()
    if not value:
        return
    messages = list(task.get("messages") or [])
    if messages and messages[-1].get("who") == "user" and messages[-1].get("text") == value:
        return
    messages.append({"who": "user", "text": value})
    task["messages"] = messages


def _append_assistant(task: dict[str, Any], text: Any) -> None:
    """相同回复不连续重复记，避免暂停/恢复把计划提示刷多遍。"""
    value = str(text or "").strip()
    if not value:
        return
    messages = list(task.get("messages") or [])
    if messages and messages[-1].get("who") == "assistant" and messages[-1].get("text") == value:
        return
    messages.append({"who": "assistant", "text": value})
    task["messages"] = messages


def _final_reply(plan: dict[str, Any]) -> str:
    """取最后一个有内容 goal 的回复，避免多 goal 时回到第一个 goal。"""
    for goal in reversed(plan.get("goals") or []):
        text = str(goal.get("reply") or "").strip()
        if text:
            return text
    return str(plan.get("reply") or "")


def _view(task: dict[str, Any]) -> dict[str, Any]:
    plan = task.get("plan") or {}
    waiting = None
    if task.get("waiting_interrupt"):
        goals = plan.get("goals") or []
        wanted = str(task.get("waiting_goal") or "")
        goal = next((item for item in goals if str(item.get("goal_id")) == wanted), goals[0] if goals else {})
        waiting = {
            "goal_id": goal.get("goal_id"),
            "type": task.get("waiting_type"),
            "card": goal.get("card"),
            "slots": goal.get("slots"),
            "reply": goal.get("reply") or plan.get("reply") or "",
        }
    return {
        "task_id": task.get("task_id"),
        "session_id": task.get("session_id"),
        "status": task.get("status"),
        "plan": plan,
        "waiting": waiting,
        "tool_calls": list(task.get("tool_calls") or []),
        "audit_events": list(task.get("audit_events") or []),
        "contract_issues": list(task.get("contract_issues") or []),
        "reply": _final_reply(plan),
    }


async def _settle(
    execution: Any,
    task: dict[str, Any],
    store: SnapshotRepository,
    ports: BusinessPorts,
) -> dict[str, Any]:
    """把执行结果落盘；暂停时记住中断号，完成时记最终状态。"""
    waiting = execution.is_waiting()
    if waiting:
        pending = execution.get_pending_interrupts()
        interrupt_id = next(iter(pending), "")
        interrupt = pending.get(interrupt_id) or {}
        plan = execution.result.get_state("plan") or {}
        task["plan"] = plan
        task["schema_version"] = 2
        task["status"] = "waiting"
        task["waiting_interrupt"] = interrupt_id
        task["waiting_type"] = str(interrupt.get("type") or "")
        payload = interrupt.get("payload") or {}
        goal_id = str(payload.get("goal_id") or "") if isinstance(payload, dict) else ""
        goals = plan.get("goals") or []
        goal = next((item for item in goals if str(item.get("goal_id")) == goal_id), goals[0] if goals else {})
        task["waiting_goal"] = str(goal.get("goal_id") or "")
        reply = str(goal.get("reply") or plan.get("reply") or "")
        if not reply:
            if task["waiting_type"] == "goal_confirm":
                reply = "请确认采购单。"
            elif task["waiting_type"] == "goal_ready":
                reply = "采购单已生成，可以提交、修改或取消。"
            else:
                reply = "请补充信息。"
        _append_assistant(task, reply)
        # TriggerFlow 在暂停时已经通过 snapshot_store 自动落盘，这里只记 run_id。
        task["tool_calls"] = list(execution.result.get_state("tool_calls") or [])
        task["audit_events"] = list(execution.result.get_state("audit_events") or [])
        task["contract_issues"] = list(execution.result.get_state("contract_issues") or [])
        task["run_id"] = str(store.last_run_id or "")
        ports.assistant.save(task)
        return _view(task)

    snapshot = await execution.async_close()
    if not isinstance(snapshot, dict):
        raise RuntimeError("助手计划没有返回现场快照")
    plan = snapshot.get("plan") or {}
    task["plan"] = plan
    task["schema_version"] = 2
    reply = _final_reply(plan)
    _append_assistant(task, reply)
    goals = plan.get("goals") or []
    failed = any(str(goal.get("status")) == "failed" for goal in goals)
    succeeded = any(
        str(goal.get("status")) in {"completed", "submitted"} for goal in goals
    )
    if failed:
        task["status"] = (
            "partial" if str(plan.get("mode")) == "best_effort" and succeeded else "failed"
        )
    elif any(str(goal.get("status")) == "ready" for goal in goals):
        task["status"] = "ready"
    elif any(str(goal.get("status")) in {"compensated", "manual"} for goal in goals):
        task["status"] = "failed"
    elif any(str(goal.get("status")) == "cancelled" for goal in goals):
        task["status"] = "cancelled"
    else:
        task["status"] = "completed"
    task["waiting_interrupt"] = ""
    task["waiting_type"] = ""
    task["tool_calls"] = list(snapshot.get("tool_calls") or [])
    task["audit_events"] = list(snapshot.get("audit_events") or [])
    task["contract_issues"] = list(snapshot.get("contract_issues") or [])
    task["run_id"] = str(store.last_run_id or "")
    ports.assistant.save(task)
    return _view(task)


def create_plan_task(
    text: str,
    identity: AssistantIdentity,
    *,
    mode: str = "best_effort",
    ports: BusinessPorts | None = None,
    session_id: str | None = None,
    idempotency_key: str = "",
) -> dict[str, Any]:
    ports = ports or business_ports()
    """只建任务，不执行；任务挂在显式 Session 下。"""
    task = ports.assistant.create(_identity_payload(identity), session_id=session_id)
    if idempotency_key:
        ledger_key = f"{identity.user_id}:{idempotency_key}"
        hit = ports.assistant.claim_idempotency(
            ledger_key,
            str(text or ""),
            task["task_id"],
        )
        if hit is not None:
            ports.assistant.delete(task["task_id"])
            if hit.get("conflict"):
                raise ValueError("同一幂等键对应了不同内容")
            existing = ports.assistant.get(str(hit["task_id"]))
            if existing is None:
                raise ValueError("幂等任务不存在")
            existing["_idempotent_hit"] = True
            return existing
    task["schema_version"] = 2
    task["status"] = "queued"
    task["text"] = str(text or "")
    task["mode"] = mode
    task["turns"] = 1
    task["tool_calls"] = []
    task["audit_events"] = []
    task["contract_issues"] = []
    task["messages"] = [{"who": "user", "text": str(text or "")}]
    refresh_context(
        task,
        settings().assistant.context_max_tokens,
        include_last=False,
    )
    attach_memories(task, _remembered(identity, str(text or "")))
    auto_remember(
        identity.user_id,
        identity.tenant_id,
        str(text or ""),
        source_session_id=str(task.get("session_id") or ""),
        source_task_id=task["task_id"],
    )
    ports.assistant.save(task)
    return task


async def run_task_start(
    task_id: str,
    *,
    planner: Planner | None = None,
    collector: Any | None = None,
    connector: Any | None = None,
    store: SnapshotRepository | None = None,
    react_model: Any | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    ports = ports or business_ports()
    """worker 执行一条 start 作业；任务在入队时已经建好。"""
    task = ports.assistant.get(task_id)
    if task is None:
        raise ValueError("任务不存在")
    if str(task.get("status")) == "cancelled":
        return _view(task)
    snapshot_store = store or ports.snapshots
    chosen = planner or LivePlanner(ports=ports)
    slot_model = collector or LiveSlotModel(ports=ports)
    react_model = react_model or LiveReactModel(ports=ports)
    identity = AssistantIdentity(**dict(task.get("identity") or {}))
    text = str(task.get("text") or "")
    mode = str(task.get("mode") or "best_effort")
    task["status"] = "running"
    ports.assistant.save(task)

    async def _run(active_connector: Any) -> dict[str, Any]:
        execution = build_assistant_flow().create_execution(
            auto_close=False,
            record_store=False,
            runtime_resources={
                "planner": chosen,
                "collector": slot_model,
                "connector": active_connector,
                "snapshot_store": snapshot_store,
                "tasks": ports.tasks,
                "react_model": react_model,
                "principal": ports.principal,
            },
        )
        await execution.async_start(
            {
                "task_id": task["task_id"],
                "text": text,
                "identity": _identity_payload(identity),
                "history": list(task.get("history") or []),
                "mode": mode,
            }
        )
        return await _settle(execution, task, snapshot_store, ports)

    if connector is not None:
        return await _run(connector)
    async with ports.assistant_connector(
        {},
        user_id=identity.user_id,
        tenant_id=identity.tenant_id,
        principal=ports.principal,
    ) as active:
        return await _run(active)


async def run_task_continue(
    task_id: str,
    *,
    planner: Planner | None = None,
    collector: Any | None = None,
    connector: Any | None = None,
    store: SnapshotRepository | None = None,
    react_model: Any | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    """worker 在同一个任务号上执行下一轮普通对话。"""
    ports = ports or business_ports()
    task = ports.assistant.get(task_id)
    if task is None:
        raise ValueError("任务不存在")
    _continue_allowed(task, queued=True)
    snapshot_store = store or ports.snapshots
    chosen = planner or LivePlanner(ports=ports)
    slot_model = collector or LiveSlotModel(ports=ports)
    react_model = react_model or LiveReactModel(ports=ports)
    identity = AssistantIdentity(**dict(task.get("identity") or {}))
    text = str(task.get("text") or "")
    mode = str(task.get("mode") or "best_effort")
    history = list(task.get("history") or [])
    task["status"] = "running"
    ports.assistant.save(task)

    async def _run(active_connector: Any) -> dict[str, Any]:
        execution = build_assistant_flow().create_execution(
            auto_close=False,
            record_store=False,
            runtime_resources={
                "planner": chosen,
                "collector": slot_model,
                "connector": active_connector,
                "snapshot_store": snapshot_store,
                "tasks": ports.tasks,
                "react_model": react_model,
                "principal": ports.principal,
            },
        )
        await execution.async_start(
            {
                "task_id": task["task_id"],
                "text": text,
                "identity": _identity_payload(identity),
                "history": history,
                "mode": mode,
            }
        )
        return await _settle(execution, task, snapshot_store, ports)

    if connector is not None:
        return await _run(connector)
    async with ports.assistant_connector(
        {},
        user_id=identity.user_id,
        tenant_id=identity.tenant_id,
        principal=ports.principal,
    ) as active:
        return await _run(active)


async def start_plan(
    text: str,
    identity: AssistantIdentity,
    *,
    planner: Planner | None = None,
    collector: Any | None = None,
    connector: Any | None = None,
    store: SnapshotRepository | None = None,
    react_model: Any | None = None,
    mode: str = "best_effort",
    ports: BusinessPorts | None = None,
    session_id: str | None = None,
    idempotency_key: str = "",
) -> dict[str, Any]:
    ports = ports or business_ports()
    task = create_plan_task(
        text,
        identity,
        mode=mode,
        ports=ports,
        session_id=session_id,
        idempotency_key=idempotency_key,
    )
    if task.get("_idempotent_hit"):
        return _view(task)
    return await run_task_start(
        task["task_id"],
        planner=planner,
        collector=collector,
        connector=connector,
        store=store,
        react_model=react_model,
        ports=ports,
    )


def enqueue_start(
    text: str,
    identity: AssistantIdentity,
    *,
    mode: str = "best_effort",
    ports: BusinessPorts | None = None,
    session_id: str | None = None,
    idempotency_key: str = "",
) -> dict[str, Any]:
    """HTTP 入口：只建任务并入队，立即返回 queued 视图。"""
    ports = ports or business_ports()
    task = create_plan_task(
        text,
        identity,
        mode=mode,
        ports=ports,
        session_id=session_id,
        idempotency_key=idempotency_key,
    )
    if task.get("_idempotent_hit"):
        return _view(task)
    ports.assistant_queue.enqueue(
        task["task_id"],
        "start",
        {"text": str(text or ""), "mode": mode},
    )
    return _view(task)


async def continue_plan(
    task_id: str,
    text: str,
    user_id: str,
    *,
    planner: Planner | None = None,
    collector: Any | None = None,
    connector: Any | None = None,
    store: SnapshotRepository | None = None,
    react_model: Any | None = None,
    ports: BusinessPorts | None = None,
    idempotency_key: str = "",
) -> dict[str, Any]:
    """同步入口：同一任务开始下一轮普通对话。"""
    ports = ports or business_ports()
    await prepare_continue(
        task_id,
        text,
        user_id,
        ports=ports,
        idempotency_key=idempotency_key,
    )
    return await run_task_continue(
        task_id,
        planner=planner,
        collector=collector,
        connector=connector,
        store=store,
        react_model=react_model,
        ports=ports,
    )


async def enqueue_continue(
    task_id: str,
    text: str,
    user_id: str,
    *,
    ports: BusinessPorts | None = None,
    idempotency_key: str = "",
) -> dict[str, Any]:
    ports = ports or business_ports()
    task = await prepare_continue(
        task_id,
        text,
        user_id,
        ports=ports,
        idempotency_key=idempotency_key,
    )
    try:
        ports.assistant_queue.enqueue(
            task_id,
            "continue",
            {"text": text, "user_id": user_id},
        )
    except ValueError:
        task["status"] = "completed"
        ports.assistant.save(task)
        raise
    return _view(task)


async def prepare_resume(
    task_id: str,
    payload: dict[str, Any],
    user_id: str,
    *,
    store: SnapshotRepository | None = None,
    ports: BusinessPorts | None = None,
    resume_operation_id: str = "",
) -> dict[str, Any]:
    ports = ports or business_ports()
    """校验暂停点、记用户动作并置 queued；真正执行交给 worker。"""
    task = _owned(task_id, user_id, ports)
    session_id = str(task.get("session_id") or "")
    with ports.assistant.session_lock(session_id):
        task = _owned(task_id, user_id, ports)
        operations = task.setdefault("operations", {})
        operation_key = f"resume:{resume_operation_id}" if resume_operation_id else ""
        if operation_key and operation_key in operations:
            task["_resume_duplicate"] = True
            return task
        active = ports.assistant.active_task(session_id) if session_id else None
        if active is not None and str(active.get("task_id")) != task_id:
            raise ValueError(f"会话有正在执行的任务：{active.get('task_id')}")
        interrupt_id = str(task.get("waiting_interrupt") or "")
        if not interrupt_id:
            raise ValueError("任务没有待恢复的暂停点")
        snapshot_store = store or ports.snapshots
        saved = await snapshot_store.get_snapshot(str(task.get("run_id") or ""))
        if saved is None:
            raise ValueError("找不到助手计划快照")
        act = str(payload.get("act") or "")
        text = str(payload.get("text") or "").strip()
        _append_user(task, text or _ACT_LABELS.get(act, ""))
        task["turns"] = int(task.get("turns") or 0) + 1
        task["status"] = "queued"
        refresh_context(
            task,
            settings().assistant.context_max_tokens,
            include_last=False,
        )
        identity = AssistantIdentity(**dict(task.get("identity") or {}))
        attach_memories(task, _remembered(identity, text or act))
        auto_remember(
            identity.user_id,
            identity.tenant_id,
            text or act,
            source_session_id=session_id,
            source_task_id=task_id,
        )
        if operation_key:
            operations[operation_key] = {
                "act": act,
                "text": text,
                "created_at": time(),
            }
        ports.assistant.save(task)
    return task


def _continue_allowed(task: dict[str, Any], *, queued: bool = False) -> None:
    status = str(task.get("status") or "")
    if status in {"cancelled", "ready", "submitted"}:
        raise ValueError("这轮对话已经结束")
    if not queued and status not in {"completed", "failed", "partial"}:
        raise ValueError("这轮对话还有待处理动作")
    plan = task.get("plan") or {}
    for goal in plan.get("goals") or []:
        if goal.get("purchase_task_id"):
            raise ValueError("采购已提交，不能在这轮对话里继续")
        if str(goal.get("status")) in {"ready", "submitted"}:
            raise ValueError("采购单已生成，请使用修改或提交按钮")


async def prepare_continue(
    task_id: str,
    text: str,
    user_id: str,
    *,
    ports: BusinessPorts | None = None,
    idempotency_key: str = "",
) -> dict[str, Any]:
    """同一任务开始下一轮普通对话；采购结束态不允许继续。"""
    ports = ports or business_ports()
    value = str(text or "").strip()
    if not value:
        raise ValueError("需要对话内容")
    task = _owned(task_id, user_id, ports)
    session_id = str(task.get("session_id") or "")
    with ports.assistant.session_lock(session_id):
        task = _owned(task_id, user_id, ports)
        operations = task.setdefault("operations", {})
        operation_key = f"continue:{idempotency_key}" if idempotency_key else ""
        if operation_key and operation_key in operations:
            previous = operations[operation_key]
            if str(previous.get("text") or "") != value:
                raise ValueError("同一幂等键对应了不同内容")
            return task
        active = ports.assistant.active_task(session_id) if session_id else None
        if active is not None and str(active.get("task_id")) != task_id:
            raise ValueError(f"会话有正在执行的任务：{active.get('task_id')}")
        _continue_allowed(task)
        history = list(task.get("messages") or [])
        _append_user(task, value)
        task["history"] = history
        task["text"] = value
        task["turns"] = int(task.get("turns") or 0) + 1
        task["status"] = "queued"
        task["waiting_interrupt"] = ""
        task["waiting_type"] = ""
        task["waiting_goal"] = ""
        refresh_context(
            task,
            settings().assistant.context_max_tokens,
            include_last=False,
        )
        identity = AssistantIdentity(**dict(task.get("identity") or {}))
        attach_memories(task, _remembered(identity, value))
        auto_remember(
            identity.user_id,
            identity.tenant_id,
            value,
            source_session_id=session_id,
            source_task_id=task_id,
        )
        if idempotency_key:
            operations[operation_key] = {
                "text": value,
                "created_at": time(),
            }
        ports.assistant.save(task)
    return task


async def run_task_resume(
    task_id: str,
    payload: dict[str, Any],
    user_id: str,
    *,
    resume_operation_id: str,
    planner: Planner | None = None,
    collector: Any | None = None,
    connector: Any | None = None,
    store: SnapshotRepository | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    ports = ports or business_ports()
    """worker 执行一条 resume 作业。"""
    task = _owned(task_id, user_id, ports)
    if str(task.get("status")) == "cancelled":
        return _view(task)
    interrupt_id = str(task.get("waiting_interrupt") or "")
    if not interrupt_id:
        raise ValueError("任务没有待恢复的暂停点")
    snapshot_store = store or ports.snapshots
    saved = await snapshot_store.get_snapshot(str(task.get("run_id") or ""))
    if saved is None:
        raise ValueError("找不到助手计划快照")
    chosen = planner or LivePlanner(ports=ports)
    slot_model = collector or LiveSlotModel(ports=ports)
    react_model = LiveReactModel(ports=ports)
    identity = AssistantIdentity(**dict(task.get("identity") or {}))
    task["status"] = "running"
    ports.assistant.save(task)

    async def _run(active_connector: Any) -> dict[str, Any]:
        execution = build_assistant_flow().create_execution(
            auto_close=False,
            record_store=False,
            runtime_resources={
                "planner": chosen,
                "collector": slot_model,
                "connector": active_connector,
                "snapshot_store": snapshot_store,
                "tasks": ports.tasks,
                "react_model": react_model,
                "principal": ports.principal,
            },
        )
        await execution.async_load(
            saved,
            runtime_resources={
                "planner": chosen,
                "collector": slot_model,
                "connector": active_connector,
                "snapshot_store": snapshot_store,
                "tasks": ports.tasks,
                "react_model": react_model,
                "principal": ports.principal,
            },
        )
        await execution.async_continue_with(
            interrupt_id,
            payload,
            resume_request_id=resume_operation_id,
        )
        return await _settle(execution, task, snapshot_store, ports)

    if connector is not None:
        return await _run(connector)
    async with ports.assistant_connector(
        {},
        user_id=identity.user_id,
        tenant_id=identity.tenant_id,
        principal=ports.principal,
    ) as active:
        return await _run(active)


async def resume_plan(
    task_id: str,
    payload: dict[str, Any],
    user_id: str,
    *,
    resume_operation_id: str,
    planner: Planner | None = None,
    collector: Any | None = None,
    connector: Any | None = None,
    store: SnapshotRepository | None = None,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    ports = ports or business_ports()
    """同步入口，给测试和 CLI 用；HTTP 走 enqueue_resume。"""
    task = await prepare_resume(
        task_id,
        payload,
        user_id,
        store=store,
        ports=ports,
        resume_operation_id=resume_operation_id,
    )
    if task.get("_resume_duplicate"):
        return _view(task)
    return await run_task_resume(
        task_id,
        payload,
        user_id,
        resume_operation_id=resume_operation_id,
        planner=planner,
        collector=collector,
        connector=connector,
        store=store,
        ports=ports,
    )


async def enqueue_resume(
    task_id: str,
    payload: dict[str, Any],
    user_id: str,
    *,
    resume_operation_id: str,
    ports: BusinessPorts | None = None,
) -> dict[str, Any]:
    """HTTP 入口：校验后入队，立即返回 queued 视图。"""
    ports = ports or business_ports()
    task = await prepare_resume(
        task_id,
        payload,
        user_id,
        ports=ports,
        resume_operation_id=resume_operation_id,
    )
    if task.get("_resume_duplicate"):
        return _view(task)
    try:
        ports.assistant_queue.enqueue(
            task_id,
            "resume",
            {"payload": payload, "user_id": user_id, "resume_operation_id": resume_operation_id},
        )
    except ValueError:
        task["status"] = "waiting"
        ports.assistant.save(task)
        raise
    return _view(task)


def cancel_plan(task_id: str, user_id: str, ports: BusinessPorts | None = None) -> dict[str, Any]:
    ports = ports or business_ports()
    """取消整个计划；已进队列的采购不在这里撤回，需要去流程页处理。"""
    task = _owned(task_id, user_id, ports)
    plan = task.get("plan") or {}
    plan["stage"] = "cancelled"
    for goal in plan.get("goals") or []:
        if goal.get("status") not in {"completed", "failed"}:
            goal["status"] = "cancelled"
    task["plan"] = plan
    task["status"] = "cancelled"
    task["waiting_interrupt"] = ""
    task["waiting_type"] = ""
    _append_user(task, "取消")
    _append_assistant(task, "已取消。")
    ports.assistant_queue.cancel_task(task_id)
    ports.assistant.save(task)
    return _view(task)


def detail(task_id: str, user_id: str, ports: BusinessPorts | None = None) -> dict[str, Any]:
    ports = ports or business_ports()
    task = _owned(task_id, user_id, ports)
    refresh_plan(task, ports)
    return _view(task)
