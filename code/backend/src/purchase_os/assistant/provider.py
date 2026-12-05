"""助手抽取的模型网关：按配置路由、按次计费，拿不到可用档时交给流程追问。

三条规则写在本模块：

- 能不能调、怎么调，由 `llm.gateway.ModelGateway` 判断。
- 选哪一档，由 `assistant/assistant_route.yaml` 加 OPA 决定，不在代码里写死。
- 路由给不出档位时不静默降级，抛 `ModelUnavailable`，由流程问用户。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from purchase_os.application.dependencies import business_ports
from purchase_os.application.ports import BusinessPorts
from purchase_os.llm.gateway import (
    DataLevel,
    ModelGateway,
    ModelProfile,
    ModelRequest,
    ModelRoute,
    RouteDecision,
)

ROUTE_FILE = Path(__file__).resolve().parent / "assistant_route.yaml"
_QUALITIES = {"standard", "high", "frontier"}
_RISKS = {"low", "medium", "high"}
_DATA_LEVELS = {"public", "internal", "confidential"}

UNAVAILABLE_TEXT = {
    "missing_api_key": "没有配置供应商密钥",
    "live_disabled": "模型调用被关闭",
    "blocked": "没有满足数据等级、上下文和质量的模型档",
    "approval_required": "超出本轮模型预算，且没有开启降级",
    "quota_exceeded": "今天这个租户的模型额度已经用完",
}


@dataclass(frozen=True, slots=True)
class AssistantRoute:
    """一次抽取的路由条件。全部来自配置文件。"""

    task_type: str
    required_quality: str
    risk_level: str
    data_sensitivity: DataLevel
    context_tokens: int
    budget_limit: float
    allow_quality_degradation: bool


class ModelUnavailable(RuntimeError):
    """这一轮没有可用的模型档。reason 与路由状态同名，方便流程换成人话。"""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


def load_assistant_route(path: Path | None = None) -> AssistantRoute:
    """读路由条件。缺字段或取值不合法时直接失败，不回退到代码里的默认值。"""
    raw = yaml.safe_load((path or ROUTE_FILE).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("助手路由条件必须是映射")
    task_type = str(raw.get("task_type") or "").strip()
    required_quality = str(raw.get("required_quality") or "").strip()
    risk_level = str(raw.get("risk_level") or "").strip()
    data_sensitivity = str(raw.get("data_sensitivity") or "").strip()
    if not task_type:
        raise ValueError("助手路由条件缺少 task_type")
    if required_quality not in _QUALITIES:
        raise ValueError(f"助手路由条件的 required_quality 不在 {sorted(_QUALITIES)} 里")
    if risk_level not in _RISKS:
        raise ValueError(f"助手路由条件的 risk_level 不在 {sorted(_RISKS)} 里")
    if data_sensitivity not in _DATA_LEVELS:
        raise ValueError(f"助手路由条件的 data_sensitivity 不在 {sorted(_DATA_LEVELS)} 里")
    context_tokens = int(raw.get("context_tokens") or 0)
    budget_limit = float(raw.get("budget_limit") or 0)
    if context_tokens <= 0:
        raise ValueError("助手路由条件的 context_tokens 必须是正数")
    if budget_limit < 0:
        raise ValueError("助手路由条件的 budget_limit 不能是负数")
    return AssistantRoute(
        task_type=task_type,
        required_quality=required_quality,
        risk_level=risk_level,
        data_sensitivity=data_sensitivity,  # type: ignore[arg-type]
        context_tokens=context_tokens,
        budget_limit=budget_limit,
        allow_quality_degradation=bool(raw.get("allow_quality_degradation", False)),
    )


class AssistantModelGateway:
    """助手任务对 ModelGateway 的薄包装：绑定身份、映射不可用原因。"""

    def __init__(
        self,
        adapter: Any | None = None,
        route: AssistantRoute | None = None,
        *,
        route_path: Path | None = None,
        live: bool | None = None,
        gateway: ModelGateway | None = None,
        ports: BusinessPorts | None = None,
    ) -> None:
        if gateway is not None:
            self.gateway = gateway
        elif adapter is not None:
            self.gateway = ModelGateway(adapter, live=live)
        else:
            base = (ports or business_ports()).llm
            self.gateway = base if live is None else base.with_live(live)
        self.adapter = self.gateway.adapter
        self.route = route or load_assistant_route(route_path)
        self.live = live
        self.tenant_id = ""
        self.task_id = ""

    def bind(self, *, tenant_id: str, task_id: str) -> None:
        """把这一轮的租户和任务号绑上，用于计费记录。"""
        self.tenant_id = str(tenant_id or "")
        self.task_id = str(task_id or "")

    def _model_route(self) -> ModelRoute:
        return ModelRoute(
            task_type=self.route.task_type,
            required_quality=self.route.required_quality,
            risk_level=self.route.risk_level,
            data_sensitivity=self.route.data_sensitivity,
            context_tokens=self.route.context_tokens,
            budget_limit=self.route.budget_limit,
            allow_quality_degradation=self.route.allow_quality_degradation,
        )

    def decide(self) -> tuple[ModelProfile, RouteDecision]:
        """先看能不能调，再让门面选档。给不出档位时抛 ModelUnavailable。"""
        status = self.gateway.status()
        if not status.enabled:
            raise ModelUnavailable(status.reason, "网关没有打开或缺少密钥")
        decision = self.gateway.route(self._model_route())
        profile = self.gateway.profile_for(decision)
        if decision.status not in {"allowed", "degraded"} or profile is None:
            raise ModelUnavailable(decision.status, decision.reason)
        self.gateway.ensure_ready()
        return profile, decision

    async def request(
        self,
        *,
        agent_name: str,
        model_input: dict[str, Any],
        info: dict[str, Any],
        instruct: str,
        output: dict[str, Any],
        validate: Any,
    ) -> tuple[Any, dict[str, Any]]:
        """通过门面请求一次。成功后在门面账本里记一行用量。"""
        result = await self.gateway.invoke(
            ModelRequest(
                route=self._model_route(),
                agent_name=agent_name,
                model_input=model_input,
                info=info,
                instruct=instruct,
                output=output,
                validate=validate,
                tenant_id=self.tenant_id,
                task_id=self.task_id,
            )
        )
        if result.error:
            detail = result.detail
            if not detail and result.error in {"blocked", "approval_required"}:
                detail = result.decision.reason
            raise ModelUnavailable(result.error, detail)
        return result.data, result.usage


def unavailable_reply(exc: ModelUnavailable) -> str:
    """把不可用原因换成一句带选项的追问。"""
    detail = UNAVAILABLE_TEXT.get(exc.reason, exc.detail or exc.reason)
    return (
        f"这一轮没有可用的模型档：{detail}。"
        "可以：① 换个说法或补充关键信息再试；"
        "② 稍后再试；"
        "③ 点「取消对话」结束这一轮。"
    )
