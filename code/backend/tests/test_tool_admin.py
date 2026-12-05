"""R3 工具注册中心管理端和审计测试。"""

from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.api.routes.admin_tools import match_admin_tools  # noqa: E402
from purchase_os.application import tools as tools_service  # noqa: E402
from purchase_os.identity.permissions import capabilities_for_tool  # noqa: E402
from purchase_os.tools import admin  # noqa: E402
from purchase_os.tools.registry import ToolRegistry  # noqa: E402

CATALOG = ROOT / "src" / "purchase_os" / "tools" / "catalog" / "tools.yaml"


def _payload() -> dict:
    return yaml.safe_load(CATALOG.read_text(encoding="utf-8"))


class ToolAdminTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.overlay = Path(self.tmp.name) / "tool_registry.json"
        self.audit_path = Path(self.tmp.name) / "tool_registry_audit.jsonl"
        self._patches = [
            patch.object(admin, "registry_overlay_path", return_value=self.overlay),
            patch.object(
                admin,
                "settings",
                return_value=SimpleNamespace(data=SimpleNamespace(dir=Path(self.tmp.name))),
            ),
            patch(
                "purchase_os.tools.registry.registry_overlay_path",
                return_value=self.overlay,
            ),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in reversed(self._patches):
            item.stop()
        self.tmp.cleanup()

    def _new_definition(self) -> dict:
        item = copy.deepcopy(_payload()["tools"][0])
        item.update(
            {
                "tool_id": "procurement.inventory.audit",
                "display_name": "库存审计查询",
                "mcp_name": "query_inventory_audit",
                "react_alias": None,
                "allowed_in_react": False,
                "status": "draft",
            }
        )
        return item

    def test_create_publish_disable_and_audit(self) -> None:
        created = admin.create_tool(self._new_definition(), actor="admin")
        self.assertEqual(created.status, "draft")
        self.assertEqual(ToolRegistry.from_file().get(created.tool_id).status, "draft")
        self.assertNotIn(
            created.mcp_name,
            {tool.mcp_name for tool in ToolRegistry.from_file().active_tools()},
        )
        published = admin.publish_version(
            created.tool_id,
            "1.0.1",
            actor="admin",
            status="active",
        )
        self.assertEqual(published["status"], "active")
        self.assertIn(
            created.mcp_name,
            {tool.mcp_name for tool in ToolRegistry.from_file().active_tools()},
        )
        disabled = admin.disable_tool("procurement.inventory.query", actor="admin")
        self.assertEqual(disabled["status"], "disabled")
        self.assertNotIn(
            "query_inventory",
            {tool.mcp_name for tool in ToolRegistry.from_file().active_tools()},
        )
        self.assertEqual(capabilities_for_tool("query_inventory"), frozenset())
        events = admin.list_audit()
        self.assertEqual(
            {item["action"] for item in events},
            {"tool.registered", "tool.version.published", "tool.disabled"},
        )

    def test_only_admin_can_manage(self) -> None:
        with self.assertRaises(PermissionError):
            tools_service.list_tools("user")
        self.assertEqual(len(tools_service.list_tools("admin")["tools"]), 13)

    def test_admin_route_matching(self) -> None:
        self.assertEqual(match_admin_tools("/api/admin/tools"), ("list", ""))
        self.assertEqual(match_admin_tools("/api/admin/tools/audit"), ("audit", ""))
        self.assertEqual(
            match_admin_tools("/api/admin/tools/procurement.inventory.query"),
            ("detail", "procurement.inventory.query"),
        )
        self.assertEqual(
            match_admin_tools("/api/admin/tools/procurement.inventory.query/versions"),
            ("versions", "procurement.inventory.query"),
        )
        self.assertEqual(
            match_admin_tools("/api/admin/tools/procurement.inventory.query/disable"),
            ("disable", "procurement.inventory.query"),
        )
        self.assertIsNone(match_admin_tools("/api/admin/tools/x/unknown"))


if __name__ == "__main__":
    unittest.main()
