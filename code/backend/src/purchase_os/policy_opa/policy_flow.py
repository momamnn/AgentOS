"""组装采购授权输入，结论交给 OPA。"""

from __future__ import annotations

from dataclasses import dataclass

from purchase_os.domain.models import (
    AgentDefinition,
    BusinessPatch,
    EvidenceRef,
    PolicyDecision,
    ResourceRef,
    Subject,
    TargetSystem,
    TaskRun,
    ToolContract,
    new_id,
    to_plain,
)
from .opa_eval import evaluate_document


@dataclass(slots=True)
class PolicyContext:
    user_roles: list[str]
    tenant_id: str
    allowed_systems: list[str]


def purchase_agent() -> AgentDefinition:
    return AgentDefinition(
        agent_id="purchase-agent",
        name="Purchase Exception Agent",
        role="draft governed procurement changes",
        allowed_tools=["erp.purchase.write"],
        policy_refs=["procurement-write-policy"],
        model_profile="private-reviewer",
    )


def purchase_tool(patch: BusinessPatch | None) -> ToolContract:
    return ToolContract(
        tool_id="erp.purchase.write",
        name="ERP purchase write-back",
        input_schema={"patch_id": "string", "idempotency_key": "string"},
        risk_level=patch.risk_level if patch else "low",
        idempotency_required=True,
        audit_policy="write",
    )


def purchase_resource(task: TaskRun, patch: BusinessPatch | None) -> ResourceRef:
    return ResourceRef(
        system=patch.target_system if patch else "ERP",
        object_ref=patch.target_object if patch else "purchase_request:none",
        tenant_id=task.tenant_id,
        permission_tags=["procurement", task.tenant_id],
    )


def build_opa_input(
    task: TaskRun,
    patch: BusinessPatch | None,
    context: PolicyContext,
    *,
    agent: AgentDefinition | None = None,
    tool: ToolContract | None = None,
    resource: ResourceRef | None = None,
) -> dict:
    """拼出 Rego 的 input。主体、工具和资源与 evaluate_patch_policy 一致。"""
    chosen_agent = agent or purchase_agent()
    chosen_tool = tool or purchase_tool(patch)
    chosen_resource = resource or purchase_resource(task, patch)
    subject = Subject(
        subject_id=task.requester,
        subject_type="user",
        roles=list(context.user_roles),
        tenant_id=context.tenant_id,
    )
    return {
        "task": to_plain(task),
        "patch": to_plain(patch) if patch else None,
        "context": to_plain(context),
        "subject": to_plain(subject),
        "agent": to_plain(chosen_agent),
        "tool": to_plain(chosen_tool),
        "resource": to_plain(chosen_resource),
        "tenant_id": context.tenant_id,
    }


def evaluate_patch_policy(
    task: TaskRun,
    patch: BusinessPatch | None,
    context: PolicyContext,
    *,
    agent: AgentDefinition | None = None,
    tool: ToolContract | None = None,
    resource: ResourceRef | None = None,
) -> PolicyDecision:
    """授权结论只来自 OPA。Python 不重复实现拒绝和审批分支。"""
    document = build_opa_input(
        task,
        patch,
        context,
        agent=agent,
        tool=tool,
        resource=resource,
    )
    outcome = evaluate_document(document)
    return PolicyDecision(
        decision_id=new_id("policy"),
        decision=outcome["decision"],
        reason=outcome["reason"],
        approval_required=bool(outcome["approval_required"]),
        approver_role=outcome.get("approver_role"),
    )


def demo_task(tenant_id: str = "hy-equipment") -> TaskRun:
    return TaskRun(
        task_id="task_policy_demo",
        goal="govern ERP purchase write-back",
        requester="buyer_001",
        tenant_id=tenant_id,
    )


def demo_patch(
    *,
    risk_level: str = "high",
    evidence: bool = False,
    approval_required: bool = True,
    status: str = "draft",
    approval_token: str | None = None,
    target_system: TargetSystem = "ERP",
) -> BusinessPatch:
    refs = []
    if evidence:
        refs.append(
            EvidenceRef(
                evidence_id="ev_budget_demo",
                source="budget",
                summary="预算证据",
                permission_tags=["procurement", "hy-equipment"],
            )
        )
    return BusinessPatch(
        patch_id="patch_policy_demo",
        target_system=target_system,
        target_object="purchase_request:PR-2026-0504",
        operation="create",
        proposed_change={"action": "create_purchase_request"},
        evidence_refs=refs,
        risk_level=risk_level,
        idempotency_key="purchase:PR-2026-0504",
        approval_required=approval_required,
        status=status,
        approval_token=approval_token,
        created_by_agent="purchase-agent",
    )


def buyer_context(tenant_id: str = "hy-equipment") -> PolicyContext:
    return PolicyContext(
        user_roles=["buyer", "procurement_manager"],
        tenant_id=tenant_id,
        allowed_systems=["ERP"],
    )
