"""v2 计划：单 goal 图、缺槽位暂停、确认生成 artifact。"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.assistant.model import (  # noqa: E402
    LiveSlotModel,
    _load_prompts,
    sanitize_collect,
    sanitize_route,
    validate_collect_output,
    validate_route_output,
)
from purchase_os.assistant.identity import lab_buyer_identity  # noqa: E402
from purchase_os.assistant.plan import LivePlanner, sanitize_plan, validate_plan_output  # noqa: E402
from purchase_os.assistant.plan_service import cancel_plan, detail, resume_plan, start_plan  # noqa: E402
from purchase_os.persistence.assistant_store import STORE  # noqa: E402
from purchase_os.connectors.local_suite import LocalConnectorSuite  # noqa: E402
from purchase_os.persistence.file_snapshot import FileSnapshotStore  # noqa: E402
from purchase_os.tasks.api import record_outcome  # noqa: E402
from purchase_os.tasks.database import DEFAULT_DB  # noqa: E402


class FakePlanner:
    def __init__(self, plan: dict[str, Any]) -> None:
        self.plan_data = plan
        self.calls = 0

    async def plan(
        self, text: str, history: list[dict[str, str]] | None = None
    ) -> dict[str, Any]:
        del text, history
        self.calls += 1
        return self.plan_data


def _purchase_goal() -> dict[str, Any]:
    return {
        "goal_id": "g1",
        "kind": "purchase",
        "text": "买 2 个 MOTOR-42",
        "slots": {
            "material_id": "MOTOR-42",
            "supplier_id": "SUP-ACME",
            "quantity": 2,
            "unit_price": 80,
        },
        "depends_on": [],
    }


class FailingQueryConnector:
    async def query_inventory(self, request: dict[str, Any], controls: Any = None) -> dict[str, Any]:
        del request, controls
        raise RuntimeError("MCP 超时")


class AssistantPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        STORE.reset()
        self.folder = tempfile.TemporaryDirectory()
        self.store = FileSnapshotStore(Path(self.folder.name) / "snapshots")

    def tearDown(self) -> None:
        self.folder.cleanup()

    def test_prompt_plan_and_react_outputs_are_nested(self) -> None:
        prompts = _load_prompts()
        self.assertIsInstance(prompts["plan"]["output"]["goals"], list)
        self.assertEqual(
            prompts["plan"]["output"]["goals"][0]["kind"][0],
            "str",
        )
        self.assertIsInstance(prompts["react"]["output"]["arguments"], dict)
        self.assertNotIn("goals_json", prompts["plan"]["output"])
        self.assertNotIn("arguments_json", prompts["react"]["output"])

    def test_kind_enums_are_filled_from_contract(self) -> None:
        class Gateway:
            def __init__(self) -> None:
                self.instruct = ""

            async def request(self, **kwargs):
                self.instruct = kwargs["instruct"]
                return {}, {}

        gateway = Gateway()
        asyncio.run(LivePlanner(gateway=gateway).plan("你好"))
        self.assertIn("react", gateway.instruct)
        self.assertIn("purchase", gateway.instruct)
        self.assertNotIn("{{goal_kinds}}", gateway.instruct)
        asyncio.run(LiveSlotModel(gateway=gateway).route("你好"))
        self.assertIn("other", gateway.instruct)
        self.assertIn("purchase", gateway.instruct)
        self.assertNotIn("{{route_kinds}}", gateway.instruct)

    def test_plan_output_validator_rejects_bad_goals(self) -> None:
        valid = {
            "goals": [
                {"goal_id": "g1", "kind": "chat"},
                {"goal_id": "g2", "kind": "inventory", "depends_on": ["g1"]},
            ]
        }
        self.assertTrue(validate_plan_output(valid))
        self.assertFalse(validate_plan_output({"goals": []})["ok"])
        self.assertFalse(validate_plan_output({"goals": [{"goal_id": "g1", "kind": "write"}]})["ok"])
        self.assertFalse(
            validate_plan_output(
                {"goals": [{"goal_id": "g1", "kind": "chat"}, {"goal_id": "g1", "kind": "chat"}]}
            )["ok"]
        )
        self.assertFalse(
            validate_plan_output(
                {"goals": [{"goal_id": "g1", "kind": "chat", "depends_on": ["missing"]}]}
            )["ok"]
        )
        self.assertFalse(
            validate_plan_output(
                {
                    "goals": [
                        {"goal_id": "g1", "kind": "chat", "depends_on": ["g2"]},
                        {"goal_id": "g2", "kind": "chat", "depends_on": ["g1"]},
                    ]
                }
            )["ok"]
        )

    def test_sanitize_plan_rejects_bad_dependency_graph(self) -> None:
        cases = [
            [
                {"goal_id": "g1", "kind": "chat"},
                {"goal_id": "g1", "kind": "chat"},
            ],
            [{"goal_id": "g1", "kind": "chat", "depends_on": ["missing"]}],
            [{"goal_id": "g1", "kind": "chat", "depends_on": ["g1"]}],
            [
                {"goal_id": "g1", "kind": "chat", "depends_on": ["g2"]},
                {"goal_id": "g2", "kind": "chat", "depends_on": ["g1"]},
            ],
        ]
        for goals in cases:
            clean = sanitize_plan({"goals": goals})
            self.assertEqual(len(clean["goals"]), 1)
            self.assertEqual(clean["goals"][0].kind, "chat")
            self.assertIn("计划依赖不合法", clean["goals"][0].reply)
            self.assertTrue(clean["issues"])
            self.assertIn("dependency_invalid", {item["code"] for item in clean["issues"]})
        dropped = sanitize_plan({"goals": [{"goal_id": "g1", "kind": "write"}]})
        self.assertEqual(dropped["issues"][0]["code"], "goal_dropped")

    def test_start_plan_exposes_cleaning_issues(self) -> None:
        planner = FakePlanner({"goals": [{"goal_id": "g1", "kind": "write"}]})
        result = asyncio.run(
            start_plan(
                "做点什么",
                lab_buyer_identity(),
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["contract_issues"][0]["code"], "goal_dropped")

    def test_route_and_collect_validators(self) -> None:
        self.assertTrue(validate_route_output({"kind": "chat", "slot_updates": {}, "reply": ""}))
        self.assertFalse(validate_route_output({"kind": "unknown"})["ok"])
        self.assertFalse(validate_route_output({"kind": ""})["ok"])
        self.assertTrue(
            validate_route_output(
                {
                    "kind": "",
                    "clarify": {"question": "选哪个？", "options": ["A", "B"]},
                }
            )
        )
        self.assertTrue(validate_collect_output({"slot_updates": {"quantity": 2}, "reply": ""}))
        self.assertFalse(validate_collect_output({"slot_updates": {"bad": 1}})["ok"])
        route = sanitize_route({"kind": "bad", "slot_updates": {"bad": 1}})
        self.assertIn("kind_dropped", {item["code"] for item in route["issues"]})
        self.assertIn("slot_dropped", {item["code"] for item in route["issues"]})
        collected = sanitize_collect({"slot_updates": {"bad": 1}})
        self.assertIn("slot_dropped", {item["code"] for item in collected["issues"]})
    def test_purchase_goal_pauses_for_confirm_and_creates_artifact(self) -> None:
        planner = FakePlanner({"goals": [_purchase_goal()]})
        identity = lab_buyer_identity()
        started = asyncio.run(
            start_plan(
                "买 2 个 MOTOR-42",
                identity,
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        self.assertEqual(started["status"], "waiting")
        self.assertEqual(started["waiting"]["type"], "goal_confirm")
        self.assertEqual(started["plan"]["goals"][0]["status"], "waiting_confirm")

        finished = asyncio.run(
            resume_plan(
                started["task_id"],
                {"goal_id": "g1", "act": "confirm"},
                identity.user_id,
                resume_operation_id="confirm-1",
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        self.assertEqual(finished["status"], "waiting")
        self.assertEqual(finished["waiting"]["type"], "goal_ready")
        self.assertIsNotNone(finished["plan"]["goals"][0]["artifact"])

        submitted = asyncio.run(
            resume_plan(
                started["task_id"],
                {"goal_id": "g1", "act": "submit"},
                identity.user_id,
                resume_operation_id="submit-1",
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        self.assertEqual(submitted["status"], "completed")
        self.assertEqual(submitted["plan"]["goals"][0]["status"], "submitted")
        self.assertTrue(submitted["plan"]["goals"][0]["purchase_task_id"])

    def test_missing_slots_pause_for_input(self) -> None:
        goal = _purchase_goal()
        goal["slots"] = {}
        planner = FakePlanner({"goals": [goal]})
        identity = lab_buyer_identity()
        started = asyncio.run(
            start_plan(
                "买点电机",
                identity,
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        self.assertEqual(started["waiting"]["type"], "goal_input")
        filled = asyncio.run(
            resume_plan(
                started["task_id"],
                {
                    "goal_id": "g1",
                    "slot_updates": {
                        "material_id": "MOTOR-42",
                        "supplier_id": "SUP-ACME",
                        "quantity": 2,
                        "unit_price": 80,
                    },
                },
                identity.user_id,
                resume_operation_id="fill-1",
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        self.assertEqual(filled["status"], "waiting")
        self.assertEqual(filled["waiting"]["type"], "goal_confirm")

    def test_query_goal_runs_without_pause(self) -> None:
        planner = FakePlanner(
            {
                "goals": [
                    {
                        "goal_id": "g1",
                        "kind": "inventory",
                        "text": "查库存",
                        "slots": {"material_id": "MOTOR-42"},
                        "depends_on": [],
                    }
                ]
            }
        )
        identity = lab_buyer_identity()
        result = asyncio.run(
            start_plan(
                "查一下 MOTOR-42",
                identity,
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["plan"]["goals"][0]["status"], "completed")
        self.assertIn("available", result["plan"]["goals"][0]["result"])
        self.assertIn("available", result["plan"]["goals"][0]["result"]["decision_facts"])
        self.assertIn("display_summary", result["plan"]["goals"][0]["result"])

    def test_invalid_plan_falls_back_to_one_chat_goal(self) -> None:
        planner = FakePlanner({"goals": [], "reply": "请再说一次。"})
        identity = lab_buyer_identity()
        result = asyncio.run(
            start_plan(
                "嗯",
                identity,
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["plan"]["goals"][0]["kind"], "chat")

    def test_plan_accepts_slot_aliases(self) -> None:
        clean = sanitize_plan(
            {
                "goals": [
                    {
                        "goal_id": "g1",
                        "kind": "purchase",
                        "slots": {
                            "material": "MOTOR-42",
                            "supplier": "SUP-ACME",
                            "qty": 2,
                            "price": 80,
                        },
                    }
                ]
            }
        )
        slots = clean["goals"][0].slots
        self.assertEqual(slots["material_id"], "MOTOR-42")
        self.assertEqual(slots["supplier_id"], "SUP-ACME")
        self.assertEqual(slots["quantity"], 2)
        self.assertEqual(slots["unit_price"], 80)

    def test_two_goals_run_in_order(self) -> None:
        planner = FakePlanner(
            {
                "goals": [
                    {
                        "goal_id": "g1",
                        "kind": "inventory",
                        "text": "查库存",
                        "slots": {"material_id": "MOTOR-42"},
                        "depends_on": [],
                    },
                    {**_purchase_goal(), "goal_id": "g2", "depends_on": ["g1"]},
                ]
            }
        )
        identity = lab_buyer_identity()
        started = asyncio.run(
            start_plan(
                "查库存再买",
                identity,
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        goals = started["plan"]["goals"]
        self.assertEqual(goals[0]["status"], "completed")
        self.assertEqual(goals[1]["status"], "waiting_confirm")
        self.assertEqual(started["waiting"]["goal_id"], "g2")

        finished = asyncio.run(
            resume_plan(
                started["task_id"],
                {"goal_id": "g2", "act": "confirm"},
                identity.user_id,
                resume_operation_id="multi-confirm-1",
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        self.assertEqual(finished["waiting"]["type"], "goal_ready")
        submitted = asyncio.run(
            resume_plan(
                started["task_id"],
                {"goal_id": "g2", "act": "submit"},
                identity.user_id,
                resume_operation_id="multi-submit-1",
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        self.assertEqual(submitted["status"], "completed")
        self.assertEqual(len(submitted["plan"]["goals"]), 2)
        self.assertEqual(submitted["plan"]["goals"][1]["status"], "submitted")
        self.assertIn("采购已提交", submitted["reply"])

    def _run_partial(self, mode: str) -> dict[str, Any]:
        planner = FakePlanner(
            {
                "goals": [
                    _purchase_goal(),
                    {
                        "goal_id": "g2",
                        "kind": "inventory",
                        "text": "查库存",
                        "slots": {"material_id": "MOTOR-42"},
                        "depends_on": ["g1"],
                    },
                ]
            }
        )
        identity = lab_buyer_identity()
        started = asyncio.run(
            start_plan(
                "买完再查库存",
                identity,
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
                mode=mode,
            )
        )
        ready = asyncio.run(
            resume_plan(
                started["task_id"],
                {"goal_id": "g1", "act": "confirm"},
                identity.user_id,
                resume_operation_id=f"{mode}-confirm",
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        self.assertEqual(ready["waiting"]["type"], "goal_ready")
        return asyncio.run(
            resume_plan(
                started["task_id"],
                {"goal_id": "g1", "act": "submit"},
                identity.user_id,
                resume_operation_id=f"{mode}-submit",
                planner=planner,
                connector=FailingQueryConnector(),
                store=self.store,
            )
        )

    def test_best_effort_keeps_submitted_goal(self) -> None:
        result = self._run_partial("best_effort")
        goals = result["plan"]["goals"]
        self.assertEqual(goals[0]["status"], "submitted")
        self.assertEqual(goals[1]["status"], "failed")
        self.assertEqual(result["status"], "partial")

    def test_atomic_compensates_unwritten_purchase(self) -> None:
        result = self._run_partial("atomic")
        goals = result["plan"]["goals"]
        self.assertEqual(goals[0]["status"], "compensated")
        self.assertEqual(goals[1]["status"], "failed")
        self.assertEqual(result["plan"]["stage"], "compensated")
        self.assertEqual(result["status"], "failed")

    def test_submitted_purchase_status_is_refreshed(self) -> None:
        planner = FakePlanner({"goals": [_purchase_goal()]})
        identity = lab_buyer_identity()
        started = asyncio.run(
            start_plan(
                "买 2 个 MOTOR-42",
                identity,
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        asyncio.run(
            resume_plan(
                started["task_id"],
                {"goal_id": "g1", "act": "confirm"},
                identity.user_id,
                resume_operation_id="refresh-confirm",
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        submitted = asyncio.run(
            resume_plan(
                started["task_id"],
                {"goal_id": "g1", "act": "submit"},
                identity.user_id,
                resume_operation_id="refresh-submit",
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        purchase_id = submitted["plan"]["goals"][0]["purchase_task_id"]
        record_outcome(
            str(DEFAULT_DB),
            purchase_id,
            "MOTOR-42",
            "waiting_approval",
            reason="等待采购经理审批",
        )
        waiting = detail(started["task_id"], identity.user_id)
        self.assertEqual(waiting["plan"]["goals"][0]["purchase_status"], "waiting_approval")
        self.assertEqual(waiting["status"], "submitted")

        record_outcome(
            str(DEFAULT_DB),
            purchase_id,
            "MOTOR-42",
            "completed",
            approval="approved",
            record_id="ERP-1",
        )
        done = detail(started["task_id"], identity.user_id)
        self.assertEqual(done["plan"]["goals"][0]["status"], "completed")
        self.assertEqual(done["status"], "completed")

    def test_cancel_plan(self) -> None:
        planner = FakePlanner({"goals": [_purchase_goal()]})
        identity = lab_buyer_identity()
        started = asyncio.run(
            start_plan(
                "买 2 个 MOTOR-42",
                identity,
                planner=planner,
                connector=LocalConnectorSuite(),
                store=self.store,
            )
        )
        cancelled = cancel_plan(started["task_id"], identity.user_id)
        self.assertEqual(cancelled["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
