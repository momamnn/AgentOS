"""把诊断结果收成 CRM 工单补丁。"""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import uuid4


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


def stable_idempotency_key(prefix: str, *parts: str) -> str:
    """同一设备和同一故障摘要始终得到同一个幂等键。"""
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
    return f"{prefix}:{digest}"


def draft_work_order_patch(
    equipment_id: str,
    fault_summary: str,
    evidence_refs: list[dict[str, Any]],
    spare_parts: list[str],
    user_id: str,
) -> dict[str, Any]:
    """工单固定为中风险，并且必须经过服务经理确认。工单号在这里生成。"""
    from purchase_os.numbers import allocate_document_number

    work_order_id = allocate_document_number("WO", user_id)
    return {
        "patch_id": _new_id("patch_work_order"),
        "work_order_id": work_order_id,
        "target_system": "CRM",
        "target_object": f"work_order:{equipment_id}",
        "operation": "create",
        "proposed_change": {
            "action": "create_work_order",
            "work_order_id": work_order_id,
            "equipment_id": equipment_id,
            "fault_summary": fault_summary,
            "recommended_team": "field_service",
            "spare_parts": list(spare_parts),
        },
        "evidence_refs": evidence_refs,
        "risk_level": "medium",
        "idempotency_key": stable_idempotency_key(
            "work-order",
            equipment_id,
            fault_summary,
        ),
        "approval_required": True,
        "approval_id": None,
        "approval_token": None,
        "created_by_agent": "operations-agent",
        "status": "draft",
    }
