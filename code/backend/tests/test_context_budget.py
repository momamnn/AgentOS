"""上下文预算、滚动摘要和重要事实测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.assistant.context import estimate_tokens, refresh_context  # noqa: E402


class ContextBudgetTests(unittest.TestCase):
    def test_short_history_is_not_trimmed(self) -> None:
        task = {
            "messages": [
                {"who": "user", "text": "你好"},
                {"who": "assistant", "text": "你好，需要采购什么？"},
            ]
        }
        refresh_context(task, 1000)
        self.assertFalse(task["context_trimmed"])
        self.assertEqual(len(task["history"]), 2)

    def test_long_history_is_summarized_and_budgeted(self) -> None:
        task = {
            "messages": [
                {"who": "user" if index % 2 == 0 else "assistant", "text": "很长的历史消息" * 20}
                for index in range(30)
            ]
        }
        refresh_context(task, 256)
        self.assertTrue(task["context_trimmed"])
        self.assertTrue(task["context_summary"])
        self.assertLessEqual(len(task["history"]), 30)
        text = "\n".join(item.get("text") or "" for item in task["history"])
        self.assertLessEqual(estimate_tokens(text), 280)

    def test_important_facts_are_kept(self) -> None:
        task = {
            "messages": [{"who": "user", "text": "采购" * 100}] * 20,
            "plan": {
                "goals": [
                    {
                        "goal_id": "g1",
                        "kind": "purchase",
                        "status": "waiting_confirm",
                        "slots": {
                            "material_id": "MOTOR-42",
                            "supplier_id": "SUP-ACME",
                            "quantity": 10,
                            "unit_price": 2850,
                        },
                    }
                ]
            },
        }
        refresh_context(task, 8)
        self.assertTrue(any("MOTOR-42" in item for item in task["context_facts"]))
        self.assertIn("MOTOR-42", task["context_summary"])


if __name__ == "__main__":
    unittest.main()
