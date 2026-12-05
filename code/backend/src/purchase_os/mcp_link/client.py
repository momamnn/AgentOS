"""MCP Client。连接已经在后台运行的服务，先获取工具和资源清单，再按清单访问。"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from time import monotonic
from typing import Any

import httpx2
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from purchase_os.mcp_link.endpoint import mcp_server_url
from purchase_os.mcp_tools.protocols import ToolDescriptor
from purchase_os.settings import settings
from purchase_os.tools.registry import ToolRegistry


@dataclass(slots=True)
class ResourceDescriptor:
    """MCP 资源描述。template 为真时，uri 是带参数的地址模板。"""

    name: str
    uri: str
    description: str
    mime_type: str
    permission_tags: list[str]
    template: bool = False


def background_server_transport() -> StreamableHttpTransport:
    """连接单独脚本启动的后台服务；支持 Bearer、CA 和 mTLS 客户端证书。"""
    found = settings().mcp
    return server_transport(mcp_server_url(), found.token)


def server_transport(url: str, token: str = "") -> StreamableHttpTransport:
    """按当前 TLS/mTLS 配置构造单个 MCP 目标的 transport。"""
    found = settings().mcp
    headers = {"Authorization": f"Bearer {token}"} if token else None
    if found.mtls_cert and found.mtls_key:
        verify: Any = str(found.tls_ca) if found.tls_ca else True

        def factory(
            headers: dict[str, str] | None = None,
            timeout: Any = None,
            auth: Any = None,
        ) -> httpx2.AsyncClient:
            kwargs: dict[str, Any] = {
                "cert": (str(found.mtls_cert), str(found.mtls_key)),
                "verify": verify,
                "follow_redirects": True,
            }
            if headers is not None:
                kwargs["headers"] = headers
            if timeout is not None:
                kwargs["timeout"] = timeout
            if auth is not None:
                kwargs["auth"] = auth
            return httpx2.AsyncClient(**kwargs)

        return StreamableHttpTransport(
            url,
            headers=headers,
            httpx_client_factory=factory,
        )
    verify = str(found.tls_ca) if found.tls_ca else None
    return StreamableHttpTransport(url, headers=headers, verify=verify)


class MCPToolClient:
    """宿主使用的 MCP 客户端。未出现在清单里的工具不能调用。"""

    def __init__(
        self,
        target: Any,
        *,
        name: str = "agentos-host",
        principal: str = "",
        refresh_seconds: float | None = None,
    ) -> None:
        self.target = target
        self.name = name
        self.principal = str(principal or "")
        self.refresh_seconds = float(
            refresh_seconds
            if refresh_seconds is not None
            else settings().mcp.tools_ttl_seconds
        )
        self._client: Client | None = None
        self._catalog: dict[str, ToolDescriptor] = {}
        self._catalog_at = 0.0
        self._resources: dict[str, ResourceDescriptor] = {}
        self.healthy = True
        self.last_error = ""

    async def __aenter__(self) -> "MCPToolClient":
        client = Client(self.target, name=self.name)
        await client.__aenter__()
        self._client = client
        self._catalog = {}
        self._catalog_at = 0.0
        self._resources = {}
        self.healthy = True
        self.last_error = ""
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        client = self._client
        self._client = None
        self._catalog = {}
        self._catalog_at = 0.0
        self._resources = {}
        if client is not None:
            await client.__aexit__(exc_type, exc, tb)

    async def list_tools(self) -> list[ToolDescriptor]:
        """从当前 Server 获取全部工具，并刷新本地清单。"""
        try:
            listed = await self._require().list_tools()
        except Exception as exc:
            self.mark_unhealthy(exc)
            raise
        descriptors = filter_tool_descriptors(
            [_to_descriptor(tool) for tool in listed],
            self.principal,
        )
        self._catalog = {item.name: item for item in descriptors}
        self._catalog_at = monotonic()
        self.healthy = True
        self.last_error = ""
        return descriptors

    async def _ensure_catalog(self) -> None:
        if not self._catalog or monotonic() - self._catalog_at >= self.refresh_seconds:
            await self.list_tools()

    async def ping(self) -> bool:
        """健康检查；成功恢复 healthy。"""
        try:
            await self._require().ping()
        except Exception as exc:
            self.mark_unhealthy(exc)
            return False
        self.healthy = True
        self.last_error = ""
        return True

    def mark_unhealthy(self, exc: BaseException | str) -> None:
        self.healthy = False
        self.last_error = str(exc)

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        """调用清单中的工具；清单过期时先刷新。"""
        await self._ensure_catalog()
        if name not in self._catalog:
            raise RuntimeError(f"工具 {name} 不在已获取的 MCP 清单中。请先调用 list_tools。")
        try:
            result = await self._require().call_tool(name, arguments or {})
        except (ConnectionError, OSError, TimeoutError) as exc:
            self.mark_unhealthy(exc)
            raise
        self.healthy = True
        return result.data

    async def list_resources(self) -> list[ResourceDescriptor]:
        """获取具体资源和地址模板，并刷新本地资源清单。"""
        client = self._require()
        concrete = await client.list_resources()
        templates = await client.list_resource_templates()
        descriptors = [_to_resource(item, template=False) for item in concrete]
        descriptors.extend(_to_resource(item, template=True) for item in templates)
        self._resources = {item.uri: item for item in descriptors}
        return descriptors

    async def read_resource(self, uri: str) -> str:
        """读取清单中的资源正文。地址必须来自上一次 list_resources。"""
        if not _resource_allows(self._resources, uri):
            raise RuntimeError(f"资源 {uri} 不在已获取的 MCP 清单中。请先调用 list_resources。")
        contents = await self._require().read_resource(uri)
        texts = [item.text for item in contents if getattr(item, "text", None)]
        if not texts:
            raise RuntimeError(f"资源 {uri} 没有可读文本。")
        return "\n".join(texts)

    def _require(self) -> Client:
        if self._client is None:
            raise RuntimeError("MCP Client 尚未连接 Server。")
        return self._client


def filter_tool_descriptors(
    descriptors: list[ToolDescriptor],
    principal: str,
) -> list[ToolDescriptor]:
    """客户端只展示 registry 允许当前主体调用的工具；服务端仍是最终边界。"""
    registry = ToolRegistry.from_file()
    visible = {
        tool.mcp_name: tool
        for tool in registry.visible_to_principal(principal)
    }
    filtered: list[ToolDescriptor] = []
    for item in descriptors:
        tool = visible.get(item.name)
        if tool is None:
            continue
        filtered.append(
            replace(
                item,
                tool_id=tool.tool_id,
                version=tool.version,
                permission_tags=list(tool.capabilities),
                capabilities=list(tool.capabilities),
            )
        )
    return filtered


def _to_descriptor(tool: Any) -> ToolDescriptor:
    schema = tool.input_schema if isinstance(tool.input_schema, dict) else {}
    properties = schema.get("properties", {})
    meta = tool.meta or {}
    tags = meta.get("permission_tags") or []
    return ToolDescriptor(
        name=tool.name,
        description=tool.description or "",
        input_schema={
            key: _schema_type(spec)
            for key, spec in properties.items()
            if isinstance(spec, dict)
        },
        permission_tags=[str(tag) for tag in tags],
        risk_level=str(meta.get("risk_level", "low")),
        tool_id=str(meta.get("tool_id") or ""),
        version=str(meta.get("version") or ""),
        capabilities=[str(tag) for tag in tags],
    )


def _to_resource(resource: Any, *, template: bool) -> ResourceDescriptor:
    meta = resource.meta or {}
    tags = meta.get("permission_tags") or []
    uri = resource.uri_template if template else str(resource.uri)
    return ResourceDescriptor(
        name=resource.name,
        uri=str(uri),
        description=resource.description or "",
        mime_type=resource.mime_type or "text/plain",
        permission_tags=[str(tag) for tag in tags],
        template=template,
    )


def _resource_allows(resources: dict[str, ResourceDescriptor], uri: str) -> bool:
    if uri in resources:
        return True
    return any(item.template and _template_matches(item.uri, uri) for item in resources.values())


def _template_matches(template: str, uri: str) -> bool:
    pattern = re.sub(r"\\\{[^{}]+\\\}", "[^/]+", re.escape(template))
    return re.fullmatch(pattern, uri) is not None


def _schema_type(spec: dict[str, Any]) -> str:
    value = spec.get("type", "object")
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "|".join(str(item) for item in value)
    return "object"
