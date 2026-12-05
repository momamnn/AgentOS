"""管理端工具注册中心用例。"""

from __future__ import annotations

from typing import Any

from purchase_os.identity.accounts import role_of
from purchase_os.tools import admin
from purchase_os.tools.registry import ToolRegistry


def _require_admin(user_id: str) -> None:
    if role_of(user_id) != "admin":
        raise PermissionError("只有管理员可以管理工具注册中心")


def _definition(tool: Any) -> dict[str, Any]:
    return tool.model_dump(mode="json")


def list_tools(user_id: str) -> dict[str, Any]:
    _require_admin(user_id)
    registry = ToolRegistry.from_file()
    return {"tools": [_definition(tool) for tool in registry.all_tools()]}


def tool_detail(user_id: str, tool_id: str) -> dict[str, Any]:
    _require_admin(user_id)
    registry = ToolRegistry.from_file()
    tool = registry.get(tool_id)
    if tool is None:
        raise KeyError(tool_id)
    return {"tool": _definition(tool)}


def create_tool(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    _require_admin(user_id)
    tool = admin.create_tool(payload, actor=user_id)
    return {"tool": _definition(tool)}


def publish_version(user_id: str, tool_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    _require_admin(user_id)
    return admin.publish_version(
        tool_id,
        str(payload.get("version") or ""),
        actor=user_id,
        status=str(payload.get("status")) if payload.get("status") else None,
    )


def disable_tool(user_id: str, tool_id: str) -> dict[str, Any]:
    _require_admin(user_id)
    return admin.disable_tool(tool_id, actor=user_id)


def list_audit(user_id: str, limit: int = 50) -> dict[str, Any]:
    _require_admin(user_id)
    return {"events": admin.list_audit(limit)}
