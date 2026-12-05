"""采购风险的共享判定：单价阈值只在这里出现一次。"""

from __future__ import annotations

from typing import Any

UNIT_PRICE_HIGH_RISK = 100


def risk_level(unit_price: Any) -> str:
    """单价超过阈值按高风险处理，其余按中风险。"""
    if isinstance(unit_price, (int, float)) and not isinstance(unit_price, bool):
        if float(unit_price) > UNIT_PRICE_HIGH_RISK:
            return "high"
    return "medium"
