"""登录账号。租户就是用户名，权限只有 admin、rd、user 三档。"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path

from purchase_os.settings import settings


RESERVED = {"admin", "rd", "user"}
_NAME = re.compile(r"^[\w\u4e00-\u9fff]{2,32}$")
_LOCK = threading.Lock()


def _users_path() -> Path:
    return settings().data.users_file


def _password_hash(password: str) -> str:
    return hashlib.sha256(f"purchase-os:{password}".encode("utf-8")).hexdigest()


def _default_users() -> list[dict[str, str]]:
    return [
        {"user_id": name, "role": name, "password": _password_hash(name)}
        for name in ("admin", "rd", "user")
    ]


def _read_users() -> list[dict[str, str]]:
    path = _users_path()
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    users = payload.get("users") if isinstance(payload, dict) else None
    if not isinstance(users, list):
        return []
    found: list[dict[str, str]] = []
    for item in users:
        if not isinstance(item, dict) or not item.get("user_id") or not item.get("password"):
            continue
        user_id = str(item["user_id"])
        role = str(item.get("role") or "user")
        if user_id in RESERVED:
            role = user_id
        elif role not in {"admin", "rd", "user"}:
            role = "user"
        found.append({"user_id": user_id, "role": role, "password": str(item["password"])})
    return found


def _write_users(users: list[dict[str, str]]) -> None:
    path = _users_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "说明": "默认账号 admin、rd、user 的密码与用户名相同。自行注册的账号权限与 user 相同。",
        "users": users,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def ensure_defaults() -> None:
    """三个默认账号始终在。已有的注册账号保留。"""
    with _LOCK:
        users = _read_users()
        known = {item["user_id"] for item in users}
        changed = False
        for item in _default_users():
            if item["user_id"] not in known:
                users.append(item)
                changed = True
        if changed or not _users_path().is_file():
            _write_users(users)


def role_of(user_id: str) -> str:
    """查账号权限。未知账号按最低权限。"""
    ensure_defaults()
    name = str(user_id or "").strip()
    if name in RESERVED:
        return name
    for item in _read_users():
        if item["user_id"] == name:
            return item["role"]
    return "user"


def enter(username: str, password: str) -> tuple[str, str]:
    """登录和注册用同一个入口。已有账号核对密码，没有这个用户名就按 user 权限建账号。"""
    ensure_defaults()
    user_id = str(username or "").strip()
    secret = str(password or "")
    if not secret.strip():
        raise ValueError("密码不能为空")
    digest = _password_hash(secret)
    with _LOCK:
        users = _read_users()
        for item in users:
            if item["user_id"] != user_id:
                continue
            if item["password"] == digest:
                return user_id, item["role"]
            raise ValueError("账号或密码不正确")
        if user_id in RESERVED:
            raise ValueError("不能注册保留账号")
        if not _NAME.fullmatch(user_id):
            raise ValueError("用户名需为 2 到 32 位字母、数字或下划线")
        users.append({"user_id": user_id, "role": "user", "password": digest})
        _write_users(users)
    return user_id, "user"
