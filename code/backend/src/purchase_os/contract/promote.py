"""校验通过后，把外部补丁收成领域里的 BusinessPatch。"""

from __future__ import annotations

from typing import Any

from purchase_os.domain.models import BusinessPatch, EvidenceRef


def promote_business_patch(patch: dict[str, Any]) -> BusinessPatch:
    """结构门和语义门都通过之后，才生成状态为 draft 的业务补丁。

    外部契约用 source_type 区分库存、合同和预算。领域对象的 source 承接这个类型。
    """
    evidence_refs = [
        EvidenceRef(
            evidence_id=item["evidence_id"],
            source=item["source_type"],
            summary=item["summary"],
        )
        for item in patch["evidence_refs"]
    ]

    return BusinessPatch(
        patch_id=patch["patch_id"],
        target_system=patch["target_system"],
        target_object=patch["target_object"],
        operation=patch.get("operation") or "create",
        proposed_change=dict(patch["proposed_change"]),
        evidence_refs=evidence_refs,
        risk_level=patch["risk_level"],
        idempotency_key=patch["idempotency_key"],
        approval_required=patch["approval_required"],
    )
