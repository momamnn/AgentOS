"""采购启动体由业务层校验，缺少对象时直接拒绝。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.contract.purchase import purchase_start  # noqa: E402


class PurchaseStartTests(unittest.TestCase):
    def test_requires_request_policy_and_patch(self) -> None:
        with self.assertRaisesRegex(ValueError, "request、policy、patch"):
            purchase_start({"request": {}, "policy": {}})

    def test_connector_defaults_to_empty_object(self) -> None:
        request, connector, policy, patch = purchase_start(
            {"request": {"material_id": "MOTOR-42"}, "policy": {}, "patch": {}}
        )
        self.assertEqual(request["material_id"], "MOTOR-42")
        self.assertEqual(connector, {})
        self.assertEqual(policy, {})
        self.assertEqual(patch, {})

    def test_connector_must_be_object(self) -> None:
        with self.assertRaisesRegex(ValueError, "connector"):
            purchase_start({"request": {}, "policy": {}, "patch": {}, "connector": "nope"})


if __name__ == "__main__":
    unittest.main()
