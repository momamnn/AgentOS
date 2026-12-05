"""v2 助手 TriggerFlow：计划 → 逐个 goal 执行 → 暂停/恢复/补偿。"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from agently import TriggerFlow

from purchase_os.assistant.assemble import assemble_purchase, confirm_card
from purchase_os.assistant.identity import AssistantIdentity
from purchase_os.assistant.lookup import missing_query_fields, run_lookup
from purchase_os.assistant.plan import new_plan, plan_graph_issues, sanitize_plan
from purchase_os.application.grounding import grounding_warnings
from purchase_os.assistant.publish import publish_intent
from purchase_os.assistant.observations import normalize_observation
from purchase_os.assistant.react import MAX_STEPS, call_read_tool, validate_tool
from purchase_os.settings import settings
from purchase_os.assistant.slots import Slots, apply_updates, missing_labels
from purchase_os.numbers import allocate_document_number
from purchase_os.observe.tool_audit import append_tool_denial, record_tool_call


def _tasks(value: Any) -> Any:
    """任务端口由运行时注入；直接单测时回退到默认装配。"""
    found = value.get_resource("tasks", None)
    if found is not None:
        return found
    from purchase_os.application.dependencies import business_ports

    return business_ports().tasks

PLAN_READY = "PlanReady"
GOAL_DONE = "GoalDone"
GOAL_READY = "GoalReady"
GOALS_LEFT = "GoalsLeft"
PLAN_DONE = "PlanDone"
COMPENSATE = "Compensate"
NEED_INPUT = "NeedInput"
NEED_CONFIRM = "NeedConfirm"
RESUME_GOAL = "ResumeGoal"
REACT_STEP = "ReactStep"
REACT_TOOL = "ReactTool"
REACT_OBSERVE = "ReactObserve"


def _initial(value: Any) -> dict[str, Any]:
    for candidate in (getattr(value, "value", None), getattr(value, "input", None)):
        if isinstance(candidate, dict) and "text" in candidate:
            return candidate
    raise RuntimeError("助手计划缺少初始输入")


def _resume_value(value: Any) -> Any:
    if getattr(value, "is_resume", False):
        resume = getattr(value, "resume", None)
        if resume is not None and hasattr(resume, "value"):
            return resume.value
    return value.value


def _plan(value: Any) -> dict[str, Any]:
    plan = value.get_state("plan") or {}
    if not isinstance(plan, dict):
        raise RuntimeError("计划状态丢失")
    return plan


def _goal(value: Any) -> dict[str, Any]:
    plan = _plan(value)
    goals = plan.get("goals") or []
    cursor = int(plan.get("cursor") or 0)
    if not goals or cursor >= len(goals):
        raise RuntimeError("计划里没有当前 goal")
    return goals[cursor]


def _slots(goal: dict[str, Any]) -> Slots:
    raw = goal.get("slots") or {}
    return Slots(
        material_id=raw.get("material_id"),
        supplier_id=raw.get("supplier_id"),
        quantity=raw.get("quantity"),
        unit_price=raw.get("unit_price"),
    )


def _identity(value: Any) -> AssistantIdentity:
    raw = value.get_state("identity") or {}
    return AssistantIdentity(
        tenant_id=str(raw.get("tenant_id") or ""),
        user_id=str(raw.get("user_id") or ""),
        roles=list(raw.get("roles") or []),
        allowed_systems=list(raw.get("allowed_systems") or []),
    )


async def _save_goal(value: Any, goal: dict[str, Any]) -> None:
    plan = _plan(value)
    cursor = int(plan.get("cursor") or 0)
    plan["goals"][cursor] = goal
    await value.async_set_state("plan", plan, emit=False)


async def _add_contract_issues(value: Any, issues: list[dict[str, Any]] | None) -> None:
    if not issues:
        return
    current = list(value.get_state("contract_issues") or [])
    current.extend(issues)
    await value.async_set_state("contract_issues", current, emit=False)


async def accept_task(value: Any) -> None:
    incoming = _initial(value)
    task_id = str(incoming.get("task_id") or "").strip()
    if not task_id:
        raise RuntimeError("助手计划缺少任务号")
    plan = new_plan(task_id, str(incoming.get("mode") or "best_effort"))
    await value.async_set_state("task_id", task_id, emit=False)
    await value.async_set_state("text", str(incoming.get("text") or ""), emit=False)
    await value.async_set_state("history", list(incoming.get("history") or []), emit=False)
    await value.async_set_state("identity", dict(incoming.get("identity") or {}), emit=False)
    await value.async_set_state("plan", plan.as_dict(), emit=False)
    await value.async_set_state(
        "principal",
        str(value.get_resource("principal", "") or ""),
        emit=False,
    )
    await value.async_set_state("tool_calls", [], emit=False)
    await value.async_set_state("audit_events", [], emit=False)
    await value.async_set_state("contract_issues", [], emit=False)


async def plan_goal(value: Any) -> None:
    planner = value.require_resource("planner")
    task_id = str(value.get_state("task_id") or "")
    if hasattr(planner, "bind"):
        planner.bind(tenant_id=_identity(value).tenant_id, task_id=task_id)
    try:
        raw = await planner.plan(
            str(value.get_state("text") or ""),
            list(value.get_state("history") or []),
        )
    except Exception as exc:  # 计划失败不把任务打死，退成一个 chat goal
        raw = {"reply": f"计划暂时不可用：{exc}", "goals": [{"kind": "chat"}]}
    clean = sanitize_plan(raw, max_goals=3)
    await value.async_set_state("contract_issues", list(clean.get("issues") or []), emit=False)
    plan = _plan(value)
    plan["goals"] = [goal.as_dict() for goal in clean["goals"]]
    plan["reply"] = clean["reply"]
    plan["stage"] = "executing"
    await value.async_set_state("plan", plan, emit=False)
    await value.async_emit(PLAN_READY)


async def validate_plan(value: Any) -> None:
    plan = _plan(value)
    if not plan.get("goals"):
        raise RuntimeError("计划校验后没有 goal")
    issues = plan_graph_issues(plan.get("goals") or [])
    if issues:
        raise RuntimeError(f"计划依赖不合法：{issues[0]}")


async def schedule(value: Any) -> None:
    """选下一个依赖满足的 goal；没有就结束计划。"""
    plan = _plan(value)
    goals = plan.get("goals") or []
    done = {
        str(goal.get("goal_id"))
        for goal in goals
        if str(goal.get("status"))
        in {"completed", "submitted", "ready", "skipped", "compensated", "manual"}
    }
    failed = {
        str(goal.get("goal_id"))
        for goal in goals
        if str(goal.get("status")) in {"failed", "cancelled"}
    }
    chosen = None
    for index, goal in enumerate(goals):
        if str(goal.get("status")) != "pending":
            continue
        deps = [str(dep) for dep in goal.get("depends_on") or []]
        if any(dep in failed for dep in deps):
            goal["status"] = "skipped"
            goal["error"] = "依赖的 goal 未完成"
            continue
        if all(dep in done for dep in deps):
            chosen = index
            break
    if chosen is None:
        await value.async_set_state("plan", plan, emit=False)
        await value.async_emit(PLAN_DONE)
        return
    plan["cursor"] = chosen
    goal = goals[chosen]
    goal["status"] = "running"
    await value.async_set_state("plan", plan, emit=False)
    await value.async_emit(PLAN_READY)


async def record_goal(value: Any) -> None:
    """当前 goal 结束，推进 cursor；还有 pending 就继续。"""
    plan = _plan(value)
    failed_current = any(
        str(goal.get("status")) == "failed" for goal in plan.get("goals") or []
    )
    if failed_current and str(plan.get("mode")) == "atomic":
        await value.async_emit(COMPENSATE)
        return
    plan["cursor"] = int(plan.get("cursor") or 0) + 1
    plan["stage"] = "executing"
    await value.async_set_state("plan", plan, emit=False)
    pending = any(str(goal.get("status")) == "pending" for goal in plan.get("goals") or [])
    await value.async_emit(GOALS_LEFT if pending else PLAN_DONE)


async def run_goal(value: Any) -> None:
    goal = _goal(value)
    kind = str(goal.get("kind") or "")
    if kind == "react":
        goal["status"] = "running"
        goal["react"] = {
            "question": str(goal.get("text") or _plan(value).get("reply") or ""),
            "step": 0,
            "max_steps": MAX_STEPS,
            "observations": [],
            "pending": None,
            "terminal": "",
        }
        await _save_goal(value, goal)
        await value.async_emit(REACT_STEP)
        return
    if kind == "chat":
        goal["status"] = "completed"
        goal["reply"] = str(goal.get("reply") or _plan(value).get("reply") or "好的。")
        await _save_goal(value, goal)
        await value.async_emit(GOAL_DONE)
        return
    if kind in {"inventory", "contract", "budget"}:
        slots = _slots(goal)
        missing = missing_query_fields(kind, slots)
        goal["status"] = "waiting_input"
        if missing:
            goal["reply"] = f"查询还缺：{missing_labels(missing)}"
            await _save_goal(value, goal)
            await value.async_emit(NEED_INPUT)
            return
        tool_id = {
            "inventory": "inventory.query",
            "contract": "contract.retrieve",
            "budget": "budget.check",
        }[kind]
        input_summary = "/".join(
            item for item in (str(slots.material_id or ""), str(slots.supplier_id or "")) if item
        )
        task_id = str(value.get_state("task_id") or "")
        try:
            result = None
            last_error: Exception | None = None
            for attempt in (1, 2):
                try:
                    result = await run_lookup(
                        kind,
                        slots,
                        value.require_resource("connector"),
                        tenant_id=_identity(value).tenant_id,
                    )
                    break
                except Exception as exc:
                    last_error = exc
                    if attempt == 2:
                        raise
                    await asyncio.sleep(0.2)
            if result is None:
                raise last_error or RuntimeError("查询没有返回")
        except Exception as exc:
            if getattr(exc, "error_type", None) == "permission_denied":
                await append_tool_denial(
                    value,
                    task_id=task_id,
                    tool_id=tool_id,
                    principal=str(value.get_state("principal") or ""),
                    actor=_identity(value).user_id,
                )
            await record_tool_call(
                value,
                task_id=task_id,
                principal=str(value.get_state("principal") or ""),
                tool_id=tool_id,
                input_summary=input_summary,
                status="error",
                error_type=type(exc).__name__,
            )
            goal["status"] = "failed"
            goal["error"] = str(exc)
            await _save_goal(value, goal)
            await value.async_emit(GOAL_DONE)
            return
        await record_tool_call(
            value,
            task_id=task_id,
            principal=str(value.get_state("principal") or ""),
            tool_id=tool_id,
            input_summary=input_summary,
            output_summary=str(result.get("display_summary") or result.get("reply") or ""),
            decision_facts=dict(result.get("decision_facts") or {}),
            status="ok",
        )
        goal["status"] = "completed"
        goal["reply"] = str(result.get("display_summary") or result.get("reply") or "")
        goal["result"] = {
            key: item
            for key, item in result.items()
            if key != "reply"
        }
        await _save_goal(value, goal)
        await value.async_emit(GOAL_DONE)
        return
    if kind == "purchase":
        slots = _slots(goal)
        missing = slots.missing()
        if missing:
            goal["status"] = "waiting_input"
            goal["reply"] = f"采购还缺：{missing_labels(missing)}"
            await _save_goal(value, goal)
            await value.async_emit(NEED_INPUT)
            return
        goal["card"] = confirm_card(slots)
        goal["status"] = "waiting_confirm"
        prefix = str(_plan(value).get("reply") or "").strip()
        goal["reply"] = f"{prefix} 请确认采购单。" if prefix else "请确认采购单。"
        await _save_goal(value, goal)
        await value.async_emit(NEED_CONFIRM)
        return
    goal["status"] = "failed"
    goal["error"] = f"不支持的 goal 类型：{kind}"
    await _save_goal(value, goal)
    await value.async_emit(GOAL_DONE)


async def _finish_react(
    value: Any,
    goal: dict[str, Any],
    state: dict[str, Any],
    reply: str,
    *,
    failed: bool = False,
    error: str = "",
) -> None:
    state["terminal"] = "failed" if failed else "answer"
    goal["status"] = "failed" if failed else "completed"
    goal["reply"] = reply
    goal["error"] = error or None
    await _save_goal(value, goal)
    await value.async_emit(GOAL_DONE)


async def _reflect_react(
    model: Any,
    question: str,
    observations: list[dict[str, Any]],
    answer: str,
) -> list[str]:
    """只读复核；关闭、缺方法或失败都返回空列表，不改变最终答复。"""
    if not settings().assistant.react_reflection:
        return []
    reflect = getattr(model, "reflect", None)
    if not callable(reflect):
        return []
    try:
        warnings = await reflect(question, observations, answer)
    except Exception:
        return []
    if not isinstance(warnings, list):
        return []
    return [str(item).strip() for item in warnings if str(item).strip()][:5]


def _react_state(goal: dict[str, Any]) -> dict[str, Any]:
    state = goal.get("react")
    if not isinstance(state, dict):
        state = {
            "question": str(goal.get("text") or ""),
            "step": 0,
            "max_steps": MAX_STEPS,
            "observations": [],
            "pending": None,
            "terminal": "",
        }
        goal["react"] = state
    return state


def _react_duplicate(state: dict[str, Any], tool_id: str, arguments: dict[str, Any]) -> bool:
    wanted = json.dumps([tool_id, arguments], ensure_ascii=False, sort_keys=True)
    for item in state.get("observations") or []:
        if not isinstance(item, dict):
            continue
        existing = json.dumps(
            [item.get("tool_id"), item.get("arguments") or {}],
            ensure_ascii=False,
            sort_keys=True,
        )
        if existing == wanted:
            return True
    return False


async def react_decide(value: Any) -> None:
    goal = _goal(value)
    state = _react_state(goal)
    question = str(state.get("question") or goal.get("text") or "")
    step = int(state.get("step") or 0)
    max_steps = int(state.get("max_steps") or MAX_STEPS)
    if step >= max_steps:
        model = None
        try:
            model = value.require_resource("react_model")
            answer = await model.finalize(
                question,
                list(value.get_state("history") or []),
                list(state.get("observations") or []),
            )
        except Exception:
            answer = ""
        reply = answer or "已经完成最多 4 步只读调查，先给出目前能确认的信息。"
        state["grounding"] = (
            grounding_warnings(
                answer,
                [
                    {
                        "source": str(item.get("tool_id") or "observation"),
                        "summary": str(
                            item.get("display_summary") or item.get("summary") or ""
                        ),
                    }
                    for item in state.get("observations") or []
                    if isinstance(item, dict)
                ],
            )
            if answer
            else []
        )
        state["reflection"] = (
            await _reflect_react(
                model,
                question,
                list(state.get("observations") or []),
                answer,
            )
            if model is not None and answer
            else []
        )
        await _finish_react(
            value,
            goal,
            state,
            reply,
        )
        return
    try:
        model = value.require_resource("react_model")
        decision = await model.decide(
            question,
            list(value.get_state("history") or []),
            list(state.get("observations") or []),
            step=step,
            max_steps=max_steps,
        )
    except Exception as exc:
        await _finish_react(
            value,
            goal,
            state,
            f"调查暂时不可用：{exc}",
            failed=True,
            error=str(exc),
        )
        return
    await _add_contract_issues(
        value,
        [
            {"stage": "react", "code": "decision_repaired", "detail": issue}
            for issue in getattr(decision, "issues", ())
        ],
    )
    if decision.action == "tool":
        try:
            arguments = validate_tool(decision.tool_id, decision.arguments)
        except ValueError as exc:
            await _finish_react(
                value,
                goal,
                state,
                str(exc),
                failed=True,
                error=str(exc),
            )
            return
        if _react_duplicate(state, decision.tool_id, arguments):
            await _finish_react(
                value,
                goal,
                state,
                "同一个只读查询已经执行过，先给出目前能确认的信息。",
            )
            return
        state["pending"] = {
            "tool_id": decision.tool_id,
            "arguments": arguments,
            "step": step + 1,
        }
        await _save_goal(value, goal)
        await value.async_emit(REACT_TOOL)
        return
    answer = decision.answer or (
        "这轮调查没有得到足够信息。" if decision.action == "stop" else "没有生成答复。"
    )
    await _finish_react(value, goal, state, answer)


async def react_call(value: Any) -> None:
    goal = _goal(value)
    state = _react_state(goal)
    pending = state.get("pending")
    if not isinstance(pending, dict):
        await _finish_react(
            value,
            goal,
            state,
            "调查动作丢失，无法继续。",
            failed=True,
            error="react pending action missing",
        )
        return
    tool_id = str(pending.get("tool_id") or "")
    arguments = dict(pending.get("arguments") or {})
    identity = _identity(value)
    error_type = ""
    status = "ok"
    summary = ""
    decision_facts: dict[str, Any] = {}
    evidence_refs: list[dict[str, Any]] = []
    try:
        result = await call_read_tool(
            value.require_resource("connector"),
            tool_id,
            arguments,
            tenant_id=identity.tenant_id,
        )
        observation = normalize_observation(tool_id, result)
        summary = str(observation.get("display_summary") or "")
        decision_facts = dict(observation.get("decision_facts") or {})
        evidence_refs = list(observation.get("evidence_refs") or [])
    except Exception as exc:
        status = "error"
        error_type = str(getattr(exc, "error_type", type(exc).__name__))
        summary = str(exc)
        decision_facts = {"status": "error", "error_type": error_type}
    if error_type == "permission_denied":
        await append_tool_denial(
            value,
            task_id=str(value.get_state("task_id") or ""),
            tool_id=tool_id,
            principal=str(value.get_state("principal") or ""),
            actor=identity.user_id,
            error_type=error_type,
        )
    await record_tool_call(
        value,
        task_id=str(value.get_state("task_id") or ""),
        principal=str(value.get_state("principal") or ""),
        tool_id=tool_id,
        input_summary=json.dumps(arguments, ensure_ascii=False, sort_keys=True),
        output_summary=summary,
        decision_facts=decision_facts,
        risk_level="low",
        status=status,
        evidence_refs=evidence_refs,
        error_type=error_type or None,
    )
    pending["status"] = status
    pending["summary"] = summary
    pending["display_summary"] = summary
    pending["decision_facts"] = decision_facts
    pending["error_type"] = error_type
    pending["evidence_refs"] = evidence_refs
    await _save_goal(value, goal)
    await value.async_emit(REACT_OBSERVE)


async def react_observe(value: Any) -> None:
    goal = _goal(value)
    state = _react_state(goal)
    pending = state.get("pending")
    if not isinstance(pending, dict):
        await _finish_react(
            value,
            goal,
            state,
            "调查动作丢失，无法继续。",
            failed=True,
            error="react pending observation missing",
        )
        return
    state.setdefault("observations", []).append(
        {
            "step": int(pending.get("step") or len(state.get("observations") or []) + 1),
            "tool_id": pending.get("tool_id"),
            "arguments": pending.get("arguments") or {},
            "status": pending.get("status") or "ok",
            "summary": pending.get("summary") or "",
            "display_summary": pending.get("display_summary") or pending.get("summary") or "",
            "decision_facts": pending.get("decision_facts") or {},
            "error_type": pending.get("error_type") or None,
            "evidence_refs": pending.get("evidence_refs") or [],
        }
    )
    state["step"] = int(pending.get("step") or 0)
    state["pending"] = None
    await _save_goal(value, goal)
    await value.async_emit(REACT_STEP)


async def wait_goal_input(value: Any) -> None:
    goal = _goal(value)
    plan = _plan(value)
    await value.async_pause_for(
        type="goal_input",
        payload={
            "task_id": plan.get("task_id"),
            "goal_id": goal.get("goal_id"),
            "kind": goal.get("kind"),
            "slots": goal.get("slots"),
        },
        resume_to="next",
        interrupt_id=_interrupt(plan, goal, "input"),
    )


async def apply_goal_input(value: Any) -> None:
    resumed = _resume_value(value)
    goal = _goal(value)
    if not isinstance(resumed, dict):
        resumed = {}
    if str(resumed.get("act") or "") == "cancel":
        goal["status"] = "cancelled"
        goal["reply"] = "已取消。"
        await _save_goal(value, goal)
        await value.async_emit(GOAL_DONE)
        return
    updates = resumed.get("slot_updates") or resumed.get("slots") or {}
    text = str(resumed.get("text") or "").strip()
    if not updates and text:
        try:
            collector = value.require_resource("collector")
            slots = _slots(goal)
            missing = (
                slots.missing()
                if goal.get("kind") == "purchase"
                else missing_query_fields(str(goal.get("kind")), slots)
            )
            collected = await collector.collect(text, slots.as_dict(), missing)
            updates = collected.get("slot_updates") or {}
            await _add_contract_issues(value, collected.get("issues") or [])
        except Exception as exc:
            goal["status"] = "waiting_input"
            goal["error"] = str(exc)
            goal["reply"] = f"没太听懂要补什么：{exc}"
            await _save_goal(value, goal)
            await value.async_emit(NEED_INPUT)
            return
    accepted, _notes = apply_updates(_slots(goal), updates)
    goal["slots"] = accepted.as_dict()
    missing = accepted.missing() if goal.get("kind") == "purchase" else missing_query_fields(
        str(goal.get("kind")), accepted
    )
    if missing:
        goal["status"] = "waiting_input"
        goal["reply"] = f"还缺：{missing_labels(missing)}"
        await _save_goal(value, goal)
        await value.async_emit(NEED_INPUT)
        return
    goal["status"] = "waiting_confirm" if goal.get("kind") == "purchase" else "running"
    await _save_goal(value, goal)
    if goal.get("kind") == "purchase":
        goal["card"] = confirm_card(accepted)
        goal["reply"] = "采购信息已补齐，请确认采购单。"
        await _save_goal(value, goal)
        await value.async_emit(NEED_CONFIRM)
    else:
        await value.async_emit(RESUME_GOAL)


async def wait_goal_confirm(value: Any) -> None:
    goal = _goal(value)
    plan = _plan(value)
    await value.async_pause_for(
        type="goal_confirm",
        payload={
            "task_id": plan.get("task_id"),
            "goal_id": goal.get("goal_id"),
            "card": goal.get("card"),
        },
        resume_to="next",
        interrupt_id=_interrupt(plan, goal, "confirm"),
    )


async def apply_goal_confirm(value: Any) -> None:
    resumed = _resume_value(value)
    goal = _goal(value)
    if not isinstance(resumed, dict):
        resumed = {}
    act = str(resumed.get("act") or "")
    if act == "cancel":
        goal["status"] = "cancelled"
        goal["reply"] = "已取消。"
        await _save_goal(value, goal)
        await value.async_emit(GOAL_DONE)
        return
    slots = _slots(goal)
    if act == "revise":
        accepted, _notes = apply_updates(slots, resumed.get("slot_updates") or {})
        goal["slots"] = accepted.as_dict()
        if accepted.missing():
            goal["status"] = "waiting_input"
            goal["card"] = None
            await _save_goal(value, goal)
            await value.async_emit(NEED_INPUT)
            return
        goal["card"] = confirm_card(accepted)
        goal["status"] = "waiting_confirm"
        goal["reply"] = "采购单已修改，请确认采购单。"
        await _save_goal(value, goal)
        await value.async_emit(NEED_CONFIRM)
        return
    if act not in {"confirm", "submit"}:
        goal["status"] = "waiting_confirm"
        await _save_goal(value, goal)
        await value.async_emit(NEED_CONFIRM)
        return
    identity = _identity(value)
    if not identity.allows_erp_purchase():
        goal["status"] = "failed"
        goal["error"] = "无权发起 ERP 采购"
        await _save_goal(value, goal)
        await value.async_emit(GOAL_DONE)
        return
    request_id = str(goal.get("request_id") or "")
    if not request_id:
        request_id = allocate_document_number("PR", identity.user_id)
        goal["request_id"] = request_id
    try:
        artifact = publish_intent(
            assemble_purchase(
                slots,
                identity,
                business_request_id=request_id,
                patch_id=f"patch_{goal['goal_id']}",
            )
        )
    except (PermissionError, ValueError) as exc:
        goal["status"] = "waiting_confirm"
        goal["error"] = str(exc)
        await _save_goal(value, goal)
        await value.async_emit(NEED_CONFIRM)
        return
    goal["artifact"] = artifact
    goal["card"] = None
    if act == "submit":
        body = artifact["body"]
        job = _tasks(value).accept_job(
            kind="purchase",
            material=str(body["request"].get("material_id") or ""),
            idempotency_key=str(body["patch"].get("idempotency_key") or ""),
            user_id=identity.user_id,
            body=body,
        )
        goal["purchase_task_id"] = str(job.get("task_id") or "")
        goal["status"] = "submitted"
        goal["reply"] = f"采购已提交，任务号 {goal['purchase_task_id']}。"
    else:
        goal["status"] = "ready"
        goal["reply"] = f"采购单已生成，申请号 {request_id}。"
        await _save_goal(value, goal)
        await value.async_emit(GOAL_READY)
        return
    await _save_goal(value, goal)
    await value.async_emit(GOAL_DONE)


async def wait_goal_ready(value: Any) -> None:
    goal = _goal(value)
    plan = _plan(value)
    await value.async_pause_for(
        type="goal_ready",
        payload={
            "task_id": plan.get("task_id"),
            "goal_id": goal.get("goal_id"),
            "artifact": goal.get("artifact"),
        },
        resume_to="next",
        interrupt_id=_interrupt(plan, goal, "ready"),
    )


async def apply_goal_ready(value: Any) -> None:
    resumed = _resume_value(value)
    goal = _goal(value)
    act = str((resumed or {}).get("act") or "") if isinstance(resumed, dict) else ""
    if act == "cancel":
        goal["status"] = "cancelled"
        goal["artifact"] = None
        goal["reply"] = "已取消。"
        await _save_goal(value, goal)
        await value.async_emit(GOAL_DONE)
        return
    if act == "revise":
        accepted, _notes = apply_updates(_slots(goal), resumed.get("slot_updates") or {})
        goal["slots"] = accepted.as_dict()
        goal["artifact"] = None
        if accepted.missing():
            goal["card"] = None
            goal["status"] = "waiting_input"
            goal["reply"] = f"修改后还缺：{missing_labels(accepted.missing())}"
            await _save_goal(value, goal)
            await value.async_emit(NEED_INPUT)
            return
        goal["card"] = confirm_card(accepted)
        goal["status"] = "waiting_confirm"
        goal["reply"] = "采购单已修改，请确认采购单。"
        await _save_goal(value, goal)
        await value.async_emit(NEED_CONFIRM)
        return
    if act != "submit":
        await _save_goal(value, goal)
        await value.async_emit(GOAL_READY)
        return
    artifact = goal.get("artifact") or {}
    body = artifact.get("body") or {}
    if not body:
        goal["status"] = "failed"
        goal["error"] = "没有可提交的采购 JSON"
        await _save_goal(value, goal)
        await value.async_emit(GOAL_DONE)
        return
    identity = _identity(value)
    job = _tasks(value).accept_job(
        kind="purchase",
        material=str(body["request"].get("material_id") or ""),
        idempotency_key=str(body["patch"].get("idempotency_key") or ""),
        user_id=identity.user_id,
        body=body,
    )
    goal["purchase_task_id"] = str(job.get("task_id") or "")
    goal["status"] = "submitted"
    goal["reply"] = f"采购已提交，任务号 {goal['purchase_task_id']}。"
    await _save_goal(value, goal)
    await value.async_emit(GOAL_DONE)


async def compensate_plan(value: Any) -> None:
    """atomic 计划失败后，取消还没写回的采购；已写回的标人工。"""
    plan = _plan(value)
    identity = _identity(value)
    for goal in reversed(plan.get("goals") or []):
        if str(goal.get("status")) == "submitted" and goal.get("purchase_task_id"):
            task_id = str(goal["purchase_task_id"])
            try:
                current = _tasks(value).query(task_id)
                status = str(current.get("status") or "")
            except Exception:
                goal["status"] = "manual"
                continue
            if status in {"created", "running", "waiting_evidence", "waiting_approval"}:
                _tasks(value).save_resume(
                    task_id,
                    {"type": "terminated", "user_id": identity.user_id},
                )
                _tasks(value).enqueue(task_id)
                goal["status"] = "compensated"
                goal["reply"] = "已取消，避免计划只完成一半。"
            else:
                goal["status"] = "manual"
                goal["reply"] = "采购已经写入外部系统，需要人工处理。"
        elif goal.get("artifact") and not goal.get("purchase_task_id"):
            goal["artifact"] = None
            goal["status"] = "cancelled"
    plan["stage"] = "compensated"
    await value.async_set_state("plan", plan, emit=False)
    await value.async_emit(PLAN_DONE)


async def finish_plan(value: Any) -> None:
    plan = _plan(value)
    if str(plan.get("stage")) != "compensated":
        plan["stage"] = "completed"
    await value.async_set_state("plan", plan, emit=False)


def _interrupt(plan: dict[str, Any], goal: dict[str, Any], suffix: str) -> str:
    return f"assistant:{plan.get('task_id')}:{goal.get('goal_id')}:{suffix}"


def build_assistant_flow() -> TriggerFlow:
    """计划 → 逐个 goal 执行；缺槽位/确认/生成后都能暂停。"""
    flow = TriggerFlow()
    flow.to(accept_task).to(plan_goal).to(validate_plan).to(schedule)
    flow.when(PLAN_READY).to(run_goal)
    flow.when(REACT_STEP).to(react_decide)
    flow.when(REACT_TOOL).to(react_call)
    flow.when(REACT_OBSERVE).to(react_observe)
    flow.when(NEED_INPUT).to(wait_goal_input).to(apply_goal_input)
    flow.when(NEED_CONFIRM).to(wait_goal_confirm).to(apply_goal_confirm)
    flow.when(GOAL_READY).to(wait_goal_ready).to(apply_goal_ready)
    flow.when(RESUME_GOAL).to(run_goal)
    flow.when(GOAL_DONE).to(record_goal)
    flow.when(GOALS_LEFT).to(schedule)
    flow.when(COMPENSATE).to(compensate_plan)
    flow.when(PLAN_DONE).to(finish_plan)
    return flow
