"""工具注册中心。

R1 只负责加载、校验和投影；不替换 MCP 注册，也不执行工具。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

from purchase_os.tools.models import McpToolDescriptor, ToolCatalog, ToolDefinition

DEFAULT_CATALOG = Path(__file__).resolve().parent / "catalog" / "tools.yaml"
_ENVIRONMENTS = {"dev", "staging", "prod"}


def registry_overlay_path() -> Path:
    """Administrative additions/overrides live beside the other runtime data."""
    from purchase_os.settings import settings

    return settings().data.dir / "tool_registry.json"


def _load_overlay(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ToolRegistryError(f"读取工具覆盖层失败：{path}（{exc}）") from exc
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ToolRegistryError("工具覆盖层必须是对象")
    return payload


def _apply_overlay(
    payload: dict[str, Any],
    overlay: dict[str, Any],
) -> dict[str, Any]:
    """把管理端新增定义和状态/版本覆盖合并到基础清单。"""
    tools = [dict(item) for item in payload.get("tools") or [] if isinstance(item, dict)]
    by_id = {str(item.get("tool_id") or ""): item for item in tools}
    for item in overlay.get("definitions") or []:
        if not isinstance(item, dict):
            raise ToolRegistryError("覆盖层 definitions 必须是对象数组")
        tool_id = str(item.get("tool_id") or "")
        if not tool_id:
            raise ToolRegistryError("覆盖层工具缺少 tool_id")
        by_id[tool_id] = dict(item)
    versions = overlay.get("versions") or {}
    statuses = overlay.get("statuses") or {}
    if not isinstance(versions, dict) or not isinstance(statuses, dict):
        raise ToolRegistryError("覆盖层 versions/statuses 必须是对象")
    for tool_id, version in versions.items():
        if tool_id in by_id:
            by_id[tool_id]["version"] = str(version)
    for tool_id, status in statuses.items():
        if tool_id in by_id:
            by_id[tool_id]["status"] = str(status)
    merged = dict(payload)
    merged["tools"] = list(by_id.values())
    return merged


class ToolRegistryError(RuntimeError):
    """工具清单无法安全加载时抛出。"""


class ToolRegistry:
    """一个环境下的不可变工具目录。"""

    def __init__(
        self,
        catalog: ToolCatalog,
        *,
        environment: str = "dev",
        statuses: Iterable[str] = ("active",),
    ) -> None:
        if environment not in _ENVIRONMENTS:
            raise ToolRegistryError(f"未知工具环境：{environment}")
        self.catalog = catalog
        self.environment = environment
        self.statuses = tuple(statuses)
        self._by_id = {tool.tool_id: tool for tool in catalog.tools}
        self._by_mcp = {tool.mcp_name: tool for tool in catalog.tools}
        self._by_react = {
            tool.react_alias: tool
            for tool in catalog.tools
            if tool.react_alias is not None
        }
        self._validate()

    @classmethod
    def from_file(
        cls,
        path: Path | None = None,
        *,
        environment: str = "dev",
        statuses: Iterable[str] = ("active",),
        overlay_path: Path | None = None,
        use_overlay: bool = True,
    ) -> "ToolRegistry":
        catalog_path = Path(path or DEFAULT_CATALOG)
        try:
            payload = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise ToolRegistryError(f"读取工具清单失败：{catalog_path}（{exc}）") from exc
        if not isinstance(payload, dict):
            raise ToolRegistryError("工具清单根对象必须是对象")
        if use_overlay:
            payload = _apply_overlay(payload, _load_overlay(overlay_path or registry_overlay_path()))
        return cls.from_payload(payload, environment=environment, statuses=statuses)

    @classmethod
    def from_payload(
        cls,
        payload: Any,
        *,
        environment: str = "dev",
        statuses: Iterable[str] = ("active",),
        overlay: dict[str, Any] | None = None,
    ) -> "ToolRegistry":
        if overlay:
            if not isinstance(payload, dict):
                raise ToolRegistryError("工具清单根对象必须是对象")
            payload = _apply_overlay(payload, overlay)
        try:
            catalog = ToolCatalog.model_validate(payload)
        except Exception as exc:
            raise ToolRegistryError(f"工具清单结构不合法：{exc}") from exc
        return cls(catalog, environment=environment, statuses=statuses)

    def _validate(self) -> None:
        ids: set[str] = set()
        mcp_names: set[str] = set()
        react_aliases: set[str] = set()
        for tool in self.catalog.tools:
            if tool.tool_id in ids:
                raise ToolRegistryError(f"tool_id 重复：{tool.tool_id}")
            if tool.mcp_name in mcp_names:
                raise ToolRegistryError(f"mcp_name 重复：{tool.mcp_name}")
            ids.add(tool.tool_id)
            mcp_names.add(tool.mcp_name)
            if tool.react_alias:
                if tool.react_alias in react_aliases:
                    raise ToolRegistryError(f"react_alias 重复：{tool.react_alias}")
                react_aliases.add(tool.react_alias)
        for status in self.statuses:
            if status not in {"draft", "active", "deprecated", "disabled"}:
                raise ToolRegistryError(f"未知工具状态：{status}")

    def all_tools(self) -> list[ToolDefinition]:
        return list(self.catalog.tools)

    def get(self, tool_id: str) -> ToolDefinition | None:
        return self._by_id.get(str(tool_id or ""))

    def by_mcp(self, mcp_name: str) -> ToolDefinition | None:
        return self._by_mcp.get(str(mcp_name or ""))

    def by_react_alias(self, alias: str) -> ToolDefinition | None:
        return self._by_react.get(str(alias or ""))

    def tools_with_statuses(
        self,
        statuses: Iterable[str] | None = None,
    ) -> list[ToolDefinition]:
        wanted = set(statuses or self.statuses)
        return [
            tool
            for tool in self.catalog.tools
            if tool.status in wanted and self.environment in tool.environments
        ]

    def active_tools(self) -> list[ToolDefinition]:
        return self.tools_with_statuses(("active",))

    def visible_to(self, capabilities: Iterable[str]) -> list[ToolDefinition]:
        allowed = set(capabilities)
        return [
            tool
            for tool in self.active_tools()
            if set(tool.capabilities).issubset(allowed)
        ]

    def visible_to_principal(self, principal: str) -> list[ToolDefinition]:
        """按角色/服务主体过滤；能力解析仍归 identity。"""
        from purchase_os.identity.permissions import capabilities_for_principal

        return self.visible_to(capabilities_for_principal(principal))

    def mcp_descriptors(self) -> list[McpToolDescriptor]:
        return [
            McpToolDescriptor(
                name=tool.mcp_name,
                description=tool.description,
                input_schema=tool.input_schema,
                permission_tags=list(tool.capabilities),
                risk_level=tool.risk_level,
                tool_id=tool.tool_id,
                version=tool.version,
                capabilities=list(tool.capabilities),
            )
            for tool in self.active_tools()
        ]

    def react_catalog(self) -> list[dict[str, Any]]:
        return [
            {
                "tool_id": tool.react_alias,
                "description": tool.description,
                "required": list(tool.react_required),
                "mcp_name": tool.mcp_name,
            }
            for tool in self.active_tools()
            if tool.allowed_in_react
        ]

    def capabilities_projection(self) -> dict[str, frozenset[str]]:
        return {
            tool.mcp_name: frozenset(tool.capabilities)
            for tool in self.active_tools()
        }

    def validate_handlers(self, handlers: Mapping[str, Any]) -> None:
        missing = [
            tool.tool_id
            for tool in self.active_tools()
            if tool.handler not in handlers
        ]
        if missing:
            raise ToolRegistryError(
                "以下工具缺少 handler：" + "、".join(sorted(missing))
            )
