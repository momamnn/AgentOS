"""编排通过 MCP 访问外部系统。异常返回如何对上流程分支，写在各方法注释里。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from purchase_os.mcp_link.router import build_mcp_client
from purchase_os.mcp_link.endpoint import mcp_server_url
from purchase_os.identity import acting_user
from purchase_os.identity.permissions import SERVICE_PRINCIPAL
from purchase_os.connectors.controls import ScenarioControls
from purchase_os.connectors.errors import ConnectorError, EnvironmentUnavailable


class McpFlowConnector:
    """把 MCP 工具结果变回编排节点已经在用的字典或 ConnectorError。

    扩展时保持这些返回形状即可，不必改流程图：
    - 查询成功：字典里要有 source、summary，库存还可带 missing。
    - 写操作失败：不要只抛普通异常。转成 ConnectorError，并带上 error_type 与 retryable。
    - 审批：字典里要有 approval_id 和 approved。
    """

    def __init__(
        self,
        client: Any,
        settings: dict[str, Any] | None = None,
        *,
        user_id: str | None = None,
        tenant_id: str | None = None,
        principal: str = SERVICE_PRINCIPAL,
    ) -> None:
        self.client = client
        self.user_id = acting_user(user_id)
        self.tenant_id = str(tenant_id or "").strip()
        self.principal = str(principal or SERVICE_PRINCIPAL)
        # 样例开关来自本次申请或工单 JSON。旧手册是否拦截仍由工单流程读取 controls。
        self.controls = ScenarioControls.from_mapping(settings)
        self._traceparent = ""

    def bind_traceparent(self, value: str) -> None:
        """把当前任务轨迹带到后续工具调用。"""
        self._traceparent = value or ""

    def _traced(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if not self._traceparent:
            return arguments
        payload = dict(arguments)
        payload["traceparent"] = self._traceparent
        return payload

    def _actor(self, resource_tenant: str | None = None) -> dict[str, str]:
        """带上本轮用户和租户。资源租户与本轮租户不一致时拒绝。"""
        resource = str(resource_tenant or "").strip()
        if self.tenant_id and resource and resource != self.tenant_id:
            raise ConnectorError("不能访问其他租户的数据", retryable=False, error_type="permission_denied")
        return {
            "user_id": self.user_id,
            "tenant_id": resource or self.tenant_id,
        }

    async def _call(self, name: str, arguments: dict[str, Any]) -> Any:
        """调用工具，并带上当前任务的 traceparent。"""
        return await self.client.call_tool(name, self._traced(arguments))

    async def query_inventory(self, request: dict[str, Any]) -> dict[str, Any]:
        """缺证如何满足：工具返回 missing=true，或没有 available。

        编排看到 missing 后把摘要留空。空摘要不算齐备证据，流程停在补证，不起草变更单。
        """
        payload = await self._call(
            "query_inventory",
            {
                "request": request,
                "controls": self.controls.to_dict(),
                **self._actor(request.get("tenant_id")),
            },
        )
        if isinstance(payload, dict) and payload.get("missing"):
            return {"material_id": request.get("material_id"), "missing": True}
        return payload if isinstance(payload, dict) else {}

    async def query_material_suppliers(self, request: dict[str, Any]) -> dict[str, Any]:
        """物料编码和供应商的绑定。缺 items 时按空表返回，不改成合同结果。"""
        payload = await self._call(
            "query_material_suppliers",
            {**self._actor(request.get("tenant_id"))},
        )
        result = dict(payload) if isinstance(payload, dict) else {}
        items = result.get("items")
        result["items"] = items if isinstance(items, list) else []
        return result

    async def retrieve_contract(self, request: dict[str, Any]) -> dict[str, Any]:
        """合同工具返回 source=contract_repository 和 summary。缺 evidence_id 时在这里补上。"""
        payload = await self._call(
            "retrieve_contract",
            {
                "supplier_id": request["supplier_id"],
                "material_id": request["material_id"],
                **self._actor(request.get("tenant_id")),
            },
        )
        evidence = dict(payload) if isinstance(payload, dict) else {}
        evidence.setdefault("evidence_id", f"ev_contract_{request['material_id']}")
        evidence.setdefault("source", "contract_repository")
        evidence.setdefault("permission_tags", ["procurement", request.get("tenant_id")])
        return evidence

    async def check_budget(self, request: dict[str, Any]) -> dict[str, Any]:
        """预算工具返回 unit_price、budget_price、over_budget。超预算只进入证据摘要。"""
        payload = await self._call(
            "check_budget",
            {"request": request, **self._actor(request.get("tenant_id"))},
        )
        return payload if isinstance(payload, dict) else {}

    async def supplier_risk(self, request: dict[str, Any]) -> dict[str, Any]:
        """风险工具返回 level 和 score。编排把它们写成 supplier_risk 证据。"""
        payload = await self._call(
            "supplier_risk",
            {"request": request, **self._actor(request.get("tenant_id"))},
        )
        return payload if isinstance(payload, dict) else {}

    async def query_equipment_profile(self, equipment_id: str) -> dict[str, Any]:
        payload = await self._call(
            "query_equipment_profile",
            {"equipment_id": equipment_id, **self._actor()},
        )
        return payload if isinstance(payload, dict) else {}

    async def retrieve_repair_history(self, equipment_id: str) -> dict[str, Any]:
        payload = await self._call(
            "retrieve_repair_history",
            {"equipment_id": equipment_id, **self._actor()},
        )
        return payload if isinstance(payload, dict) else {}

    async def search_documents(self, query: str, permission_tags: list[str]) -> list[dict[str, Any]]:
        """文稿工具返回 {\"citations\": [...]}。标签由调用方传入，空结果不是缺证。"""
        payload = await self._call(
            "search_documents",
            {"query": query, "permission_tags": list(permission_tags), **self._actor()},
        )
        if not isinstance(payload, dict):
            return []
        citations = payload.get("citations") or []
        return [item for item in citations if isinstance(item, dict)]

    async def query_spare_parts(self, fault_summary: str) -> list[str]:
        """备件工具返回 {\"parts\": [...]}。主轴或停机故障由服务端决定具体编号。"""
        payload = await self._call(
            "query_spare_parts",
            {"equipment_id": "", "fault_summary": fault_summary, **self._actor()},
        )
        if isinstance(payload, dict):
            parts = payload.get("parts") or []
            return [str(item) for item in parts]
        return []

    async def request_approval(self, patch: dict[str, Any]) -> dict[str, Any]:
        """审批如何满足：approved=false 走拒绝终点；approved=true 才允许回写。

        这里只取回结论。令牌仍由流程在恢复后颁发，不使用工具返回的令牌。
        """
        payload = await self._call(
            "request_approval",
            {"patch": patch, "controls": self.controls.to_dict(), **self._actor()},
        )
        decision = payload if isinstance(payload, dict) else {}
        if "approved" not in decision or not decision.get("approval_id"):
            raise RuntimeError("MCP 审批结果缺少 approved 或 approval_id")
        return decision

    async def write_back_erp(self, patch: dict[str, Any], tenant_id: str | None = None) -> dict[str, Any]:
        """ERP 回写异常如何满足，见 _unwrap_write。租户使用本轮会话，不读取 tenant_id。"""
        del tenant_id
        payload = await self._call(
            "write_back_erp",
            {
                "patch": patch,
                "controls": self.controls.to_dict(),
                **self._actor(),
            },
        )
        return _unwrap_write(payload)

    async def create_work_order(self, patch: dict[str, Any], tenant_id: str | None = None) -> dict[str, Any]:
        """CRM 建单异常如何满足，见 _unwrap_write。租户使用本轮会话，不读取 tenant_id。"""
        del tenant_id
        payload = await self._call(
            "create_work_order",
            {
                "patch": patch,
                "controls": self.controls.to_dict(),
                **self._actor(),
            },
        )
        return _unwrap_write(payload)

    async def record_field_feedback(self, work_order_id: str, feedback: str) -> dict[str, Any]:
        payload = await self._call(
            "record_field_feedback",
            {"work_order_id": work_order_id, "feedback": feedback, **self._actor()},
        )
        return payload if isinstance(payload, dict) else {}


def _unwrap_write(payload: Any) -> dict[str, Any]:
    """把 MCP 的结构化失败变回 ConnectorError，流程图不用改。

    可扩展的对应关系：
    - ok=true：result 是回写结果，含 write_id 和 created。created=false 表示幂等命中旧单据。
    - ok=false 且 retryable=true、error_type=timeout：同一幂等键再试一次。
    - ok=false 且 retryable=false：conflict、approval_missing、external_system_error 都进入人工补偿。
    """
    if not isinstance(payload, dict):
        raise ConnectorError("MCP 回写没有返回对象", retryable=False, error_type="tool_error")
    if payload.get("ok") is False:
        raise ConnectorError(
            str(payload.get("message") or "MCP 回写失败"),
            retryable=bool(payload.get("retryable")),
            error_type=str(payload.get("error_type") or "tool_error"),
        )
    result = payload.get("result")
    if isinstance(result, dict) and result.get("write_id"):
        return result
    if payload.get("write_id"):
        return payload
    raise ConnectorError("MCP 回写成功但没有 write_id", retryable=False, error_type="tool_error")


@asynccontextmanager
async def open_mcp(
    settings: dict[str, Any] | None,
    *,
    user_id: str | None = None,
    tenant_id: str | None = None,
    principal: str = SERVICE_PRINCIPAL,
) -> AsyncIterator[McpFlowConnector]:
    """初始化本轮客户端：连上后台 MCP 服务并读取工具清单。

    样例开关留在 settings 里，随每次工具调用传给服务。退出时只断开这次连接，服务继续运行。
    暂停之后要重新 open_mcp。
    """
    client = build_mcp_client(principal)
    connected = False
    try:
        await client.__aenter__()
        connected = True
        await client.list_tools()
    except Exception as exc:
        await client.__aexit__(type(exc), exc, exc.__traceback__)
        if connected:
            raise
        raise EnvironmentUnavailable(
            f"连不上后台 MCP 服务 {mcp_server_url()}。请先单独运行 purchase-os-mcp。"
        ) from exc
    try:
        yield McpFlowConnector(
            client,
            settings,
            user_id=user_id,
            tenant_id=tenant_id,
            principal=principal,
        )
    finally:
        await client.__aexit__(None, None, None)


class LazyMcpConnector:
    """先不连 MCP，第一次真正调用工具时才建立连接。

    采购对话、确认、提交都不查外部系统，不应该因为 MCP 没启动就整轮失败。
    """

    def __init__(
        self,
        settings: dict[str, Any] | None,
        *,
        user_id: str | None = None,
        tenant_id: str | None = None,
        principal: str = SERVICE_PRINCIPAL,
        opener: Any = None,
    ) -> None:
        self._settings = settings or {}
        self._user_id = user_id
        self._tenant_id = tenant_id
        self._principal = str(principal or SERVICE_PRINCIPAL)
        self._opener = opener or open_mcp
        self._connector: McpFlowConnector | None = None
        self._stack: Any = None

    async def _ensure(self) -> McpFlowConnector:
        if self._connector is None:
            stack = self._opener(
                self._settings,
                user_id=self._user_id,
                tenant_id=self._tenant_id,
                principal=self._principal,
            )
            try:
                self._connector = await stack.__aenter__()
            except Exception:
                stack = None
                raise
            self._stack = stack
        return self._connector

    async def close(self) -> None:
        if self._stack is not None:
            await self._stack.__aexit__(None, None, None)
        self._connector = None
        self._stack = None

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        async def call(*args: Any, **kwargs: Any) -> Any:
            connector = await self._ensure()
            method = getattr(connector, name)
            return await method(*args, **kwargs)

        return call


@asynccontextmanager
async def lazy_mcp(
    settings: dict[str, Any] | None,
    *,
    user_id: str | None = None,
    tenant_id: str | None = None,
    principal: str = SERVICE_PRINCIPAL,
    opener: Any = None,
) -> AsyncIterator[LazyMcpConnector]:
    """懒连接版本。进入上下文时不断开任何东西，退出时按需关闭。"""
    connector = LazyMcpConnector(
        settings,
        user_id=user_id,
        tenant_id=tenant_id,
        principal=principal,
        opener=opener,
    )
    try:
        yield connector
    finally:
        await connector.close()
