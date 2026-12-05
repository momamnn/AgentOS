"""模型路由。费用由宿主计算；合格档、降级档和状态交给 OPA。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from purchase_os.llm.opa_route import evaluate_model_route


DataLevel = Literal["public", "internal", "confidential"]
RouteStatus = Literal["allowed", "approval_required", "blocked", "degraded"]

QUALITY_ORDER = {
    "standard": 1,
    "high": 2,
    "frontier": 3,
}


@dataclass(slots=True)
class ModelProfile:
    """一份可被选中的模型档。别名和版本只随档保存，不参与过滤。"""

    name: str
    quality_tier: str
    max_context: int
    cost_per_1k_tokens: float
    deployment: str
    allowed_data_level: DataLevel
    alias: str
    version: str
    upstream_model: str


@dataclass(slots=True)
class RouteRequest:
    """一次路由申请。费用和数据等级由宿主在调用前填好。

    ``required_quality`` 给了就用它；没给时由 model_route.rego 的任务质量表决定。
    """

    task_type: str
    risk_level: str
    data_sensitivity: DataLevel
    context_tokens: int
    budget_limit: float
    requires_patch_evidence: bool = False
    allow_quality_degradation: bool = False
    required_quality: str | None = None


@dataclass(slots=True)
class RouteDecision:
    """一次选型结果。blocked 时 profile 为空，估计费用为 0。"""

    profile: ModelProfile | None
    reason: str
    estimated_cost: float
    status: RouteStatus
    required_quality: str
    selected_quality: str | None
    quality_degraded: bool = False


class ModelRouter:
    def __init__(self, profiles: list[ModelProfile]) -> None:
        self.profiles = profiles

    def route(self, request: RouteRequest) -> RouteDecision:
        """宿主先估算费用。OPA 给出状态和候选档，这里再按费用选定一档。"""
        verdict = evaluate_model_route(self._route_document(request))
        required_quality = verdict["required_quality"]
        pool = self._profiles_named(verdict["pool_names"])
        status = verdict["status"]
        if status == "blocked" or not pool:
            return RouteDecision(
                profile=None,
                reason="no model satisfies context, data, quality, and risk constraints",
                estimated_cost=0.0,
                status="blocked",
                required_quality=required_quality,
                selected_quality=None,
            )
        if status == "degraded":
            selected = _find_degraded_candidate(pool, request, required_quality)
            if selected is None:
                raise RuntimeError("OPA 降级名单与宿主费用规则不一致")
            return RouteDecision(
                profile=selected,
                reason=(
                    "quality_degraded: selected lower quality model within "
                    "budget; downstream policy should be conservative"
                ),
                estimated_cost=_estimate_cost(selected, request.context_tokens),
                status="degraded",
                required_quality=required_quality,
                selected_quality=selected.quality_tier,
                quality_degraded=True,
            )
        selected = min(pool, key=lambda profile: profile.cost_per_1k_tokens)
        if status == "allowed":
            return RouteDecision(
                profile=selected,
                reason="selected by data safety, context, task quality, risk, and budget",
                estimated_cost=_estimate_cost(selected, request.context_tokens),
                status="allowed",
                required_quality=required_quality,
                selected_quality=selected.quality_tier,
            )
        return RouteDecision(
            profile=selected,
            reason="selected model exceeds budget; budget override or approval required",
            estimated_cost=_estimate_cost(selected, request.context_tokens),
            status="approval_required",
            required_quality=required_quality,
            selected_quality=selected.quality_tier,
        )

    def _route_document(self, request: RouteRequest) -> dict:
        """把宿主已经算好的费用和路由条件交给 OPA。"""
        conditions = {
            "task_type": request.task_type,
            "risk_level": request.risk_level,
            "data_sensitivity": request.data_sensitivity,
            "context_tokens": request.context_tokens,
            "budget_limit": request.budget_limit,
            "requires_patch_evidence": request.requires_patch_evidence,
            "allow_quality_degradation": request.allow_quality_degradation,
        }
        if request.required_quality is not None:
            if request.required_quality not in QUALITY_ORDER:
                raise ValueError(f"未知质量档 {request.required_quality}")
            conditions["required_quality"] = request.required_quality
        return {
            "request": conditions,
            "profiles": [
                {
                    "name": profile.name,
                    "quality_tier": profile.quality_tier,
                    "max_context": profile.max_context,
                    "allowed_data_level": profile.allowed_data_level,
                    "estimated_cost": _estimate_cost(profile, request.context_tokens),
                }
                for profile in self.profiles
            ],
        }

    def _profiles_named(self, names: list[str]) -> list[ModelProfile]:
        by_name = {profile.name: profile for profile in self.profiles}
        return [by_name[name] for name in names if name in by_name]


def _data_level_rank(level: DataLevel) -> int:
    return {"public": 1, "internal": 2, "confidential": 3}[level]


def _estimate_cost(profile: ModelProfile, context_tokens: int) -> float:
    return round(profile.cost_per_1k_tokens * context_tokens / 1000, 4)


def _find_degraded_candidate(
    profiles: list[ModelProfile],
    request: RouteRequest,
    required_quality: str,
) -> ModelProfile | None:
    """在预算内寻找低于任务要求、且不低于风险下界的模型档。"""
    fallback_floor = "high" if (
        request.risk_level == "high" or request.requires_patch_evidence
    ) else "standard"
    degraded = [
        profile
        for profile in profiles
        if QUALITY_ORDER[fallback_floor]
        <= QUALITY_ORDER[profile.quality_tier]
        < QUALITY_ORDER[required_quality]
        and _estimate_cost(profile, request.context_tokens) <= request.budget_limit
    ]
    if not degraded:
        return None
    return max(
        degraded,
        key=lambda profile: (
            QUALITY_ORDER[profile.quality_tier],
            -profile.cost_per_1k_tokens,
        ),
    )
