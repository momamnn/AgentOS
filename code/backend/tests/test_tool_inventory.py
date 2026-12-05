"""P0 工具盘点的结构校验。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.identity.permissions import TOOL_CAPABILITIES  # noqa: E402
from purchase_os.tools.registry import ToolRegistry  # noqa: E402

CATALOG = ROOT / "src" / "purchase_os" / "tools" / "catalog" / "tools.yaml"


def _catalog() -> dict:
    return yaml.safe_load(CATALOG.read_text(encoding="utf-8"))


class ToolInventoryTests(unittest.TestCase):
    def test_catalog_has_thirteen_complete_definitions(self) -> None:
        payload = _catalog()
        tools = payload["tools"]
        self.assertEqual(len(tools), 13)
        self.assertEqual(len({item["tool_id"] for item in tools}), 13)
        self.assertEqual(len({item["mcp_name"] for item in tools}), 13)
        for item in tools:
            with self.subTest(tool=item["tool_id"]):
                self.assertTrue(item["display_name"])
                self.assertTrue(item["description"])
                self.assertTrue(item["owner"])
                self.assertTrue(item["version"])
                self.assertIn("input_schema", item)
                self.assertIn("output_schema", item)
                self.assertTrue(item["capabilities"])
                self.assertIn(item["side_effect"], {"read", "approval", "write"})
                self.assertTrue(item["environments"])

    def test_catalog_matches_mcp_permissions_and_react(self) -> None:
        tools = _catalog()["tools"]
        by_mcp = {item["mcp_name"]: item for item in tools}
        self.assertEqual(set(by_mcp), set(TOOL_CAPABILITIES))
        for mcp_name, item in by_mcp.items():
            self.assertEqual(
                frozenset(item["capabilities"]),
                TOOL_CAPABILITIES[mcp_name],
                mcp_name,
            )
        react_aliases = {item["react_alias"] for item in tools if item["allowed_in_react"]}
        registry = ToolRegistry.from_file()
        self.assertEqual(
            react_aliases,
            {item["tool_id"] for item in registry.react_catalog()},
        )
        for item in tools:
            if item["side_effect"] == "write":
                self.assertFalse(item["allowed_in_react"])
        for item in tools:
            self.assertTrue(item["handler"], item["tool_id"])


if __name__ == "__main__":
    unittest.main()
