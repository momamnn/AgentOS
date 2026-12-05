"""审批令牌管理入口：管理员权限和操作转发。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.application.approval_tokens import (  # noqa: E402
    approval_token_stats,
    list_approval_audit,
    list_approval_tokens,
    recover_approval_tokens,
    revoke_approval_token,
)


class _Store:
    def __init__(self) -> None:
        self.listed = 0
        self.revoked: list[str] = []
        self.recovered: list[float | None] = []
        self.events: list[dict] = []

    def list_tokens(self, limit: int) -> list[dict]:
        self.listed = limit
        return [{"token_id": "t1", "status": "claimed"}]

    def revoke(self, token_id: str) -> bool:
        self.revoked.append(token_id)
        return True

    def recover_stale(self, older_than: float | None) -> int:
        self.recovered.append(older_than)
        return 2

    def record_admin_event(self, **event):
        self.events.append(event)
        return event

    def list_admin_events(self, limit: int) -> list[dict]:
        return [{"event_id": f"e{limit}", "action": "token.list"}]

    def stats(self, days: int) -> dict:
        return {"window_days": days, "tokens": {"total": 1, "by_status": {}}}


class ApprovalAdminTests(unittest.TestCase):
    def test_admin_can_list_revoke_and_recover(self) -> None:
        store = _Store()
        with patch(
            "purchase_os.application.approval_tokens.ApprovalStore",
            return_value=store,
        ):
            listed = list_approval_tokens("admin", 5)
            revoked = revoke_approval_token("admin", "t1")
            recovered = recover_approval_tokens("admin", 60)
            audit = list_approval_audit("admin", 7)
            stats = approval_token_stats("admin", 7)
        self.assertEqual(listed["tokens"][0]["token_id"], "t1")
        self.assertEqual(store.listed, 5)
        self.assertTrue(revoked["revoked"])
        self.assertEqual(store.revoked, ["t1"])
        self.assertEqual(recovered["recovered"], 2)
        self.assertEqual(store.recovered, [60.0])
        self.assertEqual(audit["events"][0]["event_id"], "e7")
        self.assertEqual(stats["tokens"]["total"], 1)
        self.assertEqual(
            [event["action"] for event in store.events],
            ["token.list", "token.revoke", "token.recover"],
        )

    def test_non_admin_is_rejected(self) -> None:
        with self.assertRaises(PermissionError):
            list_approval_tokens("user")
        with self.assertRaises(PermissionError):
            revoke_approval_token("user", "t1")
        with self.assertRaises(PermissionError):
            recover_approval_tokens("user")

    def test_empty_token_is_rejected(self) -> None:
        with patch(
            "purchase_os.application.approval_tokens.ApprovalStore",
            return_value=_Store(),
        ):
            with self.assertRaises(ValueError):
                revoke_approval_token("admin", " ")


if __name__ == "__main__":
    unittest.main()
