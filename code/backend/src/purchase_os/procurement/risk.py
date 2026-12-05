"""采购的审批文案。

风险等级和单价阈值在 `contract/risk.py`；这里只负责把结论写成人能读的一句话。
"""

from __future__ import annotations

from typing import Any

from purchase_os.contract.risk import UNIT_PRICE_HIGH_RISK

__all__ = ["approval_reason"]


def approval_reason(patch: dict[str, Any], decision: dict[str, Any]) -> str:
    """给审批人看的一句话：先说要批什么、为什么，再说需要谁批。

    高风险采购把单价、阈值和金额补进去；其余分支沿用策略给出的中文结论。
    """
    conclusion = str(decision.get("reason") or "").strip()
    if str(decision.get("decision") or "") != "approval_required":
        return conclusion
    change = patch.get("proposed_change") or {}
    unit_price = change.get("unit_price")
    quantity = change.get("quantity")
    if str(patch.get("risk_level") or "") != "high":
        return conclusion or "需要人工审批后才能写回 ERP"
    if _number(unit_price) and _number(quantity):
        amount = float(unit_price) * float(quantity)
        return (
            f"高风险采购写回：单价 {_format(unit_price)} 元超过 {UNIT_PRICE_HIGH_RISK} 元阈值"
            f"（金额 {_format(amount)} 元），需要采购经理审批"
        )
    if _number(unit_price):
        return (
            f"高风险采购写回：单价 {_format(unit_price)} 元超过 {UNIT_PRICE_HIGH_RISK} 元阈值，"
            "需要采购经理审批"
        )
    return f"高风险采购写回：单价超过 {UNIT_PRICE_HIGH_RISK} 元阈值，需要采购经理审批"


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _format(value: Any) -> str:
    number = float(value)
    return str(int(number)) if number.is_integer() else f"{number:g}"
