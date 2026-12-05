"""助手接口路由：把 HTTP action 映射到助手应用服务。"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from purchase_os.application.assistant import (
    cancel_assistant,
    continue_assistant,
    list_sessions,
    resume_assistant,
    session_detail,
    start_assistant,
)
from purchase_os.application.errors import TaskConflict
from purchase_os.application.metrics import record_conflict_409


def match_assistant(path: str) -> tuple[str, str] | None:
    """识别助手路径。任务号/会话号里不能带斜杠。"""
    if path == "/api/assistant/tasks":
        return ("start", "")
    if path == "/api/assistant/sessions":
        return ("sessions", "")
    session_prefix = "/api/assistant/sessions/"
    if path.startswith(session_prefix):
        session_id = path[len(session_prefix) :].strip("/")
        if session_id and "/" not in session_id:
            return "session_detail", session_id
    prefix = "/api/assistant/tasks/"
    if not path.startswith(prefix):
        return None
    rest = path[len(prefix) :]
    if "/" not in rest:
        if not rest:
            return None
        return "detail", rest
    task_id, action = rest.split("/", 1)
    if not task_id or action not in {"continue", "resume", "cancel"}:
        return None
    return action, task_id


def handle_assistant(handler: Any, matched: tuple[str, str]) -> None:
    """处理一条已经匹配的助手路由。handler 提供鉴权、读取和发送。"""
    user_id = handler._require_user()
    if user_id is None:
        return
    action, task_id = matched
    if action == "sessions":
        try:
            handler._send(200, list_sessions(user_id))
        except ValueError as error:
            handler._send(400, {"error": str(error)})
        return
    if action == "session_detail":
        try:
            handler._send(200, session_detail(task_id, user_id))
        except ValueError as error:
            handler._send(404, {"error": str(error)})
        return
    if action == "detail":
        handler._send(405, {"error": "详情只支持 GET"})
        return
    try:
        if action == "cancel":
            result = cancel_assistant(task_id, user_id)
        else:
            body = handler._read_json()
            if action == "continue":
                result = asyncio.run(
                    continue_assistant(
                        task_id,
                        body,
                        user_id,
                        str(handler.headers.get("Idempotency-Key") or ""),
                        queued=True,
                    )
                )
            elif action == "start":
                result = asyncio.run(
                    start_assistant(
                        body,
                        user_id,
                        str(handler.headers.get("Idempotency-Key") or ""),
                        queued=True,
                    )
                )
            else:
                result = asyncio.run(
                    resume_assistant(
                        task_id,
                        body,
                        user_id,
                        str(
                            handler.headers.get("Resume-Operation-Id")
                            or body.get("resume_operation_id")
                            or ""
                        ),
                        queued=True,
                    )
                )
    except json.JSONDecodeError:
        handler._send(400, {"error": "请求体不是 JSON"})
        return
    except TaskConflict as error:
        record_conflict_409()
        handler._send(409, {"error": str(error)})
        return
    except ValueError as error:
        handler._send(400, {"error": str(error)})
        return
    except RuntimeError as error:
        handler._send(503, {"error": str(error)})
        return
    handler._send(200, result)
