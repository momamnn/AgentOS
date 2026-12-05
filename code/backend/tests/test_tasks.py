"""长任务模块：先入任务库，Worker 再按最新审批状态推进。"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.tasks.api import approve_task, create_task, query, record_outcome  # noqa: E402
from purchase_os.tasks.database import connect  # noqa: E402
from purchase_os.tasks.worker import process_one  # noqa: E402


class TaskQueueTests(unittest.TestCase):
    def test_worker_waits_then_writes_after_approval(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db = str(Path(folder) / "tasks.sqlite3")
            created = create_task(db, "MOTOR-42", "purchase-1")
            self.assertEqual(created["status"], "created")
            self.assertEqual(created["queued"], 1)

            waiting = process_one(db)
            assert waiting is not None
            self.assertEqual(waiting["action"], "wait_for_approval")
            self.assertIsNone(waiting["record_id"])

            approve_task(db, "purchase-1", "approved")
            written = process_one(db)
            assert written is not None
            self.assertEqual(written["status"], "completed")
            self.assertEqual(written["record_id"], "erp-purchase-1")

    def test_record_outcome_stores_real_write_without_queue(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db = str(Path(folder) / "tasks.sqlite3")
            recorded = record_outcome(
                db,
                "purchase-2",
                "MOTOR-42",
                "completed",
                approval="approved",
                record_id="erp_write_abc",
            )
            self.assertEqual(recorded["status"], "completed")
            self.assertEqual(recorded["approval"], "approved")
            self.assertEqual(recorded["record_id"], "erp_write_abc")
            self.assertEqual(recorded["queued"], 0)
            self.assertIsNone(process_one(db))

    def test_record_outcome_keeps_reason_and_clears_it_on_completion(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db = str(Path(folder) / "tasks.sqlite3")
            blocked = record_outcome(db, "purchase-3", "MOTOR-42", "blocked", reason="信息不足")
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(blocked["reason"], "信息不足")
            done = record_outcome(
                db,
                "purchase-3",
                "MOTOR-42",
                "completed",
                record_id="erp_write_1",
            )
            self.assertIsNone(done["reason"], "完成时清掉旧的等待或失败原因")

    def test_reason_is_clipped_to_one_readable_line(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db = str(Path(folder) / "tasks.sqlite3")
            recorded = record_outcome(
                db,
                "purchase-4",
                "MOTOR-42",
                "failed",
                reason="x" * 900,
            )
            self.assertEqual(len(recorded["reason"]), 500)

    def test_old_database_gets_reason_column(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db = str(Path(folder) / "tasks.sqlite3")
            legacy = sqlite3.connect(db)
            legacy.execute(
                """
                CREATE TABLE tasks (
                    task_id TEXT PRIMARY KEY,
                    material_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    approval TEXT
                )
                """
            )
            legacy.commit()
            legacy.close()
            recorded = record_outcome(
                db, "purchase-5", "MOTOR-42", "denied", reason="策略拒绝"
            )
            self.assertEqual(recorded["reason"], "策略拒绝")
            with connect(db) as connection:
                columns = {
                    str(row[1]) for row in connection.execute("PRAGMA table_info(tasks)")
                }
            self.assertIn("reason", columns)
            self.assertEqual(query(db, "purchase-5")["reason"], "策略拒绝")


    def test_old_receipt_table_loses_uniqueness_but_keeps_rows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db = str(Path(folder) / "tasks.sqlite3")
            legacy = sqlite3.connect(db)
            legacy.execute(
                """
                CREATE TABLE tasks (
                    task_id TEXT PRIMARY KEY,
                    material_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    approval TEXT
                )
                """
            )
            legacy.execute("INSERT INTO tasks VALUES ('t-1', 'MOTOR-42', 'completed', NULL)")
            legacy.execute("INSERT INTO tasks VALUES ('t-2', 'MOTOR-42', 'completed', NULL)")
            legacy.execute(
                """
                CREATE TABLE purchase_records (
                    task_id TEXT PRIMARY KEY REFERENCES tasks(task_id),
                    record_id TEXT NOT NULL UNIQUE
                )
                """
            )
            legacy.execute("INSERT INTO purchase_records VALUES ('t-1', 'erp_write_a')")
            legacy.commit()
            legacy.close()
            with connect(db) as connection:
                # 迁移去掉了 record_id 的唯一约束：重放可以让两个任务指向同一张单据。
                connection.execute("INSERT INTO purchase_records VALUES ('t-2', 'erp_write_a')")
                rows = connection.execute(
                    "SELECT task_id, record_id FROM purchase_records ORDER BY task_id"
                ).fetchall()
            self.assertEqual(
                [(str(row[0]), str(row[1])) for row in rows],
                [("t-1", "erp_write_a"), ("t-2", "erp_write_a")],
            )


if __name__ == "__main__":
    unittest.main()
