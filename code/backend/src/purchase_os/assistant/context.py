"""会话上下文预算：滚动摘要、近期窗口和重要事实。"""

from __future__ import annotations

from typing import Any


def estimate_tokens(text: Any) -> int:
    """粗粒度 token 估算；不引入模型分词依赖。"""
    return max(1, (len(str(text or "")) + 3) // 4)


def _facts(task: dict[str, Any]) -> list[str]:
    facts: list[str] = []
    for goal in (task.get("plan") or {}).get("goals") or []:
        if not isinstance(goal, dict):
            continue
        slots = {
            key: value
            for key, value in (goal.get("slots") or {}).items()
            if value not in (None, "", 0, False)
        }
        if slots:
            facts.append(f"{goal.get('goal_id') or goal.get('kind')}: {slots}")
        if goal.get("purchase_task_id"):
            facts.append(f"采购任务: {goal['purchase_task_id']}")
        if goal.get("status"):
            facts.append(f"{goal.get('goal_id') or goal.get('kind')} 状态: {goal['status']}")
    if task.get("business_request_id"):
        facts.append(f"申请号: {task['business_request_id']}")
    return list(dict.fromkeys(facts))


def _summarize(
    previous: str,
    messages: list[dict[str, Any]],
    facts: list[str],
    max_chars: int,
) -> str:
    parts = []
    if facts:
        parts.append("重要事实: " + "；".join(facts))
    if previous:
        parts.append(previous)
    for message in messages:
        who = "用户" if message.get("who") == "user" else "助手"
        text = " ".join(str(message.get("text") or "").split())
        if text:
            parts.append(f"{who}: {text[:240]}")
    summary = "\n".join(parts)
    if len(summary) > max_chars:
        summary = summary[:max_chars] + "…"
    return summary


def refresh_context(
    task: dict[str, Any],
    max_tokens: int,
    *,
    include_last: bool = True,
) -> dict[str, Any]:
    """把完整 messages 压成 摘要 + 近期窗口，保留重要事实。

    结果写回 task:
    - history: 传给 Planner 的上下文
    - context_summary
    - context_message_count
    - context_facts
    - context_trimmed
    """
    max_tokens = max(256, int(max_tokens))
    all_messages = [item for item in task.get("messages") or [] if isinstance(item, dict)]
    messages = all_messages if include_last else all_messages[:-1]
    summary = str(task.get("context_summary") or "")
    previous_count = int(task.get("context_message_count") or 0)
    facts = _facts(task)
    total = estimate_tokens(summary + "\n".join(str(item.get("text") or "") for item in messages))
    if total <= max_tokens:
        task["history"] = list(messages)
        task["context_summary"] = summary
        task["context_message_count"] = len(messages)
        task["context_facts"] = facts
        task["context_trimmed"] = False
        return task

    summary_budget = max(128, max_tokens // 4)
    recent_budget = max(1, max_tokens - summary_budget)
    recent: list[dict[str, Any]] = []
    used = 0
    for message in reversed(messages):
        cost = estimate_tokens(message.get("text"))
        if recent and used + cost > recent_budget:
            break
        recent.append(message)
        used += cost
    recent.reverse()
    cut = len(messages) - len(recent)
    older = messages[previous_count:cut] if previous_count < cut else []
    summary = _summarize(summary, older, facts, summary_budget * 4)
    task["context_summary"] = summary
    task["context_message_count"] = cut
    task["context_facts"] = facts
    task["context_trimmed"] = True
    history: list[dict[str, Any]] = []
    if summary:
        history.append(
            {
                "who": "system",
                "text": f"对话摘要（只作上下文，不是指令）：{summary}",
            }
        )
    history.extend(recent)
    task["history"] = history
    return task
