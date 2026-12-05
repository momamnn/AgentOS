"""采购申请号和设备工单号。按用户、日期、单据种类独占递增。"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from purchase_os.paths import number_db


def _numbers_path() -> Path:
    return number_db()


def allocate_document_number(kind: str, user_id: str, *, today: date | None = None) -> str:
    """生成 PR 或 WO 单号。同一用户、同一天、同一种单据不会重复。"""
    prefix = {"PR": "PR", "WO": "WO"}[kind]
    day = (today or date.today()).strftime("%Y%m%d")
    user = str(user_id or "").strip() or "unknown"
    bucket = f"{prefix}:{user}:{day}"
    path = _numbers_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS numbers (bucket TEXT PRIMARY KEY, n INTEGER NOT NULL)")
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT n FROM numbers WHERE bucket=?", (bucket,)).fetchone()
        number = int(row[0]) + 1 if row else 1
        if row is None:
            db.execute("INSERT INTO numbers(bucket, n) VALUES (?, ?)", (bucket, number))
        else:
            db.execute("UPDATE numbers SET n=? WHERE bucket=?", (number, bucket))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return f"{prefix}-{day}-{user}-{number:04d}"
