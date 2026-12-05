"""MCP 读/写 Server 路由测试。"""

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

from purchase_os.mcp_link.endpoint import mcp_targets  # noqa: E402
from purchase_os.mcp_link.router import MCPToolRouter  # noqa: E402
from purchase_os.mcp_tools.protocols import ToolDescriptor  # noqa: E402
from purchase_os.mcp_tools.server import create_tool_server  # noqa: E402


def _descriptor(name: str) -> ToolDescriptor:
    return ToolDescriptor(
        name=name,
        description=name,
        input_schema={},
        permission_tags=[],
        risk_level="low",
    )


class FakeClient:
    def __init__(self, name: str, tools: list[str]) -> None:
        self.name = name
        self.tools = tools
        self.calls: list[str] = []
        self.healthy = True
        self.last_error = ""
        self.fail_calls = False

    async def list_tools(self) -> list[ToolDescriptor]:
        return [_descriptor(item) for item in self.tools]

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        del arguments
        if self.fail_calls:
            raise ConnectionError(f"{self.name} down")
        self.calls.append(name)
        return {"server": self.name, "tool": name}

    async def ping(self) -> bool:
        return self.healthy

    def mark_unhealthy(self, exc) -> None:
        self.healthy = False
        self.last_error = str(exc)

    async def list_resources(self):
        return []

    async def read_resource(self, uri: str) -> str:
        raise RuntimeError(uri)

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None


class McpRouterTests(unittest.TestCase):
    def test_routes_by_tool_name(self) -> None:
        read = FakeClient("read", ["query_inventory"])
        write = FakeClient("write", ["write_back_erp"])
        router = MCPToolRouter([read, write])
        tools = asyncio.run(router.list_tools())
        self.assertEqual({item.name for item in tools}, {"query_inventory", "write_back_erp"})
        self.assertEqual(
            asyncio.run(router.call_tool("write_back_erp")),
            {"server": "write", "tool": "write_back_erp"},
        )
        self.assertEqual(write.calls, ["write_back_erp"])
        self.assertEqual(read.calls, [])

    def test_duplicate_tool_name_fails_over_to_next_server(self) -> None:
        primary = FakeClient("read-a", ["query_inventory"])
        replica = FakeClient("read-b", ["query_inventory"])
        router = MCPToolRouter([primary, replica])
        tools = asyncio.run(router.list_tools())
        self.assertEqual([item.name for item in tools], ["query_inventory"])
        primary.fail_calls = True
        result = asyncio.run(router.call_tool("query_inventory"))
        self.assertEqual(result["server"], "read-b")
        self.assertFalse(primary.healthy)

    def test_explicit_routes_take_precedence(self) -> None:
        mcp = SimpleNamespace(
            routes=[
                {"name": "read-a", "url": "http://read-a:8765/mcp", "token": "a"},
                {"name": "read-b", "url": "http://read-b:8765/mcp", "token": "b"},
            ]
        )
        with patch(
            "purchase_os.mcp_link.endpoint.settings",
            return_value=SimpleNamespace(mcp=mcp),
        ):
            self.assertEqual(
                mcp_targets(),
                [
                    ("read-a", "http://read-a:8765/mcp", "a"),
                    ("read-b", "http://read-b:8765/mcp", "b"),
                ],
            )

    def test_server_tool_set_filters_read_and_write(self) -> None:
        for tool_set, expected in (("read", 9), ("write", 4), ("all", 13)):
            mcp = SimpleNamespace(
                tool_set=tool_set,
                token="",
                tokens={},
                user_tokens={},
                jwt_public_key="",
                jwt_jwks_uri="",
            )
            with patch(
                "purchase_os.mcp_tools.server.settings",
                return_value=SimpleNamespace(mcp=mcp),
            ):
                server = create_tool_server()
            self.assertEqual(len(asyncio.run(server.list_tools())), expected, tool_set)


if __name__ == "__main__":
    unittest.main()
