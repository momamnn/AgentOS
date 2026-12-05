"""按 fixture 脚本模拟外部系统。长期 MCP 服务持有这个对象。"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from purchase_os.domain.models import (
    ApprovalResult,
    BusinessPatch,
    EvidenceRef,
    PurchaseRequest,
    WriteBackResult,
    new_id,
    to_plain,
)
from purchase_os.connectors.errors import ConnectorError
from purchase_os.identity import acting_user
from purchase_os.persistence.file_snapshot import claim_first_timeout, claim_write, save_feedback
from purchase_os.connectors.controls import ScenarioControls
from purchase_os.contract.master_data import material_supplier_bindings


FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
_script_user: ContextVar[str] = ContextVar("purchase_os_script_user", default="")


@contextmanager
def script_user(user_id: str | None):
    """把这次工具调用的用户绑到模拟返回序列上。每个用户各自往下取。"""
    from purchase_os.identity import acting_user

    token = _script_user.set(acting_user(user_id))
    try:
        yield
    finally:
        _script_user.reset(token)


def _load_script_items(name: str) -> list[dict]:
    """读取该方法的返回序列。文件不存在或格式不对时当作没有脚本。"""
    path = FIXTURE_DIR / f"{name}.json"
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = payload.get("responses") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


@dataclass(slots=True)
class InventoryRecord:
    material_id: str
    available: int
    reorder_point: int


@dataclass(slots=True)
class BudgetCheck:
    material_id: str
    unit_price: float
    budget_price: float
    over_budget: bool


@dataclass(slots=True)
class SupplierRisk:
    supplier_id: str
    score: int
    level: str


@dataclass(slots=True)
class ScriptedConnectorSuite:
    """按 fixtures 里的同名文件模拟外部系统。调用按顺序取下一条，取完后用原来的默认值。

    样例开关由每次调用传入，不记在这个长期对象上。
    """

    # 常驻进程里按幂等键记“已经超时过一次”，不同单据互不影响。
    _erp_timeout_keys: set[str] = field(default_factory=set)
    _work_order_timeout_keys: set[str] = field(default_factory=set)
    writes_by_key: dict[str, WriteBackResult] = field(default_factory=dict)
    feedback_by_work_order: dict[str, EvidenceRef] = field(default_factory=dict)
    _script_cursors: dict[str, int] = field(default_factory=dict)
    _script_lock: threading.Lock = field(default_factory=threading.Lock)

    def _take_script(self, name: str) -> dict | None:
        """取出该方法的下一条脚本。等待放在锁外面，避免挡住其他调用。"""
        user = _script_user.get().strip() or "admin"
        cursor_key = f"{user}:{name}"
        with self._script_lock:
            items = _load_script_items(name)
            index = self._script_cursors.get(cursor_key, 0)
            self._script_cursors[cursor_key] = index + 1
            item = items[index] if index < len(items) else None
        if item is None:
            return None
        try:
            delay_ms = float(item.get("delay_ms") or 0)
        except (TypeError, ValueError):
            delay_ms = 0
        if delay_ms > 0:
            time.sleep(delay_ms / 1000)
        return item

    def _script_parts(self, name: str) -> tuple[dict, dict | None]:
        """返回 (结果, 错误)。没有下一条时结果为空，调用方使用默认值。"""
        item = self._take_script(name)
        if not item:
            return {}, None
        error = item.get("error")
        result = item.get("result")
        return (
            result if isinstance(result, dict) else {},
            error if isinstance(error, dict) else None,
        )

    def _raise_script_error(self, error: dict | None) -> None:
        if not error:
            return
        raise ConnectorError(
            str(error.get("message") or "外部系统返回错误"),
            retryable=bool(error.get("retryable")),
            error_type=str(error.get("error_type") or "external_system_error"),
        )

    def query_inventory(
        self,
        request: PurchaseRequest,
        controls: ScenarioControls | None = None,
    ) -> InventoryRecord | dict:
        """库存来自 query_inventory.json。missing 为真时不返回可用量。"""
        active = controls or ScenarioControls()
        if active.missing_evidence:
            return {"material_id": request.material_id, "missing": True}
        script, error = self._script_parts("query_inventory")
        self._raise_script_error(error)
        if script.get("missing"):
            return {"material_id": request.material_id, "missing": True}
        available = script.get("available", 18)
        reorder_point = script.get("reorder_point", 50)
        return InventoryRecord(
            material_id=request.material_id,
            available=int(available),
            reorder_point=int(reorder_point),
        )

    def query_material_suppliers(self, request: dict | None = None) -> dict:
        """物料和供应商的绑定。脚本可替换整表，用完后回到主数据。"""
        payload = request or {}
        script, error = self._script_parts("query_material_suppliers")
        self._raise_script_error(error)
        raw_items = script.get("items")
        if not isinstance(raw_items, list):
            raw_items = material_supplier_bindings()
        items = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            material = str(item.get("material_id") or "").strip()
            supplier = str(item.get("supplier_id") or "").strip()
            if material and supplier:
                items.append(
                    {
                        "material_id": material,
                        "name": str(item.get("name") or "").strip(),
                        "supplier_id": supplier,
                        "supplier_name": str(item.get("supplier_name") or "").strip(),
                    }
                )
        return {"items": items, "tenant_id": str(payload.get("tenant_id") or "")}

    def retrieve_contract(self, request: PurchaseRequest) -> EvidenceRef:
        script, error = self._script_parts("retrieve_contract")
        self._raise_script_error(error)
        summary = script.get("summary") or (
            f"Supplier {request.supplier_id} has a framework contract for "
            f"{request.material_id}, but price variance requires review."
        )
        return EvidenceRef(
            evidence_id=str(script.get("evidence_id") or new_id("ev_contract")),
            source="contract_repository",
            summary=str(summary),
            permission_tags=["procurement", request.tenant_id],
            uri=str(script.get("uri") or f"contract://{request.supplier_id}/{request.material_id}"),
        )

    def check_budget(self, request: PurchaseRequest) -> BudgetCheck:
        script, error = self._script_parts("check_budget")
        self._raise_script_error(error)
        budget_price = float(script.get("budget_price", 100.0))
        if "over_budget" in script:
            over_budget = bool(script.get("over_budget"))
        else:
            over_budget = request.unit_price > budget_price
        return BudgetCheck(
            material_id=request.material_id,
            unit_price=request.unit_price,
            budget_price=budget_price,
            over_budget=over_budget,
        )

    def supplier_risk(self, request: PurchaseRequest) -> SupplierRisk:
        script, error = self._script_parts("supplier_risk")
        self._raise_script_error(error)
        return SupplierRisk(
            supplier_id=request.supplier_id,
            score=int(script.get("score", 72)),
            level=str(script.get("level") or "medium"),
        )

    def request_approval(
        self,
        patch: BusinessPatch,
        controls: ScenarioControls | None = None,
    ) -> ApprovalResult:
        active = controls or ScenarioControls()
        script, error = self._script_parts("request_approval")
        if active.reject_approval:
            rejected = True
        elif error:
            self._raise_script_error(error)
        elif "approved" in script:
            rejected = not bool(script.get("approved"))
        else:
            rejected = False
        return ApprovalResult(
            approval_id=str(script.get("approval_id") or new_id("oa")),
            approved=not rejected,
            approver=str(script.get("approver") or "procurement_manager"),
            reason=str(
                script.get("reason")
                or ("approved" if not rejected else "budget owner rejected")
            ),
        )

    def write_back_erp(
        self,
        patch: BusinessPatch,
        *,
        tenant_id: str | None = None,
        user_id: str | None = None,
        controls: ScenarioControls | None = None,
    ) -> WriteBackResult:
        active = controls or ScenarioControls()
        if patch.approval_required and not patch.approval_token:
            raise ConnectorError(
                "ERP write-back requires an approval token.",
                retryable=False,
                error_type="approval_missing",
            )
        script, script_error = self._script_parts("write_back_erp")
        if active.force_conflict:
            raise ConnectorError(
                "ERP purchase request conflicts with an existing order.",
                retryable=False,
                error_type="conflict",
            )
        key = patch.idempotency_key
        tenant = (tenant_id or "").strip() or "hy-equipment"
        user = acting_user(user_id)
        if active.fail_writeback_once and claim_first_timeout(tenant, "erp", key, user):
            self._erp_timeout_keys.add(f"{tenant}__{key}")
            raise ConnectorError(
                "ERP timed out while creating purchase request.",
                retryable=True,
                error_type="timeout",
            )
        self._raise_script_error(script_error)
        record = claim_write(
            {
                "write_id": new_id("erp_write"),
                "target_system": patch.target_system,
                "target_object": patch.target_object,
                "idempotency_key": patch.idempotency_key,
                "tenant_id": tenant,
                "user_id": user,
                "created": True,
                "message": str(script.get("message") or "purchase request created"),
            },
            "idempotent replay returned previous write",
        )
        result = WriteBackResult(
            write_id=record["write_id"],
            target_system=record["target_system"],
            target_object=record["target_object"],
            idempotency_key=record["idempotency_key"],
            created=bool(record["created"]),
            message=record["message"],
        )
        self.writes_by_key[patch.idempotency_key] = result
        return result

    def query_equipment_profile(self, equipment_id: str) -> EvidenceRef:
        script, error = self._script_parts("query_equipment_profile")
        self._raise_script_error(error)
        return EvidenceRef(
            evidence_id=str(script.get("evidence_id") or new_id("ev_equipment")),
            source="equipment_registry",
            summary=str(
                script.get("summary")
                or f"{equipment_id} is HY-CNC-900 in final assembly line A."
            ),
            permission_tags=["service", "hy-equipment"],
            uri=str(script.get("uri") or f"equipment://{equipment_id}"),
        )

    def retrieve_repair_history(self, equipment_id: str) -> EvidenceRef:
        script, error = self._script_parts("retrieve_repair_history")
        self._raise_script_error(error)
        return EvidenceRef(
            evidence_id=str(script.get("evidence_id") or new_id("ev_repair")),
            source="service_history",
            summary=str(
                script.get("summary")
                or f"{equipment_id} had two spindle cooling inspections in 90 days."
            ),
            permission_tags=["service", "hy-equipment"],
            uri=str(script.get("uri") or f"service-history://{equipment_id}"),
        )

    def query_spare_parts(self, equipment_id: str, fault_summary: str) -> list[str]:
        script, error = self._script_parts("query_spare_parts")
        self._raise_script_error(error)
        parts = script.get("parts")
        if isinstance(parts, list):
            return [str(item) for item in parts]
        if "spindle" in fault_summary.lower() or "shutdown" in fault_summary.lower():
            return ["SP-FAN-09", "SP-COOL-17"]
        return ["SP-GEN-01"]

    def create_work_order(
        self,
        patch: BusinessPatch,
        *,
        tenant_id: str | None = None,
        user_id: str | None = None,
        controls: ScenarioControls | None = None,
    ) -> WriteBackResult:
        active = controls or ScenarioControls()
        if patch.approval_required and not patch.approval_token:
            raise ConnectorError(
                "Work order creation requires an approval token.",
                retryable=False,
                error_type="approval_missing",
            )
        script, script_error = self._script_parts("create_work_order")
        if active.force_work_order_failure:
            raise ConnectorError(
                "CRM work order service rejected the write.",
                retryable=False,
                error_type="external_system_error",
            )
        key = patch.idempotency_key
        tenant = (tenant_id or "").strip() or "hy-equipment"
        user = acting_user(user_id)
        # 一次性超时按补丁号记：同一张工单补丁重试时不再超时，新一次运行重新计一次。
        timeout_key = f"{key}|{patch.patch_id}" if patch.patch_id else key
        if active.fail_work_order_once and claim_first_timeout(
            tenant, "work_order", timeout_key, user
        ):
            self._work_order_timeout_keys.add(f"{tenant}__{key}")
            raise ConnectorError(
                "CRM work order service timed out.",
                retryable=True,
                error_type="timeout",
            )
        self._raise_script_error(script_error)
        record = claim_write(
            {
                "write_id": new_id("crm_write"),
                "target_system": "CRM",
                "target_object": patch.target_object,
                "idempotency_key": patch.idempotency_key,
                "tenant_id": tenant,
                "user_id": user,
                "created": True,
                "message": str(script.get("message") or "work order created"),
            },
            "idempotent replay returned previous work order",
        )
        result = WriteBackResult(
            write_id=record["write_id"],
            target_system=record["target_system"],
            target_object=record["target_object"],
            idempotency_key=record["idempotency_key"],
            created=bool(record["created"]),
            message=record["message"],
        )
        self.writes_by_key[patch.idempotency_key] = result
        return result

    def record_field_feedback(
        self,
        work_order_id: str,
        feedback: str,
        *,
        tenant_id: str | None = None,
        user_id: str | None = None,
    ) -> EvidenceRef:
        tenant = (tenant_id or "").strip() or "hy-equipment"
        user = acting_user(user_id)
        script, error = self._script_parts("record_field_feedback")
        self._raise_script_error(error)
        evidence = EvidenceRef(
            evidence_id=str(script.get("evidence_id") or new_id("ev_feedback")),
            source="field_service_app",
            summary=str(script.get("summary") or feedback),
            permission_tags=["service", tenant],
            uri=str(script.get("uri") or f"feedback://{work_order_id}"),
        )
        self.feedback_by_work_order[f"{tenant}__{work_order_id}"] = evidence
        save_feedback(tenant, work_order_id, to_plain(evidence), user)
        return evidence
