"""清空脚本：流程、现场、账本和助手对话都清掉，账号等保留。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.cli import clear_tasks  # noqa: E402


class ClearAllTests(unittest.TestCase):
    def test_clears_flows_and_conversations_but_keeps_accounts(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "tasks.sqlite3"
            with clear_tasks.connect(str(db_path)) as db:
                db.execute(
                    "INSERT INTO tasks(task_id, material_id, status) VALUES ('t1', 'MOTOR-42', 'completed')"
                )
                db.execute(
                    "INSERT INTO task_jobs(task_id, kind, idempotency_key, user_id, payload) "
                    "VALUES ('t1', 'purchase', 'purchase:PR-1', 'admin', '{}')"
                )
                db.execute("INSERT INTO task_queue(task_id) VALUES ('t1')")
                db.execute("INSERT INTO purchase_records(task_id, record_id) VALUES ('t1', 'r1')")

            memory = root / "memory_store"
            for name in (*clear_tasks.SNAPSHOT_FOLDERS, *clear_tasks.LEDGER_FOLDERS):
                (memory / name).mkdir(parents=True)
                (memory / name / "a.json").write_text("{}", encoding="utf-8")

            assistant = root / "assistant"
            (assistant / "tasks").mkdir(parents=True)
            (assistant / "tasks" / "intent-1.json").write_text(
                '{"task_id": "intent-1"}', encoding="utf-8"
            )
            (assistant / "idempotency.json").write_text('{"k": {}}', encoding="utf-8")

            kept = [root / "users.json", root / "document_numbers.sqlite3", root / "llm_usage.sqlite3"]
            for path in kept:
                path.write_text("keep", encoding="utf-8")

            clear_tasks.clear_all(
                db_path=db_path,
                snapshot_root=memory,
                ledger_root=memory,
                assistant_root=assistant,
            )

            with clear_tasks.connect(str(db_path)) as db:
                counts = {
                    name: int(db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])
                    for name in clear_tasks.TABLES
                }
            self.assertEqual(set(counts.values()), {0})
            self.assertEqual(list(memory.rglob("*.json")), [])
            self.assertEqual(list(assistant.rglob("*.json")), [])
            for path in kept:
                self.assertTrue(path.is_file(), f"不该删掉 {path.name}")


if __name__ == "__main__":
    unittest.main()
