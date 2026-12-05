"""采购补丁的结构校验和业务语义校验。规则由宿主执行，不交给模型。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from purchase_os.contract.master_data import material_supplier_bindings


# 顶层允许出现的字段。审批令牌不属于这份外部契约。
ALLOWED_TOP_LEVEL = {
    "patch_id",
    "task_id",
    "title",
    "target_system",
    "target_object",
    "operation",
    "proposed_change",
    "evidence_refs",
    "risk_level",
    "approval_required",
    "idempotency_key",
    "status",
    "summary",
    "metadata",
    "schema_version",
}
REQUIRED_TOP_LEVEL = {
    "patch_id",
    "target_system",
    "target_object",
    "operation",
    "proposed_change",
    "evidence_refs",
    "risk_level",
    "approval_required",
    "idempotency_key",
}
ALLOWED_OPERATION = {"create", "update", "close"}
ALLOWED_RISK = {"low", "medium", "high"}


@dataclass(frozen=True)
class SemanticIssue:
    code: str
    field: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "field": self.field}


def stable_idempotency_key(prefix: str, *parts: str) -> str:
    """用前缀和业务字段生成稳定的幂等键。"""
    payload = "|".join([prefix, *parts])
    return f"{prefix}:{hashlib.sha256(payload.encode()).hexdigest()[:16]}"


def validate_patch_shape(patch: dict[str, Any]) -> list[dict[str, Any]]:
    """检查补丁结构。收集全部错误后一次返回。"""
    errors: list[dict[str, Any]] = []
    for key in sorted(REQUIRED_TOP_LEVEL - patch.keys()):
        errors.append({"loc": [key], "type": "missing"})
    for key in sorted(set(patch) - ALLOWED_TOP_LEVEL):
        errors.append({"loc": [key], "type": "extra_forbidden"})
    if patch.get("operation") not in ALLOWED_OPERATION:
        errors.append({"loc": ["operation"], "type": "enum"})
    if patch.get("risk_level") not in ALLOWED_RISK:
        errors.append({"loc": ["risk_level"], "type": "enum"})
    change = patch.get("proposed_change")
    if not isinstance(change, dict):
        errors.append({"loc": ["proposed_change"], "type": "dict_type"})
    else:
        if int(change.get("quantity", 0) or 0) <= 0:
            errors.append({"loc": ["proposed_change", "quantity"], "type": "greater_than"})
        if not change.get("material_id"):
            errors.append({"loc": ["proposed_change", "material_id"], "type": "missing"})
        if not change.get("supplier_id"):
            errors.append({"loc": ["proposed_change", "supplier_id"], "type": "missing"})
    evidence = patch.get("evidence_refs")
    if "evidence_refs" in patch and not isinstance(evidence, list):
        errors.append({"loc": ["evidence_refs"], "type": "list_type"})
    if len(str(patch.get("idempotency_key", ""))) < 8:
        errors.append({"loc": ["idempotency_key"], "type": "string_too_short"})
    return errors


def _bound_material(material_id: Any) -> bool:
    """物料编码是否在绑定表里。"""
    return any(item.get("material_id") == material_id for item in material_supplier_bindings())


def _bound_supplier(material_id: Any, supplier_id: Any) -> bool:
    """供应商是否与该物料绑在一起。未绑定的物料不在这里重复报。"""
    if not _bound_material(material_id):
        return True
    return any(
        item.get("material_id") == material_id and item.get("supplier_id") == supplier_id
        for item in material_supplier_bindings()
    )


def validate_business_semantics(patch: dict[str, Any]) -> list[SemanticIssue]:
    """只接受绑定表里的物料和供应商。证据由后续查询填充，此处不检查条目内容。"""
    change = patch.get("proposed_change", {})
    material_id = change.get("material_id")
    supplier_id = change.get("supplier_id")
    quantity = int(change.get("quantity", 0) or 0)
    unit_price = float(change.get("unit_price", 0) or 0)
    issues: list[SemanticIssue] = []
    if not _bound_material(material_id):
        issues.append(SemanticIssue("material_not_found", "proposed_change.material_id"))
    if not _bound_supplier(material_id, supplier_id):
        issues.append(SemanticIssue("supplier_not_found", "proposed_change.supplier_id"))
    if quantity > 100:
        issues.append(SemanticIssue("quantity_exceeds_historical_max", "proposed_change.quantity"))
    if quantity * unit_price > 30000:
        issues.append(SemanticIssue("budget_exceeded", "proposed_change"))
    return issues


def build_validation_result(patch: dict[str, Any]) -> dict[str, Any]:
    """先结构、后语义。结构失败时不再做语义检查。"""
    shape_errors = validate_patch_shape(patch)
    if shape_errors:
        return {
            "status": "invalid",
            "patch_id": patch.get("patch_id"),
            "errors": shape_errors,
        }
    issues = validate_business_semantics(patch)
    return {
        "status": "semantic_invalid" if issues else "semantic_valid",
        "patch_id": patch["patch_id"],
        "issues": [issue.as_dict() for issue in issues],
    }
