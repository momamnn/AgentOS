"""工具能力标签和工具映射的静态规则。"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.connectors.errors import ConnectorError  # noqa: E402
from purchase_os.identity.permissions import (  # noqa: E402
    ALL_CAPABILITIES,
    DOCUMENT_READ,
    FINANCE_READ,
    PRINCIPAL_CAPABILITIES,
    PROCUREMENT_APPROVE,
    PROCUREMENT_READ,
    PROCUREMENT_WRITE,
    ROLE_CAPABILITIES,
    SERVICE_PRINCIPAL,
    SERVICE_READ,
    SERVICE_WRITE,
    TOOL_CAPABILITIES,
    capabilities_for_principal,
    capabilities_for_role,
    capabilities_for_tool,
    known_tool,
)

_EXPECTED = {
    "query_inventory": {PROCUREMENT_READ},
    "query_material_suppliers": {PROCUREMENT_READ},
    "retrieve_contract": {PROCUREMENT_READ},
    "check_budget": {FINANCE_READ},
    "supplier_risk": {PROCUREMENT_READ},
    "search_documents": {DOCUMENT_READ},
    "query_equipment_profile": {SERVICE_READ},
    "retrieve_repair_history": {SERVICE_READ},
    "query_spare_parts": {SERVICE_READ},
    "request_approval": {PROCUREMENT_APPROVE},
    "write_back_erp": {PROCUREMENT_WRITE},
    "create_work_order": {SERVICE_WRITE},
    "record_field_feedback": {SERVICE_WRITE},
}


class RoleCapabilityTests(unittest.TestCase):
    def test_admin_and_service_have_all_capabilities(self) -> None:
        self.assertEqual(ROLE_CAPABILITIES["admin"], ALL_CAPABILITIES)
        self.assertEqual(PRINCIPAL_CAPABILITIES[SERVICE_PRINCIPAL], ALL_CAPABILITIES)

    def test_rd_can_read_and_approve_but_not_write(self) -> None:
        caps = capabilities_for_role("rd")
        self.assertIn(PROCUREMENT_READ, caps)
        self.assertIn(PROCUREMENT_APPROVE, caps)
        self.assertIn(FINANCE_READ, caps)
        self.assertIn(DOCUMENT_READ, caps)
        self.assertIn(SERVICE_READ, caps)
        self.assertNotIn(PROCUREMENT_WRITE, caps)
        self.assertNotIn(SERVICE_WRITE, caps)

    def test_user_is_read_only(self) -> None:
        caps = capabilities_for_role("user")
        self.assertEqual(
            caps,
            frozenset({PROCUREMENT_READ, FINANCE_READ, DOCUMENT_READ}),
        )
        self.assertFalse(caps & {PROCUREMENT_WRITE, SERVICE_WRITE, PROCUREMENT_APPROVE})

    def test_unknown_role_and_principal_are_empty(self) -> None:
        self.assertEqual(capabilities_for_role("missing"), frozenset())
        self.assertEqual(capabilities_for_principal("missing"), frozenset())
        self.assertEqual(capabilities_for_principal("admin"), ALL_CAPABILITIES)


class ServerAuthorizationTests(unittest.TestCase):
    def test_service_principal_can_call_all_tools(self) -> None:
        from purchase_os.mcp_tools.server import _authorize

        for tool_id in TOOL_CAPABILITIES:
            _authorize(SERVICE_PRINCIPAL, tool_id)

    def test_role_limits_are_enforced(self) -> None:
        from purchase_os.mcp_tools.server import _authorize

        _authorize("rd", "query_inventory")
        _authorize("user", "query_inventory")
        with self.assertRaises(ConnectorError) as caught:
            _authorize("rd", "write_back_erp")
        self.assertEqual(caught.exception.error_type, "permission_denied")
        with self.assertRaises(ConnectorError):
            _authorize("user", "create_work_order")
        with self.assertRaises(ConnectorError):
            _authorize("user", "request_approval")
        with self.assertRaises(ConnectorError):
            _authorize("", "query_inventory")

    def test_write_denial_becomes_connector_error(self) -> None:
        from purchase_os.mcp_link.session import _unwrap_write
        from purchase_os.mcp_tools.server import _authorize, _write

        denied = _write(lambda: _authorize("rd", "write_back_erp"))
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["error_type"], "permission_denied")
        self.assertFalse(denied["retryable"])
        with self.assertRaises(ConnectorError) as caught:
            _unwrap_write(denied)
        self.assertEqual(caught.exception.error_type, "permission_denied")
        self.assertFalse(caught.exception.retryable)


class ApprovalTokenTests(unittest.TestCase):
    def test_token_is_bound_to_approval_patch_and_tenant(self) -> None:
        from purchase_os.identity.approval import issue_approval_token, verify_approval_token

        token = issue_approval_token("oa-1", "patch-1", "hy-equipment")
        self.assertTrue(verify_approval_token(token, "oa-1", "patch-1", "hy-equipment"))
        self.assertFalse(verify_approval_token(token, "oa-2", "patch-1", "hy-equipment"))
        self.assertFalse(verify_approval_token(token, "oa-1", "patch-2", "hy-equipment"))
        self.assertFalse(verify_approval_token(token, "oa-1", "patch-1", "other"))
        self.assertFalse(verify_approval_token(token + "x", "oa-1", "patch-1", "hy-equipment"))


class ApprovalReplayTests(unittest.TestCase):
    def test_token_can_only_be_claimed_once(self) -> None:
        from purchase_os.identity.approval import decode_approval_token, issue_approval_token
        from purchase_os.persistence.approval_store import ApprovalStore

        with tempfile.TemporaryDirectory() as folder:
            store = ApprovalStore(Path(folder) / "approvals.sqlite3")
            token = issue_approval_token("oa-1", "patch-1", "hy-equipment")
            claims = decode_approval_token(token, "oa-1", "patch-1", "hy-equipment")
            self.assertIsNotNone(claims)
            assert claims is not None
            self.assertTrue(store.claim(claims))
            self.assertFalse(store.claim(claims))
            store.release(claims.token_id)
            self.assertTrue(store.claim(claims))
            store.consume(claims.token_id)
            self.assertFalse(store.claim(claims))
            self.assertFalse(store.revoke(claims.token_id))
            self.assertEqual(store.path, Path(folder) / "approvals.sqlite3")
            stats = store.stats(7)
            self.assertEqual(stats["tokens"]["total"], 1)
            self.assertEqual(stats["tokens"]["by_status"]["consumed"], 1)
            self.assertEqual(sum(item["consumed"] for item in stats["daily"]), 1)

    def test_revoke_blocks_unused_and_recover_releases_stale(self) -> None:
        import sqlite3
        from contextlib import closing

        from purchase_os.identity.approval import decode_approval_token, issue_approval_token
        from purchase_os.persistence.approval_store import ApprovalStore

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "approvals.sqlite3"
            store = ApprovalStore(path)
            revoked = decode_approval_token(
                issue_approval_token("oa-2", "patch-2", "t"),
                "oa-2",
                "patch-2",
                "t",
            )
            assert revoked is not None
            self.assertTrue(store.revoke(revoked.token_id))
            self.assertFalse(store.claim(revoked))

            stale = decode_approval_token(
                issue_approval_token("oa-3", "patch-3", "t"),
                "oa-3",
                "patch-3",
                "t",
            )
            assert stale is not None
            self.assertTrue(store.claim(stale))
            with closing(sqlite3.connect(path)) as connection:
                with connection:
                    connection.execute(
                        "UPDATE approval_tokens SET claimed_at = 0 WHERE token_id = ?",
                        (stale.token_id,),
                    )
            self.assertEqual(store.recover_stale(1), 1)
            self.assertTrue(store.claim(stale))

    def test_admin_events_are_persisted(self) -> None:
        from purchase_os.persistence.approval_store import ApprovalStore

        with tempfile.TemporaryDirectory() as folder:
            store = ApprovalStore(Path(folder) / "approvals.sqlite3")
            store.record_admin_event(
                actor="admin",
                action="token.revoke",
                resource="t1",
                decision="revoked",
                detail={"revoked": True},
            )
            events = store.list_admin_events(5)
        self.assertEqual(events[0]["actor"], "admin")
        self.assertEqual(events[0]["action"], "token.revoke")
        self.assertTrue(events[0]["detail"]["revoked"])


class ApprovalContextTests(unittest.TestCase):
    def test_high_risk_requires_approval_context(self) -> None:
        from purchase_os.identity.approval import issue_approval_token
        from purchase_os.mcp_tools.server import _check_approval_context

        _check_approval_context(
            "write_back_erp",
            {"approval_required": False, "risk_level": "low"},
            "hy-equipment",
        )
        token = issue_approval_token("oa-1", "patch-1", "hy-equipment")
        _check_approval_context(
            "write_back_erp",
            {
                "patch_id": "patch-1",
                "approval_required": True,
                "risk_level": "high",
                "approval_id": "oa-1",
                "approval_token": token,
            },
            "hy-equipment",
        )
        with self.assertRaises(ConnectorError) as caught:
            _check_approval_context(
                "write_back_erp",
                {"approval_required": True, "risk_level": "high"},
                "hy-equipment",
            )
        self.assertEqual(caught.exception.error_type, "approval_missing")
        with self.assertRaises(ConnectorError) as caught:
            _check_approval_context(
                "write_back_erp",
                {
                    "patch_id": "patch-1",
                    "approval_required": True,
                    "risk_level": "high",
                    "approval_id": "oa-1",
                    "approval_token": "v1:9999999999:forged",
                },
                "hy-equipment",
            )
        self.assertEqual(caught.exception.error_type, "approval_invalid")
        with self.assertRaises(ConnectorError):
            _check_approval_context(
                "create_work_order",
                {"approval_required": True, "risk_level": "medium"},
                "hy-equipment",
            )
        from purchase_os.mcp_link.session import _unwrap_write
        from purchase_os.mcp_tools.server import _write

        denied = _write(
            lambda: _check_approval_context(
                "write_back_erp",
                {"approval_required": True, "risk_level": "high"},
                "hy-equipment",
            )
        )
        self.assertEqual(denied["error_type"], "approval_missing")
        with self.assertRaises(ConnectorError) as caught:
            _unwrap_write(denied)
        self.assertEqual(caught.exception.error_type, "approval_missing")


class ToolDenialAuditTests(unittest.TestCase):
    def test_read_denial_writes_tool_and_audit_record(self) -> None:
        from purchase_os.procurement.flow import _read_tool

        class Data:
            def __init__(self) -> None:
                self.states = {
                    "task": {"task_id": "task-deny", "requester": "user"},
                    "principal": "purchase-os-service",
                    "tool_calls": [],
                    "audit_events": [],
                }

            def get_state(self, name):
                return self.states.get(name)

            async def async_append_state(self, name, value, emit=False):
                del emit
                self.states.setdefault(name, []).append(value)

        class Connector:
            async def query_inventory(self, request):
                del request
                raise ConnectorError(
                    "主体 rd 无权调用工具 query_inventory",
                    retryable=False,
                    error_type="permission_denied",
                )

        data = Data()
        with self.assertRaises(ConnectorError):
            asyncio.run(
                _read_tool(
                    data,
                    Connector(),
                    "inventory.query",
                    "MOTOR-42",
                    "query_inventory",
                    {},
                )
            )
        self.assertEqual(data.states["tool_calls"][0]["status"], "error")
        self.assertEqual(data.states["tool_calls"][0]["error_type"], "permission_denied")
        self.assertEqual(data.states["audit_events"][0]["action"], "tool.deny")
        self.assertEqual(data.states["audit_events"][0]["resource"], "inventory.query")
        self.assertEqual(data.states["audit_events"][0]["principal"], "purchase-os-service")


class PermissionViewTests(unittest.TestCase):
    def test_permission_view_exposes_role_and_tools(self) -> None:
        from purchase_os.application.auth import permission_view

        admin = permission_view("admin")
        self.assertEqual(admin["role"], "admin")
        self.assertEqual(len(admin["tools"]), 13)
        rd = permission_view("rd")
        self.assertEqual(rd["role"], "rd")
        self.assertNotIn("write_back_erp", rd["tools"])
        self.assertIn("query_inventory", rd["tools"])
        user = permission_view("user")
        self.assertEqual(len(user["tools"]), 6)


class ClientCatalogTests(unittest.TestCase):
    def test_catalog_is_filtered_by_principal(self) -> None:
        from purchase_os.mcp_link.client import filter_tool_descriptors
        from purchase_os.mcp_tools.protocols import ToolDescriptor

        descriptors = [
            ToolDescriptor(
                name=tool_id,
                description="",
                input_schema={},
                permission_tags=[],
                risk_level="low",
            )
            for tool_id in TOOL_CAPABILITIES
        ]
        self.assertEqual(len(filter_tool_descriptors(descriptors, SERVICE_PRINCIPAL)), 13)
        self.assertEqual(
            {item.name for item in filter_tool_descriptors(descriptors, "rd")},
            {
                "query_inventory",
                "query_material_suppliers",
                "retrieve_contract",
                "check_budget",
                "supplier_risk",
                "search_documents",
                "query_equipment_profile",
                "retrieve_repair_history",
                "query_spare_parts",
                "request_approval",
            },
        )
        self.assertEqual(
            {item.name for item in filter_tool_descriptors(descriptors, "user")},
            {
                "query_inventory",
                "query_material_suppliers",
                "retrieve_contract",
                "check_budget",
                "supplier_risk",
                "search_documents",
            },
        )
        self.assertEqual(filter_tool_descriptors(descriptors, ""), [])


class ToolCapabilityTests(unittest.TestCase):
    def test_all_current_tools_are_mapped(self) -> None:
        self.assertEqual(set(TOOL_CAPABILITIES), set(_EXPECTED))

    def test_each_tool_maps_to_named_capabilities(self) -> None:
        for tool_id, expected in _EXPECTED.items():
            self.assertEqual(TOOL_CAPABILITIES[tool_id], frozenset(expected))
            self.assertTrue(TOOL_CAPABILITIES[tool_id].issubset(ALL_CAPABILITIES))

    def test_read_and_write_are_separate(self) -> None:
        self.assertIn(PROCUREMENT_READ, TOOL_CAPABILITIES["query_inventory"])
        self.assertNotIn(PROCUREMENT_WRITE, TOOL_CAPABILITIES["query_inventory"])
        self.assertIn(PROCUREMENT_WRITE, TOOL_CAPABILITIES["write_back_erp"])
        self.assertNotIn(PROCUREMENT_READ, TOOL_CAPABILITIES["write_back_erp"])
        self.assertIn(SERVICE_WRITE, TOOL_CAPABILITIES["create_work_order"])
        self.assertNotIn(SERVICE_READ, TOOL_CAPABILITIES["create_work_order"])

    def test_unknown_tools_are_empty_and_tenant_tags_are_not_capabilities(self) -> None:
        self.assertEqual(capabilities_for_tool("missing"), frozenset())
        self.assertFalse(known_tool("missing"))
        self.assertNotIn("hy-equipment", ALL_CAPABILITIES)


if __name__ == "__main__":
    unittest.main()
