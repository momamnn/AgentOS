"""沙盒事件审计测试。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.application.sandbox import list_sandbox_audit  # noqa: E402
from purchase_os.observe import sandbox_audit  # noqa: E402


class SandboxAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "sandbox_audit.jsonl"
        self.patch = patch.object(sandbox_audit, "audit_path", return_value=self.path)
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.tmp.cleanup()

    def test_record_and_list_events(self) -> None:
        sandbox_audit.record(
            "filesystem.traversal_denied",
            tenant_id="admin",
            detail={"path": "../outside"},
        )
        events = sandbox_audit.list_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["action"], "filesystem.traversal_denied")
        self.assertEqual(events[0]["tenant_id"], "admin")

    def test_admin_query(self) -> None:
        sandbox_audit.record("resource.request_too_large", detail={"limit": 10})
        self.assertEqual(len(list_sandbox_audit("admin")["events"]), 1)
        with self.assertRaises(PermissionError):
            list_sandbox_audit("user")


if __name__ == "__main__":
    unittest.main()
