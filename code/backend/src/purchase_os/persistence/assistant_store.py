"""助手自己的任务记录。状态用规范六态，不写入采购队列。

任务和幂等记录按任务落到 ``var/assistant/``，界面进程重启后左栏还能看到。
落盘失败只记警告，不把对话请求打成 500；内存里那份仍然是完整的。
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from contextlib import contextmanager, nullcontext
from pathlib import Path
from time import sleep, time
from typing import Any
from uuid import uuid4

from purchase_os.paths import assistant_dir
from purchase_os.settings import settings
from purchase_os.domain.models import Session
from purchase_os.application.errors import TaskConflict

from .safe_fs import (
    FilesystemError,
    ensure_dir,
    ensure_path,
    read_json,
    secure_root,
    write_json_atomic,
)

logger = logging.getLogger(__name__)


def _default_root() -> Path:
    """任务落盘目录。``PURCHASE_OS_ASSISTANT_DIR`` 可整体换掉（测试用临时目录）。"""
    return assistant_dir()


def _safe_id(task_id: str) -> str:
    """任务号只允许普通字符，防止拼出目录外的路径。"""
    text = str(task_id or "")
    if not text or "/" in text or "\\" in text or text in {".", ".."}:
        return ""
    return text


@contextmanager
def _file_lock(path: Path, timeout: float = 5.0):
    """跨进程文件锁；进程退出时由操作系统释放。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    if handle.tell() == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    deadline = time() + timeout
    if os.name == "nt":
        import msvcrt

        while True:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time() >= deadline:
                    handle.close()
                    raise TimeoutError(f"等待会话锁超时：{path}")
                sleep(0.05)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            handle.close()
    else:
        import fcntl

        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time() >= deadline:
                    handle.close()
                    raise TimeoutError(f"等待会话锁超时：{path}")
                sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()


class AssistantStore:
    """进程内任务缓存，加上按任务的 JSON 落盘。"""

    def __init__(self, root: Path | None = None) -> None:
        self.root = secure_root(Path(root or _default_root()))
        self.tasks_dir = ensure_dir(self.root / "tasks", self.root)
        self.sessions_dir = ensure_dir(self.root / "sessions", self.root)
        self.index_file = self.root / "idempotency.json"
        self._lock = threading.RLock()
        self.tasks: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, dict[str, Any]] = {}
        self.idempotency: dict[str, dict[str, str]] = {}
        self._load()

    @contextmanager
    def task_lock(self, task_id: str):
        """任务级跨进程锁；CAS 读取和写入都在锁内完成。"""
        safe = _safe_id(task_id)
        if not safe:
            yield
            return
        lock_path = ensure_path(self.root, self.tasks_dir / f".{safe}.lock")
        with _file_lock(lock_path):
            yield

    def _read_task_file(self, task_id: str) -> dict[str, Any] | None:
        try:
            payload = read_json(
                self.tasks_dir / f"{_safe_id(task_id)}.json",
                root=self.root,
                max_bytes=settings().data.max_write_bytes,
            )
        except (FilesystemError, OSError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        payload.setdefault("version", 0)
        return payload

    def _load(self) -> None:
        """启动时把落盘的会话、任务和幂等表读回来。坏文件跳过，不影响启动。"""
        with self._lock:
            self.sessions.clear()
            for path in sorted(self.sessions_dir.glob("*.json")):
                try:
                    payload = read_json(
                        path,
                        root=self.root,
                        max_bytes=settings().data.max_write_bytes,
                    )
                except (FilesystemError, OSError, ValueError):
                    logger.warning("跳过读不出来的助手会话文件：%s", path)
                    continue
                if not isinstance(payload, dict):
                    continue
                session_id = _safe_id(payload.get("session_id"))
                if not session_id:
                    continue
                self.sessions[session_id] = payload
            for path in sorted(self.tasks_dir.glob("*.json")):
                try:
                    payload = read_json(
                        path,
                        root=self.root,
                        max_bytes=settings().data.max_write_bytes,
                    )
                except (FilesystemError, OSError, ValueError):
                    logger.warning("跳过读不出来的助手任务文件：%s", path)
                    continue
                if not isinstance(payload, dict):
                    continue
                task_id = _safe_id(payload.get("task_id"))
                if not task_id:
                    continue
                payload.setdefault("version", 0)
                self.tasks[task_id] = payload
            try:
                index = read_json(
                    self.index_file,
                    root=self.root,
                    max_bytes=settings().data.max_write_bytes,
                )
            except (FilesystemError, OSError, ValueError):
                index = {}
            if isinstance(index, dict):
                self.idempotency = {
                    str(key): value for key, value in index.items() if isinstance(value, dict)
                }

    def _write_json(
        self,
        path: Path,
        payload: Any,
        *,
        strict: bool = False,
    ) -> None:
        """受限原子写；默认失败只记警告，CAS 保存使用严格模式。"""
        if not isinstance(payload, dict):
            return
        try:
            write_json_atomic(
                path,
                payload,
                root=self.root,
                max_bytes=settings().data.max_write_bytes,
            )
        except (FilesystemError, OSError) as error:
            logger.warning("助手任务落盘失败：%s", path)
            if strict:
                raise RuntimeError(f"助手任务落盘失败：{path}") from error

    def _session_path(self, session_id: str) -> Path:
        return self.sessions_dir / f"{_safe_id(session_id)}.json"

    @contextmanager
    def session_lock(self, session_id: str):
        """同一 Session 的读改写串行化；跨 API/worker 进程有效。"""
        safe = _safe_id(session_id)
        if not safe:
            yield
            return
        lock_path = ensure_path(self.root, self.sessions_dir / f".{safe}.lock")
        with _file_lock(lock_path):
            yield

    def active_task(self, session_id: str) -> dict[str, Any] | None:
        session = self.get_session(session_id)
        if session is None:
            return None
        for task_id in session.get("task_ids", []):
            task = self.get(str(task_id))
            if task is not None and str(task.get("status")) in {"queued", "running"}:
                return task
        return None

    def create_session(
        self,
        identity_payload: dict[str, Any],
        *,
        title: str = "",
    ) -> dict[str, Any]:
        session_id = f"sess_{uuid4().hex[:12]}"
        now = time()
        session = Session(
            session_id=session_id,
            tenant_id=str(identity_payload.get("tenant_id") or ""),
            user_id=str(identity_payload.get("user_id") or ""),
            task_ids=[],
            status="active",
            title=str(title or "")[:120],
            created_at=now,
            updated_at=now,
        ).model_dump()
        with self._lock:
            self.sessions[session_id] = session
            self._write_json(self._session_path(session_id), session)
        return session

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        safe = _safe_id(session_id)
        if safe:
            try:
                payload = read_json(
                    self._session_path(safe),
                    root=self.root,
                    max_bytes=settings().data.max_write_bytes,
                )
            except (FilesystemError, OSError, ValueError):
                payload = None
            if isinstance(payload, dict) and _safe_id(payload.get("session_id")):
                with self._lock:
                    self.sessions[safe] = payload
                return payload
        return self.sessions.get(str(session_id))

    def save_session(self, session: dict[str, Any]) -> None:
        session_id = _safe_id(session.get("session_id"))
        if not session_id:
            return
        session["updated_at"] = time()
        with self._lock:
            self.sessions[session_id] = session
            self._write_json(self._session_path(session_id), session)

    def visible_sessions(self, user_id: str) -> list[dict[str, Any]]:
        found = [
            session
            for session in self.sessions.values()
            if user_id == "admin"
            or str(session.get("user_id") or "") == str(user_id or "")
        ]
        return sorted(found, key=lambda item: float(item.get("updated_at") or 0), reverse=True)

    def _ensure_session(self, task: dict[str, Any]) -> dict[str, Any]:
        session_id = _safe_id(task.get("session_id"))
        session = self.get_session(session_id) if session_id else None
        if session is None:
            session = self.create_session(dict(task.get("identity") or {}))
            task["session_id"] = session["session_id"]
            session_id = session["session_id"]
        if not session.get("title") and str(task.get("text") or "").strip():
            session["title"] = str(task["text"]).strip()[:120]
        task_id = _safe_id(task.get("task_id"))
        if task_id and task_id not in session.setdefault("task_ids", []):
            session["task_ids"].append(task_id)
        self.save_session(session)
        return session

    def save(
        self,
        task: dict[str, Any],
        *,
        expected_version: int | None = None,
    ) -> None:
        """按任务 version 做 CAS，并同步所属会话。"""
        task_id = _safe_id(task.get("task_id"))
        if not task_id:
            return
        with self.task_lock(task_id):
            with self._lock:
                current = self._read_task_file(task_id)
                expected = int(
                    task.get("version", 0)
                    if expected_version is None
                    else expected_version
                )
                current_version = int(current.get("version", 0)) if current else 0
                if current is None and expected != 0:
                    raise TaskConflict(f"任务不存在或已删除：{task_id}")
                if current is not None and current_version != expected:
                    raise TaskConflict(
                        f"任务已被其他进程修改：{task_id} "
                        f"expected={expected} current={current_version}"
                    )
                next_task = dict(task)
                next_task["version"] = expected + 1
                self._ensure_session(next_task)
                self._write_json(
                    self.tasks_dir / f"{task_id}.json",
                    next_task,
                    strict=True,
                )
                task["version"] = next_task["version"]
                task["session_id"] = next_task.get("session_id", task.get("session_id", ""))
                self.tasks[task_id] = task

    def delete(self, task_id: str) -> None:
        """删掉一条任务（幂等命中时清掉占位任务）。"""
        safe = _safe_id(task_id)
        with self.task_lock(task_id):
            with self._lock:
                task = self.tasks.pop(task_id, None)
                if task and task.get("session_id"):
                    session = self.sessions.get(_safe_id(task.get("session_id")))
                    if session is not None:
                        session["task_ids"] = [
                            item for item in session.get("task_ids") or [] if item != safe
                        ]
                        if session["task_ids"]:
                            self.save_session(session)
                        else:
                            self.sessions.pop(session["session_id"], None)
                            try:
                                ensure_path(
                                    self.root,
                                    self._session_path(session["session_id"]),
                                ).unlink(missing_ok=True)
                            except (FilesystemError, OSError):
                                pass
                if not safe:
                    return
                try:
                    ensure_path(self.root, self.tasks_dir / f"{safe}.json").unlink()
                except (FilesystemError, OSError):
                    pass

    def reset(self) -> None:
        """清空会话、任务和幂等记录，并把落盘文件一起删掉。"""
        with self._lock:
            self.tasks.clear()
            self.sessions.clear()
            self.idempotency.clear()
            for folder in (self.tasks_dir, self.sessions_dir):
                if not folder.is_dir():
                    continue
                for path in folder.glob("*.json"):
                    try:
                        ensure_path(self.root, path).unlink()
                    except (FilesystemError, OSError):
                        pass
            try:
                ensure_path(self.root, self.index_file).unlink()
            except (FilesystemError, OSError):
                pass

    def create(
        self,
        identity_payload: dict[str, Any],
        *,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        lock = self.session_lock(session_id) if session_id else nullcontext()
        with lock:
            task_id = f"intent-{uuid4().hex[:12]}"
            if session_id:
                session = self.get_session(session_id)
                if session is None:
                    raise ValueError("会话不存在")
                owner = str(session.get("user_id") or "")
                if owner and owner != str(identity_payload.get("user_id") or ""):
                    raise ValueError("会话不属于当前用户")
                active = self.active_task(session_id)
                if active is not None:
                    raise ValueError(f"会话有正在执行的任务：{active.get('task_id')}")
            else:
                session = None
            task = {
                "task_id": task_id,
                "session_id": session["session_id"] if session else "",
                "version": 0,
                "status": "queued",
                "waiting_reason": None,
                "subtype": None,
                "kind": "",
                "slots": {
                    "material_id": None,
                    "supplier_id": None,
                    "quantity": None,
                    "unit_price": None,
                },
                "turns": 0,
                "identity": identity_payload,
                "business_request_id": None,
                "patch_id": f"patch_{uuid4().hex[:12]}",
                "reply": "",
                "card": None,
                "query": None,
                "artifact": None,
                "resume_results": {},
                "failure": "",
                "stage": "routing",
                "pending_action": None,
                "updated_at": time(),
            }
            self.save(task)
        return task

    def get(self, task_id: str) -> dict[str, Any] | None:
        """优先从磁盘读一次，保证 API 进程能看到 worker 刚写的状态。"""
        safe = _safe_id(task_id)
        if safe:
            path = self.tasks_dir / f"{safe}.json"
            try:
                payload = read_json(
                    path,
                    root=self.root,
                    max_bytes=settings().data.max_write_bytes,
                )
            except (FilesystemError, OSError, ValueError):
                payload = None
            if isinstance(payload, dict) and _safe_id(payload.get("task_id")):
                payload.setdefault("version", 0)
                with self._lock:
                    self.tasks[safe] = payload
                return payload
        return self.tasks.get(str(task_id))

    def reload(self) -> None:
        """重新扫任务目录；队列 worker 和界面进程共用文件时用。"""
        with self._lock:
            self._load()

    def visible_to(self, user_id: str) -> list[dict[str, Any]]:
        """admin 看全部助手任务，其他用户只看自己的。"""
        found = []
        for task in self.tasks.values():
            owner = str((task.get("identity") or {}).get("user_id") or "")
            if user_id != "admin" and owner != user_id:
                continue
            found.append(task)
        return found

    def claim_idempotency(self, key: str, text: str, task_id: str) -> dict[str, str] | None:
        """同一键且原文相同则返回已有任务。原文不同则冲突。"""
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self._lock:
            current = self.idempotency.get(key)
            if current is None:
                self.idempotency[key] = {"hash": digest, "task_id": task_id}
                self._write_json(self.index_file, self.idempotency)
                return None
            if current["hash"] == digest:
                return current
            return {"conflict": "IDEMPOTENCY_CONFLICT", "task_id": current["task_id"]}

    def find_idempotency(self, key: str, text: str) -> dict[str, str] | None:
        """只查询幂等键，不占用新键。"""
        if not key:
            return None
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self._lock:
            current = self.idempotency.get(key)
            if current is None:
                return None
            if current["hash"] == digest:
                return current
            return {"conflict": "IDEMPOTENCY_CONFLICT", "task_id": current["task_id"]}


STORE = AssistantStore()
