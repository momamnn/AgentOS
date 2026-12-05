"""登录账号和采购、工单的查看、审批、取消权限。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.identity import can_view_record, ensure_can_cancel, ensure_can_decide, ensure_can_evidence  # noqa: E402
from purchase_os.identity.accounts import enter  # noqa: E402


class AccountPermissionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._previous = os.environ.get("PURCHASE_OS_DATA_DIR")
        self._dir = tempfile.TemporaryDirectory()
        os.environ["PURCHASE_OS_DATA_DIR"] = self._dir.name

    def tearDown(self) -> None:
        if self._previous is None:
            os.environ.pop("PURCHASE_OS_DATA_DIR", None)
        else:
            os.environ["PURCHASE_OS_DATA_DIR"] = self._previous
        self._dir.cleanup()
    def test_default_accounts_match_their_names(self) -> None:
        for name in ("admin", "rd", "user"):
            user_id, role = enter(name, name)
            self.assertEqual(user_id, name)
            self.assertEqual(role, name)

    def test_unknown_name_registers_on_login(self) -> None:
        self.assertEqual(enter("newcomer", "secret"), ("newcomer", "user"))
        self.assertEqual(enter("newcomer", "secret"), ("newcomer", "user"))
        with self.assertRaises(ValueError):
            enter("newcomer", "wrong")
        self.assertEqual(enter("zhangsan_test", "secret"), ("zhangsan_test", "user"))

    def test_cannot_register_reserved_name(self) -> None:
        with self.assertRaises(ValueError):
            enter("admin", "secret")

    def test_rd_can_approve_someone_else_but_not_self(self) -> None:
        own = {"user_id": "rd", "interrupt_type": "approval"}
        other = {"user_id": "user", "interrupt_type": "approval"}
        ensure_can_decide(other, "rd")
        with self.assertRaises(RuntimeError):
            ensure_can_decide(own, "rd")
        with self.assertRaises(RuntimeError):
            ensure_can_decide(other, "user")
        ensure_can_decide(own, "admin")
        ensure_can_decide({"user_id": "admin", "interrupt_type": "approval"}, "admin")

    def test_user_sees_only_own_record(self) -> None:
        self.assertTrue(can_view_record("user", {"user_id": "user", "interrupt_type": "approval"}))
        self.assertFalse(can_view_record("user", {"user_id": "rd", "interrupt_type": "approval"}))
        self.assertTrue(can_view_record("rd", {"user_id": "user", "interrupt_type": "approval"}))
        self.assertTrue(can_view_record("admin", {"user_id": "user", "interrupt_type": "evidence"}))

    def test_evidence_and_cancel(self) -> None:
        record = {"user_id": "user"}
        ensure_can_evidence(record, "user")
        ensure_can_evidence(record, "admin")
        with self.assertRaises(RuntimeError):
            ensure_can_evidence(record, "rd")
        ensure_can_cancel(record, "user")
        ensure_can_cancel(record, "admin")
        with self.assertRaises(RuntimeError):
            ensure_can_cancel(record, "rd")


if __name__ == "__main__":
    unittest.main()
