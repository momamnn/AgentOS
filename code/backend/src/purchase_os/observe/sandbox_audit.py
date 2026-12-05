"""沙盒事件审计：文件拒绝、资源拒绝和运行边界事件。"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from time import time
from typing import Any
from uuid import uuid4

from purchase_os.settings import settings

_LOCK = threading.RLock()
_MAX_EVENT_BYTES = 64 * 1024


def audit_path() -> Path:
    return settings().data.sandbox_audit or settings().data.dir / "sandbox_audit.jsonl"


def record(
    action: str,
    *,
    detail: dict[str, Any] | None = None,
    principal: str = "",
    tenant_id: str = "",
    source: str = "",
) -> None:
    """追加一条沙盒事件；审计失败不能反过来打断业务。"""
    event = {
        "event_id": f"sandbox_{uuid4().hex[:12]}",
        "action": str(action),
        "principal": str(principal or ""),
        "tenant_id": str(tenant_id or ""),
        "source": str(source or ""),
        "detail": detail or {},
        "created_at": time(),
    }
    raw = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
    if len(raw) > _MAX_EVENT_BYTES:
        raw = (json.dumps({"event_id": event["event_id"], "action": action, "truncated": True}) + "\n").encode("utf-8")
    try:
        path = audit_path()
        if path.is_symlink():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            fd = os.open(
                path,
                os.O_CREAT | os.O_APPEND | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            try:
                os.write(fd, raw)
            finally:
                os.close(fd)
    except OSError:
        return


def list_events(limit: int = 50) -> list[dict[str, Any]]:
    path = audit_path()
    if not path.is_file() or path.is_symlink():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events: list[dict[str, Any]] = []
    for line in lines[-max(1, min(int(limit), 200)):]:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            events.append(item)
    return list(reversed(events))
