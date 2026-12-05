"""助手任务队列：HTTP 只入队，worker 负责跑计划和恢复。

队列和助手任务分开存：任务正文/消息在 ``var/assistant/tasks``，队列在
``var/assistant/queue.sqlite3``。同一任务同时只允许一个 queued/running 作业。
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from purchase_os.paths import assistant_queue


def queue_path() -> Path:
    return assistant_queue()


def _connect() -> sqlite3.Connection:
    path = queue_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS assistant_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            action TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'queued',
            created_at REAL NOT NULL,
            started_at REAL,
            finished_at REAL,
            error TEXT
        )
        """
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS assistant_jobs_status "
        "ON assistant_jobs(status, id)"
    )
    db.commit()
    return db


def enqueue(task_id: str, action: str, payload: dict[str, Any] | None = None) -> int:
    """加入一条作业；同一任务已有 queued/running 时拒绝重复入队。"""
    with _connect() as db:
        active = db.execute(
            "SELECT id FROM assistant_jobs "
            "WHERE task_id=? AND status IN ('queued','running') LIMIT 1",
            (str(task_id),),
        ).fetchone()
        if active is not None:
            raise ValueError("任务已经在队列里")
        cursor = db.execute(
            "INSERT INTO assistant_jobs(task_id, action, payload, status, created_at) "
            "VALUES (?, ?, ?, 'queued', ?)",
            (str(task_id), str(action), json.dumps(payload or {}, ensure_ascii=False), time.time()),
        )
        db.commit()
        return int(cursor.lastrowid)


def claim() -> dict[str, Any] | None:
    """原子取最早一条 queued 作业，标记 running。"""
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM assistant_jobs WHERE status='queued' ORDER BY id LIMIT 1"
        ).fetchone()
        if row is None:
            db.commit()
            return None
        db.execute(
            "UPDATE assistant_jobs SET status='running', started_at=? WHERE id=?",
            (time.time(), row["id"]),
        )
        db.commit()
        found = dict(row)
    found["payload"] = json.loads(found.get("payload") or "{}")
    found["status"] = "running"
    return found


def finish(job_id: int, status: str, error: str | None = None) -> None:
    if status not in {"done", "failed", "cancelled"}:
        raise ValueError("未知作业状态")
    with _connect() as db:
        db.execute(
            "UPDATE assistant_jobs SET status=?, finished_at=?, error=? WHERE id=?",
            (status, time.time(), error, int(job_id)),
        )
        db.commit()


def cancel_task(task_id: str) -> int:
    """取消该任务还没开始的作业；正在跑的作业等它自己结束。"""
    with _connect() as db:
        cursor = db.execute(
            "UPDATE assistant_jobs SET status='cancelled', finished_at=? "
            "WHERE task_id=? AND status='queued'",
            (time.time(), str(task_id)),
        )
        db.commit()
        return cursor.rowcount


def pending(task_id: str) -> bool:
    with _connect() as db:
        row = db.execute(
            "SELECT 1 FROM assistant_jobs "
            "WHERE task_id=? AND status IN ('queued','running') LIMIT 1",
            (str(task_id),),
        ).fetchone()
    return row is not None


def reset() -> None:
    """测试用：清空队列。"""
    with _connect() as db:
        db.execute("DELETE FROM assistant_jobs")
        db.commit()


def recover_running() -> int:
    """worker 重启时把上次崩溃留下的 running 作业放回 queued。"""
    with _connect() as db:
        cursor = db.execute(
            "UPDATE assistant_jobs SET status='queued', started_at=NULL "
            "WHERE status='running'"
        )
        db.commit()
        return cursor.rowcount
