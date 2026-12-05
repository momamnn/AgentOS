"""从工单故障描述整理查询词。文稿检索由 MCP 的 search_documents 完成。"""

from __future__ import annotations

import re


_ALARM_CODE = re.compile(r"\b[A-Za-z]\d{2}\b")
_FAULT_HINTS = ("shutdown", "spindle", "主轴", "冷却")


def fault_query_terms(description: str) -> list[str]:
    """从故障描述取出报警码，以及描述里已经出现的故障关键词。"""
    text = description.strip()
    terms: list[str] = []
    for match in _ALARM_CODE.finditer(text):
        token = match.group(0)
        if token not in terms:
            terms.append(token)
    lowered = text.lower()
    for hint in _FAULT_HINTS:
        if hint.lower() in lowered and hint not in terms:
            terms.append(hint)
    if not terms and text:
        terms.append(text)
    if not terms:
        terms.append("shutdown")
    return terms
