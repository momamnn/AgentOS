"""受限文件写入：根目录、符号链接、路径穿越和大小限制。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

from purchase_os.observe.sandbox_audit import record as record_sandbox_event


class FilesystemError(ValueError):
    """文件路径或写入内容不符合运行时约束。"""


def _deny(action: str, path: Path, reason: str) -> None:
    record_sandbox_event(
        action,
        source="safe_fs",
        detail={"path": str(path), "reason": reason},
    )


def secure_root(root: Path) -> Path:
    """确保根目录存在且本身不是符号链接。"""
    path = Path(root)
    if path.is_symlink():
        _deny("filesystem.symlink_denied", path, "root_is_symlink")
        raise FilesystemError(f"根目录不能是符号链接：{path}")
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def ensure_path(root: Path, path: Path) -> Path:
    """路径必须位于 root 下，且现有路径组件不能是符号链接。"""
    base = secure_root(root)
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = base / candidate
    candidate = Path(os.path.abspath(candidate))
    try:
        relative = candidate.relative_to(base)
    except ValueError as exc:
        _deny("filesystem.traversal_denied", candidate, "outside_root")
        raise FilesystemError(f"路径越出根目录：{candidate}") from exc
    current = base
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            _deny("filesystem.symlink_denied", current, "path_component")
            raise FilesystemError(f"拒绝符号链接：{current}")
    return candidate


def ensure_dir(path: Path, root: Path) -> Path:
    target = ensure_path(root, path)
    target.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise FilesystemError(f"拒绝符号链接目录：{target}")
    return target


def _encoded(payload: dict[str, Any], max_bytes: int, path: Path | None = None) -> bytes:
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        default=str,
    ).encode("utf-8")
    if len(raw) > max_bytes:
        if path is not None:
            _deny("filesystem.size_denied", path, "write_limit")
        raise FilesystemError(f"写入内容超过上限：{len(raw)} > {max_bytes}")
    return raw


def write_json_atomic(
    path: Path,
    payload: dict[str, Any],
    *,
    root: Path,
    max_bytes: int,
) -> None:
    """原子写 JSON；目标路径、父目录和大小都受约束。"""
    target = ensure_path(root, path)
    ensure_dir(target.parent, root)
    raw = _encoded(payload, max_bytes, target)
    temporary = target.with_name(f".{target.name}.{uuid4().hex[:8]}.tmp")
    ensure_path(root, temporary)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(temporary, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def write_json_exclusive(
    path: Path,
    payload: dict[str, Any],
    *,
    root: Path,
    max_bytes: int,
) -> bool:
    """O_EXCL 写 JSON；已存在返回 False，用于幂等账本。"""
    target = ensure_path(root, path)
    ensure_dir(target.parent, root)
    raw = _encoded(payload, max_bytes, target)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags, 0o600)
    except FileExistsError:
        return False
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return True


def read_json(
    path: Path,
    *,
    root: Path,
    max_bytes: int,
) -> dict[str, Any] | None:
    target = ensure_path(root, path)
    if not target.is_file():
        return None
    if target.stat().st_size > max_bytes:
        _deny("filesystem.size_denied", target, "read_limit")
        raise FilesystemError(f"读取内容超过上限：{target}")
    payload = json.loads(target.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else None
