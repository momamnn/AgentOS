"""采购补丁的宿主策略。允许、拒绝和需要审批都在这里判定，不交给模型。"""

from __future__ import annotations

from uuid import uuid4

from .risk import approval_reason

WRITE_TOOL = "erp.purchase.write"
WRITE_ROLES = {"buyer", "procurement_manager"}


def _decision(
    decision: str,
    reason: str,
    *,
    approval_required: bool = False,
    approver_role: str | None = None,
) -> dict:
    return {
        "decision_id": f"policy_{uuid4().hex[:12]}",
        "decision": decision,
        "reason": reason,
        "approval_required": approval_required,
        "approver_role": approver_role,
    }


def evaluate_patch_policy(task: dict, patch: dict, context: dict) -> dict:
    """按目标系统、租户、角色、证据和风险给出唯一决定。"""
    target_system = patch["target_system"]
    if target_system not in context["allowed_systems"]:
        return _decision(
            "deny",
            f"目标系统 {target_system} 不在授权范围内",
        )
    if task["tenant_id"] != context["tenant_id"]:
        return _decision("deny", "租户与任务不一致")
    if not set(context["user_roles"]).intersection(WRITE_ROLES):
        return _decision("deny", f"当前用户缺少 {WRITE_TOOL} 所需的角色")
    if patch["risk_level"] != "low" and not patch["evidence_refs"]:
        return _decision(
            "approval_required",
            "非低风险写回缺少证据，先补齐证据再执行",
            approval_required=True,
            approver_role="business_owner",
        )
    if patch["risk_level"] == "high":
        return _decision(
            "approval_required",
            approval_reason(
                patch,
                {"decision": "approval_required", "reason": "高风险采购写回，需要采购经理审批"},
            ),
            approval_required=True,
            approver_role="procurement_manager",
        )
    if patch.get("approval_required"):
        return _decision(
            "approval_required",
            "该写回被标记为需要人工确认，需要采购经理审批",
            approval_required=True,
            approver_role="procurement_manager",
        )
    return _decision(
        "allow",
        "主体、代理、工具、租户和资源边界均已满足",
    )
