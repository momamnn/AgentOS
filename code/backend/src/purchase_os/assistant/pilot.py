"""ReAct 试点评估：只统计已有任务，不改变运行时。"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable


def summarize_tasks(tasks: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """汇总 ReAct、grounding 和 reflection 的试点数据。"""
    total = 0
    react_goals = 0
    final_answers = 0
    tasks_with_grounding = 0
    tasks_with_reflection = 0
    grounding = Counter()
    reflection = Counter()
    steps = Counter()
    for task in tasks:
        if not isinstance(task, dict):
            continue
        total += 1
        plan = task.get("plan")
        goals = plan.get("goals") if isinstance(plan, dict) else None
        if not isinstance(goals, list):
            continue
        task_grounding = False
        task_reflection = False
        for goal in goals:
            if not isinstance(goal, dict) or str(goal.get("kind") or "") != "react":
                continue
            react_goals += 1
            state = goal.get("react")
            if not isinstance(state, dict):
                continue
            if str(state.get("terminal") or "") == "answer":
                final_answers += 1
            step = int(state.get("step") or 0)
            if step:
                steps[str(step)] += 1
            warnings = state.get("grounding")
            if isinstance(warnings, list) and warnings:
                task_grounding = True
                for item in warnings:
                    if isinstance(item, dict):
                        grounding[str(item.get("code") or "unknown")] += 1
            notes = state.get("reflection")
            if isinstance(notes, list) and notes:
                task_reflection = True
                for note in notes:
                    reflection["提示"] += 1
        tasks_with_grounding += int(task_grounding)
        tasks_with_reflection += int(task_reflection)
    return {
        "tasks": total,
        "react_goals": react_goals,
        "final_answers": final_answers,
        "tasks_with_grounding": tasks_with_grounding,
        "tasks_with_reflection": tasks_with_reflection,
        "grounding_codes": dict(grounding),
        "reflection_count": sum(reflection.values()),
        "steps": dict(steps),
    }


def format_report(stats: dict[str, Any]) -> str:
    """给命令行看的一页试点摘要。"""
    return "\n".join(
        (
            f"任务总数: {stats.get('tasks', 0)}",
            f"ReAct goal: {stats.get('react_goals', 0)}",
            f"最终回答: {stats.get('final_answers', 0)}",
            f"含 grounding 的任务: {stats.get('tasks_with_grounding', 0)}",
            f"含 reflection 的任务: {stats.get('tasks_with_reflection', 0)}",
            f"reflection 提示数: {stats.get('reflection_count', 0)}",
            f"grounding warning: {stats.get('grounding_codes', {})}",
            f"步数分布: {stats.get('steps', {})}",
        )
    )
