"""环境暂时不可用时放回队列，业务异常仍记为失败。恢复失败时不得丢掉人工结论。"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.mcp_link.session import open_mcp  # noqa: E402
from purchase_os.connectors.errors import ConnectorError, EnvironmentUnavailable  # noqa: E402
from purchase_os.policy_opa.opa_eval import opa_executable  # noqa: E402
from purchase_os.tasks.api import accept_job, find_job, record_outcome, query, save_resume  # noqa: E402
from purchase_os.tasks.database import dequeue  # noqa: E402
from purchase_os.runtime.task_flows import FlowBinding  # noqa: E402
from purchase_os.runtime.queue_worker import next_retry_delay, run_queued, settle_failure  # noqa: E402


class _DownClient:
    async def __aenter__(self) -> "_DownClient":
        raise ConnectionError("refused")

    async def __aexit__(self, *_args: object) -> None:
        return None


class EnvironmentRetryTests(unittest.TestCase):
    def test_environment_failure_keeps_status_and_requeues(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            job = accept_job(
                database,
                kind="purchase",
                material="MOTOR-42",
                idempotency_key="env-retry",
                user_id="admin",
                body={"request": {"material_id": "MOTOR-42"}, "policy": {}, "patch": {}},
            )
            self.assertEqual(dequeue(database), job["task_id"])
            outcome = settle_failure(
                database,
                job["task_id"],
                EnvironmentUnavailable("连不上后台 MCP 服务"),
            )
            self.assertEqual(outcome, "retry")
            recorded = query(database, job["task_id"])
            self.assertEqual(recorded["status"], "created")
            self.assertEqual(recorded["queued"], 1)

    def test_business_failure_stays_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            job = accept_job(
                database,
                kind="purchase",
                material="MOTOR-42",
                idempotency_key="env-fail",
                user_id="admin",
                body={"request": {"material_id": "MOTOR-42"}, "policy": {}, "patch": {}},
            )
            self.assertEqual(dequeue(database), job["task_id"])
            with self.assertLogs("purchase_os.runtime.queue_worker", level="ERROR") as logs:
                outcome = settle_failure(database, job["task_id"], RuntimeError("业务中断"))
            self.assertEqual(outcome, "failed")
            self.assertTrue(any("业务中断" in line for line in logs.output))
            recorded = query(database, job["task_id"])
            self.assertEqual(recorded["status"], "failed")
            self.assertEqual(recorded["reason"], "业务中断")
            self.assertEqual(recorded["queued"], 0)

    def test_retryable_connector_error_requeues_without_failing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            job = accept_job(
                database,
                kind="purchase",
                material="MOTOR-42",
                idempotency_key="env-connector",
                user_id="admin",
                body={"request": {"material_id": "MOTOR-42"}, "policy": {}, "patch": {}},
            )
            self.assertEqual(dequeue(database), job["task_id"])
            outcome = settle_failure(
                database,
                job["task_id"],
                ConnectorError("超时", retryable=True, error_type="timeout"),
            )
            self.assertEqual(outcome, "retry")
            recorded = query(database, job["task_id"])
            self.assertEqual(recorded["status"], "created")
            self.assertEqual(recorded["queued"], 1)

    def test_retry_delay_doubles_until_cap(self) -> None:
        self.assertEqual(next_retry_delay(2, retry_seconds=2, max_retry_seconds=30), 4)
        self.assertEqual(next_retry_delay(16, retry_seconds=2, max_retry_seconds=30), 30)

    def test_missing_mcp_and_opa_are_environment_errors(self) -> None:
        async def _open() -> None:
            async with open_mcp({}):
                return None

        with patch("purchase_os.mcp_link.session.build_mcp_client", return_value=_DownClient()):
            with self.assertRaises(EnvironmentUnavailable):
                asyncio.run(_open())
        with (
            patch("purchase_os.policy_opa.opa_eval.shutil.which", return_value=None),
            patch("purchase_os.policy_opa.opa_eval.Path.is_file", return_value=False),
        ):
            with self.assertRaises(EnvironmentUnavailable):
                opa_executable()


class _ResumeStub:
    """只实现恢复一步。开工和终止不应被恢复测试调用。"""

    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.resumed: list[dict[str, Any]] = []
        self.db_paths: list[str] = []

    async def start(self, job: dict[str, Any], db_path: str) -> dict[str, Any]:
        raise AssertionError("恢复测试不应开工")

    async def resume(
        self, job: dict[str, Any], resume: dict[str, Any], db_path: str
    ) -> dict[str, Any]:
        self.resumed.append(resume)
        self.db_paths.append(db_path)
        if self.error is not None:
            raise self.error
        return {"task_id": job["task_id"], "task_status": "completed"}

    async def stop(self, job: dict[str, Any], db_path: str) -> dict[str, Any]:
        raise AssertionError("恢复测试不应终止")


def _waiting_purchase(database: str) -> dict[str, Any]:
    """建一条已经收到审批结论、正等后台恢复的采购任务。"""
    job = accept_job(
        database,
        kind="purchase",
        material="MOTOR-42",
        idempotency_key="resume-env",
        user_id="admin",
        body={"request": {"material_id": "MOTOR-42"}, "policy": {}, "patch": {}},
    )
    record_outcome(database, job["task_id"], "MOTOR-42", "waiting_approval")
    save_resume(
        database,
        job["task_id"],
        {
            "type": "approval",
            "patch_id": "patch-resume-env",
            "decision": {"approval_id": "oa-resume-env", "approved": True},
            "user_id": "admin",
        },
    )
    # 模拟 serve 已经把编号取走。
    while dequeue(database) is not None:
        pass
    return job


class ResumeRetryTests(unittest.TestCase):
    def test_environment_failure_keeps_resume_for_replay(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            job = _waiting_purchase(database)
            stub = _ResumeStub(error=EnvironmentUnavailable("连不上后台 MCP 服务"))
            binding = FlowBinding(stub.start, stub.resume, stub.stop)
            with patch("purchase_os.runtime.queue_worker.flow_for", return_value=binding):
                with self.assertRaises(EnvironmentUnavailable):
                    run_queued(database, job["task_id"])
            kept = find_job(database, job["task_id"])
            self.assertIsNotNone(kept["resume"], "环境失败后结论必须保留，重投才能重放")
            self.assertEqual(kept["resume"]["decision"]["approval_id"], "oa-resume-env")
            self.assertEqual(query(database, job["task_id"])["queued"], 0)
            self.assertEqual(
                settle_failure(database, job["task_id"], EnvironmentUnavailable("down")),
                "retry",
            )
            self.assertEqual(query(database, job["task_id"])["queued"], 1)
            self.assertIsNotNone(find_job(database, job["task_id"])["resume"])
            self.assertEqual(stub.db_paths, [database], "队列路径要原样传给恢复步骤")

    def test_successful_resume_consumes_the_decision(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            job = _waiting_purchase(database)
            stub = _ResumeStub()
            binding = FlowBinding(stub.start, stub.resume, stub.stop)
            with patch("purchase_os.runtime.queue_worker.flow_for", return_value=binding):
                outcome = run_queued(database, job["task_id"])
            self.assertEqual(outcome["action"], "resume")
            self.assertEqual(outcome["status"], "completed")
            self.assertEqual(len(stub.resumed), 1)
            self.assertEqual(stub.db_paths, [database])
            self.assertIsNone(find_job(database, job["task_id"])["resume"])


if __name__ == "__main__":
    unittest.main()
