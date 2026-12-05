"""试点评估统计的纯函数测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.assistant.pilot import format_report, summarize_tasks  # noqa: E402


class PilotTests(unittest.TestCase):
    def test_summarize_react_grounding_and_reflection(self) -> None:
        tasks = [
            {
                "plan": {
                    "goals": [
                        {
                            "kind": "react",
                            "react": {
                                "terminal": "answer",
                                "step": 4,
                                "grounding": [
                                    {"code": "unsupported_number"},
                                    {"code": "overclaim"},
                                ],
                                "reflection": ["复核提示"],
                            },
                        }
                    ]
                }
            },
            {
                "plan": {
                    "goals": [
                        {
                            "kind": "react",
                            "react": {"terminal": "answer", "step": 2},
                        }
                    ]
                }
            },
            {"plan": {"goals": [{"kind": "chat"}]}},
        ]
        stats = summarize_tasks(tasks)
        self.assertEqual(stats["tasks"], 3)
        self.assertEqual(stats["react_goals"], 2)
        self.assertEqual(stats["final_answers"], 2)
        self.assertEqual(stats["tasks_with_grounding"], 1)
        self.assertEqual(stats["tasks_with_reflection"], 1)
        self.assertEqual(stats["reflection_count"], 1)
        self.assertEqual(stats["grounding_codes"]["unsupported_number"], 1)
        self.assertEqual(stats["steps"]["4"], 1)

    def test_format_report_is_human_readable(self) -> None:
        text = format_report(
            {
                "tasks": 1,
                "react_goals": 1,
                "final_answers": 1,
                "tasks_with_grounding": 0,
                "tasks_with_reflection": 0,
                "reflection_count": 0,
                "grounding_codes": {},
                "steps": {"4": 1},
            }
        )
        self.assertIn("ReAct goal: 1", text)
        self.assertIn("步数分布", text)


if __name__ == "__main__":
    unittest.main()
