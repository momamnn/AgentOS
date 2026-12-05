"""队列任务号必须原样进入流程，不能再生成第二套编号。"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.application.dependencies import business_ports  # noqa: E402
from purchase_os.cli.input import load_purchase, load_work_order  # noqa: E402
from purchase_os.connectors.local_suite import LocalConnectorSuite  # noqa: E402
from purchase_os.persistence.file_snapshot import FileSnapshotStore, clear_scoped_ledgers  # noqa: E402
from purchase_os.procurement.flow import open_purchase  # noqa: E402
from purchase_os.procurement.scenario import connector_from_json  # noqa: E402
from purchase_os.tasks.api import accept_job, query, save_resume  # noqa: E402
from purchase_os.tasks.database import connect  # noqa: E402
from purchase_os.runtime.task_flows import flow_for  # noqa: E402
from purchase_os.runtime.queue_worker import run_queued  # noqa: E402
from purchase_os.work_orders.flow import execute_work_order  # noqa: E402


@asynccontextmanager
async def _offline_mcp(*_args, **_kwargs):
    """队列测试不连接后台 MCP，缺信息工单也不会调用外部系统。"""
    yield LocalConnectorSuite()


class TaskIdentityTests(unittest.TestCase):
    def test_work_order_queue_keeps_one_task_id(self) -> None:
        order = load_work_order("missing-info")
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            store = FileSnapshotStore(root=Path(folder) / "store")
            job = accept_job(
                database,
                kind="work_order",
                material="unknown-equipment",
                idempotency_key="wo-identity-1",
                user_id="admin",
                body={"order": order},
            )
            ports = replace(business_ports(), snapshots=store, connector=_offline_mcp)
            with patch("purchase_os.work_orders.service.business_ports", return_value=ports):
                outcome = run_queued(database, job["task_id"])
            self.assertEqual(outcome["status"], "blocked")
            recorded = query(database, job["task_id"])
            self.assertEqual(recorded["status"], "blocked")
            self.assertEqual(recorded["reason"], "信息不足，需补充后重提")
            self.assertEqual(recorded["queued"], 0)
            with connect(database) as db:
                rows = db.execute("SELECT task_id FROM tasks").fetchall()
            self.assertEqual([str(row["task_id"]) for row in rows], [job["task_id"]])
            resumed = save_resume(
                database,
                job["task_id"],
                {"type": "terminated", "user_id": "admin"},
            )
            self.assertEqual(resumed["task_id"], job["task_id"])

    def test_direct_work_order_still_mints_its_own_id(self) -> None:
        order = load_work_order("missing-info")

        async def _run(task_id: str | None) -> str:
            snapshot = await execute_work_order(order, LocalConnectorSuite(), task_id=task_id)
            return str(snapshot["task"]["task_id"])

        self.assertEqual(asyncio.run(_run("task-from-queue")), "task-from-queue")
        generated = asyncio.run(_run(None))
        self.assertTrue(generated.startswith("task_"))
        self.assertNotEqual(generated, "task-from-queue")

    def test_purchase_flow_reuses_given_task_id(self) -> None:
        request, connector, policy, _patch = load_purchase()
        clear_scoped_ledgers()

        async def _run() -> str:
            with tempfile.TemporaryDirectory() as folder:
                session = await open_purchase(
                    request,
                    connector=connector_from_json(connector),
                    policy_context=policy,
                    snapshot_store=FileSnapshotStore(root=Path(folder) / "store"),
                    task_id="task-from-queue",
                )
                task = session.execution.result.get_state("task") or {}
                if session.execution.is_waiting():
                    await session.execution.async_close(pending_interrupts="cancel")
                else:
                    await session.execution.async_close()
                return str(task.get("task_id") or "")

        self.assertEqual(asyncio.run(_run()), "task-from-queue")
        clear_scoped_ledgers()

    def test_contract_mismatch_is_denied_on_the_queue(self) -> None:
        request = json.loads((ROOT.parent / "examples" / "request" / "low-risk.json").read_text(encoding="utf-8"))
        patch = json.loads((ROOT.parent / "examples" / "motor42_valid_patch.json").read_text(encoding="utf-8"))
        policy = json.loads((ROOT.parent / "examples" / "policy_context" / "buyer-erp.json").read_text(encoding="utf-8"))
        self._assert_contract_denied(
            request,
            patch,
            policy,
            "request_patch_mismatch",
        )

    def test_invalid_contract_is_denied_on_the_queue(self) -> None:
        request = json.loads((ROOT.parent / "examples" / "request" / "normal.json").read_text(encoding="utf-8"))
        patch = json.loads((ROOT.parent / "examples" / "motor42_invalid_patch.json").read_text(encoding="utf-8"))
        policy = json.loads((ROOT.parent / "examples" / "policy_context" / "buyer-erp.json").read_text(encoding="utf-8"))
        self._assert_contract_denied(request, patch, policy, "missing")

    def _assert_contract_denied(
        self,
        request: dict,
        patch: dict,
        policy: dict,
        reason: str,
    ) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "tasks.sqlite3")
            job = accept_job(
                database,
                kind="purchase",
                material=str(request["material_id"]),
                idempotency_key=f"purchase-contract-{reason}",
                user_id="admin",
                body={"request": request, "connector": {}, "policy": policy, "patch": patch},
            )
            with self.assertLogs("purchase_os.runtime.queue_worker", level="WARNING") as logs:
                outcome = run_queued(database, job["task_id"])
            self.assertEqual(outcome["action"], "start")
            self.assertEqual(outcome["status"], "denied")
            self.assertEqual(outcome["reason"], reason)
            self.assertTrue(any("denied" in line for line in logs.output))
            recorded = query(database, job["task_id"])
            self.assertEqual(recorded["status"], "denied")
            self.assertEqual(recorded["reason"], reason)
            self.assertEqual(recorded["queued"], 0)
            with connect(database) as db:
                rows = db.execute("SELECT task_id FROM tasks").fetchall()
            self.assertEqual([str(row["task_id"]) for row in rows], [job["task_id"]])


class FlowBindingPathTests(unittest.TestCase):
    """队列用的任务库路径必须传到每一步，不能落回默认库。"""

    def test_every_purchase_step_gets_the_queue_path(self) -> None:
        seen: dict[str, str] = {}

        async def _start(request, connector, policy, patch, **kwargs):
            seen["start"] = kwargs["db_path"]
            return {"task_status": "completed"}

        async def _resume(patch_id, decision, **kwargs):
            seen["resume"] = kwargs["db_path"]
            return {"task_status": "completed"}

        async def _stop(task_id, **kwargs):
            seen["stop"] = kwargs["db_path"]
            return {"task_status": "cancelled"}

        job = {
            "task_id": "task-1",
            "user_id": "admin",
            "body": {"request": {}, "connector": {}, "policy": {}, "patch": {}},
        }
        binding = flow_for("purchase")
        with (
            patch("purchase_os.runtime.task_flows.run_purchase", _start),
            patch("purchase_os.runtime.task_flows.resume_purchase", _resume),
            patch("purchase_os.runtime.task_flows.terminate_purchase", _stop),
        ):
            asyncio.run(binding.start(job, "queue.sqlite3"))
            asyncio.run(
                binding.resume(
                    job,
                    {"type": "approval", "patch_id": "patch-1", "decision": {}},
                    "queue.sqlite3",
                )
            )
            asyncio.run(binding.stop(job, "queue.sqlite3"))
        self.assertEqual(
            seen,
            {"start": "queue.sqlite3", "resume": "queue.sqlite3", "stop": "queue.sqlite3"},
            "开工、恢复和终止都要带上同一条任务库路径",
        )

    def test_every_work_order_step_gets_the_queue_path(self) -> None:
        seen: dict[str, str] = {}

        async def _start(order, **kwargs):
            seen["start"] = kwargs["db_path"]
            return {"task_status": "completed"}

        async def _resume(patch_id, decision, **kwargs):
            seen["resume"] = kwargs["db_path"]
            return {"task_status": "completed"}

        async def _stop(task_id, **kwargs):
            seen["stop"] = kwargs["db_path"]
            return {"task_status": "cancelled"}

        job = {"task_id": "task-2", "user_id": "admin", "body": {"order": {}}}
        binding = flow_for("work_order")
        with (
            patch("purchase_os.runtime.task_flows.run_work_order", _start),
            patch("purchase_os.runtime.task_flows.resume_work_order", _resume),
            patch("purchase_os.runtime.task_flows.terminate_work_order", _stop),
        ):
            asyncio.run(binding.start(job, "queue.sqlite3"))
            asyncio.run(
                binding.resume(
                    job,
                    {"type": "approval", "patch_id": "patch-2", "decision": {}},
                    "queue.sqlite3",
                )
            )
            asyncio.run(binding.stop(job, "queue.sqlite3"))
        self.assertEqual(
            seen,
            {"start": "queue.sqlite3", "resume": "queue.sqlite3", "stop": "queue.sqlite3"},
            "开工、恢复和终止都要带上同一条任务库路径",
        )


if __name__ == "__main__":
    unittest.main()
