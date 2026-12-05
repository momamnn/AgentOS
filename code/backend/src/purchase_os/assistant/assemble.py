"""把已确认槽位收成采购启动 JSON。风险由单价决定，不读取模型。"""

from __future__ import annotations

from purchase_os.contract.contracts import build_validation_result
from purchase_os.contract.risk import risk_level
from purchase_os.contract.purchase import purchase_start

from purchase_os.assistant.identity import AssistantIdentity
from purchase_os.assistant.slots import Slots


def risk_for_price(unit_price: float) -> tuple[str, bool]:
    """单价高于阈值记为高风险并要求审批。阈值只在 procurement/risk.py 一处。"""
    level = risk_level(unit_price)
    return level, level == "high"


def confirm_card(slots: Slots) -> dict[str, object]:
    """确认卡只展示宿主已经接受的数字。"""
    price = float(slots.unit_price or 0)
    _level, approval = risk_for_price(price)
    risk_text = (
        "高风险，提交采购后需要审批"
        if approval
        else "中风险，提交采购后不因单价单独审批"
    )
    return {
        "material_id": slots.material_id,
        "supplier_id": slots.supplier_id,
        "quantity": slots.quantity,
        "unit_price": price,
        "risk_text": risk_text,
    }


def assemble_purchase(
    slots: Slots,
    identity: AssistantIdentity,
    *,
    business_request_id: str,
    patch_id: str,
) -> dict[str, object]:
    """组装 request、policy、patch，并先过现有契约。"""
    if not identity.allows_erp_purchase():
        raise PermissionError("无权发起 ERP 采购")
    if slots.missing():
        raise ValueError("采购四项尚未收齐")
    price = float(slots.unit_price or 0)
    level, approval = risk_for_price(price)
    material = str(slots.material_id)
    supplier = str(slots.supplier_id)
    quantity = int(slots.quantity or 0)
    body = {
        "request": {
            "request_id": business_request_id,
            "material_id": material,
            "supplier_id": supplier,
            "quantity": quantity,
            "unit_price": price,
            "tenant_id": identity.tenant_id,
            "requester": identity.user_id,
        },
        "policy": {
            "user_roles": identity.policy_roles(),
            "tenant_id": identity.tenant_id,
            "allowed_systems": list(identity.allowed_systems),
        },
        "patch": {
            "patch_id": patch_id,
            "target_system": "ERP",
            "target_object": "purchase_request",
            "operation": "create",
            "proposed_change": {
                "material_id": material,
                "supplier_id": supplier,
                "quantity": quantity,
                "unit_price": price,
                "budget_owner": "procurement_manager",
            },
            "evidence_refs": [],
            "risk_level": level,
            "approval_required": approval,
            "idempotency_key": f"purchase:{business_request_id}:{material}",
        },
    }
    purchase_start(body)
    validation = build_validation_result(body["patch"])
    if validation["status"] != "semantic_valid":
        raise ValueError("采购补丁未通过契约校验")
    return body
