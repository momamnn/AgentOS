"""按 approval_id 查询完整链路。"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.application.approval_trace import build_approval_trace  # noqa: E402
from purchase_os.identity.approval import decode_approval_token, issue_approval_token  # noqa: E402
from purchase_os.persistence.approval_store import ApprovalStore  # noqa: E402
from purchase_os.persistence.file_snapshot import FileSnapshotStore  # noqa: E402


class ApprovalTraceTests(unittest.TestCase):
    def test_trace_joins_token_patch_tools_and_admin_events(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = ApprovalStore(root / "approvals.sqlite3")
            token = issue_approval_token("oa-1", "patch-1", "tenant-1")
            claims = decode_approval_token(token, "oa-1", "patch-1", "tenant-1")
            assert claims is not None
            self.assertTrue(store.claim(claims))
            store.record_admin_event(
                actor="admin",
                action="token.revoke",
                resource="oa-1",
                decision="not_changed",
            )
            snapshots = FileSnapshotStore(root / "memory")
            asyncio.run(
                snapshots.put_snapshot(
                    "run-1",
                    {
                        "snapshot_id": "snap-1",
                        "created_at": 10.0,
                        "runtime_data": {
                            "task": {"task_id": "task-1", "status": "completed"},
                            "business_patch": {
                                "patch_id": "patch-1",
                                "approval_id": "oa-1",
                                "approval_token": "secret-token",
                                "status": "written",
                            },
                            "approval_requests": [
                                {"approval_id": "oa-1", "approval_token": "secret-token"}
                            ],
                            "tool_calls": [
                                {"tool_id": "write_back_erp", "status": "ok", "principal": "purchase-os-service"}
                            ],
                            "audit_events": [
                                {"action": "write_back_erp", "decision": "written"}
                            ],
                            "compensation_state": "",
                        },
                    },
                )
            )
            result = build_approval_trace(
                "admin",
                "oa-1",
                store=store,
                snapshots=snapshots,
            )
        self.assertEqual(result["tokens"][0]["approval_id"], "oa-1")
        self.assertEqual(result["task"]["task_id"], "task-1")
        self.assertEqual(result["patch"]["approval_token"], "***")
        self.assertEqual(result["approval_requests"][0]["approval_token"], "***")
        self.assertEqual(result["tool_calls"][0]["tool_id"], "write_back_erp")
        self.assertEqual(result["admin_events"][0]["action"], "token.revoke")

    def test_trace_requires_admin(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(PermissionError):
                build_approval_trace(
                    "user",
                    "oa-1",
                    store=ApprovalStore(root / "approvals.sqlite3"),
                    snapshots=FileSnapshotStore(root / "memory"),
                )


if __name__ == "__main__":
    unittest.main()
