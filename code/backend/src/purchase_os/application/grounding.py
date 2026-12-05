"""摘要的轻量 grounded check。

只给 warning，不改变 validator，也不阻断流程。
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

_NUMBER = re.compile(
    r"(?<![\w.-])(?:[¥￥$]\s*)?(\d[\d,]*(?:\.\d+)?)(\s*%)?"
)
_CODE = re.compile(r"\b[A-Z]{2,}(?:-[A-Z0-9]+)+\b")
_URI = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s，。；;]+", re.IGNORECASE)
_OVERCLAIM = (
    "已批准",
    "已经批准",
    "批准通过",
    "可以放行",
    "无需审批",
    "不需要审批",
    "已经写入",
    "已写入",
    "已下单",
    "已创建",
    "保证",
    "approved",
    "can proceed",
    "no approval required",
)


def _evidence_text(evidence_refs: list[dict[str, Any]]) -> str:
    parts = []
    for item in evidence_refs:
        if not isinstance(item, dict):
            continue
        parts.append(str(item.get("summary") or ""))
        parts.append(str(item.get("uri") or ""))
    return " ".join(parts)


def _normalized_numbers(text: str) -> set[str]:
    found: set[str] = set()
    for raw, percent in _NUMBER.findall(text):
        try:
            value = Decimal(raw.replace(",", ""))
        except InvalidOperation:
            continue
        if percent:
            value = value / Decimal(100)
        found.add(format(value.normalize(), "f"))
    return found


def _gate_conflicts(text: str, gate_facts: dict[str, Any] | None) -> list[dict[str, str]]:
    if not isinstance(gate_facts, dict):
        return []
    rules = [
        (
            "inventory_below_reorder",
            True,
            ("库存充足", "库存正常", "高于最低库存", "高于再订货点"),
            "摘要称库存充足，但事实是低于再订货点。",
        ),
        (
            "inventory_below_reorder",
            False,
            ("库存不足", "低于再订货点", "低于最低库存"),
            "摘要称库存不足，但事实是未低于再订货点。",
        ),
        (
            "budget_over_limit",
            True,
            ("未超预算", "预算未超", "没有超预算", "预算内", "在预算内"),
            "摘要称预算未超，但事实是超预算。",
        ),
        (
            "budget_over_limit",
            False,
            ("超预算", "超过预算", "超出预算"),
            "摘要称预算超限，但事实是未超预算。",
        ),
        (
            "contract_expired",
            True,
            ("合同有效", "合同未过期", "仍在有效期内", "合同正常"),
            "摘要称合同有效，但事实是合同已过期。",
        ),
        (
            "contract_expired",
            False,
            ("合同过期", "合同已过期", "合同已失效"),
            "摘要称合同过期，但事实是合同未过期。",
        ),
        (
            "knowledge_expired",
            True,
            ("知识有效", "资料有效", "手册有效", "知识未过期"),
            "摘要称知识有效，但事实是知识已过期。",
        ),
        (
            "knowledge_expired",
            False,
            ("知识过期", "资料过期", "手册过期"),
            "摘要称知识过期，但事实是知识未过期。",
        ),
        (
            "evidence_missing",
            True,
            ("证据齐全", "资料齐全", "证据完整"),
            "摘要称证据齐全，但事实是仍有证据缺失。",
        ),
        (
            "evidence_missing",
            False,
            ("证据缺失", "资料缺失", "缺少证据"),
            "摘要称证据缺失，但事实是证据已齐。",
        ),
    ]
    warnings: list[dict[str, str]] = []
    for key, expected, phrases, message in rules:
        value = gate_facts.get(key)
        if value is not expected:
            continue
        if any(phrase in text for phrase in phrases):
            warnings.append({"code": "gate_conflict", "message": message})
    return warnings


def grounding_warnings(
    summary: str,
    evidence_refs: list[dict[str, Any]],
    gate_facts: dict[str, Any] | None = None,
    *,
    max_warnings: int = 20,
) -> list[dict[str, str]]:
    """检查数字、编码、引用、gate 冲突和越权结论；全部只是 warning。"""
    text = str(summary or "").strip()
    evidence = _evidence_text(evidence_refs)
    warnings: list[dict[str, str]] = []
    if not text:
        return warnings
    has_evidence = bool(evidence.strip())
    if not has_evidence:
        warnings.append(
            {
                "code": "evidence_missing",
                "message": "摘要没有可用的证据引用。",
            }
        )
    if has_evidence:
        evidence_numbers = _normalized_numbers(evidence)
        for number in sorted(_normalized_numbers(text) - evidence_numbers):
            warnings.append(
                {
                    "code": "unsupported_number",
                    "message": f"摘要中的数字 {number} 未在证据中出现。",
                }
            )
        for code in sorted(set(_CODE.findall(text))):
            if code not in evidence:
                warnings.append(
                    {
                        "code": "unsupported_code",
                        "message": f"摘要中的编码 {code} 未在证据中出现。",
                    }
                )
        for uri in sorted(set(_URI.findall(text))):
            if uri.lower() not in evidence.lower():
                warnings.append(
                    {
                        "code": "unsupported_uri",
                        "message": f"摘要中的引用 {uri} 未在证据中出现。",
                    }
                )
    lowered = text.lower()
    for phrase in _OVERCLAIM:
        if phrase in lowered:
            warnings.append(
                {
                    "code": "overclaim",
                    "message": f"摘要出现越权或放行措辞：{phrase}。",
                }
            )
    warnings.extend(_gate_conflicts(text, gate_facts))
    unique: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in warnings:
        signature = (item["code"], item["message"])
        if signature in seen:
            continue
        seen.add(signature)
        unique.append(item)
    return unique[:max_warnings]
