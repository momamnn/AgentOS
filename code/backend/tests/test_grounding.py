"""摘要 grounded check 的最小回归。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.application.grounding import grounding_warnings  # noqa: E402


class GroundingTests(unittest.TestCase):
    def test_grounded_numbers_and_codes_have_no_warnings(self) -> None:
        evidence = [
            {
                "source": "erp_inventory",
                "summary": "MOTOR-42 available=18, reorder_point=50",
            },
            {
                "source": "contract_repository",
                "uri": "contract://SUP-ACME/MOTOR-42",
                "summary": "framework contract",
            },
        ]
        warnings = grounding_warnings("MOTOR-42 可用量 18.0，最低 50。", evidence)
        self.assertEqual(warnings, [])
        warnings = grounding_warnings("单价 ¥1,200，预算占比 50%。", [
            {"source": "budget_service", "summary": "unit_price=1200, ratio=0.5"}
        ])
        self.assertEqual(warnings, [])

    def test_unsupported_number_code_and_uri_are_warnings(self) -> None:
        evidence = [
            {
                "source": "erp_inventory",
                "summary": "MOTOR-42 available=18, reorder_point=50",
            }
        ]
        warnings = grounding_warnings("MOTOR-99 可用量 99，引用 contract://X/Y。", evidence)
        codes = {item["code"] for item in warnings}
        self.assertIn("unsupported_number", codes)
        self.assertIn("unsupported_code", codes)
        self.assertIn("unsupported_uri", codes)

    def test_gate_facts_conflict_is_warning(self) -> None:
        warnings = grounding_warnings(
            "预算未超，合同有效。",
            [{"source": "budget_service", "summary": "over_budget=True"}],
            {
                "budget_over_limit": True,
                "contract_expired": True,
            },
        )
        self.assertIn("gate_conflict", {item["code"] for item in warnings})

    def test_warnings_are_deduplicated_and_capped(self) -> None:
        warnings = grounding_warnings(
            "价格 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21",
            [{"source": "budget_service", "summary": "unit_price=0"}],
            max_warnings=5,
        )
        self.assertLessEqual(len(warnings), 5)
        self.assertEqual(len({(item["code"], item["message"]) for item in warnings}), len(warnings))

    def test_overclaim_and_missing_evidence_are_warnings(self) -> None:
        warnings = grounding_warnings("已批准，可以放行。", [])
        self.assertIn("evidence_missing", {item["code"] for item in warnings})
        warnings = grounding_warnings(
            "已批准，可以放行。",
            [{"source": "erp_inventory", "summary": "available=18"}],
        )
        self.assertIn("overclaim", {item["code"] for item in warnings})


if __name__ == "__main__":
    unittest.main()
