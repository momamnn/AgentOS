"""设备工单：取证、确认、CRM 回写和幂等重放。"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.cli.input import load_work_order  # noqa: E402
from purchase_os.llm import usage  # noqa: E402
from purchase_os.connectors.controls import ScenarioControls  # noqa: E402
from purchase_os.connectors.errors import ConnectorError  # noqa: E402
from purchase_os.connectors.local_suite import LocalConnectorSuite  # noqa: E402
from purchase_os.persistence.file_snapshot import FileSnapshotStore, clear_scoped_ledgers  # noqa: E402
from purchase_os.work_orders.flow import execute_work_order, resume_work_approval  # noqa: E402
from purchase_os.work_orders.service import (  # noqa: E402
    _confirmation,
    _observe,
    _persist,
    resume_work_order,
    run_work_order,
)


def _work_order_snapshot(approval_status: str) -> dict:
    return {
        "approval_status": approval_status,
        "task": {
            "task_id": "task-1",
            "goal": "diagnose equipment fault and prepare governed work order",
            "requester": "admin",
            "tenant_id": "admin",
            "status": "completed" if approval_status == "approved" else "denied",
        },
        "work_order_patch": {
            "patch_id": "patch-1",
            "target_system": "CRM",
            "target_object": "work_order:EQ-1",
            "operation": "create",
            "proposed_change": {"equipment_id": "EQ-1"},
            "evidence_refs": [],
            "risk_level": "medium",
            "idempotency_key": "work-order:test",
            "approval_required": True,
            "status": approval_status,
        },
    }


def _audit_decisions(observed: dict) -> set[str]:
    found: set[str] = set()
    for event in observed.get("trace") or []:
        if not isinstance(event, dict):
            continue
        data = event.get("data") or {}
        decision = data.get("decision")
        if decision:
            found.add(str(decision))
        for item in data.get("decisions") or []:
            if item:
                found.add(str(item))
    return found


def _run(name: str) -> dict:
    return asyncio.run(_drive(name))


async def _drive(name: str) -> dict:
    order = load_work_order(name)
    result = await run_work_order(order)
    if result.get("waiting") == "approval":
        approved = not bool(order.get("reject_approval"))
        result = await resume_work_order(
            result["patch_id"],
            {
                "approval_id": "oa_file",
                "approved": approved,
                "approver": "rd",
                "reason": "approved" if approved else "budget owner rejected",
            },
            user_id="rd",
        )
    return result


class _FlakyFeedback(LocalConnectorSuite):
    """第一次反馈失败，之后沿原工单号收尾。"""

    def __init__(self, *, retryable: bool) -> None:
        super().__init__()
        self.retryable = retryable
        self.feedback_calls = 0

    def record_field_feedback(self, work_order_id: str, feedback: str) -> dict:
        self.feedback_calls += 1
        if self.feedback_calls == 1:
            raise ConnectorError(
                "field feedback timed out",
                retryable=self.retryable,
                error_type="timeout" if self.retryable else "external_system_error",
            )
        return super().record_field_feedback(work_order_id, feedback)


class _PermissionDeniedWrite(LocalConnectorSuite):
    """模拟服务端权限拒绝：写 CRM 返回 permission_denied。"""

    def create_work_order(self, patch: dict, **kwargs: Any) -> dict:
        del patch, kwargs
        raise ConnectorError(
            "主体 rd 无权调用工具 create_work_order",
            retryable=False,
            error_type="permission_denied",
        )


class WorkOrderTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_scoped_ledgers()

    def test_normal_work_order_writes_crm_and_feedback(self) -> None:
        # 诊断摘要走宿主兜底，备件才由故障描述决定；避免外部模型把摘要改写成中文。
        with patch.dict(os.environ, {"AGENTOS_LLM_LIVE": "0"}):
            result = _run("normal")
        self.assertEqual(result["input_type"], "work_order")
        self.assertEqual(result["task_status"], "completed")
        self.assertEqual(result["patch_status"], "written")
        self.assertEqual(result["approval_status"], "approved")
        self.assertEqual(result["spare_parts"], ["SP-FAN-09", "SP-COOL-17"])
        # MCP 账本在测试之间保留，可能命中重放：收据带 :replay 后缀，回写次数仍是一次。
        self.assertIsNotNone(result["write_id"])
        self.assertEqual(result["writeback_attempts"], 1)
        self.assertIn(
            result["record_id"],
            {result["write_id"], f"{result['write_id']}:replay"},
        )
        self.assertEqual(result["knowledge_update_candidate"]["artifact_type"], "knowledge_update_candidate")
        self.assertTrue(all(item["passed"] for item in result["eval_results"]))
        self.assertEqual(len(result["trace_id"]), 32)
        tool_ids = {item["tool_id"] for item in result["tool_calls"]}
        self.assertIn("equipment.profile", tool_ids)
        self.assertIn("documents.search", tool_ids)
        self.assertIn("crm.work_order.create", tool_ids)
        self.assertTrue(all(item["status"] == "ok" for item in result["tool_calls"]))
        self.assertTrue(
            all(item["principal"] == "purchase-os-service" for item in result["tool_calls"])
        )

    def test_confirmation_is_recorded_as_allow_or_deny(self) -> None:
        approved = _confirmation({"approval_status": "approved"}, "task-1")
        rejected = _confirmation({"approval_status": "rejected"}, "task-1")
        assert approved is not None and rejected is not None
        self.assertEqual(approved.decision, "allow")
        self.assertFalse(approved.approval_required)
        self.assertEqual(rejected.decision, "deny")
        self.assertFalse(rejected.approval_required)
        self.assertIsNone(_confirmation({"approval_status": "not_requested"}, "task-1"))
        observed = _observe(_work_order_snapshot("approved"))
        assert observed is not None
        checks = {item["name"]: item["passed"] for item in observed["eval_results"]}
        self.assertTrue(checks["policy_matches_patch_risk"])
        self.assertIn("allow", _audit_decisions(observed))
        rejected_obs = _observe(_work_order_snapshot("rejected"))
        assert rejected_obs is not None
        self.assertIn("deny", _audit_decisions(rejected_obs))

    def test_feedback_retries_on_the_same_work_order(self) -> None:
        async def _finish(retryable: bool) -> tuple[dict, _FlakyFeedback]:
            connector = _FlakyFeedback(retryable=retryable)
            execution = await execute_work_order(load_work_order("normal"), connector)
            self.assertNotIsInstance(execution, dict)
            await resume_work_approval(
                execution,
                {
                    "approval_id": "oa_feedback",
                    "approved": True,
                    "approver": "rd",
                    "reason": "approved",
                },
            )
            snapshot = await execution.async_close()
            self.assertIsInstance(snapshot, dict)
            return snapshot, connector

        retried, connector = asyncio.run(_finish(True))
        self.assertEqual(retried["task"]["status"], "completed")
        self.assertEqual(connector.feedback_calls, 2)
        self.assertEqual(len(connector.writes_by_key), 1)
        self.assertTrue(retried["knowledge_update_candidate"])
        self.assertIsNone(retried.get("feedback_warning"))

        stopped, failed = asyncio.run(_finish(False))
        self.assertEqual(stopped["task"]["status"], "completed")
        self.assertEqual(stopped["feedback_warning"], "external_system_error")
        self.assertEqual(failed.feedback_calls, 1)
        self.assertEqual(len(failed.writes_by_key), 1)
        self.assertTrue(stopped["writeback_result"]["write_id"])
        self.assertIsNone(stopped.get("knowledge_update_candidate"))

    def test_waiting_work_order_records_approval_requested_at(self) -> None:
        async def _run() -> dict:
            # 用新用户，避免占用 admin 的模拟返回序列，影响其他用例。
            return await run_work_order(load_work_order("normal"), user_id="stamp-runner")

        result = asyncio.run(_run())
        self.assertEqual(result.get("waiting"), "approval")
        saved = asyncio.run(FileSnapshotStore().get_snapshot(result["run_id"]))
        self.assertIsInstance(saved, dict)
        runtime = saved.get("runtime_data") or {}
        self.assertGreater(runtime["approval_requested_at"], 0)
        self.assertTrue(
            all(
                entry.get("timestamp")
                for entry in runtime.get("trace") or []
                if isinstance(entry, dict)
            )
        )
        audit = runtime.get("audit_events") or []
        self.assertTrue(audit)
        self.assertTrue(
            all(event.get("principal") == "purchase-os-service" for event in audit)
        )
        facts = FileSnapshotStore().read_facts(result["task_id"])
        self.assertGreater(facts["approval"]["requested_at"], 0)
        self.assertEqual(facts["approval"]["status"], "requested")

    def test_persisted_work_order_facts_keep_decision_and_write_time(self) -> None:
        snapshot = {
            "task": {
                "task_id": "task-stamp-1",
                "goal": "stamp work order facts",
                "requester": "admin",
                "tenant_id": "admin",
                "status": "completed",
            },
            "equipment_id": "EQ-1001",
            "approval_status": "approved",
            "approval_requested_at": 10.0,
            "approval_decided_at": 20.0,
            "approval_decided_by": "rd",
            "approval_reason": "同意",
            "writeback_result": {
                "write_id": "crm_write_stamp",
                "target_system": "CRM",
                "target_object": "work_order:EQ-1001",
                "idempotency_key": "work-order:stamp",
                "created": True,
                "message": "ok",
                "written_at": 30.0,
            },
            "writeback_attempts": 1,
            "work_order_patch": {
                "patch_id": "patch-work-1",
                "proposed_change": {"equipment_id": "EQ-1001", "work_order_id": "WO-1001"},
            },
        }
        recorded = _persist(snapshot)
        self.assertEqual(recorded["status"], "completed")
        facts = FileSnapshotStore().read_facts("task-stamp-1")
        self.assertEqual(facts["approval"]["status"], "approved")
        self.assertEqual(facts["approval"]["decided_by"], "rd")
        self.assertEqual(facts["approval"]["decided_at"], 20.0)
        self.assertEqual(facts["writeback"]["written_at"], 30.0)
        self.assertEqual(facts["work_order_id"], "WO-1001")

    def test_diagnosis_summary_uses_model_and_records_cost(self) -> None:
        async def _fake(**_kwargs):
            return {"summary": "模型诊断：主轴冷却风扇异常"}, {
                "prompt_tokens": 100,
                "completion_tokens": 20,
            }

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "usage.sqlite3"
            with (
                patch.dict("os.environ", {"PURCHASE_OS_USAGE_DB": str(path)}),
                patch("purchase_os.llm.call.api_key_available", return_value=True),
                patch("purchase_os.llm.call.ensure_settings", lambda: None),
                patch("purchase_os.llm.call._call_once", _fake),
            ):
                result = asyncio.run(
                    run_work_order(load_work_order("normal"), user_id="diagnosis-runner")
                )
            rows = usage.fetch(path)
        self.assertEqual(result.get("waiting"), "approval")
        saved = asyncio.run(FileSnapshotStore().get_snapshot(result["run_id"]))
        runtime = saved["runtime_data"]
        self.assertEqual(runtime["diagnosis_summary"], "模型诊断：主轴冷却风扇异常")
        self.assertTrue(runtime["diagnosis"]["called"])
        self.assertEqual(runtime["cost_tags"][0]["scenario"], "work_order_diagnosis")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["model_alias"], "small-cost-guard")

    def test_missing_and_stale_finish_without_pause(self) -> None:
        async def _snapshot(name: str) -> dict:
            order = load_work_order(name)
            snapshot = await execute_work_order(
                order,
                LocalConnectorSuite(controls=ScenarioControls.from_mapping(order)),
            )
            self.assertIsInstance(snapshot, dict)
            return snapshot

        missing = asyncio.run(_snapshot("missing-info"))
        self.assertEqual(missing["task"]["status"], "blocked")
        self.assertEqual(missing["block_reason"], "need_more_info")
        self.assertIsNone(missing.get("work_order_patch"))
        stale = asyncio.run(_snapshot("stale-knowledge"))
        self.assertEqual(stale["task"]["status"], "blocked")
        self.assertEqual(stale["block_reason"], "expert_review_required")
        self.assertEqual(stale["knowledge_issue"], "stale_manual_version")
        self.assertIsNone(stale.get("work_order_patch"))
        self.assertTrue(stale["eval_results"][0]["passed"])

    def test_missing_info_waits_without_patch(self) -> None:
        result = _run("missing-info")
        self.assertEqual(result["task_status"], "blocked")
        self.assertEqual(result["patch_status"], "not_drafted")
        self.assertEqual(result["task_record_status"], "blocked")
        self.assertEqual(result["task_record_reason"], "信息不足，需补充后重提")
        self.assertEqual(result["block_reason"], "need_more_info")
        self.assertIsNone(result["write_id"])
        self.assertEqual(len(result["trace_id"]), 32)

    def test_rejected_confirmation_does_not_write(self) -> None:
        result = _run("approval-rejected")
        self.assertEqual(result["approval_status"], "rejected")
        self.assertEqual(result["task_status"], "denied")
        self.assertEqual(result["task_record_status"], "denied")
        self.assertEqual(result["task_record_reason"], "人工确认被拒绝")
        self.assertIsNone(result["write_id"])

    def test_timeout_retries_once(self) -> None:
        result = _run("write-timeout")
        self.assertEqual(result["task_status"], "completed")
        self.assertEqual(result["writeback_attempts"], 2)
        self.assertIsNotNone(result["write_id"])
        self.assertIn(
            result["record_id"],
            {result["write_id"], f"{result['write_id']}:replay"},
        )

    def test_permission_denied_enters_compensation(self) -> None:
        async def _run() -> dict:
            execution = await execute_work_order(
                load_work_order("normal"),
                _PermissionDeniedWrite(),
            )
            self.assertNotIsInstance(execution, dict)
            await resume_work_approval(
                execution,
                {
                    "approval_id": "oa_permission",
                    "approved": True,
                    "approver": "rd",
                    "reason": "approved",
                },
            )
            snapshot = await execution.async_close()
            self.assertIsInstance(snapshot, dict)
            return snapshot

        with patch.dict(os.environ, {"AGENTOS_LLM_LIVE": "0"}):
            snapshot = asyncio.run(_run())
        self.assertEqual(snapshot["task"]["status"], "failed")
        self.assertEqual(snapshot["compensation_state"], "human_takeover_required")
        self.assertIsNone(snapshot.get("writeback_result"))
        denials = [
            event
            for event in snapshot.get("audit_events") or []
            if event.get("action") == "tool.deny"
        ]
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[0]["resource"], "crm.work_order.create")
        self.assertEqual(denials[0]["decision"], "permission_denied")
        self.assertEqual(denials[0]["principal"], "purchase-os-service")

    def test_hard_failure_is_takeover(self) -> None:
        result = _run("write-failure")
        self.assertEqual(result["task_status"], "failed")
        self.assertEqual(result["task_record_status"], "failed")
        self.assertIsNone(result["write_id"])
        self.assertTrue(all(item["passed"] for item in result["eval_results"]))

    def test_stale_knowledge_blocks_draft(self) -> None:
        result = _run("stale-knowledge")
        self.assertEqual(result["knowledge_issue"], "stale_manual_version")
        self.assertEqual(result["task_status"], "blocked")
        self.assertEqual(result["block_reason"], "expert_review_required")
        self.assertEqual(result["task_record_reason"], "资料过期，需专家复核")
        self.assertEqual(result["patch_status"], "not_drafted")
        self.assertIsNone(result["write_id"])
        self.assertTrue(result["eval_results"][0]["passed"])

    def test_replay_returns_previous_work_order(self) -> None:
        result = _run("idempotent-replay")
        self.assertEqual(result["task_status"], "completed")
        self.assertFalse(result["writeback_created"])
        self.assertTrue(result["write_id"])
        self.assertEqual(result["record_id"], f"{result['write_id']}:replay")


if __name__ == "__main__":
    unittest.main()
