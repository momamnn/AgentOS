"""采购/工单 gate facts 的最小回归。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.application.gate_facts import (  # noqa: E402
    procurement_gate_facts,
    work_order_gate_facts,
)


class GateFactsTests(unittest.TestCase):
    def test_procurement_gate_facts_from_evidence_and_missing_sources(self) -> None:
        runtime = {
            "evidence_refs": [
                {
                    "source": "erp_inventory",
                    "summary": "MOTOR-42 available=18, reorder_point=50",
                },
                {
                    "source": "budget_service",
                    "summary": "unit_price=120, budget_price=100, over_budget=True",
                },
                {
                    "source": "contract_repository",
                    "summary": "framework contract expired at 2025-12-31",
                },
            ],
            "missing_evidence_sources": ["document_platform"],
        }
        facts = procurement_gate_facts(runtime)
        self.assertTrue(facts["inventory_below_reorder"])
        self.assertTrue(facts["budget_over_limit"])
        self.assertTrue(facts["contract_expired"])
        self.assertTrue(facts["evidence_missing"])

        unknown = procurement_gate_facts(
            {
                "evidence_refs": [
                    {
                        "source": "contract_repository",
                        "summary": "framework contract under review",
                    }
                ]
            }
        )
        self.assertIsNone(unknown["contract_expired"])

    def test_work_order_gate_facts(self) -> None:
        facts = work_order_gate_facts(
            {
                "knowledge_issue": "stale_manual_version",
                "need_more_info": True,
            }
        )
        self.assertTrue(facts["knowledge_expired"])
        self.assertTrue(facts["evidence_missing"])


if __name__ == "__main__":
    unittest.main()
