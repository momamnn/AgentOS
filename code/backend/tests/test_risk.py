"""采购风险阈值与审批文案：一句话里要有触发条件，不能只说"高风险"。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.contract.risk import UNIT_PRICE_HIGH_RISK, risk_level  # noqa: E402
from purchase_os.procurement.risk import approval_reason  # noqa: E402


class RiskLevelTests(unittest.TestCase):
    def test_threshold_partitions_risk(self) -> None:
        self.assertEqual(UNIT_PRICE_HIGH_RISK, 100)
        self.assertEqual(risk_level(100), "medium")
        self.assertEqual(risk_level(100.01), "high")
        self.assertEqual(risk_level(2850), "high")
        self.assertEqual(risk_level(0), "medium")

    def test_approval_reason_names_price_threshold_and_amount(self) -> None:
        patch = {
            "risk_level": "high",
            "proposed_change": {"unit_price": 128, "quantity": 20},
        }
        reason = approval_reason(
            patch,
            {"decision": "approval_required", "reason": "高风险采购写回，需要采购经理审批"},
        )
        self.assertIn("单价 128 元超过 100 元阈值", reason)
        self.assertIn("金额 2560 元", reason)
        self.assertIn("需要采购经理审批", reason)

    def test_missing_quantity_still_names_the_threshold(self) -> None:
        patch = {"risk_level": "high", "proposed_change": {"unit_price": 2850.0}}
        reason = approval_reason(
            patch,
            {"decision": "approval_required", "reason": "高风险采购写回，需要采购经理审批"},
        )
        self.assertIn("单价 2850 元超过 100 元阈值", reason)
        self.assertNotIn("金额", reason)

    def test_other_branches_keep_the_policy_conclusion(self) -> None:
        patch = {"risk_level": "medium", "proposed_change": {}}
        reason = approval_reason(
            patch,
            {"decision": "approval_required", "reason": "该写回被标记为需要人工确认，需要采购经理审批"},
        )
        self.assertEqual(reason, "该写回被标记为需要人工确认，需要采购经理审批")


if __name__ == "__main__":
    unittest.main()
