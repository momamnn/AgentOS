"""登录会话应用服务：持久化 token、TTL、轮换、撤销。"""

from __future__ import annotations

from typing import Any

from purchase_os.application.auth import enter
from purchase_os.identity.accounts import role_of
from purchase_os.persistence.login_session_store import LoginSessionStore


def _store() -> LoginSessionStore:
    return LoginSessionStore()


def _token_from_header(header: str | None) -> str:
    text = str(header or "").strip()
    if not text.startswith("Bearer "):
        return ""
    return text[len("Bearer ") :].strip()


def login(username: str, password: str) -> tuple[str, str, str]:
    """核对账号密码，签发持久化登录 token。"""
    user_id, role = enter(username, password)
    token, _session = _store().create(user_id)
    return token, user_id, role


def user_from_authorization(header: str | None) -> str:
    """校验 Bearer token；未知、过期、撤销一律拒绝。"""
    token = _token_from_header(header)
    if not token:
        raise PermissionError("请先登录")
    session = _store().validate(token)
    if session is None:
        raise PermissionError("登录已失效，请重新登录")
    return str(session["user_id"])


def refresh_authorization(header: str | None) -> tuple[str, str, str]:
    """轮换 token，旧 token 立即失效。"""
    token = _token_from_header(header)
    if not token:
        raise PermissionError("请先登录")
    result = _store().rotate(token)
    if result is None:
        raise PermissionError("登录已失效，请重新登录")
    new_token, session = result
    user_id = str(session["user_id"])
    return new_token, user_id, role_of(user_id)


def logout_authorization(header: str | None) -> bool:
    token = _token_from_header(header)
    if not token:
        raise PermissionError("请先登录")
    return _store().revoke(token)


def list_login_sessions(user_id: str, limit: int = 100) -> dict[str, Any]:
    if role_of(user_id) != "admin":
        raise PermissionError("只有管理员可以查看登录会话")
    return {"sessions": _store().list_active(limit)}


def revoke_login_session(user_id: str, session_id: str) -> dict[str, Any]:
    if role_of(user_id) != "admin":
        raise PermissionError("只有管理员可以撤销登录会话")
    if not _store().revoke_session(session_id):
        raise KeyError("登录会话不存在或已撤销")
    return {"session_id": session_id, "revoked": True}
