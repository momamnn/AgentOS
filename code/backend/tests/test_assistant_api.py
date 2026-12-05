"""助手 v2 API：开始、恢复、取消、详情和左栏。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from purchase_os.application.assistant import (  # noqa: E402
    cancel_assistant,
    continue_assistant,
    list_assistant,
    list_material_suppliers,
    resume_assistant,
    start_assistant,
    task_detail,
)
from purchase_os.api.routes.assistant import match_assistant  # noqa: E402
from purchase_os.persistence.assistant_store import STORE  # noqa: E402
from purchase_os.connectors.local_suite import LocalConnectorSuite  # noqa: E402
from tests.test_assistant_plan import FakePlanner  # noqa: E402


def _purchase_goal() -> dict[str, Any]:
    return {
        "goal_id": "g1",
        "kind": "purchase",
        "text": "买 10 个 MOTOR-42",
        "slots": {
            "material_id": "MOTOR-42",
            "supplier_id": "SUP-ACME",
            "quantity": 10,
            "unit_price": 2850,
        },
        "depends_on": [],
    }


class AssistantApiTests(unittest.TestCase):
    def setUp(self) -> None:
        STORE.reset()

    def test_paths(self) -> None:
        self.assertEqual(match_assistant("/api/assistant/tasks"), ("start", ""))
        self.assertEqual(match_assistant("/api/assistant/tasks/intent-1"), ("detail", "intent-1"))
        self.assertEqual(match_assistant("/api/assistant/sessions"), ("sessions", ""))
        self.assertEqual(
            match_assistant("/api/assistant/sessions/sess-1"),
            ("session_detail", "sess-1"),
        )
        self.assertEqual(match_assistant("/api/assistant/tasks/intent-1/continue"), ("continue", "intent-1"))
        self.assertEqual(match_assistant("/api/assistant/tasks/intent-1/resume"), ("resume", "intent-1"))
        self.assertEqual(match_assistant("/api/assistant/tasks/intent-1/cancel"), ("cancel", "intent-1"))
        self.assertIsNone(match_assistant("/api/assistant/tasks/intent-1/dispatch"))
        self.assertIsNone(match_assistant("/api/purchase"))

    def test_continue_uses_same_task_for_next_chat_turn(self) -> None:
        planner = FakePlanner({"goals": [{"goal_id": "g1", "kind": "chat", "reply": "你好"}]})
        opened = asyncio.run(
            start_assistant(
                {"text": "你好"},
                "buyer_001",
                "continue-key-1",
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        self.assertEqual(opened["status"], "completed")
        continued = asyncio.run(
            continue_assistant(
                opened["task_id"],
                {"text": "再说一句"},
                "buyer_001",
                "continue-key-2",
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        self.assertEqual(continued["task_id"], opened["task_id"])
        self.assertEqual(continued["status"], "completed")
        self.assertEqual(planner.calls, 2)
        messages = task_detail(opened["task_id"], "buyer_001")["messages"]
        self.assertEqual(
            [item["text"] for item in messages if item["who"] == "user"],
            ["你好", "再说一句"],
        )

    def test_confirm_button_creates_artifact(self) -> None:
        planner = FakePlanner({"goals": [_purchase_goal()]})
        opened = asyncio.run(
            start_assistant(
                {"text": "采购"},
                "buyer_001",
                "api-key-1",
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        self.assertEqual(opened["status"], "waiting")
        self.assertEqual(opened["waiting"]["type"], "goal_confirm")
        finished = asyncio.run(
            resume_assistant(
                opened["task_id"],
                {"goal_id": "g1", "act": "confirm"},
                "buyer_001",
                "resume-api-1",
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        self.assertEqual(finished["status"], "waiting")
        self.assertEqual(finished["waiting"]["type"], "goal_ready")
        self.assertEqual(
            finished["plan"]["goals"][0]["artifact"]["body"]["patch"]["risk_level"],
            "high",
        )
        submitted = asyncio.run(
            resume_assistant(
                opened["task_id"],
                {"goal_id": "g1", "act": "submit"},
                "buyer_001",
                "resume-api-2",
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        self.assertEqual(submitted["status"], "completed")
        self.assertTrue(submitted["plan"]["goals"][0]["purchase_task_id"])
        row = list_assistant("buyer_001")["items"][0]
        self.assertTrue(row["title"].startswith("PR-"))
        history = task_detail(opened["task_id"], "buyer_001")["messages"]
        self.assertIn("确认采购单", [item["text"] for item in history])
        self.assertIn("提交采购单", [item["text"] for item in history])
        cancelled = cancel_assistant(finished["task_id"], "buyer_001")
        self.assertEqual(cancelled["status"], "cancelled")

    def test_sidebar_and_detail(self) -> None:
        planner = FakePlanner({"goals": [_purchase_goal()]})
        opened = asyncio.run(
            start_assistant(
                {"text": "采购"},
                "buyer_001",
                "api-key-list",
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        buyer = list_assistant("buyer_001")["items"]
        other = list_assistant("service_engineer_001")["items"]
        self.assertEqual(buyer[0]["task_id"], opened["task_id"])
        self.assertEqual(buyer[0]["summary"], "待确认采购单")
        self.assertGreater(buyer[0]["updated_at"], 0)
        self.assertEqual(other, [])

        detail = task_detail(opened["task_id"], "buyer_001")
        self.assertEqual(detail["task"]["task_id"], opened["task_id"])
        self.assertEqual(detail["messages"][0], {"who": "user", "text": "采购"})
        self.assertEqual(detail["messages"][1]["who"], "assistant")
        with self.assertRaises(ValueError):
            task_detail(opened["task_id"], "service_engineer_001")

    def test_revise_from_ready_updates_card(self) -> None:
        planner = FakePlanner({"goals": [_purchase_goal()]})
        opened = asyncio.run(
            start_assistant(
                {"text": "采购"},
                "buyer_001",
                "api-key-revise",
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        ready = asyncio.run(
            resume_assistant(
                opened["task_id"],
                {"goal_id": "g1", "act": "confirm"},
                "buyer_001",
                "revise-confirm-1",
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        self.assertEqual(ready["waiting"]["type"], "goal_ready")
        revised = asyncio.run(
            resume_assistant(
                opened["task_id"],
                {"goal_id": "g1", "act": "revise", "quantity": 3, "unit_price": 100},
                "buyer_001",
                "revise-save-1",
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        self.assertEqual(revised["status"], "waiting")
        self.assertEqual(revised["waiting"]["type"], "goal_confirm")
        self.assertEqual(revised["waiting"]["card"]["quantity"], 3)
        self.assertEqual(revised["waiting"]["card"]["unit_price"], 100)

    def test_cancel_before_publish(self) -> None:
        planner = FakePlanner({"goals": [_purchase_goal()]})
        opened = asyncio.run(
            start_assistant(
                {"text": "采购"},
                "buyer_001",
                "api-key-2",
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        cancelled = cancel_assistant(opened["task_id"], "buyer_001")
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(cancelled["plan"]["stage"], "cancelled")

    def test_inventory_goal_completes(self) -> None:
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
        opened = asyncio.run(
            start_assistant(
                {"text": "查库存"},
                "buyer_001",
                "api-key-inventory",
                planner=planner,
                connector=LocalConnectorSuite(),
            )
        )
        self.assertEqual(opened["status"], "completed")
        self.assertEqual(opened["plan"]["goals"][0]["status"], "completed")
        self.assertIn("available", opened["plan"]["goals"][0]["result"])
        self.assertEqual(len(opened["tool_calls"]), 1)
        self.assertEqual(opened["tool_calls"][0]["tool_id"], "inventory.query")
        self.assertEqual(opened["tool_calls"][0]["status"], "ok")
        self.assertEqual(opened["tool_calls"][0]["principal"], "purchase-os-service")

    def test_material_supplier_query_returns_bindings(self) -> None:
        found = asyncio.run(
            list_material_suppliers("buyer_001", open_connector=_local_connector)
        )
        self.assertGreaterEqual(len(found["items"]), 5)
        first = found["items"][0]
        self.assertEqual(first["material_id"], "MOTOR-42")
        self.assertEqual(first["name"], "主轴电机")
        self.assertEqual(first["supplier_id"], "SUP-ACME")
        self.assertEqual(first["supplier_name"], "艾克美")
        self.assertIn("SP-FAN-09", [item["material_id"] for item in found["items"]])


from contextlib import asynccontextmanager  # noqa: E402


@asynccontextmanager
async def _local_connector(user_id: str, tenant_id: str):
    del user_id, tenant_id
    yield LocalConnectorSuite()


if __name__ == "__main__":
    unittest.main()
