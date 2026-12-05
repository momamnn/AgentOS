"""不启动 MCP 时使用的进程内外部系统桩。一轮编排持有一个对象。"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import uuid4

from purchase_os.connectors.errors import ConnectorError
from purchase_os.contract.master_data import material_supplier_bindings
from purchase_os.persistence.file_snapshot import claim_write
from purchase_os.connectors.controls import ScenarioControls


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


def _write_tenant(patch: dict, tenant_id: str | None) -> str:
    """幂等账使用调用方租户。补丁上带了租户时也可采用。"""
    return str(tenant_id or patch.get("tenant_id") or "").strip()


def _memory_key(tenant: str, idempotency_key: str) -> str:
    return f"{tenant}::{idempotency_key}" if tenant else idempotency_key


@dataclass(slots=True)
class LocalConnectorSuite:
    """进程内桩。数字只生成证据，不决定流程图走向。

    样例开关放在 controls 里。这个对象只服务一轮编排。
    """

    controls: ScenarioControls = field(default_factory=ScenarioControls)
    _failed_once: bool = False
    _work_order_failed_once: bool = False
    writes_by_key: dict[str, dict] = field(default_factory=dict)
    existing_orders: dict[str, dict] = field(default_factory=dict)
    feedback_by_work_order: dict[str, dict] = field(default_factory=dict)

    def query_inventory(self, request: dict, controls: ScenarioControls | None = None) -> dict:
        active = controls or self.controls
        if active.missing_evidence:
            return {
                "material_id": request["material_id"],
                "missing": True,
            }
        return {
            "material_id": request["material_id"],
            "available": 18,
            "reorder_point": 50,
        }

    def query_material_suppliers(self, request: dict | None = None) -> dict:
        """返回已绑定的物料编码和供应商。不按单笔申请过滤。"""
        payload = request or {}
        return {
            "items": [dict(item) for item in material_supplier_bindings()],
            "tenant_id": str(payload.get("tenant_id") or ""),
        }

    def retrieve_contract(self, request: dict) -> dict:
        supplier_id = request["supplier_id"]
        material_id = request["material_id"]
        return {
            "evidence_id": new_id("ev_contract"),
            "source": "contract_repository",
            "summary": (
                f"Supplier {supplier_id} has a framework contract for "
                f"{material_id}, but price variance requires review."
            ),
            "permission_tags": ["procurement", request["tenant_id"]],
            "uri": f"contract://{supplier_id}/{material_id}",
        }

    def check_budget(self, request: dict) -> dict:
        budget_price = 100.0
        return {
            "material_id": request["material_id"],
            "unit_price": request["unit_price"],
            "budget_price": budget_price,
            "over_budget": request["unit_price"] > budget_price,
        }

    def supplier_risk(self, request: dict) -> dict:
        return {
            "supplier_id": request["supplier_id"],
            "score": 72,
            "level": "medium",
        }

    def search_documents(self, query: str, permission_tags: list[str]) -> list[dict]:
        """进程内检索文稿。返回形态与 MCP 的 citations 一致，没有命中时为空列表。"""
        from purchase_os.rag.corpus import sample_equipment_chunks
        from purchase_os.rag.retrieve import retrieve_allowed_chunks

        tags = [str(item).strip() for item in permission_tags if str(item).strip()]
        text = str(query or "").strip()
        if not tags or not text:
            return []
        return retrieve_allowed_chunks(sample_equipment_chunks(), text, tags)

    def request_approval(self, patch: dict, controls: ScenarioControls | None = None) -> dict:
        active = controls or self.controls
        approved = not active.reject_approval
        return {
            "approval_id": new_id("oa"),
            "approved": approved,
            "approver": "procurement_manager",
            "reason": "approved" if approved else "budget owner rejected",
        }

    def write_back_erp(
        self,
        patch: dict,
        controls: ScenarioControls | None = None,
        tenant_id: str | None = None,
    ) -> dict:
        active = controls or self.controls
        if patch["approval_required"] and not patch.get("approval_token"):
            raise ConnectorError(
                "ERP write-back requires an approval token.",
                retryable=False,
                error_type="approval_missing",
            )
        idempotency_key = patch["idempotency_key"]
        tenant = _write_tenant(patch, tenant_id)
        if active.force_conflict or idempotency_key in self.existing_orders:
            raise ConnectorError(
                "ERP purchase request conflicts with an existing order.",
                retryable=False,
                error_type="conflict",
            )
        if active.fail_writeback_once and not self._failed_once:
            self._failed_once = True
            raise ConnectorError(
                "ERP timed out while creating purchase request.",
                retryable=True,
                error_type="timeout",
            )
        previous = claim_write(
            {
                "write_id": new_id("erp_write"),
                "target_system": patch["target_system"],
                "target_object": patch["target_object"],
                "idempotency_key": idempotency_key,
                "tenant_id": tenant,
                "created": True,
                "message": "purchase request created",
            },
            "idempotent replay returned previous write",
        )
        self.writes_by_key[_memory_key(tenant, idempotency_key)] = previous
        return previous

    def query_equipment_profile(self, equipment_id: str) -> dict:
        """设备档案。供设备工单取证，不参与采购路由。"""
        return {
            "evidence_id": new_id("ev_equipment"),
            "source": "equipment_registry",
            "summary": f"{equipment_id} is HY-CNC-900 in final assembly line A.",
            "permission_tags": ["service", "hy-equipment"],
            "uri": f"equipment://{equipment_id}",
        }

    def retrieve_repair_history(self, equipment_id: str) -> dict:
        """近期维修记录。"""
        return {
            "evidence_id": new_id("ev_repair"),
            "source": "service_history",
            "summary": f"{equipment_id} had two spindle cooling inspections in 90 days.",
            "permission_tags": ["service", "hy-equipment"],
            "uri": f"service-history://{equipment_id}",
        }

    def query_spare_parts(self, fault_summary: str) -> list[str]:
        """按诊断摘要给出备件。主轴或停机故障返回冷却相关备件。"""
        text = fault_summary.lower()
        if "spindle" in text or "shutdown" in text:
            return ["SP-FAN-09", "SP-COOL-17"]
        return ["SP-GEN-01"]

    def create_work_order(
        self,
        patch: dict,
        controls: ScenarioControls | None = None,
        tenant_id: str | None = None,
    ) -> dict:
        """创建 CRM 工单。超时只失败一次，同一幂等键再次调用返回原工单。"""
        active = controls or self.controls
        if patch["approval_required"] and not patch.get("approval_token"):
            raise ConnectorError(
                "Work order creation requires an approval token.",
                retryable=False,
                error_type="approval_missing",
            )
        if active.force_work_order_failure:
            raise ConnectorError(
                "CRM work order service rejected the write.",
                retryable=False,
                error_type="external_system_error",
            )
        if active.fail_work_order_once and not self._work_order_failed_once:
            self._work_order_failed_once = True
            raise ConnectorError(
                "CRM work order service timed out.",
                retryable=True,
                error_type="timeout",
            )
        idempotency_key = patch["idempotency_key"]
        tenant = _write_tenant(patch, tenant_id)
        previous = claim_write(
            {
                "write_id": new_id("crm_write"),
                "target_system": patch["target_system"],
                "target_object": patch["target_object"],
                "idempotency_key": idempotency_key,
                "tenant_id": tenant,
                "created": True,
                "message": "work order created",
            },
            "idempotent replay returned previous work order",
        )
        self.writes_by_key[_memory_key(tenant, idempotency_key)] = previous
        return previous

    def record_field_feedback(self, work_order_id: str, feedback: str) -> dict:
        """把现场反馈收成证据，并挂到工单号上。"""
        evidence = {
            "evidence_id": new_id("ev_feedback"),
            "source": "field_service_app",
            "summary": feedback,
            "permission_tags": ["service", "hy-equipment"],
            "uri": f"feedback://{work_order_id}",
        }
        self.feedback_by_work_order[work_order_id] = evidence
        return evidence
