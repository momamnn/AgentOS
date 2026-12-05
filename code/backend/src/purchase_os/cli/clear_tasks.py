"""清空所有流程和助手对话，保留账号、申请号和模型用量。

清掉的内容：

- 任务库：队列、回写收据、已提交任务、任务状态（表结构保留）。
- 现场：``snapshots``、``waiting``、``facts``。
- 账本：``writes``、``timeouts``、``feedback``。
- 助手对话：``tasks/*.json`` 和 ``idempotency.json``。

保留：``users.json``、``document_numbers.sqlite3``、``llm_usage.sqlite3`` 和 ``knowledge/``。
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from purchase_os.persistence.assistant_store import AssistantStore
from purchase_os.persistence.file_snapshot import LEDGER_ROOT, SNAPSHOT_ROOT
from purchase_os.tasks.database import DEFAULT_DB, connect

# 先删引用任务号的表，再删任务本身。
TABLES = ("task_queue", "purchase_records", "task_jobs", "tasks")
SNAPSHOT_FOLDERS = ("snapshots", "waiting", "facts")
LEDGER_FOLDERS = ("writes", "timeouts", "feedback")


def _counts(db) -> dict[str, int]:
    """读取任务表的当前行数。表还不存在时记为 0。"""
    found: dict[str, int] = {}
    for name in TABLES:
        row = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (name,),
        ).fetchone()
        if row is None:
            found[name] = 0
            continue
        found[name] = int(db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])
    return found


def clear_task_db(db_path: str | Path | None = None) -> dict[str, tuple[int, int]]:
    """删掉队列、回写收据、已提交任务和任务状态。表结构保留。"""
    path = str(db_path or DEFAULT_DB)
    print(f"任务库：{path}")
    with connect(path) as db:
        before = _counts(db)
        for name in TABLES:
            if before[name]:
                db.execute(f"DELETE FROM {name}")
        after = _counts(db)
    print("清空前：", before)
    print("清空后：", after)
    return {name: (before[name], after[name]) for name in TABLES}


def _clear_folder(folder: Path) -> tuple[int, int]:
    """只删这一层里的文件，不递归，也不删目录本身。"""
    if not folder.is_dir():
        return 0, 0
    removed = 0
    for path in folder.iterdir():
        if not path.is_file():
            continue
        try:
            path.unlink()
            removed += 1
        except OSError as error:
            print(f"删不掉：{path}（{error}）")
    remaining = sum(1 for path in folder.iterdir() if path.is_file())
    return removed, remaining


def clear_memory_store(
    snapshot_root: str | Path | None = None,
    ledger_root: str | Path | None = None,
) -> dict[str, tuple[int, int]]:
    """清掉现场快照、等待索引、事实文件，以及回写/超时/反馈账本。"""
    roots: list[Path] = []
    for root in (
        Path(snapshot_root or SNAPSHOT_ROOT),
        Path(ledger_root or LEDGER_ROOT),
    ):
        if root not in roots:
            roots.append(root)
    found: dict[str, tuple[int, int]] = {}
    for root in roots:
        for name in (*SNAPSHOT_FOLDERS, *LEDGER_FOLDERS):
            folder = root / name
            if not folder.is_dir():
                continue
            key = str(folder)
            if key in found:
                continue
            found[key] = _clear_folder(folder)
    if found:
        print("现场与账本（删除 / 剩余）：")
        for folder, (removed, remaining) in sorted(found.items()):
            print(f"  {folder}：{removed} / {remaining}")
    return found


def clear_assistant(root: str | Path | None = None) -> dict[str, object]:
    """清掉助手任务文件和幂等表。目录保留。"""
    store = AssistantStore(Path(root) if root else None)
    before = {"tasks": len(store.tasks), "idempotency": len(store.idempotency)}
    store.reset()
    after = {"tasks": len(store.tasks), "idempotency": len(store.idempotency)}
    print(f"助手对话：{store.root}")
    print(f"  清空前：{before}")
    print(f"  清空后：{after}")
    return {"root": str(store.root), "before": before, "after": after}


def clear_all(
    *,
    db_path: str | Path | None = None,
    snapshot_root: str | Path | None = None,
    ledger_root: str | Path | None = None,
    assistant_root: str | Path | None = None,
) -> None:
    """一次清空流程和对话。账号、申请号、模型用量都不动。"""
    clear_task_db(db_path)
    clear_memory_store(snapshot_root, ledger_root)
    clear_assistant(assistant_root)
    print("保留：账号 users.json、申请号 document_numbers.sqlite3、模型用量 llm_usage.sqlite3、知识库 knowledge/")


if __name__ == "__main__":
    clear_all()
