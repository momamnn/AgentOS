"""调用身份。界面用户来自登录令牌；进程内调用未传入用户时仍视为 admin。"""

from __future__ import annotations

from typing import Any

from purchase_os.identity.accounts import role_of


DEFAULT_USER_ID = "admin"


def acting_user(user_id: str | None) -> str:
    """空用户回落到 admin。"""
    text = str(user_id or "").strip()
    return text or DEFAULT_USER_ID


def _owner(record: dict[str, Any]) -> str:
    return acting_user(str(record.get("user_id") or ""))


def can_view_record(actor: str | None, record: dict[str, Any]) -> bool:
    """admin 看全部。rd 看自己的，以及待自己处理、不是自己发起的审批或确认。user 只看自己的。"""
    if actor is None:
        return True
    person = acting_user(actor)
    owner = _owner(record)
    if role_of(person) == "admin" or person == owner:
        return True
    if role_of(person) == "rd" and record.get("interrupt_type") == "approval" and person != owner:
        return True
    return False


def can_view_decided(actor: str, owner: str, decided_by: str | None) -> bool:
    """已经处理过的流程：admin 全部，发起人自己的，处理人自己审过或确认过的。"""
    person = acting_user(actor)
    if role_of(person) == "admin" or person == acting_user(owner):
        return True
    return bool(decided_by) and person == decided_by


def ensure_can_resume(record: dict[str, Any], user_id: str | None) -> None:
    """admin 可以恢复任何现场，其他用户只能恢复自己留下的现场。"""
    actor = acting_user(user_id)
    if role_of(actor) == "admin" or actor == _owner(record):
        return
    raise RuntimeError("无权恢复该现场")


def ensure_can_decide(record: dict[str, Any], user_id: str | None) -> None:
    """审批采购或确认工单。admin 可以处理全部，包括自己发起的。rd 不能处理自己发起的。"""
    actor = acting_user(user_id)
    if role_of(actor) == "admin":
        return
    if role_of(actor) == "rd" and actor != _owner(record):
        return
    raise RuntimeError("无权审批或确认该现场")


def ensure_can_cancel(record: dict[str, Any], user_id: str | None) -> None:
    """admin 可取消任何未完成流程，其他人只能取消自己发起的。"""
    actor = acting_user(user_id)
    if role_of(actor) == "admin" or actor == _owner(record):
        return
    raise RuntimeError("无权取消该现场")


def ensure_can_evidence(record: dict[str, Any], user_id: str | None) -> None:
    """补证由发起人或 admin 提交。rd 不能替别人补证。"""
    actor = acting_user(user_id)
    if role_of(actor) == "admin" or actor == _owner(record):
        return
    raise RuntimeError("无权补证")
