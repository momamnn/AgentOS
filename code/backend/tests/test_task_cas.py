"""任务级 version / CAS 冲突测试。"""

from __future__ import annotations

import sys
import tempfile
import unittest
import asyncio
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.application.assistant import retry_task_conflict  # noqa: E402
from purchase_os.persistence.assistant_store import AssistantStore, TaskConflict  # noqa: E402

IDENTITY = {"user_id": "admin", "tenant_id": "admin", "roles": ["admin"]}


class TaskCasTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_stale_writer_is_rejected(self) -> None:
        first = AssistantStore(self.root)
        task = first.create(IDENTITY)
        second = AssistantStore(self.root)
        worker_copy = second.get(task["task_id"])
        api_copy = first.get(task["task_id"])
        worker_copy["status"] = "running"
        second.save(worker_copy)
        api_copy["status"] = "completed"
        with self.assertRaises(TaskConflict):
            first.save(api_copy)

    def test_version_increments_on_each_save(self) -> None:
        store = AssistantStore(self.root)
        task = store.create(IDENTITY)
        first_version = task["version"]
        task["status"] = "completed"
        store.save(task)
        self.assertEqual(task["version"], first_version + 1)

    def test_retry_is_bounded(self) -> None:
        calls = 0

        @retry_task_conflict
        async def flaky() -> str:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise TaskConflict("stale")
            return "ok"

        self.assertEqual(asyncio.run(flaky()), "ok")
        self.assertEqual(calls, 3)


if __name__ == "__main__":
    unittest.main()
