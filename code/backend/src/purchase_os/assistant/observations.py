"""把工具结果拆成展示字段和决策字段。"""

from __future__ import annotations

from typing import Any

_DISPLAY_KEYS = {"reply", "display_summary", "decision_facts", "evidence_refs"}


def normalize_observation(tool_id: str, result: Any) -> dict[str, Any]:
    """展示字段给人看，decision_facts 给流程和模型做判断。"""
    payload = result if isinstance(result, dict) else {}
    facts = payload.get("decision_facts")
    if not isinstance(facts, dict):
        facts = {
            key: value
            for key, value in payload.items()
            if key not in _DISPLAY_KEYS
        }
    display = str(payload.get("display_summary") or payload.get("reply") or "").strip()
    evidence = payload.get("evidence_refs")
    return {
        "tool_id": str(tool_id or ""),
        "display_summary": display,
        "decision_facts": facts,
        "evidence_refs": list(evidence) if isinstance(evidence, list) else [],
    }
