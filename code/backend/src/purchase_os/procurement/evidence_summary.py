"""根据库存、合同、预算和供应商风险写采购证据摘要。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from purchase_os.application.dependencies import business_ports
from purchase_os.application.gate_facts import procurement_gate_facts
from purchase_os.application.grounding import grounding_warnings
from purchase_os.application.ports import BusinessPorts
from purchase_os.llm.gateway import DataLevel, ModelGateway, ModelRequest, ModelRoute


REQUIRED_SOURCES = (
    "erp_inventory",
    "contract_repository",
    "budget_service",
    "supplier_risk",
)
SOURCE_LABELS = {
    "erp_inventory": "库存",
    "contract_repository": "合同",
    "budget_service": "预算",
    "supplier_risk": "供应商风险",
}
DOCUMENT_SOURCE = "document_platform"
DOCUMENT_LABEL = "规格说明"
SCENARIO = "purchase_evidence_summary"
ROUTE_FILE = Path(__file__).resolve().parent / "evidence_route.yaml"


@dataclass(slots=True)
class EvidenceRoute:
    """采购摘要这次交给模型路由的业务条件。"""

    task_type: str
    context_tokens: int
    budget_limit: float
    allow_quality_degradation: bool
    summary_max_chars: int


def load_evidence_route(path: Path | None = None) -> EvidenceRoute:
    raw = yaml.safe_load((path or ROUTE_FILE).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("采购摘要路由条件必须是映射")
    return EvidenceRoute(
        task_type=str(raw["task_type"]),
        context_tokens=int(raw["context_tokens"]),
        budget_limit=float(raw["budget_limit"]),
        allow_quality_degradation=bool(raw["allow_quality_degradation"]),
        summary_max_chars=int(raw["summary_max_chars"]),
    )


def accept_summary(data: Any, _context: Any = None) -> dict[str, Any] | bool:
    """摘要只检查类型和长度。模型档和费用不从模型输出读取。"""
    if not isinstance(data, dict):
        return {"ok": False, "reason": "输出必须是包含 summary 的对象。"}
    summary = data.get("summary")
    if not isinstance(summary, str):
        return {"ok": False, "reason": "summary 必须是字符串。"}
    text = summary.strip()
    limit = load_evidence_route().summary_max_chars
    if not text or len(text) > limit:
        return {
            "ok": False,
            "reason": f"summary 去掉首尾空白后长度必须在 1 到 {limit} 之间。",
        }
    return True


async def summarize_evidence_materials(
    evidence_refs: list[dict[str, Any]],
    *,
    tenant_id: str,
    task_id: str,
    live: bool | None = None,
    adapter: Any | None = None,
    traceparent: str = "",
    ports: BusinessPorts | None = None,
    gate_facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """四份证据齐了才路由。模型失败时回退宿主摘要，费用仍由门面记录。"""
    ports = ports or business_ports()
    if adapter is not None:
        gateway = ModelGateway(adapter, live=live)
    else:
        gateway = ports.llm if live is None else ports.llm.with_live(live)
    route_config = load_evidence_route()
    materials = _materials(evidence_refs)
    route = _route_request(route_config, evidence_refs, materials)
    model_input = _model_input(materials, route_config.summary_max_chars)
    result = await gateway.invoke(
        ModelRequest(
            route=route,
            agent_name="purchase-evidence-summary",
            model_input=model_input,
            info={
                "tenant_id": tenant_id,
                "scenario": SCENARIO,
                "evidence_sources": list(REQUIRED_SOURCES),
                "adapter_version": gateway.adapter.routing.adapter_version,
            },
            instruct=(
                "只根据 [input] 里的库存、合同、预算、供应商风险，以及 [info] 已给出的来源，"
                "写给审批人看的中文摘要。"
                + (
                    "若 [input] 含有 document_spec，可以把它作为规格说明写进摘要。"
                    if model_input.get("document_spec")
                    else ""
                )
                + "summary 去掉首尾空白后长度为 1 到 [input.max_summary_chars] 个字符。"
                "不要编造库存、数量、单价、合同条款或新的放行结论。"
                "摘要说明这是采购证据摘要，不代表采购已经放行。"
            ),
            output={
                "summary": (
                    str,
                    "给审批人阅读的中文采购证据摘要，长度 1 到 400 个字符",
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
    cached = result.cached
    called = result.called
    source = "host"
    if called:
        source = "model"
    elif cached:
        source = "cache"

    summary = _host_summary(materials, route_config.summary_max_chars)
    if isinstance(result.data, dict) and isinstance(result.data.get("summary"), str):
        text = str(result.data["summary"]).strip()
        if text:
            summary = text

    prompt_tokens = result.cost.prompt_tokens
    completion_tokens = result.cost.completion_tokens
    actual_cost = result.cost.actual_cost
    if called and actual_cost is None:
        actual_cost = _actual_cost(result.usage, profile, prompt_tokens, completion_tokens)
    model_cost = actual_cost if actual_cost is not None else decision.estimated_cost
    error_type = _error_type(result.error)
    must_not_call = result.error in {"blocked", "approval_required"}
    return {
        "summary": summary,
        "grounding": grounding_warnings(
            summary,
            evidence_refs,
            gate_facts
            if gate_facts is not None
            else procurement_gate_facts({"evidence_refs": evidence_refs}),
        ),
        "source": source,
        "called": called,
        "cached": cached,
        "dry_run": not called,
        "alias": profile.alias if profile is not None else None,
        "profile": profile.name if profile is not None else None,
        "version": profile.version if profile is not None else None,
        "upstream_model": profile.upstream_model if profile is not None else None,
        "adapter_version": gateway.adapter.routing.adapter_version,
        "settings_version": gateway.adapter.routing.settings_version,
        "route_status": decision.status,
        "route_reason": decision.reason,
        "quality_degraded": decision.quality_degraded,
        "required_quality": decision.required_quality,
        "selected_quality": decision.selected_quality,
        "estimated_cost": decision.estimated_cost,
        "actual_cost": actual_cost,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "routing_strategy": gateway.adapter.routing.routing_strategy,
        "error_type": error_type,
        "must_not_call_provider": must_not_call or not called,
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


def _materials(evidence_refs: list[dict[str, Any]]) -> dict[str, str]:
    found: dict[str, str] = {}
    for item in evidence_refs:
        if not isinstance(item, dict):
            continue
        source = str(item.get("source") or "")
        text = str(item.get("summary") or "").strip()
        if source in SOURCE_LABELS and text:
            found[source] = text
    spec = _document_spec(evidence_refs)
    if spec:
        found[DOCUMENT_SOURCE] = spec
    missing = [source for source in REQUIRED_SOURCES if source not in found]
    if missing:
        raise ValueError("库存、合同、预算、供应商风险没有齐，不能写采购证据摘要")
    return found


def _route_request(
    route_config: EvidenceRoute,
    evidence_refs: list[dict[str, Any]],
    materials: dict[str, str],
) -> ModelRoute:
    return ModelRoute(
        task_type=route_config.task_type,
        risk_level=_risk_level(materials["supplier_risk"]),
        data_sensitivity=_data_level(evidence_refs),
        context_tokens=route_config.context_tokens,
        budget_limit=route_config.budget_limit,
        allow_quality_degradation=route_config.allow_quality_degradation,
    )


def _risk_level(text: str) -> str:
    compact = text.replace(" ", "")
    if "level=high" in compact:
        return "high"
    if "level=low" in compact:
        return "low"
    return "medium"


def _data_level(evidence_refs: list[dict[str, Any]]) -> DataLevel:
    for item in evidence_refs:
        if not isinstance(item, dict):
            continue
        tags = item.get("permission_tags") or []
        if "confidential" in tags:
            return "confidential"
    return "internal"


def _document_spec(evidence_refs: list[dict[str, Any]]) -> str:
    """规格说明是可选项。只取一段短摘，避免挤掉四项必填摘要。"""
    parts: list[str] = []
    for item in evidence_refs:
        if not isinstance(item, dict) or item.get("source") != DOCUMENT_SOURCE:
            continue
        text = str(item.get("summary") or "").strip()
        if text:
            parts.append(text)
    return " ".join(parts)[:80]


def _host_summary(materials: dict[str, str], limit: int) -> str:
    parts = [
        f"{SOURCE_LABELS[source]}：{materials[source]}"
        for source in REQUIRED_SOURCES
    ]
    spec = materials.get(DOCUMENT_SOURCE, "").strip()
    if spec:
        parts.append(f"{DOCUMENT_LABEL}：{spec}")
    text = "；".join(parts).strip()
    if len(text) > limit:
        return text[:limit]
    return text


def _model_input(materials: dict[str, str], limit: int) -> dict[str, Any]:
    """模型只看四份证据和摘要长度。有规格说明时才附带，费用和路由留在宿主记录里。"""
    payload: dict[str, Any] = {
        "inventory": materials["erp_inventory"],
        "contract": materials["contract_repository"],
        "budget": materials["budget_service"],
        "supplier_risk": materials["supplier_risk"],
        "max_summary_chars": limit,
    }
    spec = materials.get(DOCUMENT_SOURCE, "").strip()
    if spec:
        payload["document_spec"] = spec
    return payload


def _actual_cost(
    usage: dict[str, Any],
    profile: Any | None,
    prompt_tokens: int | None,
    completion_tokens: int | None,
) -> float | None:
    """实际费用优先用网关算好的值，缺用量时退回按 token 估算。"""
    given = usage.get("actual_cost")
    if isinstance(given, (int, float)) and not isinstance(given, bool):
        return float(given)
    if (
        profile is not None
        and prompt_tokens is not None
        and completion_tokens is not None
    ):
        return round(
            profile.cost_per_1k_tokens * (prompt_tokens + completion_tokens) / 1000,
            4,
        )
    return None
