"""接收请求：先写任务库，再把任务编号放进队列。"""

from __future__ import annotations

import json
import uuid

from .database import connect, enqueue_in, query


def create_task(path: str, material: str, task_id: str | None = None) -> dict:
    """创建采购任务。新任务先落成 created，提交成功后再入队。"""
    material = material.strip()
    if not material:
        raise ValueError("物料不能为空")
    task_id = task_id or f"task-{material.lower()}-{uuid.uuid4().hex[:12]}"
    if "/" in task_id:
        raise ValueError("任务编号不能包含 /")
    with connect(path) as db:
        existing = db.execute(
            "SELECT * FROM tasks WHERE task_id=?", (task_id,)
        ).fetchone()
        if existing and existing["material_id"] != material:
            raise ValueError("同一任务 ID 不能用于另一种物料")
        if existing is None:
            db.execute(
                "INSERT INTO tasks (task_id, material_id, status) VALUES (?, ?, 'created')",
                (task_id, material),
            )
            enqueue_in(db, task_id)
    return query(path, task_id)


def approve_task(path: str, task_id: str, decision: str) -> dict:
    """把审批结果写进任务库。只有这次确实写下了新决定，才把编号再次入队。"""
    if decision not in {"approved", "rejected"}:
        raise ValueError("审批结果必须为 approved 或 rejected")
    with connect(path) as db:
        task = db.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if task is None:
            raise ValueError("任务不存在，请先提交任务")
        if task["approval"] and task["approval"] != decision:
            raise ValueError("已有审批结果，不能覆盖为相反决定")
        if task["status"] in {"created", "waiting_approval"} and not task["approval"]:
            db.execute(
                "UPDATE tasks SET approval=? WHERE task_id=?",
                (decision, task_id),
            )
            enqueue_in(db, task_id)
    return query(path, task_id)


_OUTCOME_STATUSES = {
    "waiting_evidence",
    "waiting_approval",
    "blocked",
    "denied",
    "completed",
    "failed",
    "cancelled",
}
_REASON_LIMIT = 500


def _clip_reason(reason: str | None) -> str | None:
    """失败原因只留一段可读文本，避免整段异常或快照灌进任务行。"""
    text = str(reason or "").strip()
    return text[:_REASON_LIMIT] if text else None


def record_outcome(
    path: str,
    task_id: str,
    material: str,
    status: str,
    approval: str | None = None,
    record_id: str | None = None,
    reason: str | None = None,
) -> dict:
    """记下这笔任务的最终状态和原因。完成时收据使用真实回写编号，并且不入队。"""
    material = material.strip()
    if not material:
        raise ValueError("物料不能为空")
    if "/" in task_id:
        raise ValueError("任务编号不能包含 /")
    if status not in _OUTCOME_STATUSES:
        raise ValueError("无法记账的采购状态")
    if approval is not None and approval not in {"approved", "rejected"}:
        raise ValueError("审批结果必须为 approved 或 rejected")
    if status == "completed" and not record_id:
        raise ValueError("完成的采购必须带上回写编号")
    if status != "completed" and record_id:
        raise ValueError("只有完成的采购才记录回写收据")
    reason_text = _clip_reason(reason)
    with connect(path) as db:
        existing = db.execute(
            "SELECT * FROM tasks WHERE task_id=?", (task_id,)
        ).fetchone()
        if existing and existing["material_id"] != material:
            raise ValueError("同一任务 ID 不能用于另一种物料")
        if existing and existing["approval"] and approval and existing["approval"] != approval:
            raise ValueError("已有审批结果，不能覆盖为相反决定")
        if existing is None:
            db.execute(
                """
                INSERT INTO tasks (task_id, material_id, status, approval, reason)
                VALUES (?, ?, ?, ?, ?)
                """,
                (task_id, material, status, approval, reason_text),
            )
        else:
            db.execute(
                "UPDATE tasks SET status=?, approval=?, reason=? WHERE task_id=?",
                (
                    status,
                    approval if approval is not None else existing["approval"],
                    reason_text,
                    task_id,
                ),
            )
        if record_id:
            current = db.execute(
                "SELECT record_id FROM purchase_records WHERE task_id=?",
                (task_id,),
            ).fetchone()
            if current and current["record_id"] != record_id:
                raise ValueError("已有回写收据，不能换成另一笔")
            if current is None:
                db.execute(
                    "INSERT INTO purchase_records VALUES (?, ?)",
                    (task_id, record_id),
                )
        if status not in {"waiting_evidence", "waiting_approval"}:
            db.execute("DELETE FROM task_queue WHERE task_id=?", (task_id,))
    return query(path, task_id)


def find_job(path: str, task_id: str) -> dict:
    """读取已收下的采购或工单。没有这条任务时报错。"""
    with connect(path) as db:
        row = db.execute(
            "SELECT rowid AS seq, * FROM task_jobs WHERE task_id=?", (task_id,)
        ).fetchone()
    if row is None:
        raise ValueError("任务不存在，请先提交任务")
    payload = dict(row)
    payload["seq"] = int(row["seq"])
    payload["body"] = json.loads(str(row["payload"]))
    resume = row["resume_json"]
    payload["resume"] = json.loads(resume) if resume else None
    return payload


def accept_job(
    path: str,
    *,
    kind: str,
    material: str,
    idempotency_key: str,
    user_id: str,
    body: dict,
) -> dict:
    """新任务写入任务库并入队。同一幂等键再次提交只返回已有编号。"""
    if kind not in {"purchase", "work_order"}:
        raise ValueError("任务种类必须是 purchase 或 work_order")
    key = idempotency_key.strip()
    if not key:
        raise ValueError("幂等键不能为空")
    with connect(path) as db:
        existing = db.execute(
            "SELECT task_id FROM task_jobs WHERE idempotency_key=?",
            (key,),
        ).fetchone()
    if existing is not None:
        found = query(path, str(existing["task_id"]))
        found["accepted"] = False
        found["duplicate"] = True
        found["kind"] = kind
        return found
    created = create_task(path, material, None)
    with connect(path) as db:
        db.execute(
            """
            INSERT INTO task_jobs (task_id, kind, idempotency_key, user_id, payload, resume_json)
            VALUES (?, ?, ?, ?, ?, NULL)
            """,
            (created["task_id"], kind, key, user_id, json.dumps(body, ensure_ascii=False)),
        )
    found = query(path, str(created["task_id"]))
    found["accepted"] = True
    found["duplicate"] = False
    found["kind"] = kind
    return found


def list_jobs(path: str) -> list[dict]:
    """列出已处理任务；权限过滤由接口或查询层负责。"""
    with connect(path) as db:
        rows = [
            (
                int(row["seq"]),
                str(row["task_id"]),
                str(row["kind"]),
                str(row["user_id"]),
                str(row["decided_by"] or ""),
            )
            for row in db.execute(
                "SELECT rowid AS seq, task_id, kind, user_id, decided_by FROM task_jobs"
            )
        ]
    found: list[dict] = []
    for seq, task_id, kind, owner, decided in rows:
        current = query(path, task_id)
        found.append(
            {
                "seq": seq,
                "task_id": task_id,
                "kind": kind,
                "user_id": owner,
                "decided_by": decided or None,
                "status": current.get("status"),
                "reason": current.get("reason"),
                "interrupt_type": None,
            }
        )
    return found


def save_resume(path: str, task_id: str, resume: dict) -> dict:
    """写下补证或审批结论。内容有变化时才把任务号再次入队。"""
    encoded = json.dumps(resume, ensure_ascii=False, sort_keys=True)
    with connect(path) as db:
        row = db.execute(
            "SELECT resume_json FROM task_jobs WHERE task_id=?",
            (task_id,),
        ).fetchone()
        if row is None:
            raise ValueError("任务不存在，请先提交任务")
        if row["resume_json"] != encoded:
            db.execute(
                "UPDATE task_jobs SET resume_json=? WHERE task_id=?",
                (encoded, task_id),
            )
            if resume.get("type") == "approval":
                db.execute(
                    "UPDATE task_jobs SET decided_by=? WHERE task_id=?",
                    (str(resume.get("user_id") or ""), task_id),
                )
            enqueue_in(db, task_id)
    found = query(path, task_id)
    found["resume"] = resume
    return found


def clear_resume(path: str, task_id: str) -> None:
    """恢复已经执行过，避免下一次取队列重复恢复。"""
    with connect(path) as db:
        db.execute("UPDATE task_jobs SET resume_json=NULL WHERE task_id=?", (task_id,))
