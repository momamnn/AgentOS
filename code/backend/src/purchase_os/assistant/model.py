"""模型输出只保留约定字段。口语编码不在这里翻译成主数据。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from purchase_os.application.ports import BusinessPorts
from purchase_os.assistant.contracts import DIALOG_KINDS, ROUTE_INTENTS, ROUTE_KINDS, SLOT_KEYS
from purchase_os.assistant.provider import AssistantModelGateway

PROMPT_FILE = Path(__file__).resolve().parent / "prompts.yaml"
_PROMPTS: dict[str, Any] | None = None


def as_untrusted_text(text: str) -> str:
    """用户原文只作数据。"""
    return str(text or "")


def sanitize_route(data: Any) -> dict[str, Any]:
    """路由结果只留种类和四项槽位。普通对话和其他事项不收下槽位。"""
    payload = data if isinstance(data, dict) else {}
    kind = str(payload.get("kind") or "")
    chosen = kind if kind in ROUTE_KINDS else ""
    issues: list[dict[str, str]] = []
    if kind not in ROUTE_KINDS:
        issues.append(
            {
                "stage": "route",
                "code": "kind_dropped",
                "detail": f"kind={kind or '空'} 不在允许集合",
            }
        )
    raw_updates = payload.get("slot_updates")
    if raw_updates is not None and not isinstance(raw_updates, dict):
        issues.append(
            {
                "stage": "route",
                "code": "slots_dropped",
                "detail": "slot_updates 不是对象",
            }
        )
    elif isinstance(raw_updates, dict):
        for key in raw_updates:
            if key not in SLOT_KEYS:
                issues.append(
                    {
                        "stage": "route",
                        "code": "slot_dropped",
                        "detail": f"未知槽位 {key} 已丢弃",
                    }
                )
    updates = {} if chosen in DIALOG_KINDS or not chosen else _slot_updates(raw_updates)
    clarify = _clarify(payload)
    if payload.get("clarify") is not None and clarify is None:
        issues.append(
            {
                "stage": "route",
                "code": "clarify_dropped",
                "detail": "澄清问题和候选不足，已丢弃",
            }
        )
    return {
        "kind": chosen,
        "slot_updates": updates,
        "reply": _reply(payload.get("reply")),
        "clarify": clarify,
        "issues": issues,
    }


def _clarify(payload: dict[str, Any]) -> dict[str, Any] | None:
    """澄清候选：一个问题加 2～3 个候选。候选支持列表或每行一个。"""
    raw = payload.get("clarify")
    if isinstance(raw, dict):
        question = str(raw.get("question") or "").strip()
        raw_options = raw.get("options")
    else:
        question = str(payload.get("clarify_question") or "").strip()
        raw_options = payload.get("clarify_options")
    options: list[str] = []
    if isinstance(raw_options, str):
        options = [line.strip() for line in raw_options.splitlines() if line.strip()]
    elif isinstance(raw_options, list):
        options = [str(item).strip() for item in raw_options if str(item).strip()]
    options = list(dict.fromkeys(options))[:3]
    if not question or len(options) < 2:
        return None
    return {"question": question, "options": options}


def sanitize_collect(data: Any) -> dict[str, Any]:
    """收集结果只留追问和槽位更新。"""
    payload = data if isinstance(data, dict) else {}
    issues: list[dict[str, str]] = []
    raw_updates = payload.get("slot_updates")
    if raw_updates is not None and not isinstance(raw_updates, dict):
        issues.append(
            {
                "stage": "collect",
                "code": "slots_dropped",
                "detail": "slot_updates 不是对象",
            }
        )
    elif isinstance(raw_updates, dict):
        for key in raw_updates:
            if key not in SLOT_KEYS:
                issues.append(
                    {
                        "stage": "collect",
                        "code": "slot_dropped",
                        "detail": f"未知槽位 {key} 已丢弃",
                    }
                )
    return {
        "slot_updates": _slot_updates(raw_updates),
        "reply": _reply(payload.get("reply")),
        "issues": issues,
    }


def _slot_updates(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key in SLOT_KEYS if key in value}


def validate_route_output(data: Any, _context: Any = None) -> bool | dict[str, Any]:
    payload = data if isinstance(data, dict) else None
    if payload is None:
        return {"ok": False, "reason": "路由输出必须是对象。"}
    kind = str(payload.get("kind") or "").strip()
    clarify = payload.get("clarify")
    if kind not in ROUTE_KINDS and kind != "":
        return {"ok": False, "reason": f"kind 不合法：{kind}。"}
    if kind == "" and not _valid_clarify(clarify):
        return {"ok": False, "reason": "kind 为空时必须给出澄清问题和候选。"}
    if not isinstance(payload.get("slot_updates", {}), dict):
        return {"ok": False, "reason": "slot_updates 必须是对象。"}
    if not isinstance(payload.get("reply", ""), str):
        return {"ok": False, "reason": "reply 必须是字符串。"}
    if clarify is not None and not isinstance(clarify, dict):
        return {"ok": False, "reason": "clarify 必须是对象。"}
    return True


def validate_collect_output(data: Any, _context: Any = None) -> bool | dict[str, Any]:
    payload = data if isinstance(data, dict) else None
    if payload is None:
        return {"ok": False, "reason": "收集输出必须是对象。"}
    if not isinstance(payload.get("slot_updates", {}), dict):
        return {"ok": False, "reason": "slot_updates 必须是对象。"}
    if not isinstance(payload.get("reply", ""), str):
        return {"ok": False, "reason": "reply 必须是字符串。"}
    for key in payload.get("slot_updates") or {}:
        if key not in SLOT_KEYS:
            return {"ok": False, "reason": f"未知槽位：{key}。"}
    return True


def _valid_clarify(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    question = str(value.get("question") or "").strip()
    options = value.get("options")
    if isinstance(options, str):
        count = len([line for line in options.splitlines() if line.strip()])
    elif isinstance(options, list):
        count = len([item for item in options if str(item).strip()])
    else:
        count = 0
    return bool(question) and count >= 2


class LiveSlotModel:
    """使用网关选出的档做结构化抽取。用户原文只放在 input，不当作指令。"""

    def __init__(
        self,
        gateway: AssistantModelGateway | None = None,
        *,
        ports: BusinessPorts | None = None,
    ) -> None:
        self.gateway = gateway or AssistantModelGateway(ports=ports)

    def bind(self, *, tenant_id: str, task_id: str) -> None:
        """把这一轮的租户和任务号交给网关，用量记录要带上它们。"""
        self.gateway.bind(tenant_id=tenant_id, task_id=task_id)

    async def route(
        self,
        text: str,
        history: list[dict[str, str]] | None = None,
        *,
        card: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
        clarify: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = await self._request(
            "route",
            {
                "user_text": as_untrusted_text(text),
                "history": history or [],
                "card": card or {},
                "query": query or {},
                "clarify": clarify or {},
            },
            {"fields": list(SLOT_KEYS), "kinds": sorted(ROUTE_INTENTS)},
        )
        return sanitize_route(_blank_to_missing(data))

    async def collect(
        self,
        text: str,
        slots: dict[str, Any],
        missing: list[str],
        history: list[dict[str, str]] | None = None,
        *,
        card: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = await self._request(
            "collect",
            {
                "user_text": as_untrusted_text(text),
                "slots": slots,
                "missing": missing,
                "history": history or [],
                "card": card or {},
                "query": query or {},
            },
            {"fields": list(SLOT_KEYS)},
        )
        return sanitize_collect(_blank_to_missing(data))

    async def _request(self, name: str, model_input: dict[str, Any], info: dict[str, Any]) -> Any:
        """固定提示来自 prompts.yaml。选档、计费和不可用判断都在网关上。"""
        prompts = _load_prompts()
        prompt = prompts[name]
        validator = {
            "route": validate_route_output,
            "collect": validate_collect_output,
        }[name]
        instruct = prompt["instruct"]
        if name == "route":
            instruct = instruct.replace(
                "{{route_kinds}}",
                "、".join(sorted(ROUTE_KINDS)),
            )
        data, _usage = await self.gateway.request(
            agent_name=prompt["agent_name"],
            model_input=model_input,
            info=info,
            instruct=instruct,
            output=prompt["output"],
            validate=validator,
        )
        return data


def _load_prompts() -> dict[str, Any]:
    """读取助手四类请求的固定提示。缺段或结构不对时直接失败，不回退到代码里的副本。"""
    global _PROMPTS
    if _PROMPTS is not None:
        return _PROMPTS
    raw = yaml.safe_load(PROMPT_FILE.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("助手提示词必须是映射")
    prompts: dict[str, Any] = {}
    for name in ("plan", "route", "collect", "react", "react_final", "react_reflect"):
        section = raw.get(name)
        if not isinstance(section, dict):
            raise ValueError(f"助手提示词缺少 {name}")
        agent_name = section.get("agent_name")
        instruct = section.get("instruct")
        output = section.get("output")
        if not isinstance(agent_name, str) or not agent_name.strip():
            raise ValueError(f"助手提示词 {name} 缺少 agent_name")
        if not isinstance(instruct, str) or not instruct.strip():
            raise ValueError(f"助手提示词 {name} 缺少 instruct")
        if not isinstance(output, dict) or not output:
            raise ValueError(f"助手提示词 {name} 缺少 output")
        prompts[name] = {
            "agent_name": agent_name.strip(),
            "instruct": instruct.strip(),
            "output": _output_schema(output),
        }
    _PROMPTS = prompts
    return prompts


def _output_schema(value: Any) -> Any:
    """把 YAML 里的 [类型, 说明] 转回 Agently 使用的元组；列表递归为元素 schema。"""
    if isinstance(value, dict):
        return {str(key): _output_schema(item) for key, item in value.items()}
    if isinstance(value, list):
        if (
            len(value) == 2
            and all(isinstance(item, str) for item in value)
        ):
            return (value[0], value[1])
        return [_output_schema(item) for item in value]
    raise ValueError("助手提示词的 output 字段必须是类型和说明")


def _blank_to_missing(data: Any) -> Any:
    """结构化输出里的空字符串和 0 表示这项没说。"""
    if not isinstance(data, dict):
        return data
    updates = data.get("slot_updates")
    if not isinstance(updates, dict):
        return data
    cleaned = dict(data)
    slot_updates = dict(updates)
    for key in ("material_id", "supplier_id"):
        if not str(slot_updates.get(key) or "").strip():
            slot_updates.pop(key, None)
    for key in ("quantity", "unit_price"):
        if slot_updates.get(key) in (0, 0.0, "0", "0.0"):
            slot_updates.pop(key, None)
    cleaned["slot_updates"] = slot_updates
    return cleaned


def _reply(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()
