"""进程内回写按租户和幂等键分账。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.connectors.local_suite import LocalConnectorSuite  # noqa: E402
from purchase_os.persistence.file_snapshot import clear_scoped_ledgers  # noqa: E402


def _patch(key: str) -> dict:
    return {
        "target_system": "ERP",
        "target_object": "purchase_request",
        "idempotency_key": key,
        "approval_required": False,
    }


class LocalLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_scoped_ledgers()

    def tearDown(self) -> None:
        clear_scoped_ledgers()

    def test_same_key_is_separate_per_tenant(self) -> None:
        suite = LocalConnectorSuite()
        patch = _patch("purchase:shared")
        admin = suite.write_back_erp(patch, tenant_id="admin")
        other = suite.write_back_erp(patch, tenant_id="rd")
        replay = suite.write_back_erp(patch, tenant_id="admin")
        self.assertTrue(admin["created"])
        self.assertTrue(other["created"])
        self.assertNotEqual(admin["write_id"], other["write_id"])
        self.assertFalse(replay["created"])
        self.assertEqual(replay["write_id"], admin["write_id"])
        self.assertEqual(len(suite.writes_by_key), 2)

    def test_work_order_key_is_separate_per_tenant(self) -> None:
        suite = LocalConnectorSuite()
        patch = _patch("work-order:shared")
        patch["target_system"] = "CRM"
        first = suite.create_work_order(patch, tenant_id="admin")
        second = suite.create_work_order(patch, tenant_id="user")
        self.assertTrue(first["created"])
        self.assertTrue(second["created"])
        self.assertNotEqual(first["write_id"], second["write_id"])


if __name__ == "__main__":
    unittest.main()
