"""容器化 MCP/Worker 的静态安全配置回归。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))


class ContainerAssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.compose = yaml.safe_load(
            (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        )

    def test_mcp_and_workers_are_read_only_non_root(self) -> None:
        services = self.compose["services"]
        for name in ("mcp-read", "mcp-write", "queue-worker", "assistant-worker"):
            service = services[name]
            self.assertTrue(service["read_only"], name)
            self.assertIn("ALL", service["cap_drop"], name)
            self.assertIn("no-new-privileges:true", service["security_opt"], name)
            self.assertGreaterEqual(service["pids_limit"], 64, name)
            self.assertIn("mem_limit", service, name)
            self.assertIn("cpus", service, name)
            self.assertIn("/tmp:size=64m,noexec,nosuid,nodev", service["tmpfs"], name)

    def test_mcp_read_and_write_are_separate(self) -> None:
        services = self.compose["services"]
        self.assertEqual(services["mcp-read"]["ports"], ["127.0.0.1:8765:8765"])
        self.assertEqual(services["mcp-write"]["ports"], ["127.0.0.1:8766:8766"])
        self.assertEqual(services["mcp-read"]["environment"]["PURCHASE_OS_MCP_TOOL_SET"], "read")
        self.assertEqual(services["mcp-write"]["environment"]["PURCHASE_OS_MCP_TOOL_SET"], "write")
        self.assertIn("purchase_data:/data:ro", services["mcp-read"]["volumes"])
        self.assertIn("purchase_data:/data", services["mcp-write"]["volumes"])

    def test_mcp_is_localhost_only_and_has_healthcheck(self) -> None:
        for name, port in (("mcp-read", 8765), ("mcp-write", 8766)):
            mcp = self.compose["services"][name]
            self.assertEqual(mcp["ports"], [f"127.0.0.1:{port}:{port}"])
            self.assertIn("healthcheck", mcp)
            self.assertEqual(mcp["command"], ["purchase-os-mcp"])

    def test_app_network_is_internal_and_has_egress_proxy(self) -> None:
        services = self.compose["services"]
        networks = self.compose["networks"]
        self.assertTrue(networks["app_net"]["internal"])
        self.assertIn("egress_net", networks)
        for name in ("mcp-read", "mcp-write", "queue-worker", "assistant-worker", "opa"):
            self.assertEqual(services[name]["networks"], ["app_net"], name)
        proxy = services["egress-proxy"]
        self.assertEqual(proxy["networks"], ["app_net", "egress_net"])
        for worker in ("queue-worker", "assistant-worker"):
            env = services[worker]["environment"]
            self.assertEqual(env["HTTP_PROXY"], "http://egress-proxy:3128")
            self.assertEqual(env["HTTPS_PROXY"], "http://egress-proxy:3128")
            self.assertIn("mcp", env["NO_PROXY"])

    def test_egress_allowlist_denies_by_default(self) -> None:
        config = (ROOT / "infra" / "egress" / "squid.conf").read_text(encoding="utf-8")
        self.assertIn("acl allowed_domains dstdomain", config)
        self.assertIn("http_access deny all", config)
        self.assertIn("cache deny all", config)
        self.assertIn(".openai.com", config)

    def test_image_is_non_root(self) -> None:
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("USER ${APP_UID}:${APP_GID}", dockerfile)
        self.assertIn("useradd", dockerfile)
        self.assertIn("ARG APP_UID=10001", dockerfile)
        ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        for item in ("var", ".env", ".tmp-test", "certs"):
            self.assertIn(item, ignore)


if __name__ == "__main__":
    unittest.main()
