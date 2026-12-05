"""助手队列 + worker：HTTP 入队后由 worker 推进。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.tasks import assistant_queue  # noqa: E402
from purchase_os.assistant.identity import lab_buyer_identity  # noqa: E402
from purchase_os.assistant.plan_service import enqueue_resume, enqueue_start, start_plan  # noqa: E402
from purchase_os.persistence.assistant_store import STORE  # noqa: E402
from purchase_os.runtime.assistant_worker import build_parser, run_once  # noqa: E402
from purchase_os.connectors.local_suite import LocalConnectorSuite  # noqa: E402
from tests.test_assistant_plan import FakePlanner, _purchase_goal  # noqa: E402


class AssistantQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        STORE.reset()
        assistant_queue.reset()

    def test_start_job_is_executed_by_worker(self) -> None:
        planner = FakePlanner({"goals": [_purchase_goal()]})
        queued = enqueue_start("采购", lab_buyer_identity(), mode="best_effort")
        self.assertEqual(queued["status"], "queued")
        self.assertFalse(queued.get("plan"))
        job = asyncio.run(
            run_once(planner=planner, connector=LocalConnectorSuite())
        )
        self.assertEqual(job["status"], "waiting")
        task = STORE.get(queued["task_id"])
        self.assertEqual(task["status"], "waiting")
        self.assertEqual(task["waiting_type"], "goal_confirm")

    def test_resume_job_is_executed_by_worker(self) -> None:
        planner = FakePlanner({"goals": [_purchase_goal()]})
        started = asyncio.run(
            start_plan(
                "采购",
                lab_buyer_identity(),
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        self.assertEqual(started["status"], "waiting")
        queued = asyncio.run(
            enqueue_resume(
                started["task_id"],
                {"goal_id": "g1", "act": "confirm"},
                lab_buyer_identity().user_id,
                resume_operation_id="queue-confirm-1",
            )
        )
        self.assertEqual(queued["status"], "queued")
        job = asyncio.run(
            run_once(planner=planner, connector=LocalConnectorSuite())
        )
        self.assertEqual(job["status"], "waiting")
        task = STORE.get(started["task_id"])
        self.assertEqual(task["waiting_type"], "goal_ready")

    def test_worker_cli_options(self) -> None:
        args = build_parser().parse_args(["--once", "--poll", "0.1", "--no-recover"])
        self.assertTrue(args.once)
        self.assertEqual(args.poll, 0.1)
        self.assertTrue(args.no_recover)

    def test_cancel_queued_job(self) -> None:
        queued = enqueue_start("采购", lab_buyer_identity())
        asyncio.run(self._cancel(queued["task_id"]))
        self.assertEqual(STORE.get(queued["task_id"])["status"], "cancelled")
        self.assertIsNone(asyncio.run(run_once(connector=LocalConnectorSuite())))

    async def _cancel(self, task_id: str) -> None:
        from purchase_os.assistant.plan_service import cancel_plan

        cancel_plan(task_id, lab_buyer_identity().user_id)


if __name__ == "__main__":
    unittest.main()
