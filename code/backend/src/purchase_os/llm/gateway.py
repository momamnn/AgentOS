"""模型网关门面：业务只描述任务，路由、调用、费用和缓存留在 llm。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from purchase_os.llm.adapter import (
    CostRecord,
    ModelCallAdapter,
    load_adapter,
    new_cost_id,
)
from purchase_os.llm.call import GatewayStatus, gateway_status, request_data
from purchase_os.llm.ops import QuotaExceeded
from purchase_os.llm.router import (
    DataLevel,
    ModelProfile,
    RouteDecision,
    RouteRequest,
)
from purchase_os.observe.otel_observability import current_traceparent


@dataclass(frozen=True, slots=True)
class ModelRoute:
    """一个业务任务交给模型网关的路由条件。"""

    task_type: str
    risk_level: str
    data_sensitivity: DataLevel
    context_tokens: int
    budget_limit: float
    required_quality: str | None = None
    allow_quality_degradation: bool = False
    requires_patch_evidence: bool = False

    def as_request(self) -> RouteRequest:
        return RouteRequest(
            task_type=self.task_type,
            risk_level=self.risk_level,
            data_sensitivity=self.data_sensitivity,
            context_tokens=self.context_tokens,
            budget_limit=self.budget_limit,
            requires_patch_evidence=self.requires_patch_evidence,
            allow_quality_degradation=self.allow_quality_degradation,
            required_quality=self.required_quality,
        )


@dataclass(frozen=True, slots=True)
class ModelRequest:
    """一次结构化模型请求。业务提供材料、提示词和输出契约。"""

    route: ModelRoute
    agent_name: str
    model_input: dict[str, Any]
    info: dict[str, Any]
    instruct: str
    output: dict[str, Any]
    validate: Callable[..., Any]
    tenant_id: str = ""
    task_id: str = ""
    scenario: str = ""
    traceparent: str = ""


@dataclass(frozen=True, slots=True)
class ModelResult:
    """一次网关决策和它的结果。没调用时 data 为 None，cost 仍然存在。"""

    decision: RouteDecision
    profile: ModelProfile | None
    cost: CostRecord
    data: Any = None
    usage: dict[str, Any] = field(default_factory=dict)
    called: bool = False
    cached: bool = False
    error: str | None = None
    detail: str = ""


class ModelGateway:
    """所有模型调用的统一入口。

    - `route()` 只选档，不产生副作用；
    - `invoke()` 负责开关、调用、缓存、费用和用量；
    - 路由被拒绝或网关关闭时返回结果，不替业务决定抛错还是兜底。
    """

    def __init__(
        self,
        adapter: ModelCallAdapter | None = None,
        *,
        live: bool | None = None,
    ) -> None:
        self.adapter = adapter or load_adapter()
        self.live = live

    def status(self) -> GatewayStatus:
        return gateway_status(self.live)

    def with_live(self, live: bool | None) -> "ModelGateway":
        """同一套适配器，换一个调用开关，供测试或单次任务使用。"""
        return ModelGateway(self.adapter, live=live)

    def route(self, route: ModelRoute) -> RouteDecision:
        return self.adapter.route(route.as_request())

    def profile_for(self, decision: RouteDecision) -> ModelProfile | None:
        return self.adapter.profile_for(decision)

    def ensure_ready(self) -> None:
        self.adapter.ensure_alias_alignment()

    async def invoke(self, request: ModelRequest) -> ModelResult:
        decision = self.route(request.route)
        profile = self.adapter.profile_for(decision)
        scenario = request.scenario or request.route.task_type
        base = {
            "tenant_id": request.tenant_id or "unknown",
            "scenario": scenario,
            "task_id": request.task_id or "unknown",
            "model_alias": profile.alias if profile is not None else "",
            "model_profile": profile.name if profile is not None else "",
            "model_version": profile.version if profile is not None else "",
            "upstream_model": profile.upstream_model if profile is not None else "",
            "adapter_version": self.adapter.routing.adapter_version,
            "route_status": decision.status,
            "estimated_cost": decision.estimated_cost,
        }

        if decision.status in {"blocked", "approval_required"}:
            cost = self._record(**base, called=False)
            return ModelResult(
                decision=decision,
                profile=profile,
                cost=cost,
                error=decision.status,
                detail=decision.reason,
            )

        status = self.status()
        if not status.enabled:
            cost = self._record(**base, called=False)
            return ModelResult(
                decision=decision,
                profile=profile,
                cost=cost,
                error=status.reason,
            )

        if profile is None:
            cost = self._record(**base, called=False)
            return ModelResult(
                decision=decision,
                profile=None,
                cost=cost,
                error="blocked",
                detail=decision.reason,
            )

        self.adapter.ensure_alias_alignment()
        try:
            data, usage = await request_data(
                alias=profile.alias,
                agent_name=request.agent_name,
                model_input=request.model_input,
                info=request.info,
                instruct=request.instruct,
                output=request.output,
                validate=request.validate,
                traceparent=request.traceparent or current_traceparent(),
                model_profile=profile.name,
                provider_model=profile.upstream_model,
                route_status=decision.status,
                degraded=decision.quality_degraded,
                cost_per_1k_tokens=profile.cost_per_1k_tokens,
                tenant_id=request.tenant_id,
            )
        except QuotaExceeded as exc:
            cost = self._record(**base, called=False)
            return ModelResult(
                decision=decision,
                profile=profile,
                cost=cost,
                error="quota_exceeded",
                detail=str(exc),
            )
        except Exception as exc:
            cost = self._record(**base, called=False)
            return ModelResult(
                decision=decision,
                profile=profile,
                cost=cost,
                error=type(exc).__name__,
                detail=str(exc),
            )

        cached = bool(usage.get("cached"))
        called = not cached
        cost = self._record(
            **base,
            called=called,
            actual_cost=0.0 if cached else usage.get("actual_cost"),
            prompt_tokens=None if cached else usage.get("prompt_tokens"),
            completion_tokens=None if cached else usage.get("completion_tokens"),
            attempts=int(usage.get("attempts") or 0),
        )
        return ModelResult(
            decision=decision,
            profile=profile,
            cost=cost,
            data=data,
            usage=usage,
            called=called,
            cached=cached,
        )

    def _record(
        self,
        *,
        tenant_id: str,
        scenario: str,
        task_id: str,
        model_alias: str,
        model_profile: str,
        model_version: str,
        upstream_model: str,
        adapter_version: str,
        route_status: str,
        estimated_cost: float,
        called: bool,
        actual_cost: float | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        attempts: int = 0,
    ) -> CostRecord:
        record = CostRecord(
            record_id=new_cost_id(),
            tenant_id=tenant_id,
            scenario=scenario,
            task_id=task_id,
            model_alias=model_alias,
            model_profile=model_profile,
            model_version=model_version,
            upstream_model=upstream_model,
            adapter_version=adapter_version,
            route_status=route_status,
            estimated_cost=estimated_cost,
            actual_cost=actual_cost,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            called=called,
            attempts=attempts,
        )
        return self.adapter.record_cost(record)
