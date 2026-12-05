"""MCP 懒连接：不查工具就不建立连接。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.application.assistant import start_assistant  # noqa: E402
from purchase_os.mcp_link.session import LazyMcpConnector  # noqa: E402
from purchase_os.persistence.assistant_store import STORE  # noqa: E402
from tests.test_assistant_plan import FakePlanner, _purchase_goal  # noqa: E402


class FakeConnector:
    async def query_inventory(self, request: dict[str, Any]) -> dict[str, Any]:
        del request
        return {"available": 3, "reorder_point": 1}


class ExplodingConnector:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"纯采购对话不应使用连接器：{name}")


class LazyMcpTests(unittest.TestCase):
    def setUp(self) -> None:
        STORE.reset()

    def test_connect_only_on_first_tool_call(self) -> None:
        events: list[str] = []

        @asynccontextmanager
        async def fake_open(settings: Any, **kwargs: Any):
            del settings, kwargs
            events.append("open")
            yield FakeConnector()

        connector = LazyMcpConnector({}, opener=fake_open)
        self.assertEqual(events, [])
        result = asyncio.run(connector.query_inventory({"material_id": "MOTOR-42"}))
        self.assertEqual(result["available"], 3)
        self.assertEqual(events, ["open"])
        asyncio.run(connector.close())

    def test_principal_is_passed_to_lazy_opener(self) -> None:
        captured: dict[str, Any] = {}

        @asynccontextmanager
        async def fake_open(settings: Any, **kwargs: Any):
            del settings
            captured.update(kwargs)
            yield FakeConnector()

        connector = LazyMcpConnector(
            {},
            user_id="rd",
            tenant_id="hy-equipment",
            principal="purchase-os-service",
            opener=fake_open,
        )
        asyncio.run(connector.query_inventory({"material_id": "MOTOR-42"}))
        self.assertEqual(captured["user_id"], "rd")
        self.assertEqual(captured["tenant_id"], "hy-equipment")
        self.assertEqual(captured["principal"], "purchase-os-service")
        asyncio.run(connector.close())

    def test_purchase_turn_never_uses_connector(self) -> None:
        planner = FakePlanner({"goals": [_purchase_goal()]})
        result = asyncio.run(
            start_assistant(
                {"text": "采购电机"},
                "buyer_001",
                "lazy-key-1",
                planner=planner,
                connector=ExplodingConnector(),
            )
        )
        self.assertEqual(result["status"], "waiting")
        self.assertEqual(result["waiting"]["type"], "goal_confirm")


if __name__ == "__main__":
    unittest.main()
