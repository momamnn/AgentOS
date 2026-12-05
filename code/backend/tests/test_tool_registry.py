"""R1 ToolRegistry 的加载、投影和过滤测试。"""

from __future__ import annotations

import asyncio
import copy
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.identity.permissions import (  # noqa: E402
    TOOL_CAPABILITIES,
    capabilities_for_principal,
)
from purchase_os.mcp_tools.server import create_tool_server  # noqa: E402
from purchase_os.tools.registry import ToolRegistry, ToolRegistryError  # noqa: E402
from purchase_os.tools.runtime import ToolRuntime, ToolRuntimeError  # noqa: E402

CATALOG = ROOT / "src" / "purchase_os" / "tools" / "catalog" / "tools.yaml"


def _payload() -> dict:
    return yaml.safe_load(CATALOG.read_text(encoding="utf-8"))


class ToolRegistryTests(unittest.TestCase):
    def test_loads_thirteen_active_tools_and_projections(self) -> None:
        registry = ToolRegistry.from_file(CATALOG)
        self.assertEqual(len(registry.active_tools()), 13)
        self.assertEqual(len(registry.mcp_descriptors()), 13)
        self.assertEqual(registry.capabilities_projection(), dict(TOOL_CAPABILITIES))
        react = {item["tool_id"]: item for item in registry.react_catalog()}
        expected = {
            "inventory.query": ["material_id"],
            "material.suppliers": [],
            "contract.retrieve": ["material_id", "supplier_id"],
            "budget.check": ["material_id", "unit_price"],
            "supplier.risk": ["material_id"],
            "documents.search": ["material_id"],
        }
        self.assertEqual(set(react), set(expected))
        for alias, required in expected.items():
            self.assertEqual(react[alias]["required"], required)
            self.assertEqual(registry.by_react_alias(alias).side_effect, "read")

    def test_mcp_server_registers_active_registry_tools(self) -> None:
        server = create_tool_server()
        tools = asyncio.run(server.list_tools())
        self.assertEqual({tool.name for tool in tools}, set(TOOL_CAPABILITIES))
        by_name = {tool.name: tool for tool in tools}
        self.assertEqual(
            by_name["query_inventory"].meta["tool_id"],
            "procurement.inventory.query",
        )
        self.assertEqual(
            by_name["write_back_erp"].meta["version"],
            "1.0.0",
        )
        self.assertEqual(
            by_name["write_back_erp"].meta["permission_tags"],
            ["procurement:write"],
        )

    def test_principal_and_environment_filters(self) -> None:
        registry = ToolRegistry.from_file(CATALOG)
        self.assertEqual(len(registry.visible_to(capabilities_for_principal("admin"))), 13)
        self.assertEqual(len(registry.visible_to_principal("admin")), 13)
        user_tools = registry.visible_to_principal("user")
        self.assertIn("query_inventory", {tool.mcp_name for tool in user_tools})
        self.assertNotIn("write_back_erp", {tool.mcp_name for tool in user_tools})
        self.assertNotIn("query_equipment_profile", {tool.mcp_name for tool in user_tools})

        prod_payload = copy.deepcopy(_payload())
        prod_payload["tools"][0]["environments"] = ["prod"]
        dev = ToolRegistry.from_payload(prod_payload, environment="dev")
        prod = ToolRegistry.from_payload(prod_payload, environment="prod")
        self.assertEqual(len(dev.active_tools()), 12)
        self.assertEqual(len(prod.active_tools()), 13)

    def test_invalid_catalog_fails_closed(self) -> None:
        duplicate = copy.deepcopy(_payload())
        duplicate["tools"][1]["tool_id"] = duplicate["tools"][0]["tool_id"]
        with self.assertRaises(ToolRegistryError):
            ToolRegistry.from_payload(duplicate)

        react_write = copy.deepcopy(_payload())
        react_write["tools"][6]["allowed_in_react"] = True
        react_write["tools"][6]["react_alias"] = "erp.write"
        with self.assertRaises(ToolRegistryError):
            ToolRegistry.from_payload(react_write)

    def test_runtime_requires_all_active_handlers(self) -> None:
        registry = ToolRegistry.from_file(CATALOG)
        with self.assertRaises(ToolRuntimeError):
            ToolRuntime(registry, {})
        handlers = {tool.handler: (lambda: None) for tool in registry.all_tools()}
        runtime = ToolRuntime(registry, handlers)
        self.assertEqual(runtime.tool("procurement.inventory.query").mcp_name, "query_inventory")
        self.assertIs(runtime.mcp_handler("query_inventory"), handlers["query_inventory"])
        with self.assertRaises(ToolRuntimeError):
            runtime.handler("missing.tool")


if __name__ == "__main__":
    unittest.main()
