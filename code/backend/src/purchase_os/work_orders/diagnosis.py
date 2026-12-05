"""工单诊断摘要：模型可用时用模型，不可用时保留宿主摘要。

和采购证据摘要同一套网关：先按配置路由，再在网关入口里判开关、配额和超时，
最后记一行用量。任何一步不满足都退回宿主摘要，不让工单卡在诊断上。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from purchase_os.application.dependencies import business_ports
from purchase_os.application.gate_facts import work_order_gate_facts
from purchase_os.application.grounding import grounding_warnings
from purchase_os.application.ports import BusinessPorts
from purchase_os.llm.gateway import DataLevel, ModelGateway, ModelRequest, ModelRoute

ROUTE_FILE = Path(__file__).resolve().parent / "work_order_route.yaml"
SCENARIO = "work_order_diagnosis"
MAX_SUMMARY_CHARS = 200
_QUALITIES = {"standard", "high", "frontier"}
_RISKS = {"low", "medium", "high"}
_DATA_LEVELS = {"public", "internal", "confidential"}


@dataclass(frozen=True, slots=True)
class DiagnosisRoute:
    """一次诊断摘要的路由条件。全部来自配置文件。"""

    task_type: str
    required_quality: str
    risk_level: str
    data_sensitivity: DataLevel
    context_tokens: int
    budget_limit: float
    allow_quality_degradation: bool


def load_route(path: Path | None = None) -> DiagnosisRoute:
    """读路由条件。缺字段或取值不合法时直接失败。"""
    raw = yaml.safe_load((path or ROUTE_FILE).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("工单诊断路由条件必须是映射")
    task_type = str(raw.get("task_type") or "").strip()
    required_quality = str(raw.get("required_quality") or "").strip()
    risk_level = str(raw.get("risk_level") or "").strip()
    data_sensitivity = str(raw.get("data_sensitivity") or "").strip()
    if not task_type:
        raise ValueError("工单诊断路由条件缺少 task_type")
    if required_quality not in _QUALITIES:
        raise ValueError(f"工单诊断路由条件的 required_quality 不在 {sorted(_QUALITIES)} 里")
    if risk_level not in _RISKS:
        raise ValueError(f"工单诊断路由条件的 risk_level 不在 {sorted(_RISKS)} 里")
    if data_sensitivity not in _DATA_LEVELS:
        raise ValueError(f"工单诊断路由条件的 data_sensitivity 不在 {sorted(_DATA_LEVELS)} 里")
    context_tokens = int(raw.get("context_tokens") or 0)
    budget_limit = float(raw.get("budget_limit") or 0)
    if context_tokens <= 0:
        raise ValueError("工单诊断路由条件的 context_tokens 必须是正数")
    if budget_limit < 0:
        raise ValueError("工单诊断路由条件的 budget_limit 不能是负数")
    return DiagnosisRoute(
        task_type=task_type,
        required_quality=required_quality,
        risk_level=risk_level,
        data_sensitivity=data_sensitivity,  # type: ignore[arg-type]
        context_tokens=context_tokens,
        budget_limit=budget_limit,
        allow_quality_degradation=bool(raw.get("allow_quality_degradation", False)),
    )


def accept_summary(data: Any, _context: Any = None) -> dict[str, Any] | bool:
    """摘要只检查类型和长度。模型档和费用不从模型输出读取。"""
    if not isinstance(data, dict):
        return {"ok": False, "reason": "输出必须是包含 summary 的对象。"}
    summary = data.get("summary")
    if not isinstance(summary, str):
        return {"ok": False, "reason": "summary 必须是字符串。"}
    text = summary.strip()
    if not text or len(text) > MAX_SUMMARY_CHARS:
        return {
            "ok": False,
            "reason": f"summary 去掉首尾空白后长度必须在 1 到 {MAX_SUMMARY_CHARS} 之间。",
        }
    return True


async def diagnose(
    fault_description: str,
    evidence: list[dict[str, Any]],
    *,
    tenant_id: str,
    task_id: str,
    fallback: str,
    traceparent: str = "",
    adapter: Any | None = None,
    route_path: Path | None = None,
    live: bool | None = None,
    ports: BusinessPorts | None = None,
    gate_facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """写一句诊断摘要。返回的 summary 一定是可用的：模型失败就用 fallback。"""
    ports = ports or business_ports()
    if adapter is not None:
        gateway = ModelGateway(adapter, live=live)
    else:
        gateway = ports.llm if live is None else ports.llm.with_live(live)
    route_config = load_route(route_path)
    materials = [
        {
            "source": str(item.get("source") or ""),
            "summary": _clip(item.get("summary"), 400),
        }
        for item in evidence
        if isinstance(item, dict)
    ]
    result = await gateway.invoke(
        ModelRequest(
            route=ModelRoute(
                task_type=route_config.task_type,
                required_quality=route_config.required_quality,
                risk_level=route_config.risk_level,
                data_sensitivity=route_config.data_sensitivity,
                context_tokens=route_config.context_tokens,
                budget_limit=route_config.budget_limit,
                allow_quality_degradation=route_config.allow_quality_degradation,
            ),
            agent_name="work-order-diagnosis",
            model_input={
                "fault_description": fault_description,
                "evidence": materials,
                "max_summary_chars": MAX_SUMMARY_CHARS,
            },
            info={
                "tenant_id": tenant_id,
                "task_id": task_id,
                "scenario": SCENARIO,
            },
            instruct=(
                "只根据 [input] 里的故障描述和已检索到的资料，写一句给维修人员看的中文诊断摘要。"
                "summary 去掉首尾空白后长度为 1 到 [input.max_summary_chars] 个字符。"
                "不要编造设备型号、故障代码或维修步骤；信息不足时就说需要现场确认。"
            ),
            output={
                "summary": (
                    str,
                    "中文诊断摘要，长度 1 到 200 个字符",
                    True,
                ),
            },
            validate=accept_summary,
            tenant_id=tenant_id,
            task_id=task_id,
            scenario=SCENARIO,
            traceparent=traceparent,
        )
    )
    decision = result.decision
    profile = result.profile
    summary = fallback
    source = "host"
    if isinstance(result.data, dict):
        text = _clip(result.data.get("summary"), MAX_SUMMARY_CHARS)
        if text:
            summary = text
            source = "cache" if result.cached else "model"
    prompt_tokens = result.cost.prompt_tokens
    completion_tokens = result.cost.completion_tokens
    actual_cost = result.cost.actual_cost
    model_cost = actual_cost if actual_cost is not None else decision.estimated_cost
    return {
        "summary": summary,
        "grounding": grounding_warnings(
            summary,
            evidence,
            gate_facts if gate_facts is not None else work_order_gate_facts({}),
        ),
        "called": result.called,
        "cached": result.cached,
        "source": source,
        "alias": profile.alias if profile is not None else None,
        "profile": profile.name if profile is not None else None,
        "route_status": decision.status,
        "estimated_cost": decision.estimated_cost,
        "actual_cost": actual_cost,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "error_type": _error_type(result.error),
        "cost_tag": {
            "task_id": task_id,
            "tenant_id": tenant_id,
            "scenario": SCENARIO,
            "model_profile": result.cost.model_profile,
            "model_alias": result.cost.model_alias,
            "model_version": result.cost.model_version,
            "upstream_model": result.cost.upstream_model,
            "model_cost": model_cost,
            "estimated_cost": result.cost.estimated_cost,
            "actual_cost": result.cost.actual_cost,
            "route_status": result.cost.route_status,
            "called": result.cost.called,
            "adapter_version": result.cost.adapter_version,
            "cost_id": result.cost.record_id,
        },
    }


def _error_type(error: str | None) -> str | None:
    if error == "blocked":
        return "sensitivity_mismatch"
    if error == "approval_required":
        return "budget_approval_required"
    if error == "live_disabled":
        return None
    return error


def _clip(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    return text if len(text) <= limit else f"{text[:limit]}…"
