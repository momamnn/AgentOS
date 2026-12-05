"""MCP Server。企业连接器留在本进程，由单独脚本在固定地址上后台运行。"""

from __future__ import annotations

import hmac
import logging
import ssl
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.auth import TokenVerifier
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.server.dependencies import get_access_token

from purchase_os.connectors.errors import ConnectorError
from purchase_os.connectors.controls import ScenarioControls
from .scripted_suite import ScriptedConnectorSuite, script_user
from purchase_os.mcp_link.endpoint import mcp_server_url
from purchase_os.settings import effective_config, settings, validate_settings
from purchase_os.domain.models import BusinessPatch, PurchaseRequest, to_plain
from purchase_os.identity import acting_user
from purchase_os.identity.approval import ApprovalClaims, decode_approval_token
from purchase_os.identity.permissions import (
    SERVICE_PRINCIPAL,
    capabilities_for_principal,
    capabilities_for_tool,
)
from purchase_os.persistence.approval_store import ApprovalStore
from purchase_os.observe.otel_observability import tool_span
from purchase_os.rag.corpus import sample_equipment_chunks
from purchase_os.rag.retrieve import retrieve_allowed_chunks
from purchase_os.runtime.resource_limits import body_limit_middleware, install_resource_limits
from purchase_os.tools.registry import ToolRegistry
from purchase_os.tools.runtime import ToolRuntime
from .protocols import contract_search_stub


SERVER_NAME = "agentos-contracts"


class _StaticTokenVerifier(TokenVerifier):
    """静态用户 token：token → principal 或 claims。"""

    def __init__(self, tokens: dict[str, str | dict[str, str]] | str) -> None:
        super().__init__()
        if isinstance(tokens, str):
            self.tokens = {str(tokens): {"principal": SERVICE_PRINCIPAL}} if tokens else {}
        else:
            self.tokens = dict(tokens)

    async def verify_token(self, token: str) -> AccessToken | None:
        supplied = str(token or "")
        for candidate, value in self.tokens.items():
            if not hmac.compare_digest(supplied, candidate):
                continue
            if isinstance(value, dict):
                claims = dict(value)
                principal = str(
                    claims.get("principal") or claims.get("role") or SERVICE_PRINCIPAL
                )
            else:
                principal = str(value)
                claims = {"principal": principal}
            claims.setdefault("principal", principal)
            return AccessToken(
                token=supplied,
                client_id=principal,
                scopes=[],
                claims=claims,
            )
        return None


def _claims() -> dict[str, Any]:
    access = get_access_token()
    if access is None:
        return {}
    claims = dict(access.claims or {})
    if access.client_id:
        claims.setdefault("principal", access.client_id)
    return claims


def _principal() -> str:
    """从 FastMCP 传输层取主体；没有认证时只能是本机服务主体。"""
    claims = _claims()
    if claims.get("principal"):
        return str(claims["principal"])
    access = get_access_token()
    if access is not None and access.client_id:
        return str(access.client_id)
    return SERVICE_PRINCIPAL


def _build_auth() -> TokenVerifier | None:
    found = settings().mcp
    jwt_public_key = str(getattr(found, "jwt_public_key", "") or "")
    jwt_jwks_uri = str(getattr(found, "jwt_jwks_uri", "") or "")
    if jwt_public_key or jwt_jwks_uri:
        return JWTVerifier(
            public_key=jwt_public_key or None,
            jwks_uri=jwt_jwks_uri or None,
            issuer=str(getattr(found, "jwt_issuer", "") or "") or None,
            audience=str(getattr(found, "jwt_audience", "") or "") or None,
            algorithm=str(getattr(found, "jwt_algorithm", "RS256") or "RS256"),
        )
    tokens: dict[str, str | dict[str, str]] = dict(
        getattr(found, "tokens", {}) or {}
    )
    for token, claims in (getattr(found, "user_tokens", {}) or {}).items():
        tokens[token] = dict(claims)
    token = str(getattr(found, "token", "") or "")
    if token and not tokens:
        tokens[token] = {"principal": SERVICE_PRINCIPAL}
    return _StaticTokenVerifier(tokens) if tokens else None


def create_tool_server(suite: ScriptedConnectorSuite | None = None) -> FastMCP:
    """创建工具服务器。启动前校验注册表并绑定所有 active handler。"""
    registry = ToolRegistry.from_file()
    bound = suite or ScriptedConnectorSuite()
    handlers = _tool_handlers(bound)
    runtime = ToolRuntime(registry, handlers)
    mcp = FastMCP(
        SERVER_NAME,
        auth=_build_auth(),
    )
    install_resource_limits(mcp)
    _register_tools(mcp, runtime)
    _register_resources(mcp, bound)
    return mcp


def _controls(value: Any) -> ScenarioControls:
    """工具参数可能是控制对象，也可能是 MCP 传来的字典。"""
    if isinstance(value, ScenarioControls):
        return value
    if isinstance(value, dict):
        return ScenarioControls.from_mapping(value)
    if value is None:
        return ScenarioControls()
    data = {
        key: getattr(value, key)
        for key in ScenarioControls.__dataclass_fields__
        if hasattr(value, key)
    }
    return ScenarioControls.from_mapping(data)


def _tool_handlers(suite: ScriptedConnectorSuite) -> dict[str, Any]:
    def query_inventory(
        request: PurchaseRequest,
        controls: ScenarioControls | None = None,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """查询物料库存。返回可用量和最低库存量。

        缺证如何满足：本次调用的 controls.missing_evidence 为真时返回 missing=true，不返回可用量。
        编排把这种情况写成空摘要，从而停在补证。开关跟着调用走，不写在服务启动参数上。
        用户缺省为 admin。租户取自申请，不能查询其他租户。
        """
        with tool_span(traceparent, "query_inventory"):
            user, tenant = _caller(user_id, tenant_id, request.tenant_id)
            _authorize(_principal(), "query_inventory")
            with script_user(user):
                raw = suite.query_inventory(request, _controls(controls))
            if isinstance(raw, dict):
                payload = dict(raw)
                payload.setdefault("material_id", request.material_id)
                payload["tenant_id"] = tenant
                payload["user_id"] = user
                return payload
            result = to_plain(raw)
            result["tenant_id"] = tenant
            result["user_id"] = user
            return result

    def query_material_suppliers(
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """查询已绑定的物料编码和供应商。结果只说明对应关系，不生成采购申请。"""
        with tool_span(traceparent, "query_material_suppliers"):
            user, tenant = _caller(user_id, tenant_id)
            _authorize(_principal(), "query_material_suppliers")
            with script_user(user):
                return to_plain(suite.query_material_suppliers({"tenant_id": tenant}))

    def retrieve_contract(
        supplier_id: str,
        material_id: str,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """检索框架合同。返回字典，permission_tags 可以是字符串列表。"""
        with tool_span(traceparent, "retrieve_contract"):
            _user, tenant = _caller(user_id, tenant_id)
            _authorize(_principal(), "retrieve_contract")
            request = PurchaseRequest(
                request_id="mcp",
                material_id=material_id,
                supplier_id=supplier_id,
                quantity=1,
                unit_price=0,
                tenant_id=tenant,
            )
            with script_user(_user):
                return to_plain(suite.retrieve_contract(request))

    def check_budget(
        request: PurchaseRequest,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """核对申请单价是否超过预算单价。"""
        with tool_span(traceparent, "check_budget"):
            user, _tenant = _caller(user_id, tenant_id, request.tenant_id)
            _authorize(_principal(), "check_budget")
            with script_user(user):
                return to_plain(suite.check_budget(request))

    def supplier_risk(
        request: PurchaseRequest,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """读取供应商风险分数和等级。"""
        with tool_span(traceparent, "supplier_risk"):
            user, _tenant = _caller(user_id, tenant_id, request.tenant_id)
            _authorize(_principal(), "supplier_risk")
            with script_user(user):
                return to_plain(suite.supplier_risk(request))

    def request_approval(
        patch: BusinessPatch,
        controls: ScenarioControls | None = None,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """提交采购审批。只返回是否批准，不颁发回写令牌。

        拒绝如何满足：本次调用的 controls.reject_approval 为真时 approved=false。
        """
        with tool_span(traceparent, "request_approval"):
            user, _tenant = _caller(user_id, tenant_id)
            _authorize(_principal(), "request_approval")
            with script_user(user):
                return to_plain(suite.request_approval(patch, _controls(controls)))

    def write_back_erp(
        patch: BusinessPatch,
        controls: ScenarioControls | None = None,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """把业务补丁写回 ERP。失败时带回错误类型和是否可重试。

        超时如何满足：controls.fail_writeback_once 为真时，同一幂等键只超时一次，再次调用继续写入。
        冲突如何满足：controls.force_conflict 为真时返回不可重试的 conflict。
        """
        with tool_span(traceparent, "write_back_erp"):
            user, tenant = _caller(user_id, tenant_id)
            active = _controls(controls)

            def _run():
                _authorize(_principal(), "write_back_erp")
                claims = _claim_approval_context("write_back_erp", patch, tenant)
                try:
                    result = _call_as(
                        user,
                        lambda: suite.write_back_erp(
                            patch,
                            tenant_id=tenant,
                            user_id=user,
                            controls=active,
                        ),
                    )
                except ConnectorError as exc:
                    _settle_approval(claims, retryable=exc.retryable)
                    raise
                except Exception:
                    _settle_approval(claims, retryable=True)
                    raise
                _settle_approval(claims, retryable=False)
                return result

            return _write(_run)

    def query_equipment_profile(
        equipment_id: str,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """查询设备档案。"""
        with tool_span(traceparent, "query_equipment_profile"):
            user, _tenant = _caller(user_id, tenant_id)
            _authorize(_principal(), "query_equipment_profile")
            return to_plain(_call_as(user, lambda: suite.query_equipment_profile(equipment_id)))

    def retrieve_repair_history(
        equipment_id: str,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """查询设备维修记录。"""
        with tool_span(traceparent, "retrieve_repair_history"):
            user, _tenant = _caller(user_id, tenant_id)
            _authorize(_principal(), "retrieve_repair_history")
            return to_plain(_call_as(user, lambda: suite.retrieve_repair_history(equipment_id)))

    def search_documents(
        query: str,
        permission_tags: list[str] | None = None,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """按查询词检索文稿。只返回调用方标签能够覆盖的切片。"""
        with tool_span(traceparent, "search_documents"):
            _caller(user_id, tenant_id)
            _authorize(_principal(), "search_documents")
            tags = [str(item).strip() for item in (permission_tags or []) if str(item).strip()]
            text = str(query or "").strip()
            if not tags or not text:
                return {"citations": []}
            citations = retrieve_allowed_chunks(sample_equipment_chunks(), text, tags)
            return {"citations": citations}

    def query_spare_parts(
        equipment_id: str,
        fault_summary: str,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """按故障摘要查询备件编号。"""
        with tool_span(traceparent, "query_spare_parts"):
            user, _tenant = _caller(user_id, tenant_id)
            _authorize(_principal(), "query_spare_parts")
            return {"parts": _call_as(user, lambda: suite.query_spare_parts(equipment_id, fault_summary))}

    def create_work_order(
        patch: BusinessPatch,
        controls: ScenarioControls | None = None,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """创建 CRM 工单。门禁与 ERP 回写相同。

        超时如何满足：controls.fail_work_order_once 为真时，同一幂等键只超时一次。
        失败如何满足：controls.force_work_order_failure 为真时返回不可重试的 external_system_error。
        """
        with tool_span(traceparent, "create_work_order"):
            user, tenant = _caller(user_id, tenant_id)
            active = _controls(controls)

            def _run():
                _authorize(_principal(), "create_work_order")
                claims = _claim_approval_context("create_work_order", patch, tenant)
                try:
                    result = _call_as(
                        user,
                        lambda: suite.create_work_order(
                            patch,
                            tenant_id=tenant,
                            user_id=user,
                            controls=active,
                        ),
                    )
                except ConnectorError as exc:
                    _settle_approval(claims, retryable=exc.retryable)
                    raise
                except Exception:
                    _settle_approval(claims, retryable=True)
                    raise
                _settle_approval(claims, retryable=False)
                return result

            return _write(_run)

    def record_field_feedback(
        work_order_id: str,
        feedback: str,
        traceparent: str = "",
        user_id: str = "admin",
        tenant_id: str = "",
    ) -> dict[str, Any]:
        """记录现场反馈。按租户和工单号写入文件，不只留在本进程。"""
        with tool_span(traceparent, "record_field_feedback"):
            user, tenant = _caller(user_id, tenant_id)
            _authorize(_principal(), "record_field_feedback")
            return to_plain(
                _call_as(
                    user,
                    lambda: suite.record_field_feedback(
                        work_order_id,
                        feedback,
                        tenant_id=tenant,
                        user_id=user,
                    ),
                )
            )


    return {
        "query_inventory": query_inventory,
        "query_material_suppliers": query_material_suppliers,
        "retrieve_contract": retrieve_contract,
        "check_budget": check_budget,
        "supplier_risk": supplier_risk,
        "request_approval": request_approval,
        "write_back_erp": write_back_erp,
        "query_equipment_profile": query_equipment_profile,
        "retrieve_repair_history": retrieve_repair_history,
        "search_documents": search_documents,
        "query_spare_parts": query_spare_parts,
        "create_work_order": create_work_order,
        "record_field_feedback": record_field_feedback,
    }


def _register_tools(mcp: FastMCP, runtime: ToolRuntime) -> None:
    """按 ToolRegistry 的 active 工具注册 MCP handler；可按 read/write 分组。"""
    tool_set = str(getattr(settings().mcp, "tool_set", "all") or "all").lower()
    for tool in runtime.registry.active_tools():
        if tool_set == "read" and tool.side_effect != "read":
            continue
        if tool_set == "write" and tool.side_effect == "read":
            continue
        handler = runtime.handler(tool.tool_id)
        mcp.tool(
            name=tool.mcp_name,
            description=tool.description,
            tags={tool.domain},
            meta={
                "risk_level": tool.risk_level,
                "permission_tags": list(tool.capabilities),
                "tool_id": tool.tool_id,
                "version": tool.version,
            },
            timeout=tool.timeout_seconds,
        )(handler)


def _register_resources(mcp: FastMCP, suite: ScriptedConnectorSuite) -> None:
    """登记只读材料。资源按地址返回正文，不执行审批或回写。"""

    @mcp.resource(
        "manual://procurement/review",
        name="procurement_review_note",
        mime_type="text/plain",
        tags={"procurement"},
        meta={"permission_tags": ["procurement"]},
    )
    def procurement_review_note() -> str:
        """采购复核说明。说明何时需要先审批再回写。"""
        return "预算单价为 100。申请单价更高时，先审批再回写 ERP。"

    @mcp.resource(
        "contract://{supplier_id}/{material_id}",
        name="framework_contract",
        mime_type="text/plain",
        tags={"procurement"},
        meta={"permission_tags": ["procurement"]},
    )
    def framework_contract(supplier_id: str, material_id: str) -> str:
        """供应商框架合同的可读正文。"""
        return contract_search_stub(supplier_id, material_id)["summary"]

    @mcp.resource(
        "equipment://{equipment_id}",
        name="equipment_profile",
        mime_type="text/plain",
        tags={"service"},
        meta={"permission_tags": ["service", "hy-equipment"]},
    )
    def equipment_profile(equipment_id: str) -> str:
        """设备档案的可读说明。"""
        return suite.query_equipment_profile(equipment_id).summary

    @mcp.resource(
        "service-history://{equipment_id}",
        name="repair_history",
        mime_type="text/plain",
        tags={"service"},
        meta={"permission_tags": ["service", "hy-equipment"]},
    )
    def repair_history(equipment_id: str) -> str:
        """维修记录的可读说明。"""
        return suite.retrieve_repair_history(equipment_id).summary


def _authorize(principal: str, tool_id: str) -> None:
    """服务端工具授权：未知主体、未知工具或能力不足都拒绝。"""
    subject = str(principal or "").strip()
    required = capabilities_for_tool(tool_id)
    allowed = capabilities_for_principal(subject)
    if not subject or not required or not required.issubset(allowed):
        raise ConnectorError(
            f"主体 {subject or 'unknown'} 无权调用工具 {tool_id}",
            retryable=False,
            error_type="permission_denied",
        )


def _patch_value(patch: Any, name: str, default: Any = None) -> Any:
    if isinstance(patch, dict):
        return patch.get(name, default)
    return getattr(patch, name, default)


def _claim_approval_context(
    tool_id: str,
    patch: Any,
    tenant_id: str,
    *,
    claim: bool = True,
) -> ApprovalClaims | None:
    """高风险写工具校验并原子领取审批令牌；低风险补丁不要求。"""
    approval_required = bool(_patch_value(patch, "approval_required", False))
    risk_level = str(_patch_value(patch, "risk_level", "low") or "low")
    if not approval_required and risk_level != "high":
        return None
    approval_id = str(_patch_value(patch, "approval_id") or "")
    token = str(_patch_value(patch, "approval_token") or "")
    patch_id = str(_patch_value(patch, "patch_id") or "")
    if not approval_id or not token:
        raise ConnectorError(
            f"工具 {tool_id} 缺少审批上下文",
            retryable=False,
            error_type="approval_missing",
        )
    claims = decode_approval_token(token, approval_id, patch_id, tenant_id)
    if claims is None:
        raise ConnectorError(
            f"工具 {tool_id} 的审批令牌无效",
            retryable=False,
            error_type="approval_invalid",
        )
    if not claim:
        return claims
    try:
        claimed = ApprovalStore().claim(claims)
    except Exception as exc:
        raise ConnectorError(
            f"工具 {tool_id} 的审批令牌存储不可用：{exc}",
            retryable=False,
            error_type="approval_store_unavailable",
        ) from exc
    if not claimed:
        raise ConnectorError(
            f"工具 {tool_id} 的审批令牌已使用",
            retryable=False,
            error_type="approval_replayed",
        )
    return claims


def _settle_approval(claims: ApprovalClaims | None, *, retryable: bool) -> None:
    if claims is None:
        return
    store = ApprovalStore()
    if retryable:
        store.release(claims.token_id)
    else:
        store.consume(claims.token_id)


def _check_approval_context(tool_id: str, patch: Any, tenant_id: str) -> None:
    """只校验，不领取；测试和诊断用。"""
    _claim_approval_context(tool_id, patch, tenant_id, claim=False)


def _call_as(user_id: str, action: Any) -> Any:
    """在该用户自己的模拟返回序列里执行一次连接器调用。"""
    with script_user(user_id):
        return action()


def _caller(user_id: str, tenant_id: str, resource_tenant: str = "") -> tuple[str, str]:
    """核对调用用户和租户。token claims 优先，参数只在本机无认证时兜底。"""
    claims = _claims()
    user = (
        str(claims.get("user_id") or claims.get("sub") or "").strip()
        or acting_user(user_id)
    )
    given = str(claims.get("tenant_id") or "").strip() or str(tenant_id or "").strip()
    resource = str(resource_tenant or "").strip()
    if given and resource and given != resource:
        raise ConnectorError("不能访问其他租户的数据", retryable=False, error_type="permission_denied")
    return user, resource or given or "hy-equipment"


def _write(action: Any) -> dict[str, Any]:
    """连接器仍抛 ConnectorError。跨 MCP 时改成结构化结果，避免丢掉错误类型。"""
    try:
        result = action()
    except ConnectorError as exc:
        return {
            "ok": False,
            "error_type": exc.error_type,
            "retryable": exc.retryable,
            "message": str(exc),
        }
    return {"ok": True, "result": to_plain(result)}


def serve_http() -> None:
    """在固定地址上一直运行。连接器保持正常应答，样例开关由每次工具调用传入。"""
    logging.getLogger("fastmcp").setLevel(logging.ERROR)
    found = validate_settings()
    print(f"有效配置：{effective_config(found)}", flush=True)
    mcp = found.mcp
    if bool(mcp.tls_cert) != bool(mcp.tls_key):
        raise RuntimeError("AGENTOS_MCP_TLS_CERT 和 AGENTOS_MCP_TLS_KEY 必须同时设置")
    uvicorn_config: dict[str, Any] = {
        "limit_concurrency": mcp.max_connections,
        "timeout_keep_alive": 5,
    }
    if mcp.tls_cert and mcp.tls_key:
        uvicorn_config.update(
            {
                "ssl_certfile": str(mcp.tls_cert),
                "ssl_keyfile": str(mcp.tls_key),
            }
        )
        if mcp.mtls_ca:
            uvicorn_config["ssl_ca_certs"] = str(mcp.mtls_ca)
            uvicorn_config["ssl_cert_reqs"] = ssl.CERT_REQUIRED
    print(f"MCP 服务监听 {mcp_server_url()}", flush=True)
    create_tool_server(ScriptedConnectorSuite()).run(
        transport="http",
        host=mcp.host,
        port=mcp.port,
        path=mcp.path,
        show_banner=False,
        middleware=[body_limit_middleware(mcp.max_request_bytes)],
        uvicorn_config=uvicorn_config,
    )


if __name__ == "__main__":
    serve_http()