"""管理端沙盒事件查询。"""

from __future__ import annotations

from typing import Any

from purchase_os.identity.accounts import role_of
from purchase_os.observe.sandbox_audit import list_events


def list_sandbox_audit(user_id: str, limit: int = 50) -> dict[str, Any]:
    if role_of(user_id) != "admin":
        raise PermissionError("只有管理员可以查看沙盒审计")
    return {"events": list_events(limit)}
