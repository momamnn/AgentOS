"""管理端工具注册中心 HTTP 路由。"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import unquote

from purchase_os.application.tools import (
    create_tool,
    disable_tool,
    list_audit,
    list_tools,
    publish_version,
    tool_detail,
)

_PREFIX = "/api/admin/tools"


def match_admin_tools(path: str) -> tuple[str, str] | None:
    """返回 (action, tool_id)；未知路径返回 None。"""
    if path == _PREFIX:
        return "list", ""
    if path == f"{_PREFIX}/audit":
        return "audit", ""
    if not path.startswith(f"{_PREFIX}/"):
        return None
    rest = path[len(_PREFIX) + 1 :]
    if "/" not in rest:
        return ("detail" if rest else "list", unquote(rest))
    tool_id, action = rest.split("/", 1)
    if not tool_id or action not in {"versions", "disable"}:
        return None
    return action, unquote(tool_id)


def handle_admin_tools(handler: Any, matched: tuple[str, str], *, method: str) -> None:
    user_id = handler._require_user()
    if user_id is None:
        return
    action, tool_id = matched
    if action == "list" and method == "POST":
        action = "create"
    if method == "GET" and action in {"versions", "disable", "create"}:
        handler._send(405, {"error": "该管理路径只支持 POST"})
        return
    if method == "POST" and action in {"detail", "audit"}:
        handler._send(405, {"error": "该管理路径只支持 GET"})
        return
    try:
        if action == "list":
            result = list_tools(user_id)
        elif action == "audit":
            result = list_audit(user_id)
        elif action == "detail":
            result = tool_detail(user_id, tool_id)
        elif action == "create":
            body = handler._read_json()
            result = create_tool(user_id, body)
        elif action == "versions":
            body = handler._read_json()
            result = publish_version(user_id, tool_id, body)
        elif action == "disable":
            result = disable_tool(user_id, tool_id)
        else:
            handler._send(404, {"error": "未知管理路径"})
            return
    except PermissionError as error:
        handler._send(403, {"error": str(error)})
        return
    except KeyError as error:
        handler._send(404, {"error": str(error)})
        return
    except json.JSONDecodeError:
        handler._send(400, {"error": "请求体不是 JSON"})
        return
    except (TypeError, ValueError) as error:
        handler._send(400, {"error": str(error)})
        return
    status = 201 if action == "create" else 200
    handler._send(status, result)
