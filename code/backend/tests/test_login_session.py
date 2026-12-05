"""登录 Session 的持久化、TTL、轮换和撤销测试。"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.persistence.login_session_store import LoginSessionStore  # noqa: E402


class LoginSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "login.sqlite3"
        self.store = LoginSessionStore(self.path, ttl_seconds=3600)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_token_is_hashed_and_validated(self) -> None:
        token, session = self.store.create("admin")
        self.assertNotIn(token, self.path.read_text(encoding="utf-8", errors="ignore"))
        self.assertEqual(self.store.validate(token)["user_id"], "admin")
        self.assertEqual(session["session_id"], self.store.validate(token)["session_id"])

    def test_rotation_revokes_old_token(self) -> None:
        token, _ = self.store.create("admin")
        rotated = self.store.rotate(token)
        self.assertIsNotNone(rotated)
        new_token, _ = rotated
        self.assertIsNone(self.store.validate(token))
        self.assertEqual(self.store.validate(new_token)["user_id"], "admin")

    def test_revoke_and_expiry(self) -> None:
        token, session = self.store.create("admin")
        self.assertTrue(self.store.revoke(token))
        self.assertIsNone(self.store.validate(token))
        second_token, second = self.store.create("admin")
        with closing(sqlite3.connect(self.path)) as connection:
            with connection:
                connection.execute(
                    "UPDATE login_sessions SET expires_at = 0 WHERE session_id = ?",
                    (second["session_id"],),
                )
        self.assertIsNone(self.store.validate(second_token))
        self.assertEqual(
            [item["session_id"] for item in self.store.list_active()],
            [],
        )


if __name__ == "__main__":
    unittest.main()
