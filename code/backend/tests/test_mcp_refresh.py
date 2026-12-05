"""MCP 工具清单 TTL 刷新测试。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.mcp_link.client import MCPToolClient  # noqa: E402
from purchase_os.tools.registry import ToolRegistry  # noqa: E402


class FakeTarget:
    def __init__(self) -> None:
        self.list_calls = 0
        self.tools = []
        self._build_tools()

    def _build_tools(self) -> None:
        self.tools = []
        for descriptor in ToolRegistry.from_file(use_overlay=False).mcp_descriptors():
            self.tools.append(
                SimpleNamespace(
                    name=descriptor.name,
                    description=descriptor.description,
                    input_schema=descriptor.input_schema,
                    meta={
                        "risk_level": descriptor.risk_level,
                        "permission_tags": descriptor.capabilities,
                        "tool_id": descriptor.tool_id,
                        "version": descriptor.version,
                    },
                )
            )

    async def list_tools(self):
        self.list_calls += 1
        return list(self.tools)

    async def call_tool(self, name, arguments=None):
        del arguments
        return SimpleNamespace(data={"ok": True, "name": name})


class McpRefreshTests(unittest.TestCase):
    def test_list_tools_loads_catalog(self) -> None:
        target = FakeTarget()
        client = MCPToolClient(target, principal="admin", refresh_seconds=10)
        client._client = target
        tools = asyncio.run(client.list_tools())
        self.assertEqual(len(tools), 13)
        self.assertEqual(target.list_calls, 1)

    def test_call_tool_refreshes_stale_catalog(self) -> None:
        target = FakeTarget()
        client = MCPToolClient(target, principal="admin", refresh_seconds=10)
        client._client = target
        asyncio.run(client.list_tools())
        target.tools = [tool for tool in target.tools if tool.name != "query_inventory"]
        client._catalog_at = monotonic() - 100
        with self.assertRaises(RuntimeError):
            asyncio.run(client.call_tool("query_inventory"))
        self.assertEqual(target.list_calls, 2)


if __name__ == "__main__":
    unittest.main()
