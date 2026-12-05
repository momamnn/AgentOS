"""助手 react goal：只读工具选择、观察回边和终止条件。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from purchase_os.assistant.identity import identity_for_login  # noqa: E402
from purchase_os.assistant.plan_service import start_plan  # noqa: E402
from purchase_os.connectors.local_suite import LocalConnectorSuite  # noqa: E402
from tests.test_assistant_plan import FakePlanner  # noqa: E402
from purchase_os.assistant.react import sanitize_decision, validate_react_output  # noqa: E402


class FakeReact:
    def __init__(self, decisions: list[dict[str, Any]]) -> None:
        self.decisions = list(decisions)
        self.calls = 0
        self.finalize_calls = 0
        self.reflection_calls = 0

    async def decide(
        self,
        question: str,
        history: list[dict[str, str]],
        observations: list[dict[str, Any]],
        *,
        step: int,
        max_steps: int,
    ) -> Any:
        del question, history, observations, step, max_steps
        self.calls += 1
        item = self.decisions.pop(0) if self.decisions else {"action": "stop"}
        from purchase_os.assistant.react import sanitize_decision

        return sanitize_decision(item)

    async def finalize(self, question, history, observations):
        del question, history, observations
        self.finalize_calls += 1
        return "综合结论：目前能确认的信息。"

    async def reflect(self, question, observations, answer):
        del question, observations, answer
        self.reflection_calls += 1
        return ["复核提示：确认证据覆盖。"]


def _plan() -> dict[str, Any]:
    return {"goals": [{"goal_id": "g1", "kind": "react", "text": "查清楚 MOTOR-42"}]}


class AssistantReactTests(unittest.TestCase):
    def test_react_output_validator_rejects_bad_actions(self) -> None:
        self.assertTrue(
            validate_react_output(
                {
                    "action": "tool",
                    "tool_id": "inventory.query",
                    "arguments": {"material_id": "MOTOR-42"},
                }
            )
        )
        self.assertFalse(validate_react_output({"action": "write"})["ok"])
        self.assertFalse(
            validate_react_output(
                {"action": "tool", "tool_id": "write_back_erp", "arguments": {}}
            )["ok"]
        )
        self.assertFalse(
            validate_react_output(
                {"action": "tool", "tool_id": "inventory.query", "arguments": {}}
            )["ok"]
        )
        self.assertFalse(validate_react_output({"action": "answer", "answer": ""})["ok"])
        repaired = sanitize_decision({"action": "bad", "arguments": "not-an-object"})
        self.assertEqual(repaired.action, "stop")
        self.assertEqual(len(repaired.issues), 2)

    def test_tool_observation_returns_to_next_decision(self) -> None:
        model = FakeReact(
            [
                {
                    "action": "tool",
                    "tool_id": "inventory.query",
                    "arguments": {"material_id": "MOTOR-42"},
                },
                {"action": "answer", "answer": "库存可以确认。"},
            ]
        )
        result = asyncio.run(
            start_plan(
                "查清楚 MOTOR-42",
                identity_for_login("admin"),
                planner=FakePlanner(_plan()),
                connector=LocalConnectorSuite(),
                react_model=model,
            )
        )
        self.assertEqual(result["status"], "completed")
        react = result["plan"]["goals"][0]["react"]
        self.assertEqual(len(react["observations"]), 1)
        observation = react["observations"][0]
        self.assertEqual(observation["tool_id"], "inventory.query")
        self.assertTrue(observation["display_summary"])
        self.assertIn("available", observation["decision_facts"])
        self.assertIn("available", result["tool_calls"][0]["decision_facts"])
        self.assertEqual(model.calls, 2)
        self.assertEqual(model.finalize_calls, 0)
        self.assertIn("inventory.query", [item["tool_id"] for item in result["tool_calls"]])

    def test_forbidden_write_tool_fails_closed(self) -> None:
        model = FakeReact(
            [{"action": "tool", "tool_id": "write_back_erp", "arguments": {}}]
        )
        result = asyncio.run(
            start_plan(
                "查清楚",
                identity_for_login("admin"),
                planner=FakePlanner(_plan()),
                connector=LocalConnectorSuite(),
                react_model=model,
            )
        )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["plan"]["goals"][0]["error"], "工具不在只读目录：write_back_erp")

    def test_max_steps_stops_the_loop(self) -> None:
        decisions = [
            {
                "action": "tool",
                "tool_id": "inventory.query",
                "arguments": {"material_id": f"M-{index}"},
            }
            for index in range(4)
        ]
        model = FakeReact(decisions)
        result = asyncio.run(
            start_plan(
                "查清楚",
                identity_for_login("admin"),
                planner=FakePlanner(_plan()),
                connector=LocalConnectorSuite(),
                react_model=model,
            )
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(result["plan"]["goals"][0]["react"]["observations"]), 4)
        self.assertEqual(model.finalize_calls, 1)
        self.assertEqual(model.reflection_calls, 0)
        self.assertIn("综合结论", result["plan"]["goals"][0]["reply"])

    def test_reflection_is_optional_and_does_not_rewrite_answer(self) -> None:
        decisions = [
            {
                "action": "tool",
                "tool_id": "inventory.query",
                "arguments": {"material_id": f"M-{index}"},
            }
            for index in range(4)
        ]
        model = FakeReact(decisions)
        with patch(
            "purchase_os.assistant.plan_flow.settings",
            return_value=SimpleNamespace(
                assistant=SimpleNamespace(react_reflection=True)
            ),
        ):
            result = asyncio.run(
                start_plan(
                    "查清楚",
                    identity_for_login("admin"),
                    planner=FakePlanner(_plan()),
                    connector=LocalConnectorSuite(),
                    react_model=model,
                )
            )
        goal = result["plan"]["goals"][0]
        self.assertEqual(model.reflection_calls, 1)
        self.assertEqual(goal["reply"], "综合结论：目前能确认的信息。")
        self.assertEqual(goal["react"]["reflection"], ["复核提示：确认证据覆盖。"])


if __name__ == "__main__":
    unittest.main()
