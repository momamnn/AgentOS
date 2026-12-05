"""助手任务落盘：重启后还能读回，幂等键也跟着走。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.persistence.assistant_store import AssistantStore  # noqa: E402

IDENTITY = {"user_id": "admin", "tenant_id": "admin", "roles": ["admin"]}


class AssistantStoreTests(unittest.TestCase):
    def test_tasks_survive_reload(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = AssistantStore(root)
            task = first.create(IDENTITY)
            task["status"] = "waiting"
            task["reply"] = "采购需要审批"
            task["messages"] = [{"who": "user", "text": "采购"}, {"who": "assistant", "text": "采购需要审批"}]
            first.save(task)

            second = AssistantStore(root)
            loaded = second.get(task["task_id"])
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["reply"], "采购需要审批")
            self.assertEqual(loaded["status"], "waiting")
            self.assertEqual(loaded["messages"][0]["text"], "采购")
            self.assertEqual(len(second.visible_to("admin")), 1)

    def test_idempotency_survives_reload(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = AssistantStore(root)
            task = first.create(IDENTITY)
            self.assertIsNone(first.claim_idempotency("key-1", "采购", task["task_id"]))

            second = AssistantStore(root)
            hit = second.claim_idempotency("key-1", "采购", "intent-other")
            self.assertIsNotNone(hit)
            self.assertEqual(hit["task_id"], task["task_id"])
            conflict = second.claim_idempotency("key-1", "别的", "intent-other")
            self.assertEqual(conflict["conflict"], "IDEMPOTENCY_CONFLICT")

    def test_reset_clears_files(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = AssistantStore(root)
            task = store.create(IDENTITY)
            store.claim_idempotency("key-1", "采购", task["task_id"])
            store.reset()
            self.assertEqual(store.visible_to("admin"), [])
            self.assertEqual(list(root.rglob("*.json")), [])

    def test_corrupt_file_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tasks").mkdir(parents=True)
            (root / "tasks" / "bad.json").write_text("{oops", encoding="utf-8")
            store = AssistantStore(root)
            self.assertEqual(store.tasks, {})


if __name__ == "__main__":
    unittest.main()
