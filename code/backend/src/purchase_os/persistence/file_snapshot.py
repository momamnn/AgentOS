"""把暂停现场写成 JSON 文件，便于直接打开查看，也便于进程退出后恢复。

两类文件分开：

- 快照和等待现场由执行流程的进程写，目录可用 ``PURCHASE_OS_SNAPSHOT_DIR`` 单独指定。
- 回写、超时和反馈账本由调用方与服务端共用，固定在 ``PURCHASE_OS_DATA_DIR`` 下，
  换目录会让两边看不到同一笔幂等记录。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from purchase_os.paths import data_dir, snapshot_dir
from purchase_os.settings import settings

from .safe_fs import (
    FilesystemError,
    ensure_dir,
    ensure_path,
    read_json,
    secure_root,
    write_json_atomic,
    write_json_exclusive,
)


# 与服务端共用的幂等账本、超时记录和现场反馈。
LEDGER_ROOT = data_dir() / "memory_store"
SNAPSHOT_ROOT = snapshot_dir()


def _safe_name(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in "-_" else "_" for char in value)
    return cleaned or "unnamed"


def _scoped_name(tenant_id: str | None, key: str) -> str:
    """有租户时把租户写进文件名，避免两个租户共用同一笔账。"""
    if tenant_id:
        return _safe_name(f"{tenant_id}__{key}")
    return _safe_name(key)


def _tenant_name(tenant_id: str | None) -> str:
    return _safe_name(str(tenant_id or "").strip() or "_shared")


def _max_bytes() -> int:
    return int(settings().data.max_write_bytes)


class FileSnapshotStore:
    """按运行号保存快照，按补丁号或任务号保存等待索引。

    连接器和 MCP 客户端不写入文件。恢复时重新接上运行资源。
    """

    def __init__(self, root: Path | None = None) -> None:
        self.root = secure_root(Path(root or SNAPSHOT_ROOT))
        self.snapshots = self.root / "snapshots"
        self.waiting = self.root / "waiting"
        ensure_dir(self.snapshots, self.root)
        ensure_dir(self.waiting, self.root)
        self.writes = self.root / "writes"
        ensure_dir(self.writes, self.root)
        self.facts = self.root / "facts"
        ensure_dir(self.facts, self.root)
        self.last_run_id: str | None = None

    async def put_snapshot(
        self,
        run_id: str,
        state: dict[str, Any],
        *,
        step_id: str | None = None,
        expected_state_version: int | None = None,
    ) -> dict[str, Any]:
        self.last_run_id = str(run_id)
        _write_json(
            self.snapshots / f"{_safe_name(str(run_id))}.json",
            state,
            root=self.root,
        )
        return {
            "run_id": str(run_id),
            "step_id": step_id,
            "state_version": expected_state_version,
        }

    async def get_snapshot(self, run_id: str) -> dict[str, Any] | None:
        path = self.snapshots / f"{_safe_name(str(run_id))}.json"
        return _read_object(path, self.root)

    def write_waiting(self, key: str, record: dict[str, Any]) -> Path:
        tenant_id = str(record.get("tenant_id") or "").strip() or None
        folder = ensure_dir(self.waiting / _tenant_name(tenant_id), self.root)
        path = folder / f"{_safe_name(key)}.json"
        _write_json(path, record, root=self.root)
        return path

    def write_facts(self, task_id: str, payload: dict[str, Any]) -> Path:
        """按任务号记一份审批/写回事实。快照在恢复后不会更新，这里单独落一份最新的。"""
        path = self.facts / f"{_safe_name(str(task_id))}.json"
        _write_json(path, payload, root=self.root)
        return path

    def read_facts(self, task_id: str) -> dict[str, Any] | None:
        path = self.facts / f"{_safe_name(str(task_id))}.json"
        return _read_object(path, self.root)

    def list_waiting(self, user_id: str | None = None, tenant_id: str | None = None) -> list[dict[str, Any]]:
        """列出等待中的现场。按登录账号的权限过滤，可再按租户收窄。"""
        from purchase_os.identity import acting_user, can_view_record

        actor = acting_user(user_id) if user_id is not None else None
        tenant = str(tenant_id or "").strip()
        found: list[dict[str, Any]] = []
        for path in sorted(self.waiting.rglob("*.json")):
            payload = _read_object(path, self.root)
            if payload is None:
                continue
            if actor and not can_view_record(actor, payload):
                continue
            if tenant and str(payload.get("tenant_id") or "") not in {"", tenant}:
                continue
            found.append(payload)
        return found

    def find_waiting_task(self, task_id: str, kind: str, user_id: str | None = None) -> dict[str, Any]:
        """按任务号和种类找回唯一一份等待现场。"""
        matches = [
            item
            for item in self.list_waiting(user_id, None)
            if item.get("task_id") == task_id and item.get("kind") == kind
        ]
        if not matches:
            raise KeyError(f"没有等待中的现场：{task_id}")
        if len(matches) > 1:
            raise RuntimeError("该任务有多份等待现场")
        return matches[0]

    def read_waiting(self, key: str, user_id: str | None = None) -> dict[str, Any]:
        """按补丁号或任务号找回现场。能查看的人才能读到。"""
        from purchase_os.identity import acting_user, can_view_record

        matches = _matching_waiting(self.waiting, key, self.root)
        actor = acting_user(user_id) if user_id is not None else None
        if actor:
            matches = [item for item in matches if can_view_record(actor, item)]
        chosen = _choose_waiting(matches, key)
        if chosen is None:
            raise KeyError(f"没有等待中的现场：{key}")
        return chosen

    def delete_waiting(self, key: str, tenant_id: str | None = None) -> None:
        tenant = str(tenant_id or "").strip()
        for path in self.waiting.rglob("*.json"):
            payload = _read_object(path, self.root)
            if payload is None or not _waiting_matches(path, payload, key):
                continue
            if tenant and str(payload.get("tenant_id") or "") not in {"", tenant}:
                continue
            path.unlink()


def _write_json(path: Path, payload: dict[str, Any], *, root: Path) -> None:
    """先写临时文件再替换，避免读到写了一半的现场。"""
    write_json_atomic(path, payload, root=root, max_bytes=_max_bytes())


def write_record_path(
    idempotency_key: str,
    root: Path | None = None,
    tenant_id: str | None = None,
) -> Path:
    """幂等账按租户子目录和键单独成文。"""
    base = secure_root(Path(root or LEDGER_ROOT))
    folder = ensure_dir(base / "writes" / _tenant_name(tenant_id), base)
    return folder / f"{_safe_name(idempotency_key)}.json"


def load_write(
    idempotency_key: str,
    root: Path | None = None,
    tenant_id: str | None = None,
) -> dict[str, Any] | None:
    path = write_record_path(idempotency_key, root, tenant_id)
    return _read_object(path, Path(root or LEDGER_ROOT))


def claim_write(record: dict[str, Any], replay_message: str, root: Path | None = None) -> dict[str, Any]:
    """记下第一次回写。键已存在时返回原单据，并把 created 改为 false。

    账本按租户和幂等键分开。两个进程同时抢同一个新键时，只有先创建成功的文件生效。
    """
    base = Path(root or LEDGER_ROOT)
    tenant_id = str(record.get("tenant_id") or "").strip() or None
    key = str(record["idempotency_key"])
    path = write_record_path(key, base, tenant_id)
    existing = load_write(key, base, tenant_id)
    if existing is not None:
        return _as_replay(existing, replay_message)
    payload = dict(record)
    payload["created"] = True
    created = write_json_exclusive(
        path,
        payload,
        root=base,
        max_bytes=_max_bytes(),
    )
    if not created:
        winner = load_write(key, base, tenant_id) or payload
        return _as_replay(winner, replay_message)
    return payload


def _as_replay(record: dict[str, Any], replay_message: str) -> dict[str, Any]:
    replay = dict(record)
    replay["created"] = False
    replay["message"] = replay_message
    return replay


def claim_first_timeout(
    tenant_id: str,
    kind: str,
    idempotency_key: str,
    user_id: str,
    root: Path | None = None,
) -> bool:
    """同一租户、同一幂等键只记第一次超时。返回 True 表示这次应当超时。"""
    base = secure_root(Path(root or LEDGER_ROOT))
    folder = ensure_dir(base / "timeouts" / _tenant_name(tenant_id), base)
    path = folder / f"{_safe_name(f'{kind}__{idempotency_key}')}.json"
    return write_json_exclusive(
        path,
        {
            "tenant_id": tenant_id,
            "kind": kind,
            "idempotency_key": idempotency_key,
            "user_id": user_id,
        },
        root=base,
        max_bytes=_max_bytes(),
    )


def save_feedback(
    tenant_id: str,
    work_order_id: str,
    evidence: dict[str, Any],
    user_id: str,
    root: Path | None = None,
) -> None:
    """现场反馈按租户和工单号落文件，换一个服务进程仍能读到。"""
    base = secure_root(Path(root or LEDGER_ROOT))
    folder = ensure_dir(base / "feedback" / _tenant_name(tenant_id), base)
    path = folder / f"{_safe_name(work_order_id)}.json"
    _write_json(
        path,
        {"tenant_id": tenant_id, "user_id": user_id, "work_order_id": work_order_id, "evidence": evidence},
        root=base,
    )


def clear_scoped_ledgers(root: Path | None = None) -> None:
    """清掉回写、超时和反馈文件，便于同一幂等键重新从第一次开始。"""
    base = secure_root(Path(root or LEDGER_ROOT))
    for name in ("writes", "timeouts", "feedback"):
        folder = base / name
        if not folder.is_dir():
            continue
        for path in folder.rglob("*.json"):
            ensure_path(base, path).unlink(missing_ok=True)
        for child in sorted(folder.rglob("*"), reverse=True):
            if child.is_dir() and not child.is_symlink():
                try:
                    child.rmdir()
                except OSError:
                    pass


def _read_object(path: Path, root: Path) -> dict[str, Any] | None:
    try:
        return read_json(path, root=root, max_bytes=_max_bytes())
    except (FilesystemError, OSError, ValueError):
        return None


def _waiting_matches(path: Path, payload: dict[str, Any], key: str) -> bool:
    """按写入时的文件名找回。补丁号只对应审批现场，不把同一补丁的补证现场算进来。"""
    del payload
    safe_key = _safe_name(key)
    return path.stem == safe_key or path.stem.endswith(f"__{safe_key}")


def _choose_waiting(matches: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
    """同一笔现场只留一条。不同租户都有记录时拒绝，避免恢复到别人的单。"""
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    tenants = {str(item.get("tenant_id") or "") for item in matches}
    named = {item for item in tenants if item}
    if len(named) > 1:
        raise KeyError(f"多个租户都有该现场：{key}")
    scoped = [item for item in matches if item.get("tenant_id")]
    return scoped[-1] if scoped else matches[-1]


def _matching_waiting(folder: Path, key: str, root: Path) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    if not folder.is_dir():
        return matches
    for path in sorted(folder.rglob("*.json")):
        payload = _read_object(path, root)
        if payload is not None and _waiting_matches(path, payload, key):
            matches.append(payload)
    return matches
