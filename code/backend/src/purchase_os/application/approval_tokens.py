"""审批令牌的管理入口。只有 admin 可以查看、撤销和回收。"""

from __future__ import annotations

from typing import Any

from purchase_os.identity.accounts import role_of
from purchase_os.persistence.approval_store import ApprovalStore


def _require_admin(user_id: str) -> None:
    if role_of(user_id) != "admin":
        raise PermissionError("只有管理员可以管理审批令牌")


def _store() -> ApprovalStore:
    return ApprovalStore()


def list_approval_tokens(user_id: str, limit: int = 100) -> dict[str, Any]:
    _require_admin(user_id)
    store = _store()
    tokens = store.list_tokens(max(int(limit), 1))
    store.record_admin_event(
        actor=user_id,
        action="token.list",
        resource="approval_tokens",
        detail={"count": len(tokens)},
    )
    return {"tokens": tokens}


def list_approval_audit(user_id: str, limit: int = 50) -> dict[str, Any]:
    _require_admin(user_id)
    return {"events": _store().list_admin_events(max(int(limit), 1))}


def approval_token_stats(user_id: str, days: int = 7) -> dict[str, Any]:
    _require_admin(user_id)
    window = min(max(int(days), 1), 90)
    return _store().stats(window)


def revoke_approval_token(user_id: str, token_id: str) -> dict[str, Any]:
    _require_admin(user_id)
    if not str(token_id or "").strip():
        raise ValueError("需要 token_id")
    target = str(token_id).strip()
    store = _store()
    changed = store.revoke(target)
    store.record_admin_event(
        actor=user_id,
        action="token.revoke",
        resource=target,
        decision="revoked" if changed else "not_changed",
        detail={"revoked": changed},
    )
    return {"token_id": target, "revoked": changed}


def recover_approval_tokens(user_id: str, older_than: float | None = None) -> dict[str, Any]:
    _require_admin(user_id)
    store = _store()
    count = store.recover_stale(older_than)
    store.record_admin_event(
        actor=user_id,
        action="token.recover",
        resource="approval_tokens",
        detail={"recovered": count, "older_than": older_than},
    )
    return {"recovered": count}
