"""任务冲突指标测试。"""

from __future__ import annotations

import sys
import tempfile
import unittest
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.persistence.task_conflict_metrics import TaskConflictMetrics  # noqa: E402


class TaskConflictMetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskConflictMetrics(Path(self.tmp.name) / "metrics.sqlite3")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_counts_and_rates(self) -> None:
        for _ in range(4):
            self.store.increment("operations")
        self.store.increment("retries", 2)
        self.store.increment("conflicts_409")
        self.store.increment("final_failures")
        snapshot = self.store.snapshot()
        self.assertEqual(snapshot["conflicts_409"], 1)
        self.assertEqual(snapshot["retries"], 2)
        self.assertEqual(snapshot["failure_rate"], 0.25)

    def test_empty_snapshot(self) -> None:
        self.assertEqual(self.store.snapshot()["failure_rate"], 0.0)

    def test_alert_when_threshold_reached(self) -> None:
        self.store.increment("operations", 20)
        self.store.increment("final_failures", 5)
        snapshot = self.store.snapshot()
        self.assertTrue(snapshot["alert"]["active"])
        self.assertEqual(len(self.store.alerts()), 1)

    def test_rotation_keeps_history(self) -> None:
        self.store.increment("operations", 3)
        with closing(sqlite3.connect(self.store.path)) as connection:
            with connection:
                connection.execute(
                    "UPDATE task_conflict_meta SET value = ? WHERE key = 'last_day'",
                    ((date.today() - timedelta(days=1)).isoformat(),),
                )
        snapshot = self.store.snapshot()
        self.assertTrue(snapshot["history"])
        self.assertEqual(snapshot["operations"], 0)


if __name__ == "__main__":
    unittest.main()
