"""工具注册表到实际 handler 的绑定。

R1 只解析和校验绑定，不改变 MCP 工具执行。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from purchase_os.tools.models import ToolDefinition
from purchase_os.tools.registry import ToolRegistry, ToolRegistryError


class ToolRuntimeError(RuntimeError):
    """handler 缺失或不可调用。"""


class ToolRuntime:
    """把一个环境下的 active 工具绑定到可调用对象。"""

    def __init__(
        self,
        registry: ToolRegistry,
        handlers: Mapping[str, Callable[..., Any]],
    ) -> None:
        try:
            registry.validate_handlers(handlers)
        except ToolRegistryError as exc:
            raise ToolRuntimeError(str(exc)) from exc
        self.registry = registry
        self._handlers: dict[str, Callable[..., Any]] = {}
        for tool in registry.active_tools():
            handler = handlers.get(tool.handler)
            if not callable(handler):
                raise ToolRuntimeError(f"工具 {tool.tool_id} 的 handler 不可调用")
            self._handlers[tool.tool_id] = handler

    def tool(self, tool_id: str) -> ToolDefinition | None:
        return self.registry.get(tool_id)

    def handler(self, tool_id: str) -> Callable[..., Any]:
        handler = self._handlers.get(str(tool_id or ""))
        if handler is None:
            raise ToolRuntimeError(f"工具不在当前运行时：{tool_id}")
        return handler

    def mcp_handler(self, mcp_name: str) -> Callable[..., Any]:
        tool = self.registry.by_mcp(mcp_name)
        if tool is None:
            raise ToolRuntimeError(f"MCP 工具不在当前注册表：{mcp_name}")
        return self.handler(tool.tool_id)
