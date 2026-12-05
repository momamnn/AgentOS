"""独立工具注册中心服务的 HTTP 测试。"""

from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.runtime.registry_server import create_registry_server  # noqa: E402
from purchase_os.tools.registry import ToolRegistry  # noqa: E402
from purchase_os.tools.remote import fetch_registry, registry_from_url  # noqa: E402


class RegistryServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = ToolRegistry.from_file(use_overlay=False)
        self.server = create_registry_server(
            "127.0.0.1",
            0,
            token="secret",
            registry=self.registry,
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def _get(self, path: str, token: str = "") -> tuple[int, dict]:
        request = urllib.request.Request(self.base + path)
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=2) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_health_auth_and_tools(self) -> None:
        status, health = self._get("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")
        status, _ = self._get("/api/tools")
        self.assertEqual(status, 401)
        status, payload = self._get("/api/tools", token="secret")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["tools"]), 13)
        status, detail = self._get(
            "/api/tools/procurement.inventory.query",
            token="secret",
        )
        self.assertEqual(status, 200)
        self.assertEqual(detail["tool"]["mcp_name"], "query_inventory")

    def test_remote_client_loads_registry(self) -> None:
        payload = fetch_registry(self.base, token="secret")
        self.assertEqual(len(payload["tools"]), 13)
        registry = registry_from_url(self.base, token="secret")
        self.assertEqual(len(registry.active_tools()), 13)
        self.assertEqual(
            registry.get("procurement.inventory.query").mcp_name,
            "query_inventory",
        )


if __name__ == "__main__":
    unittest.main()
