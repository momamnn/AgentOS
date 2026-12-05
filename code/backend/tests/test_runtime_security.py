"""P6 运行时安全配置静态检查。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))


class RuntimeSecurityTests(unittest.TestCase):
    def test_seccomp_denies_dangerous_syscalls(self) -> None:
        profile = json.loads(
            (ROOT / "infra" / "security" / "seccomp-mcp.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(profile["defaultAction"], "SCMP_ACT_ALLOW")
        names = {
            name
            for item in profile["syscalls"]
            for name in item["names"]
        }
        for name in ("ptrace", "mount", "bpf", "unshare", "reboot"):
            self.assertIn(name, names)
        self.assertEqual(profile["syscalls"][0]["action"], "SCMP_ACT_ERRNO")

    def test_compose_applies_seccomp_to_workloads(self) -> None:
        compose = yaml.safe_load(
            (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        )
        for name in ("mcp-read", "mcp-write", "queue-worker", "assistant-worker"):
            options = compose["services"][name]["security_opt"]
            self.assertIn(
                "seccomp=./infra/security/seccomp-mcp.json",
                options,
                name,
            )

    def test_apparmor_and_supply_chain_assets_exist(self) -> None:
        apparmor = (ROOT / "infra" / "security" / "apparmor" / "purchase-os-mcp").read_text(
            encoding="utf-8"
        )
        self.assertIn("profile purchase-os-mcp", apparmor)
        self.assertIn("deny /sys/** w", apparmor)
        workflow_path = ROOT / ".github" / "workflows" / "container-security.yml"
        if not workflow_path.is_file():
            # 在 AgentOS 根仓库中，workflow 位于 code/ 的上一级。
            workflow_path = ROOT.parent / ".github" / "workflows" / "container-security.yml"
        self.assertTrue(workflow_path.is_file(), str(workflow_path))
        workflow = workflow_path.read_text(encoding="utf-8")
        for tool in ("sbom-action", "trivy-action", "cosign"):
            self.assertIn(tool, workflow)
        self.assertTrue((ROOT / "scripts" / "security" / "scan-image.ps1").is_file())


if __name__ == "__main__":
    unittest.main()
