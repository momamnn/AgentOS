"""Session 与 Task 分离的持久化测试。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.persistence.assistant_store import AssistantStore  # noqa: E402

IDENTITY = {"user_id": "admin", "tenant_id": "admin", "roles": ["admin"]}


class AssistantSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_task_belongs_to_session(self) -> None:
        store = AssistantStore(self.root)
        task = store.create(IDENTITY)
        self.assertTrue(task["session_id"].startswith("sess_"))
        session = store.get_session(task["session_id"])
        self.assertIsNotNone(session)
        self.assertEqual(session["user_id"], "admin")
        self.assertEqual(session["task_ids"], [task["task_id"]])

    def test_multiple_tasks_can_share_session(self) -> None:
        store = AssistantStore(self.root)
        first = store.create(IDENTITY)
        first["status"] = "completed"
        store.save(first)
        second = store.create(IDENTITY, session_id=first["session_id"])
        session = store.get_session(first["session_id"])
        self.assertEqual(session["task_ids"], [first["task_id"], second["task_id"]])

    def test_sessions_survive_reload_and_reset(self) -> None:
        first = AssistantStore(self.root)
        task = first.create(IDENTITY)
        second = AssistantStore(self.root)
        self.assertIsNotNone(second.get_session(task["session_id"]))
        second.reset()
        self.assertEqual(second.sessions, {})
        self.assertEqual(list(self.root.rglob("*.json")), [])


if __name__ == "__main__":
    unittest.main()
