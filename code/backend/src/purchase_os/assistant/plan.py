"""v2 助手计划：一个任务拆成最多 N 个 goal，先支持单个 goal。"""

from __future__ import annotations

from dataclasses import dataclass, field
from time import time
from typing import Any, Protocol
from uuid import uuid4

from purchase_os.assistant.contracts import GOAL_KINDS, GOAL_STATUSES, SLOT_KEYS
from purchase_os.assistant.model import _load_prompts
from purchase_os.application.ports import BusinessPorts
from purchase_os.assistant.provider import AssistantModelGateway


@dataclass(slots=True)
class Goal:
    """一个可独立执行、可独立暂停/失败/补偿的子任务。"""

    goal_id: str
    kind: str
    text: str = ""
    slots: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    status: str = "pending"
    attempts: int = 0
    card: dict[str, Any] | None = None
    artifact: dict[str, Any] | None = None
    react: dict[str, Any] | None = None
    purchase_task_id: str | None = None
    purchase_status: str | None = None
    purchase_reason: str | None = None
    error: str | None = None
    reply: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "goal_id": self.goal_id,
            "kind": self.kind,
            "text": self.text,
            "slots": dict(self.slots),
            "depends_on": list(self.depends_on),
            "status": self.status,
            "attempts": self.attempts,
            "card": self.card,
            "artifact": self.artifact,
            "react": self.react,
            "purchase_task_id": self.purchase_task_id,
            "purchase_status": self.purchase_status,
            "purchase_reason": self.purchase_reason,
            "error": self.error,
            "reply": self.reply,
        }


@dataclass(slots=True)
class Plan:
    """一次对话的计划。cursor 表示下一个要执行的 goal。"""

    plan_id: str
    task_id: str
    mode: str = "best_effort"
    stage: str = "planning"
    cursor: int = 0
    goals: list[Goal] = field(default_factory=list)
    reply: str = ""
    clarify: dict[str, Any] | None = None
    error: str | None = None
    created_at: float = field(default_factory=time)

    def as_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "task_id": self.task_id,
            "mode": self.mode,
            "stage": self.stage,
            "cursor": self.cursor,
            "goals": [goal.as_dict() for goal in self.goals],
            "reply": self.reply,
            "clarify": self.clarify,
            "error": self.error,
            "created_at": self.created_at,
        }


def new_plan(task_id: str, mode: str = "best_effort") -> Plan:
    return Plan(
        plan_id=f"plan-{uuid4().hex[:12]}",
        task_id=task_id,
        mode=mode if mode in {"best_effort", "atomic"} else "best_effort",
    )


def _parse_goals(data: Any) -> list[dict[str, Any]]:
    source = data if isinstance(data, dict) else {}
    raw = source.get("goals")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


_SLOT_ALIASES = {
    "material": "material_id",
    "material_code": "material_id",
    "supplier": "supplier_id",
    "supplier_code": "supplier_id",
    "qty": "quantity",
    "price": "unit_price",
}


def _goal_slots(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    found: dict[str, Any] = {}
    for key, item in value.items():
        canonical = _SLOT_ALIASES.get(str(key), str(key))
        if canonical not in SLOT_KEYS:
            continue
        if item is None or item == "" or item == 0:
            continue
        found[canonical] = item
    return found


def plan_graph_issues(goals: list[Any]) -> list[str]:
    """检查 goal 图：重复编号、未知依赖、自依赖和环。"""
    parsed: list[tuple[str, list[str]]] = []
    issues: list[str] = []
    for index, item in enumerate(goals):
        if isinstance(item, Goal):
            goal_id = item.goal_id
            depends = list(item.depends_on)
        elif isinstance(item, dict):
            goal_id = str(item.get("goal_id") or f"g{index + 1}")
            depends = [str(dep) for dep in item.get("depends_on") or []]
        else:
            issues.append(f"goals[{index}] 不是 goal 对象")
            continue
        parsed.append((goal_id, depends))
    ids = [goal_id for goal_id, _ in parsed]
    for goal_id in sorted({item for item in ids if ids.count(item) > 1}):
        issues.append(f"goal_id 重复：{goal_id}")
    known = set(ids)
    for goal_id, depends in parsed:
        for dep in depends:
            if dep == goal_id:
                issues.append(f"{goal_id} 不能依赖自身")
            elif dep not in known:
                issues.append(f"{goal_id} 依赖未知 goal：{dep}")
    if _has_cycle(parsed):
        issues.append("goals 依赖存在环")
    return issues


def sanitize_plan(data: Any, *, max_goals: int = 3) -> dict[str, Any]:
    """把模型计划收成 goal 列表；依赖图不合法时退成 chat。"""
    source = data if isinstance(data, dict) else {}
    goals: list[Goal] = []
    issues: list[dict[str, str]] = []
    for index, item in enumerate(_parse_goals(source)):
        kind = str(item.get("kind") or "").strip()
        if kind not in GOAL_KINDS:
            issues.append(
                {
                    "stage": "plan",
                    "code": "goal_dropped",
                    "detail": f"goals[{index}] kind={kind or '空'} 不在允许集合",
                }
            )
            continue
        goal_id = str(item.get("goal_id") or f"g{index + 1}").strip() or f"g{index + 1}"
        goals.append(
            Goal(
                goal_id=goal_id,
                kind=kind,
                text=str(item.get("text") or ""),
                slots=_goal_slots(item.get("slots")),
                depends_on=[
                    str(dep).strip()
                    for dep in item.get("depends_on") or []
                    if str(dep).strip()
                ],
            )
        )
        if len(goals) >= max_goals:
            issues.append(
                {
                    "stage": "plan",
                    "code": "goal_limit",
                    "detail": f"最多 {max_goals} 个 goal，后面的 goal 已丢弃",
                }
            )
            break
    graph_issues = plan_graph_issues(goals)
    for issue in graph_issues:
        issues.append(
            {
                "stage": "plan",
                "code": "dependency_invalid",
                "detail": issue,
            }
        )
    if goals and graph_issues:
        goals = [
            Goal(
                goal_id="g1",
                kind="chat",
                text=str(source.get("user_text") or ""),
                reply=f"计划依赖不合法，先按普通对话处理：{graph_issues[0]}",
            )
        ]
    if not goals:
        issues.append(
            {
                "stage": "plan",
                "code": "plan_fallback",
                "detail": "计划没有可用 goal，退成普通对话",
            }
        )
        goals = [
            Goal(
                goal_id="g1",
                kind="chat",
                text=str(source.get("user_text") or ""),
                reply=str(source.get("reply") or "没太听懂，请再说一次。"),
            )
        ]
    return {
        "goals": goals,
        "reply": str(source.get("reply") or ""),
        "issues": issues,
    }


def validate_plan_output(data: Any, _context: Any = None) -> bool | dict[str, Any]:
    """计划输出契约：goal 数量、编号、kind、依赖和基本字段。"""
    payload = data if isinstance(data, dict) else {}
    goals = payload.get("goals")
    if not isinstance(goals, list) or not goals:
        return {"ok": False, "reason": "goals 必须是非空数组。"}
    if len(goals) > 3:
        return {"ok": False, "reason": "goals 最多 3 个。"}
    ids: list[str] = []
    for index, item in enumerate(goals):
        if not isinstance(item, dict):
            return {"ok": False, "reason": f"goals[{index}] 必须是对象。"}
        goal_id = str(item.get("goal_id") or "").strip()
        if not goal_id:
            return {"ok": False, "reason": f"goals[{index}].goal_id 不能为空。"}
        if goal_id in ids:
            return {"ok": False, "reason": f"goal_id 重复：{goal_id}。"}
        ids.append(goal_id)
        kind = str(item.get("kind") or "").strip()
        if kind not in GOAL_KINDS:
            return {"ok": False, "reason": f"goal kind 不合法：{kind or '空'}。"}
        slots = item.get("slots", {})
        if not isinstance(slots, dict):
            return {"ok": False, "reason": f"{goal_id}.slots 必须是对象。"}
        depends = item.get("depends_on", [])
        if depends is None:
            depends = []
        if not isinstance(depends, list) or any(not isinstance(dep, str) for dep in depends):
            return {"ok": False, "reason": f"{goal_id}.depends_on 必须是字符串数组。"}
    issues = plan_graph_issues(goals)
    if issues:
        return {"ok": False, "reason": issues[0]}
    return True


def _has_cycle(parsed: list[tuple[str, list[str]]]) -> bool:
    edges = {goal_id: list(depends) for goal_id, depends in parsed}
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(node: str) -> bool:
        if node in visiting:
            return True
        if node in done:
            return False
        visiting.add(node)
        for child in edges.get(node, []):
            if visit(child):
                return True
        visiting.remove(node)
        done.add(node)
        return False

    return any(visit(node) for node in edges)


class Planner(Protocol):
    async def plan(
        self, text: str, history: list[dict[str, str]] | None = None
    ) -> dict[str, Any]:
        """产出一份计划原文，字段由 sanitize_plan 收紧。"""


class LivePlanner:
    """用网关做一次计划调用。只有这里决定“拆几个 goal”。"""

    def __init__(
        self,
        gateway: AssistantModelGateway | None = None,
        *,
        ports: BusinessPorts | None = None,
    ) -> None:
        self.gateway = gateway or AssistantModelGateway(ports=ports)

    def bind(self, *, tenant_id: str, task_id: str) -> None:
        self.gateway.bind(tenant_id=tenant_id, task_id=task_id)

    async def plan(
        self, text: str, history: list[dict[str, str]] | None = None
    ) -> dict[str, Any]:
        prompt = _load_prompts()["plan"]
        instruct = prompt["instruct"].replace(
            "{{goal_kinds}}",
            "、".join(sorted(GOAL_KINDS)),
        )
        data, _usage = await self.gateway.request(
            agent_name=prompt["agent_name"],
            model_input={"user_text": str(text or ""), "history": history or []},
            info={"scenario": "assistant_plan"},
            instruct=instruct,
            output=prompt["output"],
            validate=validate_plan_output,
        )
        return data if isinstance(data, dict) else {}
