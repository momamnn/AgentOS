"""助手只读 ReAct：模型选工具，宿主校验、调用和记录观察。"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any

from purchase_os.application.ports import BusinessPorts
from purchase_os.assistant.lookup import lookup_material_suppliers, run_lookup
from purchase_os.assistant.model import _load_prompts
from purchase_os.assistant.observations import normalize_observation
from purchase_os.assistant.provider import AssistantModelGateway
from purchase_os.assistant.slots import Slots
from purchase_os.tools.registry import ToolRegistry

MAX_STEPS = 4

_REACT_LOOKUP_KINDS = {
    "query_inventory": "inventory",
    "retrieve_contract": "contract",
    "check_budget": "budget",
}


def _registry() -> ToolRegistry:
    return ToolRegistry.from_file()


@dataclass(frozen=True, slots=True)
class ReactDecision:
    action: str
    tool_id: str
    arguments: dict[str, Any]
    answer: str
    reason_summary: str
    issues: tuple[str, ...] = ()


def tool_catalog() -> list[dict[str, Any]]:
    """从 ToolRegistry 生成只读目录；写工具和审批工具永不进入。"""
    return [
        {
            "tool_id": item["tool_id"],
            "description": item["description"],
            "required": list(item["required"]),
        }
        for item in _registry().react_catalog()
    ]


def sanitize_decision(data: Any) -> ReactDecision:
    payload = data if isinstance(data, dict) else {}
    issues: list[str] = []
    action = str(payload.get("action") or "").strip().lower()
    if action not in {"tool", "answer", "stop"}:
        issues.append(f"action={action or '空'} 不合法，已停止")
        action = "stop"
    raw_args = payload.get("arguments")
    if raw_args is not None and not isinstance(raw_args, dict):
        issues.append("arguments 不是对象，已丢弃")
    arguments = raw_args if isinstance(raw_args, dict) else {}
    return ReactDecision(
        action=action,
        tool_id=str(payload.get("tool_id") or "").strip(),
        arguments=arguments,
        answer=str(payload.get("answer") or "").strip(),
        reason_summary=str(payload.get("reason_summary") or "").strip()[:160],
        issues=tuple(issues),
    )


def validate_tool(tool_id: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """返回过滤后的参数；未知工具和缺参数直接拒绝。"""
    tool = _registry().by_react_alias(tool_id)
    if tool is None or not tool.allowed_in_react:
        raise ValueError(f"工具不在只读目录：{tool_id}")
    filtered = {
        key: value
        for key, value in arguments.items()
        if key in {"material_id", "supplier_id", "quantity", "unit_price"}
    }
    missing = [
        key
        for key in tool.react_required
        if filtered.get(key) in (None, "")
    ]
    if missing:
        raise ValueError(f"工具 {tool_id} 缺少参数：{', '.join(missing)}")
    return filtered


def validate_react_output(data: Any, _context: Any = None) -> bool | dict[str, Any]:
    payload = data if isinstance(data, dict) else None
    if payload is None:
        return {"ok": False, "reason": "ReAct 输出必须是对象。"}
    action = str(payload.get("action") or "").strip().lower()
    if action not in {"tool", "answer", "stop"}:
        return {"ok": False, "reason": "action 必须是 tool、answer 或 stop。"}
    if not isinstance(payload.get("arguments", {}), dict):
        return {"ok": False, "reason": "arguments 必须是对象。"}
    if action == "tool":
        tool_id = str(payload.get("tool_id") or "")
        try:
            validate_tool(tool_id, payload.get("arguments") or {})
        except ValueError as exc:
            return {"ok": False, "reason": str(exc)}
    if action == "answer" and not str(payload.get("answer") or "").strip():
        return {"ok": False, "reason": "action=answer 时 answer 不能为空。"}
    return True


def validate_react_final(data: Any, _context: Any = None) -> bool | dict[str, Any]:
    payload = data if isinstance(data, dict) else None
    if payload is None or not str(payload.get("answer") or "").strip():
        return {"ok": False, "reason": "最终答复必须包含非空 answer。"}
    return True


def validate_react_reflection(data: Any, _context: Any = None) -> bool | dict[str, Any]:
    payload = data if isinstance(data, dict) else None
    if payload is None or not isinstance(payload.get("warnings"), list):
        return {"ok": False, "reason": "复核结果必须包含 warnings 数组。"}
    if any(not isinstance(item, str) for item in payload["warnings"]):
        return {"ok": False, "reason": "warnings 必须是字符串数组。"}
    return True


def sanitize_reflection_warnings(data: Any) -> list[str]:
    payload = data if isinstance(data, dict) else {}
    warnings = payload.get("warnings")
    if not isinstance(warnings, list):
        return []
    return [
        str(item).strip()
        for item in warnings
        if str(item).strip()
    ][:5]


def sanitize_final_answer(data: Any) -> str:
    payload = data if isinstance(data, dict) else {}
    return str(payload.get("answer") or "").strip()


async def call_read_tool(
    connector: Any,
    tool_id: str,
    arguments: dict[str, Any],
    *,
    tenant_id: str,
) -> dict[str, Any]:
    """执行一个只读工具，返回可观察的摘要和证据引用。"""
    tool = _registry().by_react_alias(tool_id)
    if tool is None or not tool.allowed_in_react:
        raise ValueError(f"工具不在只读目录：{tool_id}")
    slots = Slots(
        material_id=arguments.get("material_id"),
        supplier_id=arguments.get("supplier_id"),
        quantity=arguments.get("quantity"),
        unit_price=arguments.get("unit_price"),
    )
    if tool.mcp_name in _REACT_LOOKUP_KINDS:
        return await run_lookup(
            _REACT_LOOKUP_KINDS[tool.mcp_name],
            slots,
            connector,
            tenant_id=tenant_id,
        )
    if tool.mcp_name == "query_material_suppliers":
        return await lookup_material_suppliers(connector, tenant_id=tenant_id)
    if tool.mcp_name == "supplier_risk":
        raw = await _call(
            connector,
            "supplier_risk",
            {
                "request_id": "react",
                "material_id": str(arguments.get("material_id") or ""),
                "tenant_id": tenant_id,
            },
        )
        return {
            "kind": "supplier_risk",
            "material_id": arguments.get("material_id"),
            "level": raw.get("level"),
            "score": raw.get("score"),
            "reply": f"供应商风险等级 {raw.get('level')}，评分 {raw.get('score')}。",
            "display_summary": f"供应商风险等级 {raw.get('level')}，评分 {raw.get('score')}。",
            "decision_facts": {
                "material_id": arguments.get("material_id"),
                "level": raw.get("level"),
                "score": raw.get("score"),
            },
        }
    if tool.mcp_name != "search_documents":
        raise ValueError(f"工具 {tool_id} 没有 ReAct 适配器")
    raw = await _call(
        connector,
        "search_documents",
        str(arguments.get("material_id") or ""),
        ["procurement", tenant_id],
    )
    documents = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    summary = str(documents[0].get("summary") or "") if documents else "没有命中文档。"
    return {
        "kind": "documents",
        "material_id": arguments.get("material_id"),
        "summary": summary,
        "reply": summary,
        "display_summary": summary,
        "decision_facts": {
            "material_id": arguments.get("material_id"),
            "hit_count": len(documents),
        },
        "evidence_refs": documents,
    }


async def _call(connector: Any, method_name: str, *args: Any) -> Any:
    method = getattr(connector, method_name)
    outcome = method(*args)
    if inspect.isawaitable(outcome):
        outcome = await outcome
    return outcome if isinstance(outcome, (dict, list)) else {}


class LiveReactModel:
    """一次 ReAct 决策请求；每次观察后由流程再次调用。"""

    def __init__(
        self,
        gateway: AssistantModelGateway | None = None,
        *,
        ports: BusinessPorts | None = None,
    ) -> None:
        self.gateway = gateway or AssistantModelGateway(ports=ports)

    def bind(self, *, tenant_id: str, task_id: str) -> None:
        self.gateway.bind(tenant_id=tenant_id, task_id=task_id)

    async def decide(
        self,
        question: str,
        history: list[dict[str, str]],
        observations: list[dict[str, Any]],
        *,
        step: int,
        max_steps: int,
    ) -> ReactDecision:
        prompt = _load_prompts()["react"]
        data, _usage = await self.gateway.request(
            agent_name=prompt["agent_name"],
            model_input={
                "question": str(question or ""),
                "history": history,
                "observations": observations,
                "allowed_tools": tool_catalog(),
                "step": step,
                "max_steps": max_steps,
            },
            info={"scenario": "assistant_react_step"},
            instruct=prompt["instruct"],
            output=prompt["output"],
            validate=validate_react_output,
        )
        return sanitize_decision(data)

    async def finalize(
        self,
        question: str,
        history: list[dict[str, str]],
        observations: list[dict[str, Any]],
    ) -> str:
        prompt = _load_prompts()["react_final"]
        data, _usage = await self.gateway.request(
            agent_name=prompt["agent_name"],
            model_input={
                "question": str(question or ""),
                "history": history,
                "observations": observations,
            },
            info={"scenario": "assistant_react_final"},
            instruct=prompt["instruct"],
            output=prompt["output"],
            validate=validate_react_final,
        )
        return sanitize_final_answer(data)

    async def reflect(
        self,
        question: str,
        observations: list[dict[str, Any]],
        answer: str,
    ) -> list[str]:
        prompt = _load_prompts()["react_reflect"]
        data, _usage = await self.gateway.request(
            agent_name=prompt["agent_name"],
            model_input={
                "question": str(question or ""),
                "observations": observations,
                "answer": str(answer or ""),
            },
            info={"scenario": "assistant_react_reflect"},
            instruct=prompt["instruct"],
            output=prompt["output"],
            validate=validate_react_reflection,
        )
        return sanitize_reflection_warnings(data)
