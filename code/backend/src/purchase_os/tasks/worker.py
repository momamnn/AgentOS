"""任务库演示推进。只改任务表状态，不执行采购或工单。正式执行在 runtime.queue_worker。"""

from __future__ import annotations

import sqlite3

from .database import connect, dequeue, enqueue, query


def next_action(task: sqlite3.Row) -> str:
    """根据当前行决定这一次只做哪一步。审批以任务库里的值为准。"""
    status = task["status"]
    approval = task["approval"]
    if status == "completed":
        return "already_completed"
    if status == "denied":
        return "already_denied"
    if status == "cancelled":
        return "already_cancelled"
    if approval == "rejected":
        return "deny"
    if approval == "approved":
        return "write_back"
    if status == "created":
        return "wait_for_approval"
    if status == "waiting_approval":
        return "still_waiting"
    raise ValueError(f"无法推进的状态: {status}")


def advance(path: str, task_id: str) -> dict:
    """重新读取任务并只提交这一步。采购记录和完成状态在同一次事务里写入。"""
    with connect(path) as db:
        task = db.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if task is None:
            raise ValueError("队列中的任务在任务库里不存在")
        action = next_action(task)
        if action == "wait_for_approval":
            db.execute(
                "UPDATE tasks SET status='waiting_approval' WHERE task_id=?",
                (task_id,),
            )
        elif action == "deny":
            db.execute(
                "UPDATE tasks SET status='denied' WHERE task_id=?",
                (task_id,),
            )
        elif action == "write_back":
            # 唯一键保证重复推进不会创建第二条模拟采购记录。
            db.execute(
                "INSERT OR IGNORE INTO purchase_records VALUES (?, ?)",
                (task_id, f"erp-{task_id}"),
            )
            db.execute(
                "UPDATE tasks SET status='completed' WHERE task_id=?",
                (task_id,),
            )
    snapshot = query(path, task_id)
    snapshot["action"] = action
    return snapshot


def process_one(path: str) -> dict | None:
    """处理队列中的一个编号。队列空时返回 None；推进失败时把编号放回队列。"""
    task_id = dequeue(path)
    if task_id is None:
        return None
    try:
        return advance(path, task_id)
    except Exception:
        enqueue(path, task_id)
        raise
