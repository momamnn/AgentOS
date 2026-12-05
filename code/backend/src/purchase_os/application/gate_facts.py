"""采购/工单的少量 gate facts。

只从已有快照字段提取，不替代 policy，也不把模型摘要当作决策依据。
"""

from __future__ import annotations

import re
from typing import Any

_INVENTORY = re.compile(r"available=([0-9.]+).*?reorder_point=([0-9.]+)", re.IGNORECASE)
_BUDGET = re.compile(r"over_budget=(true|false)", re.IGNORECASE)


def _evidence_text(runtime: dict[str, Any], source: str) -> str:
    for item in runtime.get("evidence_refs") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("source") or "") == source:
            return str(item.get("summary") or "")
    return ""


def procurement_gate_facts(runtime: dict[str, Any]) -> dict[str, Any]:
    inventory = _INVENTORY.search(_evidence_text(runtime, "erp_inventory"))
    budget = _BUDGET.search(_evidence_text(runtime, "budget_service"))
    contract = _evidence_text(runtime, "contract_repository").lower()
    missing = [
        item for item in runtime.get("missing_evidence_sources") or [] if str(item).strip()
    ]
    if "expired" in contract or "过期" in contract or "废止" in contract:
        contract_expired: bool | None = True
    elif "valid" in contract or "有效" in contract:
        contract_expired = False
    else:
        contract_expired = None
    return {
        "inventory_below_reorder": (
            float(inventory.group(1)) < float(inventory.group(2))
            if inventory
            else None
        ),
        "budget_over_limit": (
            budget.group(1).lower() == "true" if budget else None
        ),
        "contract_expired": contract_expired,
        "evidence_missing": bool(missing),
    }


def work_order_gate_facts(runtime: dict[str, Any]) -> dict[str, Any]:
    reason = str(runtime.get("block_reason") or "")
    return {
        "knowledge_expired": str(runtime.get("knowledge_issue") or "")
        == "stale_manual_version",
        "evidence_missing": bool(runtime.get("need_more_info")) or reason == "need_more_info",
    }
