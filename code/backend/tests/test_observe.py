"""观测模块：策略检查和回写当时写入 Span、评估和轨迹。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.observe.scenario import run_observation  # noqa: E402


class ObserveTests(unittest.TestCase):
    def test_policy_and_writeback_are_recorded(self) -> None:
        result = run_observation()
        self.assertEqual(
            result["otel"]["spans"],
            [
                "agentos.purchase_observability",
                "agentos.policy_check",
                "agentos.write_back_erp",
            ],
        )
        self.assertTrue(all(item["passed"] for item in result["eval_results"]))
        self.assertTrue(result["trace"])
        self.assertEqual(len(result["otel"]["trace_id"]), 32)


if __name__ == "__main__":
    unittest.main()
