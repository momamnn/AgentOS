"""Session 并发守卫和 start/continue 幂等测试。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.assistant.identity import identity_for_login  # noqa: E402
from purchase_os.assistant.plan_service import (  # noqa: E402
    create_plan_task,
    prepare_continue,
)
from purchase_os.persistence.assistant_store import STORE  # noqa: E402


class SessionConcurrencyTests(unittest.TestCase):
    def setUp(self) -> None:
        STORE.reset()

    def tearDown(self) -> None:
        STORE.reset()

    def test_start_idempotency_reuses_task(self) -> None:
        identity = identity_for_login("admin")
        first = create_plan_task("采购 10 个 MOTOR-42", identity, idempotency_key="start-1")
        second = create_plan_task("采购 10 个 MOTOR-42", identity, idempotency_key="start-1")
        self.assertEqual(first["task_id"], second["task_id"])
        self.assertEqual(len(STORE.visible_to("admin")), 1)

    def test_continue_idempotency_appends_one_turn(self) -> None:
        identity = identity_for_login("admin")
        task = create_plan_task("先聊一下", identity)
        task["status"] = "completed"
        STORE.save(task)
        first = asyncio.run(
            prepare_continue(
                task["task_id"],
                "再聊一下",
                identity.user_id,
                idempotency_key="turn-1",
            )
        )
        second = asyncio.run(
            prepare_continue(
                task["task_id"],
                "再聊一下",
                identity.user_id,
                idempotency_key="turn-1",
            )
        )
        self.assertEqual(first["turns"], 2)
        self.assertEqual(second["turns"], 2)
        self.assertEqual(len(second["messages"]), 2)

    def test_session_rejects_second_active_task(self) -> None:
        identity = identity_for_login("admin")
        first = create_plan_task("第一个任务", identity)
        with self.assertRaises(ValueError):
            create_plan_task(
                "第二个任务",
                identity,
                session_id=first["session_id"],
            )
        first["status"] = "completed"
        STORE.save(first)
        second = create_plan_task(
            "第二个任务",
            identity,
            session_id=first["session_id"],
        )
        self.assertEqual(second["session_id"], first["session_id"])


if __name__ == "__main__":
    unittest.main()
