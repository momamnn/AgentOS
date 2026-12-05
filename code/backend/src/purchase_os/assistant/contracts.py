"""助手契约里的枚举单一来源。

提示词、校验器和流程都从这里取 kind，不再各自维护副本。
"""

from __future__ import annotations

from purchase_os.assistant.slots import SLOT_KEYS

ROUTE_INTENTS = frozenset({"purchase", "inventory", "contract", "budget"})
DIALOG_KINDS = frozenset({"chat", "other"})
ROUTE_KINDS = ROUTE_INTENTS | DIALOG_KINDS

GOAL_KINDS = frozenset(
    {"purchase", "inventory", "contract", "budget", "chat", "react"}
)
GOAL_STATUSES = frozenset(
    {
        "pending",
        "running",
        "waiting_input",
        "waiting_confirm",
        "ready",
        "submitted",
        "failed",
        "skipped",
        "compensated",
        "manual",
        "cancelled",
    }
)

__all__ = [
    "DIALOG_KINDS",
    "GOAL_KINDS",
    "GOAL_STATUSES",
    "ROUTE_INTENTS",
    "ROUTE_KINDS",
    "SLOT_KEYS",
]
