"""任务库和任务编号队列共用一个 SQLite 文件。

任务行是状态来源。队列表只保存任务编号，不保存物料、审批或步骤。
"""

from __future__ import annotations

from contextlib import contextmanager
import sqlite3
from pathlib import Path

from purchase_os.paths import task_db


DEFAULT_DB = task_db()

# 旧库缺列时按顺序补上。表名和列名都是本文件内的常量，不做外部拼接。
_MIGRATIONS = (
    ("tasks", "reason", "ALTER TABLE tasks ADD COLUMN reason TEXT"),
    ("task_jobs", "decided_by", "ALTER TABLE task_jobs ADD COLUMN decided_by TEXT"),
)


def _ensure_columns(db: sqlite3.Connection) -> None:
    """把后加的列补到已有库上。已经有该列时不执行 ALTER。"""
    for table, column, statement in _MIGRATIONS:
        columns = {str(row[1]) for row in db.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            db.execute(statement)
    db.commit()


def _drop_receipt_uniqueness(db: sqlite3.Connection) -> None:
    """旧库的收据表对 record_id 有唯一约束。

    重放会让两个任务指向同一张外部单据，唯一约束会拒绝第二条。任务号已经是主键，
    同一任务也不会换收据，所以这张表只需要按任务唯一。
    """
    row = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='purchase_records'"
    ).fetchone()
    if row is None or "UNIQUE" not in str(row[0]).upper():
        return
    db.execute("ALTER TABLE purchase_records RENAME TO purchase_records_old")
    db.execute(
        """
        CREATE TABLE purchase_records (
            task_id TEXT PRIMARY KEY REFERENCES tasks(task_id),
            record_id TEXT NOT NULL
        )
        """
    )
    db.execute(
        """
        INSERT INTO purchase_records(task_id, record_id)
        SELECT task_id, record_id FROM purchase_records_old
        """
    )
    db.execute("DROP TABLE purchase_records_old")
    db.commit()


@contextmanager
def connect(path: str):
    """打开数据库并立即加写锁。建表提交后，业务语句处在同一次事务里。"""
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                material_id TEXT NOT NULL,
                status TEXT NOT NULL,
                approval TEXT,
                reason TEXT
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS purchase_records (
                task_id TEXT PRIMARY KEY REFERENCES tasks(task_id),
                record_id TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS task_queue (
                queue_id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL REFERENCES tasks(task_id)
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS task_jobs (
                task_id TEXT PRIMARY KEY REFERENCES tasks(task_id),
                kind TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                user_id TEXT NOT NULL,
                payload TEXT NOT NULL,
                resume_json TEXT
            )
            """
        )
        db.commit()
        _ensure_columns(db)
        _drop_receipt_uniqueness(db)
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def enqueue_in(db: sqlite3.Connection, task_id: str) -> None:
    """在当前事务里追加任务编号。调用方必须已经写入任务行。"""
    db.execute("INSERT INTO task_queue(task_id) VALUES (?)", (task_id,))


def enqueue(path: str, task_id: str) -> None:
    """单独把任务编号放回队列。用于 Worker 推进失败后的重新投递。"""
    with connect(path) as db:
        enqueue_in(db, task_id)


def dequeue(path: str) -> str | None:
    """取出最早的任务编号。队列里没有任务时返回 None。"""
    with connect(path) as db:
        row = db.execute(
            "SELECT queue_id, task_id FROM task_queue ORDER BY queue_id LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        db.execute("DELETE FROM task_queue WHERE queue_id=?", (row["queue_id"],))
        return str(row["task_id"])


def query(path: str, task_id: str) -> dict:
    """读取任务库当前行，并附带该编号还在队列中的次数。"""
    with connect(path) as db:
        task = db.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if task is None:
            raise ValueError("任务不存在，请先提交任务")
        record = db.execute(
            "SELECT record_id FROM purchase_records WHERE task_id=?", (task_id,)
        ).fetchone()
        queued = db.execute(
            "SELECT COUNT(*) FROM task_queue WHERE task_id=?", (task_id,)
        ).fetchone()
        return {
            **dict(task),
            "writeback_result": "success" if record else "not_written",
            "record_id": record[0] if record else None,
            "queued": int(queued[0]),
        }
