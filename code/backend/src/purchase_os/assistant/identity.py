"""助手使用的调用身份。租户和角色只来自这里，不来自模型。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class AssistantIdentity:
    """一次对话的可信身份。"""

    tenant_id: str
    user_id: str
    roles: list[str] = field(default_factory=list)
    allowed_systems: list[str] = field(default_factory=list)

    def allows_erp_purchase(self) -> bool:
        """没有采购角色，或不允许 ERP 时，不能发布采购 JSON。"""
        roles = set(self.roles)
        return bool(roles & {"buyer", "procurement_manager"}) and "ERP" in self.allowed_systems

    def policy_roles(self) -> list[str]:
        """只保留采购启动会用到的角色。"""
        allowed = [role for role in self.roles if role in {"buyer", "procurement_manager"}]
        return list(dict.fromkeys(allowed))


def identity_for_login(user_id: str) -> AssistantIdentity:
    """登录账号的租户就是用户名。三种权限都可以发起采购。"""
    return AssistantIdentity(
        tenant_id=user_id,
        user_id=user_id,
        roles=["buyer"],
        allowed_systems=["ERP", "OA"],
    )


def lab_buyer_identity(user_id: str = "buyer_001") -> AssistantIdentity:
    """实验绑定，与 examples/policy_context/buyer-erp.json 相同，不是模型结果。"""
    return AssistantIdentity(
        tenant_id="hy-equipment",
        user_id=user_id,
        roles=["buyer"],
        allowed_systems=["ERP", "OA"],
    )
