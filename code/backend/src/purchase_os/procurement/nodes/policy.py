"""Draft the business patch and evaluate the control-plane policy."""

from __future__ import annotations

from typing import Any

from purchase_os.procurement.flow import (
    ROUTE_APPROVAL,
    ROUTE_BLOCKED,
    ROUTE_WRITE,
    _audit,
    _checkpoint,
    _set_patch,
    _set_task,
    _trace,
    new_id,
)
from purchase_os.procurement.policy import evaluate_patch_policy
from purchase_os.contract.risk import risk_level as unit_price_risk_level

from .evidence import _missing_evidence_sources


async def draft_business_patch(data: Any) -> None:
    """证据已齐才起草补丁。单价高于 100 记为高风险并要求审批。"""
    evidence_refs = data.get_state("evidence_refs") or []
    if _missing_evidence_sources(evidence_refs):
        raise RuntimeError("没有证据不得生成变更单")
    request = data.get_state("request")
    await _checkpoint(data, "draft_business_patch", "Drafted governed BusinessPatch")
    task = data.get_state("task")
    incoming_patch = data.get_state("incoming_patch", None)
    if isinstance(incoming_patch, dict):
        # 沿用契约补丁的编号、幂等键和风险，不按单价再判一次。
        patch = {
            "patch_id": incoming_patch["patch_id"],
            "target_system": incoming_patch["target_system"],
            "target_object": incoming_patch["target_object"],
            "operation": incoming_patch.get("operation") or "create",
            "proposed_change": dict(incoming_patch["proposed_change"]),
            "evidence_refs": evidence_refs,
            "risk_level": incoming_patch["risk_level"],
            "idempotency_key": incoming_patch["idempotency_key"],
            "approval_required": bool(incoming_patch["approval_required"]),
            "approval_id": incoming_patch.get("approval_id"),
            "approval_token": incoming_patch.get("approval_token"),
            "created_by_agent": incoming_patch.get("created_by_agent") or "purchase-agent",
            "status": "draft",
        }
    else:
        risk_level = unit_price_risk_level(request["unit_price"])
        patch = {
            "patch_id": new_id("patch"),
            "target_system": "ERP",
            "target_object": f"purchase_request:{request['request_id']}",
            "operation": "create",
            "proposed_change": {
                "material_id": request["material_id"],
                "supplier_id": request["supplier_id"],
                "quantity": request["quantity"],
                "unit_price": request["unit_price"],
                "action": "create_purchase_request",
            },
            "evidence_refs": evidence_refs,
            "risk_level": risk_level,
            "idempotency_key": f"purchase:{request['request_id']}:{request['material_id']}",
            "approval_required": risk_level == "high",
            "approval_id": None,
            "approval_token": None,
            "created_by_agent": "purchase-agent",
            "status": "draft",
        }
    await data.async_set_state("business_patch", patch, emit=False)
    await _set_task(data, patch_id=patch["patch_id"])
    await data.async_append_state(
        "cost_tags",
        {
            "task_id": task["task_id"],
            "tenant_id": task["tenant_id"],
            "scenario": "purchase_exception",
            "model_profile": "policy-summary-model",
            "model_cost": 0.02,
        },
        emit=False,
    )
    await _trace(data, "draft_business_patch", "ok")
    await _audit(data, "draft_business_patch", patch["patch_id"], "draft")

async def policy_check(data: Any) -> None:
    """宿主策略给出唯一出口，再发出对应的编排事件。"""
    await _checkpoint(data, "policy_check", "Evaluated control-plane policy")
    task = data.get_state("task")
    patch = data.get_state("business_patch")
    context = data.get_state("policy_context")
    # 未注入时仍走宿主策略。集成采购在回写前注入 OPA，作为唯一授权。
    evaluator = data.get_resource("policy", None)
    if evaluator is None:
        decision = evaluate_patch_policy(task, patch, context)
    else:
        decision = evaluator(task, patch, context)
    await data.async_set_state("policy_decision", decision, emit=False)
    if decision["decision"] == "deny":
        await _set_task(data, status="denied")
        await _set_patch(data, status="failed")
        await data.async_set_state("block_reason", decision["reason"], emit=False)
        route = ROUTE_BLOCKED
    elif decision["decision"] == "approval_required":
        await _set_task(data, status="waiting_approval")
        await _set_patch(data, status="approval_required")
        route = ROUTE_APPROVAL
    else:
        await _set_patch(data, status="approved")
        route = ROUTE_WRITE
    await _trace(data, "policy_check", decision["decision"])
    await _audit(data, "policy_check", patch["patch_id"], decision["decision"])
    await data.async_emit(route, decision)
