"""应用层的登录与角色入口。"""

from __future__ import annotations

from purchase_os.identity.accounts import enter, role_of
from purchase_os.identity.permissions import capabilities_for_role
from purchase_os.tools.registry import ToolRegistry

__all__ = ["enter", "permission_view", "role_of"]


def permission_view(user_id: str) -> dict[str, object]:
    """当前账号的角色、能力和可用工具，供界面展示。"""
    role = role_of(user_id)
    capabilities = capabilities_for_role(role)
    tools = sorted(
        tool.mcp_name
        for tool in ToolRegistry.from_file().visible_to(capabilities)
    )
    return {
        "role": role,
        "capabilities": sorted(capabilities),
        "tools": tools,
    }
