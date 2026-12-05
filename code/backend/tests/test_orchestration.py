"""采购编排模块：正常回写和审批拒绝。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.cli.input import load_purchase  # noqa: E402
from purchase_os.persistence.file_snapshot import clear_scoped_ledgers  # noqa: E402
from purchase_os.procurement.flow import summarize  # noqa: E402
from purchase_os.procurement.scenario import connector_from_json, run_scenario  # noqa: E402


def _run(connector_name: str = "default") -> dict:
    request, connector, policy, _patch = load_purchase(
        "normal",
        "buyer-erp",
        connector_name,
        "motor42_valid_patch",
    )
    return summarize(
        asyncio.run(run_scenario(request, connector_from_json(connector), policy))
    )


class OrchestrationTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_scoped_ledgers()

    def test_normal_request_writes_back(self) -> None:
        summary = _run()
        self.assertEqual(summary["task_status"], "completed")
        self.assertEqual(summary["patch_status"], "written")
        self.assertTrue(summary["writeback_created"])

    def test_rejected_approval_does_not_write(self) -> None:
        summary = _run("reject-approval")
        self.assertEqual(summary["task_status"], "denied")
        self.assertNotEqual(summary["patch_status"], "written")
        self.assertFalse(summary["writeback_created"])


if __name__ == "__main__":
    unittest.main()
