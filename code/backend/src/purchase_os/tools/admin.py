"""工具注册中心的管理端存储和变更审计。

管理端只写覆盖层，不修改代码里的 tools.yaml。
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from time import time
from typing import Any
from uuid import uuid4

from purchase_os.settings import settings
from purchase_os.tools.models import ToolDefinition
from purchase_os.tools.registry import (
    ToolRegistry,
    ToolRegistryError,
    registry_overlay_path,
)

_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_LOCK = threading.RLock()


def _overlay_path() -> Path:
    return registry_overlay_path()


def _audit_path() -> Path:
    return settings().data.dir / "tool_registry_audit.jsonl"


def read_overlay() -> dict[str, Any]:
    path = _overlay_path()
    if not path.is_file():
        return {"definitions": [], "versions": {}, "statuses": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ToolRegistryError(f"读取工具覆盖层失败：{exc}") from exc
    if not isinstance(payload, dict):
        raise ToolRegistryError("工具覆盖层必须是对象")
    payload.setdefault("definitions", [])
    payload.setdefault("versions", {})
    payload.setdefault("statuses", {})
    return payload


def write_overlay(payload: dict[str, Any]) -> None:
    path = _overlay_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex[:6]}.tmp")
    try:
        temp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(path)
    finally:
        if temp.exists():
            temp.unlink(missing_ok=True)


def _audit(actor: str, action: str, tool_id: str, detail: dict[str, Any]) -> None:
    path = _audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "event_id": f"tool_audit_{uuid4().hex[:12]}",
        "actor": str(actor or ""),
        "action": action,
        "resource": str(tool_id or ""),
        "detail": detail,
        "created_at": time(),
    }
    with _LOCK:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def list_audit(limit: int = 50) -> list[dict[str, Any]]:
    path = _audit_path()
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    with _LOCK:
        lines = path.read_text(encoding="utf-8").splitlines()
    for line in lines[-max(1, min(int(limit), 200)):]:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            events.append(item)
    return list(reversed(events))


def _known_handlers() -> set[str]:
    base = ToolRegistry.from_file(use_overlay=False)
    return {tool.handler for tool in base.all_tools()}


def _validate_unique(definition: ToolDefinition, overlay: dict[str, Any]) -> None:
    registry = ToolRegistry.from_file()
    overlay_definitions = {
        str(item.get("tool_id") or ""): item
        for item in overlay.get("definitions") or []
        if isinstance(item, dict)
    }
    for other in registry.all_tools():
        if other.tool_id == definition.tool_id:
            raise ValueError(f"tool_id 已存在：{definition.tool_id}")
    for tool_id, item in overlay_definitions.items():
        if tool_id == definition.tool_id:
            raise ValueError(f"tool_id 已存在：{definition.tool_id}")
        if str(item.get("mcp_name") or "") == definition.mcp_name:
            raise ValueError(f"mcp_name 已存在：{definition.mcp_name}")
        if definition.react_alias and str(item.get("react_alias") or "") == definition.react_alias:
            raise ValueError(f"react_alias 已存在：{definition.react_alias}")
    if definition.mcp_name in {tool.mcp_name for tool in registry.all_tools()}:
        raise ValueError(f"mcp_name 已存在：{definition.mcp_name}")
    if definition.react_alias and definition.react_alias in {
        tool.react_alias for tool in registry.all_tools() if tool.react_alias
    }:
        raise ValueError(f"react_alias 已存在：{definition.react_alias}")


def create_tool(payload: dict[str, Any], actor: str) -> ToolDefinition:
    """注册一个 draft 工具；handler 必须是已部署的 handler 名称。"""
    try:
        definition = ToolDefinition.model_validate(payload)
    except Exception as exc:
        raise ValueError(f"工具定义不合法：{exc}") from exc
    if definition.handler not in _known_handlers():
        raise ValueError(f"handler 未部署：{definition.handler}")
    with _LOCK:
        overlay = read_overlay()
        _validate_unique(definition, overlay)
        if definition.status != "draft":
            raise ValueError("新工具必须以 draft 状态注册")
        overlay["definitions"].append(definition.model_dump(mode="json"))
        write_overlay(overlay)
        _audit(actor, "tool.registered", definition.tool_id, {"status": "draft"})
    return definition


def publish_version(
    tool_id: str,
    version: str,
    actor: str,
    *,
    status: str | None = None,
) -> dict[str, Any]:
    if not _VERSION.match(str(version or "")):
        raise ValueError("version 必须是 x.y.z")
    if status is not None and status not in {"draft", "active", "deprecated", "disabled"}:
        raise ValueError(f"status 不合法：{status}")
    with _LOCK:
        overlay = read_overlay()
        registry = ToolRegistry.from_file()
        tool = registry.get(tool_id)
        if tool is None:
            raise KeyError(tool_id)
        overlay["versions"][tool_id] = str(version)
        if status is not None:
            overlay["statuses"][tool_id] = status
        write_overlay(overlay)
        _audit(
            actor,
            "tool.version.published",
            tool_id,
            {"version": version, "status": status},
        )
    return {
        "tool_id": tool_id,
        "version": version,
        "status": status or tool.status,
    }


def disable_tool(tool_id: str, actor: str) -> dict[str, Any]:
    with _LOCK:
        overlay = read_overlay()
        registry = ToolRegistry.from_file()
        tool = registry.get(tool_id)
        if tool is None:
            raise KeyError(tool_id)
        overlay["statuses"][tool_id] = "disabled"
        write_overlay(overlay)
        _audit(actor, "tool.disabled", tool_id, {})
    return {"tool_id": tool_id, "status": "disabled"}
