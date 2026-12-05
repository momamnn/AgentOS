"""助手 v2 入口：对话直接进计划，不再有旧的单轮状态机。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import wraps
from typing import Any

from purchase_os.identity.permissions import SERVICE_PRINCIPAL
from purchase_os.mcp_link.session import lazy_mcp
from purchase_os.assistant.identity import identity_for_login
from purchase_os.assistant.lookup import lookup_material_suppliers
from purchase_os.assistant.plan import Planner
from purchase_os.assistant.plan_service import (
    cancel_plan,
    continue_plan,
    detail,
    enqueue_continue,
    enqueue_resume,
    enqueue_start,
    refresh_all,
    resume_plan,
    start_plan,
)
from purchase_os.application.errors import TaskConflict
from purchase_os.application.metrics import (
    record_final_failure,
    record_operation,
    record_retry,
)
from purchase_os.persistence.repositories import repositories


ConnectorOpener = Callable[[str, str], AsyncIterator[Any]]


def retry_task_conflict(function):
    """有限重试 CAS 冲突；最终仍冲突则交给 API 返回 409。"""

    @wraps(function)
    async def wrapper(*args, **kwargs):
        record_operation()
        for attempt in range(3):
            try:
                return await function(*args, **kwargs)
            except TaskConflict:
                if attempt == 2:
                    record_final_failure()
                    raise
                record_retry()
                await asyncio.sleep(0.05 * (attempt + 1))

    return wrapper


@asynccontextmanager
async def mcp_connector(
    user_id: str,
    tenant_id: str,
    principal: str = SERVICE_PRINCIPAL,
) -> AsyncIterator[Any]:
    """懒连接 MCP：只有真去查库存/合同/预算时才建立连接。"""
    async with lazy_mcp(
        {},
        user_id=user_id,
        tenant_id=tenant_id,
        principal=principal,
    ) as connector:
        yield connector


@retry_task_conflict
async def start_assistant(
    body: dict[str, Any],
    user_id: str,
    idempotency_key: str,
    *,
    planner: Planner | None = None,
    connector: Any | None = None,
    queued: bool = False,
) -> dict[str, Any]:
    """开始一个计划。单意图就是只有一个 goal 的计划。

    HTTP 入口传 queued=True：只建任务、入队，立即返回。
    测试/CLI 默认同步执行。
    """
    identity = identity_for_login(user_id)
    session_id = str(body.get("session_id") or "").strip() or None
    if queued:
        return enqueue_start(
            str(body.get("text") or ""),
            identity,
            mode=str(body.get("mode") or "best_effort"),
            session_id=session_id,
            idempotency_key=idempotency_key,
        )
    return await start_plan(
        str(body.get("text") or ""),
        identity,
        planner=planner,
        connector=connector,
        mode=str(body.get("mode") or "best_effort"),
        session_id=session_id,
        idempotency_key=idempotency_key,
    )


@retry_task_conflict
async def resume_assistant(
    task_id: str,
    body: dict[str, Any],
    user_id: str,
    resume_operation_id: str,
    *,
    planner: Planner | None = None,
    connector: Any | None = None,
    queued: bool = False,
) -> dict[str, Any]:
    """恢复一个 goal。按钮传 act，直接说话时按关键词补一个 act。"""
    payload = {
        "goal_id": str(body.get("goal_id") or ""),
        "act": str(body.get("act") or "").strip() or _infer_act(body.get("text")),
        "text": str(body.get("text") or ""),
        "slot_updates": _slot_updates(body),
    }
    if queued:
        return await enqueue_resume(
            task_id,
            payload,
            user_id,
            resume_operation_id=resume_operation_id,
        )
    return await resume_plan(
        task_id,
        payload,
        user_id,
        resume_operation_id=resume_operation_id,
        planner=planner,
        connector=connector,
    )


@retry_task_conflict
async def continue_assistant(
    task_id: str,
    body: dict[str, Any],
    user_id: str,
    idempotency_key: str,
    *,
    planner: Planner | None = None,
    connector: Any | None = None,
    queued: bool = False,
) -> dict[str, Any]:
    """同一任务继续下一轮普通对话；采购结束态由服务层拒绝。"""
    text = str(body.get("text") or "")
    if queued:
        return await enqueue_continue(
            task_id,
            text,
            user_id,
            idempotency_key=idempotency_key,
        )
    return await continue_plan(
        task_id,
        text,
        user_id,
        planner=planner,
        connector=connector,
        idempotency_key=idempotency_key,
    )


async def list_material_suppliers(
    user_id: str,
    *,
    open_connector: ConnectorOpener = mcp_connector,
) -> dict[str, Any]:
    """查询物料编码和绑定供应商。不写入采购槽位，也不生成采购 JSON。"""
    identity = identity_for_login(user_id)
    async with open_connector(user_id, identity.tenant_id) as connector:
        return await lookup_material_suppliers(connector, tenant_id=identity.tenant_id)


def cancel_assistant(task_id: str, user_id: str) -> dict[str, Any]:
    """取消整个计划。"""
    return cancel_plan(task_id, user_id)


def list_assistant(user_id: str) -> dict[str, Any]:
    """左栏用的助手任务摘要。提交后的采购状态会先回写。"""
    repositories().assistant.reload()
    refresh_all(user_id)
    items = [_sidebar_row(task) for task in repositories().assistant.visible_to(user_id) if _has_dialogue(task)]
    return {"items": items}


def task_detail(task_id: str, user_id: str) -> dict[str, Any]:
    """一条助手对话的计划视图和消息历史。"""
    task = repositories().assistant.get(task_id)
    if task is None:
        raise ValueError("任务不存在")
    return {
        "task": detail(task_id, user_id),
        "messages": list(task.get("messages") or []),
    }


def _has_dialogue(task: dict[str, Any]) -> bool:
    if task.get("messages"):
        return True
    return bool(str(task.get("reply") or "").strip())


def _sidebar_row(task: dict[str, Any]) -> dict[str, Any]:
    if task.get("schema_version") == 2:
        plan = task.get("plan") or {}
        goals = plan.get("goals") or []
        goal = goals[0] if goals else {}
        request_id = next(
            (str(item.get("request_id")) for item in goals if item.get("request_id")),
            "",
        )
        fallback = str(task.get("text") or "")
        if not fallback:
            for message in task.get("messages") or []:
                if message.get("who") == "user":
                    fallback = str(message.get("text") or "")
                    break
        title = request_id or str(goal.get("text") or fallback or "对话").strip()
        if len(title) > 18:
            title = title[:18] + "…"
        status = str(task.get("status") or "")
        waiting = str(task.get("waiting_type") or "")
        summary = {
            "queued": "排队中",
            "running": "处理中",
            "waiting": "待确认采购单" if waiting == "goal_confirm" else ("采购单已生成" if waiting == "goal_ready" else "待补充信息"),
            "ready": "采购单已生成",
            "submitted": "采购处理中",
            "completed": "已完成",
            "partial": "部分完成",
            "failed": "未能继续",
            "cancelled": "已取消",
        }.get(status, "正在处理")
        return {
            "task_id": str(task.get("task_id") or ""),
            "session_id": str(task.get("session_id") or ""),
            "title": title,
            "summary": summary,
            "updated_at": float(task.get("updated_at") or 0),
        }
    status = str(task.get("status") or "")
    return {
        "task_id": str(task.get("task_id") or ""),
        "session_id": str(task.get("session_id") or ""),
        "title": "对话",
        "summary": {"cancelled": "已取消", "failed": "未能继续"}.get(status, "已完成"),
        "updated_at": float(task.get("updated_at") or 0),
    }


def list_sessions(user_id: str) -> dict[str, Any]:
    """列出当前用户的会话；任务摘要从这里下钻。"""
    repositories().assistant.reload()
    items = []
    for session in repositories().assistant.visible_sessions(user_id):
        tasks = [
            repositories().assistant.get(task_id)
            for task_id in session.get("task_ids") or []
        ]
        existing = [task for task in tasks if task is not None]
        latest = max(
            (float(task.get("updated_at") or 0) for task in existing),
            default=float(session.get("updated_at") or 0),
        )
        items.append(
            {
                "session_id": session.get("session_id"),
                "title": session.get("title") or "对话",
                "status": session.get("status") or "active",
                "task_ids": list(session.get("task_ids") or []),
                "task_count": len(existing),
                "updated_at": latest,
            }
        )
    return {"items": items}


def session_detail(session_id: str, user_id: str) -> dict[str, Any]:
    """会话视图：会话元数据 + 所属任务摘要。"""
    repositories().assistant.reload()
    session = repositories().assistant.get_session(session_id)
    if session is None:
        raise ValueError("会话不存在")
    owner = str(session.get("user_id") or "")
    if user_id != "admin" and owner != user_id:
        raise ValueError("会话不存在")
    tasks = []
    for task_id in session.get("task_ids") or []:
        task = repositories().assistant.get(task_id)
        if task is not None:
            tasks.append(_sidebar_row(task))
    return {"session": session, "tasks": tasks}


def _slot_updates(body: dict[str, Any]) -> dict[str, Any]:
    return {
        key: body[key]
        for key in ("material_id", "supplier_id", "quantity", "unit_price")
        if key in body
    }


def _infer_act(text: Any) -> str:
    value = str(text or "")
    if any(marker in value for marker in ("取消", "算了", "不买了")):
        return "cancel"
    if any(marker in value for marker in ("修改", "改一下", "改成", "换成", "调整")):
        return "revise"
    if any(marker in value for marker in ("提交", "下单", "确认")):
        return "submit"
    return ""
