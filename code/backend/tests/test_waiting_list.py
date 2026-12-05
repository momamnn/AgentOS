"""左栏列表：等待现场和已处理任务都要带一句原因。"""

from __future__ import annotations

import asyncio
import sys
from contextlib import contextmanager
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.application.queries import _purchase_facts, _work_order_facts, list_waiting  # noqa: E402
from purchase_os.persistence.assistant_store import STORE  # noqa: E402
from purchase_os.persistence.file_snapshot import FileSnapshotStore  # noqa: E402
from purchase_os.persistence.repositories import Repositories, set_repositories  # noqa: E402
from purchase_os.tasks.adapters import TasksAdapter  # noqa: E402
from purchase_os.tasks.api import accept_job, list_jobs, record_outcome  # noqa: E402


class _StoreStub:
    """替掉文件现场，只返回给定的等待现场。"""

    def __init__(self, items: list[dict]) -> None:
        self._items = items

    def list_waiting(self, user_id=None, tenant_id=None) -> list[dict]:
        del user_id, tenant_id
        return [dict(item) for item in self._items]


@contextmanager
def _using(database: str, store):
    set_repositories(Repositories(tasks=TasksAdapter(database), snapshots=store, assistant=STORE))
    try:
        yield
    finally:
        set_repositories(None)


def _job(database: str, *, status: str, reason: str | None, key: str) -> dict:
    job = accept_job(
        database,
        kind="purchase",
        material="MOTOR-42",
        idempotency_key=key,
        user_id="admin",
        body={"request": {"material_id": "MOTOR-42"}, "policy": {}, "patch": {}},
    )
    record_outcome(database, job["task_id"], "MOTOR-42", status, reason=reason)
    return job


class WaitingListTests(unittest.TestCase):
    def test_list_jobs_carries_reason(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            _job(database, status="blocked", reason="信息不足，需补充后重提", key="wait-1")
            rows = list_jobs(database)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "blocked")
        self.assertEqual(rows[0]["reason"], "信息不足，需补充后重提")

    def test_processed_task_keeps_reason_in_the_list(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            _job(
                database,
                status="denied",
                reason="目标系统 ERP 不在授权范围内",
                key="wait-2",
            )
            with _using(database, _StoreStub([])):
                listed = list_waiting("admin", None)["items"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["status"], "denied")
        self.assertEqual(
            listed[0]["reason"], "目标系统 ERP 不在授权范围内"
        )
        self.assertGreaterEqual(listed[0]["seq"], 1, "已处理流程带任务库里的提交顺序")

    def test_waiting_record_takes_reason_from_the_task_row(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            job = _job(
                database,
                status="waiting_evidence",
                reason="缺证：erp_inventory",
                key="wait-3",
            )
            record = {
                "kind": "purchase",
                "task_id": job["task_id"],
                "interrupt_type": "evidence",
                "missing_evidence_sources": ["erp_inventory"],
                "user_id": "admin",
            }
            with _using(database, _StoreStub([record])):
                listed = list_waiting("admin", None)["items"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["reason"], "缺证：erp_inventory")
        self.assertGreaterEqual(listed[0]["seq"], 1, "等待中的流程也带提交顺序")

    def test_waiting_list_adds_purchase_facts_from_snapshot(self) -> None:
        run_id = "run-facts-1"
        store = FileSnapshotStore()
        asyncio.run(
            store.put_snapshot(
                run_id,
                {
                    "runtime_data": {
                        "task": {"task_id": "task-facts-1"},
                        "request": {
                            "request_id": "PR-FACTS-1",
                            "supplier_id": "SUP-ACME",
                            "quantity": 10,
                            "unit_price": 2850.0,
                        },
                        "evidence_refs": [
                            {"source": "erp_inventory", "summary": "MOTOR-42 available=18"},
                            {"source": "contract_repository", "summary": "框架合同有效"},
                            {"source": "document_platform", "summary": "长" * 400},
                        ],
                        "evidence_summary": {
                            "called": True,
                            "source": "model",
                            "alias": "high",
                            "profile": "profile-high-v1",
                            "route_status": "allowed",
                            "estimated_cost": 0.02,
                            "actual_cost": 0.0003,
                            "prompt_tokens": 100,
                            "completion_tokens": 20,
                        },
                        "cost_tags": [
                            {
                                "scenario": "purchase_evidence_summary",
                                "model_profile": "profile-high-v1",
                                "model_cost": 0.0244,
                                "actual_cost": 0.0244,
                                "called": True,
                            },
                            {
                                "scenario": "purchase_exception",
                                "model_profile": "policy-summary-model",
                                "model_cost": 0.02,
                            },
                        ],
                        "policy_decision": {
                            "decision": "approval_required",
                            "reason": "高风险采购写回，需要采购经理审批",
                            "approver_role": "procurement_manager",
                            "decision_id": "policy_demo_1",
                        },
                        "approval_requests": [
                            {
                                "approval_request_id": "approval_req:patch-1",
                                "patch_id": "patch-1",
                                "requester": "admin",
                                "approver_role": "procurement_manager",
                                "status": "requested",
                                "reason": "",
                                "approval_token": None,
                                "requested_at": 100.0,
                                "decided_at": None,
                                "decided_by": None,
                            }
                        ],
                        "trace_id": "bd4b68297b9788deb098a1adaf7885d8",
                        "checkpoints": [
                            {
                                "step": "draft_business_patch",
                                "state_summary": "Drafted governed BusinessPatch",
                                "timestamp": 10.0,
                            },
                            {
                                "step": "policy_check",
                                "state_summary": "Evaluated control-plane policy",
                                "timestamp": 11.0,
                            },
                        ],
                    }
                },
            )
        )
        record = {
            "kind": "purchase",
            "run_id": run_id,
            "task_id": "task-facts-1",
            "interrupt_type": "approval",
            "user_id": "admin",
            "tenant_id": "hy-equipment",
        }
        store.write_waiting("facts-1", record)
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            with _using(database, store):
                items = list_waiting(None, None)["items"]
        listed = [item for item in items if item.get("task_id") == "task-facts-1"]
        self.assertEqual(len(listed), 1)
        item = listed[0]
        self.assertEqual(item["supplier_id"], "SUP-ACME")
        self.assertEqual(item["quantity"], 10)
        self.assertEqual(item["unit_price"], 2850.0)
        self.assertEqual(item["amount"], 28500.0)
        self.assertEqual(item["request_id"], "PR-FACTS-1")
        self.assertEqual(
            [entry["source"] for entry in item["evidence"]],
            ["erp_inventory", "contract_repository", "document_platform"],
        )
        self.assertEqual(len(item["evidence"][-1]["summary"]), 400, "长摘要在接口层不截断")
        self.assertEqual(item["llm"]["alias"], "high")
        self.assertEqual(item["llm"]["actual_cost"], 0.0003)
        self.assertEqual(item["llm"]["route_status"], "allowed")
        self.assertEqual(item["cost"]["total"], 0.0444)
        self.assertEqual(item["cost"]["count"], 2)
        self.assertEqual(item["cost"]["items"][0]["estimated"], False)
        self.assertEqual(item["cost"]["items"][1]["estimated"], True)
        self.assertEqual(item["policy"]["decision"], "approval_required")
        self.assertEqual(item["policy"]["approver_role"], "procurement_manager")
        self.assertEqual(item["policy"]["decision_id"], "policy_demo_1")
        self.assertEqual(item["approval"]["status"], "requested")
        self.assertEqual(item["approval"]["approver_role"], "procurement_manager")
        self.assertEqual(item["approval"]["requested_at"], 100.0)
        self.assertEqual(item["approval"]["decided_at"], None)
        self.assertEqual(item["trace_id"], "bd4b68297b9788deb098a1adaf7885d8")
        self.assertEqual(
            [entry["step"] for entry in item["checkpoints"]],
            ["draft_business_patch", "policy_check"],
        )
        self.assertEqual(item["checkpoints"][0]["timestamp"], 10.0)

    def test_work_order_facts_carry_approval_and_trace(self) -> None:
        snapshot = {
            "runtime_data": {
                "work_order_patch": {
                    "proposed_change": {
                        "work_order_id": "WO-1",
                        "equipment_id": "EQ-1001",
                        "fault_summary": "主轴冷却风扇故障",
                        "spare_parts": ["SP-FAN-09"],
                    }
                },
                "evidence_refs": [{"source": "equipment_registry", "summary": "设备档案"}],
                "diagnosis_summary": "模型诊断：主轴冷却风扇异常",
                "diagnosis": {
                    "called": True,
                    "source": "model",
                    "alias": "small-cost-guard",
                    "profile": "profile-small-cost-guard-v1",
                    "route_status": "allowed",
                    "estimated_cost": 0.02,
                    "actual_cost": 0.0012,
                },
                "cost_tags": [
                    {
                        "scenario": "work_order_diagnosis",
                        "model_profile": "profile-small-cost-guard-v1",
                        "model_cost": 0.0012,
                        "actual_cost": 0.0012,
                        "called": True,
                    }
                ],
                "trace_id": "trace-1",
                "trace": [
                    {"node": "classify_fault", "status": "ok", "timestamp": 10.0},
                    {"node": "human_confirm", "status": "waiting_approval", "timestamp": 20.0},
                ],
            }
        }
        stored = {
            "approval": {
                "status": "approved",
                "approver_role": "service_manager",
                "requested_at": 20.0,
                "decided_at": 30.0,
                "decided_by": "rd",
                "reason": "同意",
            },
            "writeback": {"write_id": "w-1", "created": True, "written_at": 40.0, "attempts": 1},
        }
        facts = _work_order_facts(
            snapshot,
            {"kind": "work_order", "interrupt_type": None},
            stored,
        )
        self.assertEqual(facts["work_order_id"], "WO-1")
        self.assertEqual(facts["equipment_id"], "EQ-1001")
        self.assertEqual(facts["spare_parts"], ["SP-FAN-09"])
        self.assertEqual(facts["evidence"][0]["source"], "equipment_registry")
        self.assertEqual(facts["trace_id"], "trace-1")
        self.assertEqual(
            [entry["step"] for entry in facts["checkpoints"]],
            ["classify_fault", "human_confirm"],
        )
        self.assertEqual(facts["checkpoints"][1]["timestamp"], 20.0)
        self.assertEqual(facts["approval"]["decided_by"], "rd")
        self.assertEqual(facts["writeback"]["written_at"], 40.0)
        self.assertEqual(facts["diagnosis_summary"], "模型诊断：主轴冷却风扇异常")
        self.assertEqual(facts["llm"]["alias"], "small-cost-guard")
        self.assertEqual(facts["cost"]["total"], 0.0012)

    def test_sidecar_facts_override_snapshot_for_processed_tasks(self) -> None:
        snapshot = {
            "runtime_data": {
                "request": {
                    "request_id": "PR-FACTS-2",
                    "supplier_id": "SUP-ACME",
                    "quantity": 4,
                    "unit_price": 50.0,
                },
                "evidence_refs": [],
                "approval_requests": [{"status": "requested", "requested_at": 10.0}],
            }
        }
        stored = {
            "approval": {
                "status": "approved",
                "approver_role": "procurement_manager",
                "requested_at": 10.0,
                "decided_at": 20.0,
                "decided_by": "rd",
                "reason": "同意",
            },
            "writeback": {"write_id": "w-2", "created": True, "written_at": 30.0, "attempts": 1},
            "policy": {"decision": "approval_required", "decision_id": "p-2"},
        }
        facts = _purchase_facts(
            snapshot,
            {"kind": "purchase", "interrupt_type": None},
            stored,
        )
        self.assertEqual(facts["approval"]["status"], "approved")
        self.assertEqual(facts["approval"]["decided_by"], "rd")
        self.assertEqual(facts["writeback"]["written_at"], 30.0)
        self.assertEqual(facts["policy"]["decision_id"], "p-2")
        self.assertNotIn(
            "approval",
            _purchase_facts(snapshot, {"kind": "purchase", "interrupt_type": None}),
            "已处理任务没有 sidecar 时不猜审批状态",
        )

    def test_purchase_facts_uses_stored_request_without_snapshot(self) -> None:
        facts = _purchase_facts(
            None,
            {"kind": "purchase", "interrupt_type": None},
            {
                "request_id": "PR-STORED-1",
                "supplier_id": "SUP-ACME",
                "quantity": 2,
                "unit_price": 80,
            },
        )
        self.assertEqual(facts["request_id"], "PR-STORED-1")
        self.assertEqual(facts["supplier_id"], "SUP-ACME")
        self.assertEqual(facts["amount"], 160.0)

    def test_completed_job_without_snapshot_keeps_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            job = accept_job(
                database,
                kind="purchase",
                material="MOTOR-42",
                idempotency_key="purchase:PR-1:MOTOR-42",
                user_id="admin",
                body={
                    "request": {
                        "request_id": "PR-1",
                        "material_id": "MOTOR-42",
                        "supplier_id": "SUP-ACME",
                        "quantity": 2,
                        "unit_price": 80,
                    },
                    "policy": {},
                    "patch": {
                        "idempotency_key": "purchase:PR-1:MOTOR-42",
                        "patch_id": "patch_1",
                    },
                },
            )
            with _using(database, _StoreStub([])):
                listed = list_waiting("admin", None)["items"]
        self.assertEqual(listed[0]["request_id"], "PR-1")
        self.assertEqual(listed[0]["idempotency_key"], "purchase:PR-1:MOTOR-42")
        self.assertEqual(listed[0]["amount"], 160.0)
        self.assertTrue(job["task_id"])

    def test_waiting_record_without_task_row_lists_missing_sources(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            record = {
                "kind": "purchase",
                "task_id": "task-missing",
                "interrupt_type": "evidence",
                "missing_evidence_sources": ["erp_inventory", "budget_service"],
                "user_id": "admin",
            }
            with _using(database, _StoreStub([record])):
                listed = list_waiting("admin", None)["items"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["reason"], "缺证：erp_inventory、budget_service")


if __name__ == "__main__":
    unittest.main()
