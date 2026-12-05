"""HTTP 入队 → worker → 暂停点：助手队列的端到端测试。"""

from __future__ import annotations

import asyncio
import http.client
import json
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.api.server import InterfaceHandler  # noqa: E402
from purchase_os.api.session import login  # noqa: E402
from purchase_os.tasks import assistant_queue  # noqa: E402
from purchase_os.persistence.assistant_store import STORE  # noqa: E402
from purchase_os.runtime.assistant_worker import run_once  # noqa: E402
from purchase_os.connectors.local_suite import LocalConnectorSuite  # noqa: E402
from tests.test_assistant_plan import FakePlanner, _purchase_goal  # noqa: E402


class AssistantHttpQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        STORE.reset()
        assistant_queue.reset()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), InterfaceHandler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address[:2]
        self.token, self.user_id, _role = login("admin", "admin")
        self.planner = FakePlanner({"goals": [_purchase_goal()]})

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        connection = http.client.HTTPConnection(self.host, self.port, timeout=10)
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        all_headers = {"Authorization": f"Bearer {self.token}"}
        all_headers.update(headers or {})
        if payload is not None:
            all_headers["Content-Type"] = "application/json"
        connection.request(method, path, body=payload, headers=all_headers)
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        return response.status, json.loads(raw.decode("utf-8")) if raw else {}

    def test_cancel_queued_task(self) -> None:
        status, started = self._request(
            "POST",
            "/api/assistant/tasks",
            {"text": "采购"},
            {"Idempotency-Key": "http-queue-cancel"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(started["status"], "queued")

        status, cancelled = self._request(
            "POST",
            f"/api/assistant/tasks/{started['task_id']}/cancel",
            {},
        )
        self.assertEqual(status, 200)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertIsNone(
            asyncio.run(run_once(planner=self.planner, connector=LocalConnectorSuite()))
        )

    def test_start_and_resume_go_through_queue(self) -> None:
        status, started = self._request(
            "POST",
            "/api/assistant/tasks",
            {"text": "采购"},
            {"Idempotency-Key": "http-queue-start"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(started["status"], "queued")
        task_id = started["task_id"]
        self.assertFalse(started.get("plan"))

        job = asyncio.run(run_once(planner=self.planner, connector=LocalConnectorSuite()))
        self.assertEqual(job["status"], "waiting")

        status, waiting = self._request("GET", f"/api/assistant/tasks/{task_id}")
        self.assertEqual(status, 200)
        self.assertEqual(waiting["task"]["status"], "waiting")
        self.assertEqual(waiting["task"]["waiting"]["type"], "goal_confirm")

        status, resumed = self._request(
            "POST",
            f"/api/assistant/tasks/{task_id}/resume",
            {"goal_id": "g1", "act": "confirm"},
            {"Resume-Operation-Id": "http-queue-confirm"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(resumed["status"], "queued")

        job = asyncio.run(run_once(planner=self.planner, connector=LocalConnectorSuite()))
        self.assertEqual(job["status"], "waiting")
        _, ready = self._request("GET", f"/api/assistant/tasks/{task_id}")
        self.assertEqual(ready["task"]["waiting"]["type"], "goal_ready")


if __name__ == "__main__":
    unittest.main()
