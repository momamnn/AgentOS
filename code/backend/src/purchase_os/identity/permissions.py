"""工具能力标签和工具映射。

工具能力从 ToolRegistry 投影；角色能力仍在这里声明。
本模块只声明规则，不做授权判断。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final, Mapping

from purchase_os.tools.registry import ToolRegistry

PROCUREMENT_READ: Final = "procurement:read"
PROCUREMENT_WRITE: Final = "procurement:write"
PROCUREMENT_APPROVE: Final = "procurement:approve"
SERVICE_READ: Final = "service:read"
SERVICE_WRITE: Final = "service:write"
FINANCE_READ: Final = "finance:read"
DOCUMENT_READ: Final = "document:read"

ALL_CAPABILITIES: Final[frozenset[str]] = frozenset(
    {
        PROCUREMENT_READ,
        PROCUREMENT_WRITE,
        PROCUREMENT_APPROVE,
        SERVICE_READ,
        SERVICE_WRITE,
        FINANCE_READ,
        DOCUMENT_READ,
    }
)

# 工具能力从 ToolRegistry 投影，不再在本文件手写工具名。
_TOOL_REGISTRY = ToolRegistry.from_file()
TOOL_CAPABILITIES: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    _TOOL_REGISTRY.capabilities_projection()
)

# 管理角色只声明能力，不在这里执行工具校验。
ROLE_CAPABILITIES: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        "admin": ALL_CAPABILITIES,
        "rd": frozenset(
            {
                PROCUREMENT_READ,
                PROCUREMENT_APPROVE,
                FINANCE_READ,
                DOCUMENT_READ,
                SERVICE_READ,
            }
        ),
        "user": frozenset(
            {
                PROCUREMENT_READ,
                FINANCE_READ,
                DOCUMENT_READ,
            }
        ),
    }
)

SERVICE_PRINCIPAL: Final = "purchase-os-service"

# 流程写操作使用服务主体；actor 仍然单独记录。
PRINCIPAL_CAPABILITIES: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        **ROLE_CAPABILITIES,
        SERVICE_PRINCIPAL: ALL_CAPABILITIES,
    }
)

__all__ = [
    "ALL_CAPABILITIES",
    "DOCUMENT_READ",
    "FINANCE_READ",
    "PRINCIPAL_CAPABILITIES",
    "PROCUREMENT_APPROVE",
    "PROCUREMENT_READ",
    "PROCUREMENT_WRITE",
    "ROLE_CAPABILITIES",
    "SERVICE_PRINCIPAL",
    "SERVICE_READ",
    "SERVICE_WRITE",
    "TOOL_CAPABILITIES",
    "capabilities_for_principal",
    "capabilities_for_role",
    "capabilities_for_tool",
    "known_tool",
]


def capabilities_for_role(role: str) -> frozenset[str]:
    """未知角色返回空集合，后续由服务端拒绝。"""
    return ROLE_CAPABILITIES.get(str(role or ""), frozenset())


def capabilities_for_principal(principal: str) -> frozenset[str]:
    """角色或服务主体对应的能力；未知主体返回空集合。"""
    return PRINCIPAL_CAPABILITIES.get(str(principal or ""), frozenset())


def capabilities_for_tool(tool_id: str) -> frozenset[str]:
    """返回当前 active 工具需要的能力；支持 tool_id 和 mcp_name。"""
    registry = ToolRegistry.from_file()
    name = str(tool_id or "")
    tool = registry.get(name) or registry.by_mcp(name)
    if tool is None or tool.status != "active":
        return frozenset()
    return frozenset(tool.capabilities)


def known_tool(tool_id: str) -> bool:
    return str(tool_id or "") in TOOL_CAPABILITIES
