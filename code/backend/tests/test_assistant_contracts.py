"""助手输出契约的回归矩阵。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.assistant.model import (  # noqa: E402
    _load_prompts,
    sanitize_collect,
    sanitize_route,
    validate_collect_output,
    validate_route_output,
)
from purchase_os.assistant.plan import (  # noqa: E402
    sanitize_plan,
    validate_plan_output,
)
from purchase_os.assistant.react import (  # noqa: E402
    sanitize_decision,
    validate_react_output,
)
from purchase_os.llm.call import _cached_is_valid  # noqa: E402


class AssistantContractTests(unittest.TestCase):
    def test_nested_schema_is_not_a_json_string(self) -> None:
        prompts = _load_prompts()
        plan_output = prompts["plan"]["output"]
        route_output = prompts["route"]["output"]
        react_output = prompts["react"]["output"]
        self.assertIsInstance(plan_output["goals"], list)
        self.assertIsInstance(plan_output["goals"][0], dict)
        self.assertIsInstance(plan_output["goals"][0]["depends_on"], list)
        self.assertEqual(route_output["kind"][0], "str")
        self.assertIsInstance(react_output["arguments"], dict)
        self.assertNotIn("goals_json", plan_output)
        self.assertNotIn("arguments_json", react_output)

    def test_plan_contract_matrix(self) -> None:
        valid = {
            "goals": [
                {"goal_id": "g1", "kind": "chat"},
                {
                    "goal_id": "g2",
                    "kind": "inventory",
                    "slots": {"material_id": "MOTOR-42"},
                    "depends_on": ["g1"],
                },
            ]
        }
        self.assertTrue(validate_plan_output(valid))
        invalid_cases = [
            {},
            {"goals": []},
            {"goals": [{"goal_id": "g1", "kind": "write"}]},
            {"goals": [{"goal_id": "g1", "kind": "chat"}, {"goal_id": "g1", "kind": "chat"}]},
            {"goals": [{"goal_id": "g1", "kind": "chat", "slots": []}]},
            {"goals": [{"goal_id": "g1", "kind": "chat", "depends_on": "g2"}]},
            {"goals": [{"goal_id": "g1", "kind": "chat", "depends_on": ["g1"]}]},
            {"goals": [{"goal_id": "g1", "kind": "chat", "depends_on": ["missing"]}]},
            {
                "goals": [
                    {"goal_id": "g1", "kind": "chat", "depends_on": ["g2"]},
                    {"goal_id": "g2", "kind": "chat", "depends_on": ["g1"]},
                ]
            },
        ]
        for payload in invalid_cases:
            with self.subTest(payload=payload):
                self.assertFalse(validate_plan_output(payload)["ok"])

    def test_route_collect_and_react_contract_matrix(self) -> None:
        self.assertTrue(validate_route_output({"kind": "chat", "slot_updates": {}, "reply": ""}))
        self.assertTrue(
            validate_route_output(
                {
                    "kind": "",
                    "clarify": {"question": "选哪个？", "options": ["A", "B"]},
                }
            )
        )
        self.assertFalse(validate_route_output({"kind": ""})["ok"])
        self.assertFalse(validate_route_output({"kind": "unknown"})["ok"])
        self.assertFalse(validate_route_output({"kind": "chat", "slot_updates": []})["ok"])

        self.assertTrue(validate_collect_output({"slot_updates": {"quantity": 2}, "reply": ""}))
        self.assertFalse(validate_collect_output({"slot_updates": {"bad": 1}})["ok"])
        self.assertFalse(validate_collect_output({"slot_updates": []})["ok"])

        self.assertTrue(
            validate_react_output(
                {
                    "action": "tool",
                    "tool_id": "inventory.query",
                    "arguments": {"material_id": "MOTOR-42"},
                }
            )
        )
        self.assertTrue(validate_react_output({"action": "answer", "answer": "可以"}))
        self.assertTrue(validate_react_output({"action": "stop"}))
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

    def test_sanitizers_keep_repairs_visible(self) -> None:
        plan = sanitize_plan(
            {
                "goals": [
                    {"goal_id": "g1", "kind": "write"},
                ]
            }
        )
        self.assertEqual(plan["goals"][0].kind, "chat")
        self.assertTrue(plan["issues"])
        route = sanitize_route({"kind": "bad", "slot_updates": {"bad": 1}})
        self.assertIn("kind_dropped", {item["code"] for item in route["issues"]})
        self.assertIn("slot_dropped", {item["code"] for item in route["issues"]})
        collected = sanitize_collect({"slot_updates": {"bad": 1}})
        self.assertIn("slot_dropped", {item["code"] for item in collected["issues"]})
        decision = sanitize_decision({"action": "bad", "arguments": "bad"})
        self.assertEqual(decision.action, "stop")
        self.assertEqual(len(decision.issues), 2)

    def test_cache_hit_validation_supports_sync_async_and_failure(self) -> None:
        async def async_validator(data):
            return {"ok": data == {"summary": "ok"}}

        self.assertTrue(asyncio.run(_cached_is_valid({"summary": "ok"}, lambda data: True)))
        self.assertTrue(
            asyncio.run(_cached_is_valid({"summary": "ok"}, async_validator))
        )
        self.assertFalse(
            asyncio.run(_cached_is_valid({"summary": "stale"}, async_validator))
        )
        self.assertFalse(
            asyncio.run(_cached_is_valid({"summary": "ok"}, lambda data: False))
        )

        def boom(_data):
            raise RuntimeError("validator failure")

        self.assertFalse(asyncio.run(_cached_is_valid({"summary": "ok"}, boom)))


if __name__ == "__main__":
    unittest.main()
