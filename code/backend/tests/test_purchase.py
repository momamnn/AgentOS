"""一次完整采购：同一张补丁走完校验、编排、授权、回写、记账和观测。"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.cli.input import load_purchase, load_purchase_companions  # noqa: E402
from purchase_os.persistence.file_snapshot import FileSnapshotStore, clear_scoped_ledgers  # noqa: E402
from purchase_os.procurement.service import _persist, resume_purchase, run_purchase  # noqa: E402
from purchase_os.tasks.api import query  # noqa: E402


def _latest_snapshot(task_id: str) -> dict:
    """同一任务可能有多份快照，取最新的一份。"""
    store = FileSnapshotStore()
    best: tuple[float, dict] | None = None
    for path in store.snapshots.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        runtime = payload.get("runtime_data") if isinstance(payload, dict) else None
        task = runtime.get("task") if isinstance(runtime, dict) else None
        if not isinstance(task, dict) or str(task.get("task_id")) != task_id:
            continue
        mtime = path.stat().st_mtime
        if best is None or mtime >= best[0]:
            best = (mtime, payload)
    if best is None:
        raise AssertionError(f"找不到任务 {task_id} 的快照")
    return best[1]


def _run_purchase(policy_name: str = "buyer-erp", connector_name: str = "default") -> dict:
    request, connector, policy, patch = load_purchase(
        "normal",
        policy_name,
        connector_name,
        "motor42_valid_patch",
    )
    return asyncio.run(_drive(request, connector, policy, patch))


async def _drive(request, connector, policy, patch):
    result = await run_purchase(request, connector, policy, patch)
    if result.get("waiting") == "approval":
        approved = not bool(connector.get("reject_approval"))
        result = await resume_purchase(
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


class PurchaseTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_scoped_ledgers()

    def test_low_risk_request_does_not_match_valid_patch(self) -> None:
        with self.assertRaisesRegex(ValueError, "不是同一笔采购"):
            load_purchase("low-risk", "buyer-erp", "default", "motor42_valid_patch")

    def test_companions_reject_a_different_purchase(self) -> None:
        request = json.loads((ROOT.parent / "examples" / "request" / "low-risk.json").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "不是同一笔采购"):
            load_purchase_companions(request, "buyer-erp", "default", "motor42_valid_patch")

    def test_waiting_approval_can_be_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "tasks.sqlite3"
            recorded = _persist(
                {"task": {"task_id": "task-wait", "status": "waiting_approval"}},
                {"material_id": "MOTOR-42"},
                "not_requested",
                db_path=str(database),
            )
            self.assertEqual(recorded["status"], "waiting_approval")
            self.assertIsNone(recorded["approval"])
            self.assertEqual(recorded["queued"], 0)
            self.assertEqual(query(str(database), "task-wait")["status"], "waiting_approval")

    def test_replayed_write_records_a_replay_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "tasks.sqlite3"
            replay = _persist(
                {
                    "task": {"task_id": "task-replay", "status": "completed"},
                    "writeback_result": {"write_id": "erp_write_1", "created": False},
                },
                {"material_id": "MOTOR-42"},
                "not_requested",
                db_path=str(database),
            )
            self.assertEqual(replay["record_id"], "erp_write_1:replay")
            first = _persist(
                {
                    "task": {"task_id": "task-first", "status": "completed"},
                    "writeback_result": {"write_id": "erp_write_2", "created": True},
                },
                {"material_id": "MOTOR-42"},
                "not_requested",
                db_path=str(database),
            )
            self.assertEqual(first["record_id"], "erp_write_2")

    def test_request_patch_mismatch_stops_before_flow(self) -> None:
        request = json.loads((ROOT.parent / "examples" / "request" / "low-risk.json").read_text(encoding="utf-8"))
        patch = json.loads((ROOT.parent / "examples" / "motor42_valid_patch.json").read_text(encoding="utf-8"))
        policy = json.loads((ROOT.parent / "examples" / "policy_context" / "buyer-erp.json").read_text(encoding="utf-8"))
        result = asyncio.run(run_purchase(request, {}, policy, patch))
        self.assertEqual(result["contract"]["status"], "semantic_invalid")
        self.assertEqual(result["contract"]["issues"][0]["code"], "request_patch_mismatch")
        self.assertNotIn("task_status", result)

    def test_one_purchase_uses_same_patch_and_write(self) -> None:
        result = _run_purchase()
        self.assertEqual(result["contract_status"], "semantic_valid")
        self.assertEqual(result["patch_id"], "patch_motor42_001")
        self.assertEqual(result["idempotency_key"], "purchase:MOTOR-42:SUP-ACME:20260527")
        self.assertEqual(result["policy_decision"], "allow")
        self.assertEqual(result["approval_status"], "not_requested")
        self.assertEqual(result["task_status"], "completed")
        self.assertEqual(result["patch_status"], "written")
        # MCP 的幂等账本在测试之间保留，同一笔业务键可能命中重放：此时不新建单据，
        # 收据仍指向原单并带 :replay 后缀。回写次数才是“写了几次”的依据。
        self.assertIsNotNone(result["write_id"])
        self.assertEqual(result["writeback_attempts"], 1)
        self.assertEqual(result["task_record_status"], "completed")
        self.assertIsNone(result["task_record_reason"])
        self.assertIn(
            result["record_id"],
            {result["write_id"], f"{result['write_id']}:replay"},
        )
        self.assertTrue(result["decision_id"])
        self.assertEqual(len(result["trace_id"]), 32)
        self.assertNotIn("tool_status", result)

    def test_policy_deny_does_not_write(self) -> None:
        result = _run_purchase("oa-only")
        self.assertEqual(result["policy_decision"], "deny")
        self.assertEqual(result["approval_status"], "not_requested")
        self.assertEqual(result["task_status"], "denied")
        self.assertEqual(result["task_record_status"], "denied")
        self.assertEqual(
            result["task_record_reason"], "目标系统 ERP 不在授权范围内"
        )
        self.assertIsNone(result["write_id"])
        self.assertIsNone(result["record_id"])

    def test_high_risk_approval_reason_is_chinese_with_the_trigger(self) -> None:
        request, connector, policy, patch = load_purchase(
            "normal", "buyer-erp", "default", "motor42_valid_patch"
        )
        patch = {**patch, "risk_level": "high", "approval_required": True}
        result = asyncio.run(run_purchase(request, connector, policy, patch))
        self.assertEqual(result.get("waiting"), "approval")
        reason = result["task_record_reason"]
        self.assertIn("高风险采购写回", reason)
        self.assertIn("单价 2850 元", reason)
        self.assertIn("100 元阈值", reason)
        self.assertIn("金额 28500 元", reason)
        self.assertIn("需要采购经理审批", reason)

    def test_approval_and_writeback_timestamps_are_recorded(self) -> None:
        request, connector, policy, patch = load_purchase(
            "normal", "buyer-erp", "default", "motor42_valid_patch"
        )
        patch = {**patch, "risk_level": "high", "approval_required": True}
        waiting = asyncio.run(run_purchase(request, connector, policy, patch))
        self.assertEqual(waiting.get("waiting"), "approval")
        runtime = _latest_snapshot(waiting["task_id"])["runtime_data"]
        approval = runtime["approval_requests"][0]
        self.assertGreater(approval["requested_at"], 0)
        self.assertIsNone(approval["decided_at"])
        self.assertGreater(runtime["checkpoints"][0]["timestamp"], 0)
        approved = asyncio.run(
            resume_purchase(
                waiting["patch_id"],
                {
                    "approval_id": "oa_file",
                    "approved": True,
                    "approver": "rd",
                    "reason": "同意",
                },
                user_id="rd",
            )
        )
        self.assertEqual(approved["task_status"], "completed")
        stored = FileSnapshotStore().read_facts(waiting["task_id"])
        self.assertEqual(stored["approval"]["status"], "approved")
        self.assertEqual(stored["approval"]["decided_by"], "rd")
        self.assertGreater(stored["approval"]["decided_at"], 0)
        self.assertGreater(stored["writeback"]["written_at"], 0)
        self.assertEqual(stored["request_id"], "PR-2026-0001")

    def test_reject_switch_does_not_stop_allowed_write(self) -> None:
        """样例补丁是低风险且不要求审批，策略直接允许，拒绝开关不会拦住回写。"""
        result = _run_purchase(connector_name="reject-approval")
        self.assertEqual(result["policy_decision"], "allow")
        self.assertEqual(result["approval_status"], "not_requested")
        self.assertEqual(result["task_status"], "completed")
        self.assertEqual(result["patch_status"], "written")
        self.assertIsNotNone(result["write_id"])
        self.assertEqual(result["writeback_attempts"], 1)
        self.assertEqual(result["task_record_status"], "completed")
        self.assertIn(
            result["record_id"],
            {result["write_id"], f"{result['write_id']}:replay"},
        )

    def test_conflict_is_failed_not_rejected(self) -> None:
        result = _run_purchase(connector_name="erp-conflict")
        self.assertEqual(result["policy_decision"], "allow")
        self.assertEqual(result["approval_status"], "not_requested")
        self.assertEqual(result["task_status"], "failed")
        self.assertEqual(result["task_record_status"], "failed")
        self.assertEqual(result["task_record_reason"], "单据冲突，已有相同幂等键的单据")
        self.assertIsNone(result["write_id"])
        self.assertIsNone(result["record_id"])

    def test_missing_evidence_waits_without_policy_or_write(self) -> None:
        result = _run_purchase(connector_name="missing-evidence")
        self.assertEqual(result["task_status"], "waiting_evidence")
        self.assertEqual(result["patch_status"], "not_drafted")
        self.assertEqual(result["task_record_status"], "waiting_evidence")
        self.assertEqual(result["task_record_reason"], "缺证：erp_inventory")
        self.assertIsNone(result["policy_decision"])
        self.assertEqual(result["approval_status"], "not_requested")
        self.assertIsNone(result["write_id"])
        self.assertEqual(result["patch_id"], "patch_motor42_001")


if __name__ == "__main__":
    unittest.main()
