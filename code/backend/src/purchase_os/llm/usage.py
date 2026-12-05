"""模型用量与费用的落库。一次调用一行，按 record_id 去重。

默认写 `var/llm_usage.sqlite3`，可用 `PURCHASE_OS_USAGE_DB` 整体换库（测试用临时目录）。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from purchase_os.paths import usage_db

_TABLE = "llm_usage"
_COLUMNS = (
    "record_id",
    "tenant_id",
    "scenario",
    "task_id",
    "model_alias",
    "model_profile",
    "model_version",
    "upstream_model",
    "adapter_version",
    "route_status",
    "estimated_cost",
    "actual_cost",
    "prompt_tokens",
    "completion_tokens",
    "attempts",
    "called",
    "created_at",
)


def usage_path(path: str | Path | None = None) -> Path:
    """这次要写的库。显式传入优先，其次环境变量，最后回到运行数据目录。"""
    if path is not None:
        return Path(path)
    return usage_db()


def record(entry: Any, path: str | Path | None = None) -> None:
    """写入一条调用记录。同 record_id 重复写入按替换处理。"""
    payload = {key: getattr(entry, key, None) for key in _COLUMNS if key != "created_at"}
    payload["created_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db_path = usage_path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path, timeout=10)
    try:
        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {_TABLE} (
                record_id TEXT PRIMARY KEY,
                tenant_id TEXT,
                scenario TEXT,
                task_id TEXT,
                model_alias TEXT,
                model_profile TEXT,
                model_version TEXT,
                upstream_model TEXT,
                adapter_version TEXT,
                route_status TEXT,
                estimated_cost REAL,
                actual_cost REAL,
                prompt_tokens INTEGER,
                completion_tokens INTEGER,
                attempts INTEGER,
                called INTEGER,
                created_at TEXT NOT NULL
            )
            """
        )
        placeholders = ", ".join("?" for _ in _COLUMNS)
        names = ", ".join(_COLUMNS)
        db.execute(
            f"INSERT OR REPLACE INTO {_TABLE} ({names}) VALUES ({placeholders})",
            tuple(payload[key] for key in _COLUMNS),
        )
        db.commit()
    finally:
        db.close()


def fetch(path: str | Path | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """按写入时间倒序读取用量行。库不存在时返回空列表。"""
    db_path = usage_path(path)
    if not db_path.is_file():
        return []
    db = sqlite3.connect(db_path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        rows = db.execute(
            f"SELECT * FROM {_TABLE} ORDER BY created_at DESC, record_id DESC LIMIT ?",
            (max(int(limit), 1),),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        db.close()
    return [dict(row) for row in rows]


def count(path: str | Path | None = None) -> int:
    """当前库里的用量行数。库不存在时返回 0。"""
    db_path = usage_path(path)
    if not db_path.is_file():
        return 0
    db = sqlite3.connect(db_path, timeout=10)
    try:
        row = db.execute(f"SELECT COUNT(*) FROM {_TABLE}").fetchone()
    except sqlite3.OperationalError:
        return 0
    finally:
        db.close()
    return int(row[0]) if row else 0


def summary_since(
    since: datetime,
    tenant_id: str | None = None,
    path: str | Path | None = None,
) -> dict[str, int]:
    """从某个时刻起，已生效调用（called=1）的条数和 token 总数。

    缓存命中的行 called=0，不计入配额。
    """
    db_path = usage_path(path)
    empty = {"calls": 0, "tokens": 0}
    if not db_path.is_file():
        return empty
    conditions = ["created_at >= ?", "called = 1"]
    params: list[Any] = [since.isoformat(timespec="seconds")]
    if tenant_id:
        conditions.append("tenant_id = ?")
        params.append(tenant_id)
    db = sqlite3.connect(db_path, timeout=10)
    try:
        row = db.execute(
            f"""
            SELECT COUNT(*),
                   COALESCE(SUM(COALESCE(prompt_tokens, 0) + COALESCE(completion_tokens, 0)), 0)
            FROM {_TABLE}
            WHERE {" AND ".join(conditions)}
            """,
            tuple(params),
        ).fetchone()
    except sqlite3.OperationalError:
        return empty
    finally:
        db.close()
    if not row:
        return empty
    return {"calls": int(row[0] or 0), "tokens": int(row[1] or 0)}
