"""MCP 主体认证和工具 schema 的 P0 回归。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from fastmcp.server.auth.auth import AccessToken

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.mcp_link.endpoint import mcp_server_url  # noqa: E402
from purchase_os.mcp_tools.server import (  # noqa: E402
    _StaticTokenVerifier,
    _caller,
    _principal,
    create_tool_server,
)


class McpPrincipalTests(unittest.TestCase):
    def test_tools_do_not_accept_caller_principal(self) -> None:
        server = create_tool_server()
        tools = asyncio.run(server.list_tools())
        self.assertEqual(len(tools), 13)
        for tool in tools:
            properties = (tool.parameters or {}).get("properties", {})
            self.assertNotIn("principal", properties, tool.name)

    def test_static_token_maps_to_service_principal(self) -> None:
        verifier = _StaticTokenVerifier("secret")
        token = asyncio.run(verifier.verify_token("secret"))
        self.assertIsNotNone(token)
        self.assertEqual(token.client_id, "purchase-os-service")
        self.assertIsNone(asyncio.run(verifier.verify_token("wrong")))

    def test_token_map_can_represent_different_callers(self) -> None:
        verifier = _StaticTokenVerifier(
            {
                "service-token": "purchase-os-service",
                "admin-token": {"principal": "admin", "user_id": "buyer_001", "tenant_id": "hy-equipment"},
            }
        )
        self.assertEqual(
            asyncio.run(verifier.verify_token("service-token")).client_id,
            "purchase-os-service",
        )
        admin = asyncio.run(verifier.verify_token("admin-token"))
        self.assertEqual(admin.client_id, "admin")
        self.assertEqual(admin.claims["user_id"], "buyer_001")
        self.assertEqual(admin.claims["tenant_id"], "hy-equipment")
        self.assertIsNone(asyncio.run(verifier.verify_token("missing")))

    def test_user_claims_override_tool_arguments(self) -> None:
        token = AccessToken(
            token="user-token",
            client_id="idp-subject",
            scopes=[],
            claims={
                "principal": "admin",
                "user_id": "buyer_001",
                "tenant_id": "hy-equipment",
            },
        )
        with patch(
            "purchase_os.mcp_tools.server.get_access_token",
            return_value=token,
        ):
            self.assertEqual(_principal(), "admin")
            self.assertEqual(_caller("attacker", "other"), ("buyer_001", "hy-equipment"))

    def test_tls_configuration_uses_https(self) -> None:
        with patch(
            "purchase_os.mcp_link.endpoint.settings",
            return_value=SimpleNamespace(
                mcp=SimpleNamespace(
                    host="mcp.local",
                    port=8765,
                    path="/mcp",
                    tls_cert=Path("server.crt"),
                    tls_key=Path("server.key"),
                )
            ),
        ):
            self.assertEqual(mcp_server_url(), "https://mcp.local:8765/mcp")

    def test_server_uses_token_auth_when_configured(self) -> None:
        with patch(
            "purchase_os.mcp_tools.server.settings",
            return_value=SimpleNamespace(mcp=SimpleNamespace(token="secret")),
        ):
            server = create_tool_server()
        self.assertIsNotNone(server.auth)


if __name__ == "__main__":
    unittest.main()
