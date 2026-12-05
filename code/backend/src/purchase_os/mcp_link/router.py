"""MCP 多目标路由：按工具名分发、健康检查和故障切换。"""

from __future__ import annotations

from typing import Any

from purchase_os.mcp_link.client import MCPToolClient, ResourceDescriptor, server_transport
from purchase_os.mcp_link.endpoint import mcp_targets
from purchase_os.mcp_tools.protocols import ToolDescriptor


class MCPToolRouter:
    """聚合多个 MCP Server；同名工具保留多个副本并按健康状态切换。"""

    def __init__(self, clients: list[MCPToolClient]) -> None:
        self.clients = list(clients)
        self._routes: dict[str, list[MCPToolClient]] = {}
        self._enter_errors: list[str] = []

    @property
    def enter_errors(self) -> list[str]:
        return list(self._enter_errors)

    async def __aenter__(self) -> "MCPToolRouter":
        entered: list[MCPToolClient] = []
        for client in self.clients:
            try:
                await client.__aenter__()
                entered.append(client)
            except Exception as exc:
                client.mark_unhealthy(exc)
                self._enter_errors.append(f"{client.name}: {exc}")
        if not entered:
            raise RuntimeError("没有可用的 MCP Server：" + "; ".join(self._enter_errors))
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        for client in reversed(self.clients):
            try:
                await client.__aexit__(exc_type, exc, tb)
            except Exception:
                continue

    async def list_tools(self) -> list[ToolDescriptor]:
        merged: dict[str, ToolDescriptor] = {}
        routes: dict[str, list[MCPToolClient]] = {}
        for client in self.clients:
            try:
                descriptors = await client.list_tools()
            except Exception:
                continue
            for descriptor in descriptors:
                merged.setdefault(descriptor.name, descriptor)
                routes.setdefault(descriptor.name, []).append(client)
        if not merged:
            raise RuntimeError("所有 MCP Server 都没有可用工具")
        self._routes = routes
        return list(merged.values())

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        clients = self._routes.get(name)
        if not clients:
            await self.list_tools()
            clients = self._routes.get(name)
        if not clients:
            raise RuntimeError(f"工具 {name} 不在已获取的 MCP 清单中。请先调用 list_tools。")
        last_error: Exception | None = None
        for client in clients:
            if not client.healthy and not await client.ping():
                continue
            try:
                return await client.call_tool(name, arguments or {})
            except (ConnectionError, OSError, TimeoutError) as exc:
                client.mark_unhealthy(exc)
                last_error = exc
                continue
        if last_error is not None:
            raise last_error
        raise RuntimeError(f"工具 {name} 当前没有健康副本")

    async def list_resources(self) -> list[ResourceDescriptor]:
        resources: dict[str, ResourceDescriptor] = {}
        for client in self.clients:
            try:
                listed = await client.list_resources()
            except Exception:
                continue
            for item in listed:
                resources.setdefault(item.uri, item)
        return list(resources.values())

    async def read_resource(self, uri: str) -> str:
        last_error: Exception | None = None
        for client in self.clients:
            if not client.healthy and not await client.ping():
                continue
            try:
                return await client.read_resource(uri)
            except (ConnectionError, OSError, TimeoutError) as exc:
                client.mark_unhealthy(exc)
                last_error = exc
            except RuntimeError as exc:
                last_error = exc
        raise last_error or RuntimeError(f"没有 MCP Server 提供资源：{uri}")

    async def health_check(self) -> dict[str, bool]:
        result: dict[str, bool] = {}
        for client in self.clients:
            result[client.name] = await client.ping()
        return result


def build_mcp_client(principal: str) -> Any:
    """单 Server 返回 MCPToolClient；多 Server 返回带故障切换的 MCPToolRouter。"""
    targets = mcp_targets()
    clients = [
        MCPToolClient(
            server_transport(url, token),
            name=f"agentos-{name}",
            principal=principal,
        )
        for name, url, token in targets
    ]
    return clients[0] if len(clients) == 1 else MCPToolRouter(clients)
