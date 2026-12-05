"""按 approval_id 聚合审批令牌、补丁、工具调用和补偿结果。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from purchase_os.identity.accounts import role_of
from purchase_os.persistence.approval_store import ApprovalStore
from purchase_os.persistence.file_snapshot import FileSnapshotStore


def _require_admin(user_id: str) -> None:
    if role_of(user_id) != "admin":
        raise PermissionError("只有管理员可以查看审批链路")


def _read_snapshot(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _state_of(snapshot: dict[str, Any]) -> dict[str, Any]:
    runtime = snapshot.get("runtime_data")
    if isinstance(runtime, dict):
        return runtime
    return snapshot


def _patch_id(state: dict[str, Any]) -> str:
    patch = state.get("business_patch") or state.get("work_order_patch") or {}
    return str(patch.get("patch_id") or "") if isinstance(patch, dict) else ""


def _find_snapshot(
    snapshots: FileSnapshotStore,
    approval_id: str,
    patch_ids: set[str],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    best: tuple[float, dict[str, Any], dict[str, Any]] | None = None
    for path in snapshots.snapshots.glob("*.json"):
        snapshot = _read_snapshot(path)
        if snapshot is None:
            continue
        state = _state_of(snapshot)
        patch = state.get("business_patch") or state.get("work_order_patch") or {}
        patch_id = str(patch.get("patch_id") or "") if isinstance(patch, dict) else ""
        patch_approval = str(patch.get("approval_id") or "") if isinstance(patch, dict) else ""
        matched = (
            patch_approval == approval_id
            or (patch_id and patch_id in patch_ids)
        )
        if not matched:
            continue
        created = float(snapshot.get("created_at") or path.stat().st_mtime)
        if best is None or created >= best[0]:
            best = (created, snapshot, state)
    if best is None:
        return None
    return best[1], best[2]


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: ("***" if key == "approval_token" else _redact(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def build_approval_trace(
    user_id: str,
    approval_id: str,
    *,
    store: ApprovalStore | None = None,
    snapshots: FileSnapshotStore | None = None,
) -> dict[str, Any]:
    """管理员按审批号查看完整业务链路。"""
    _require_admin(user_id)
    target = str(approval_id or "").strip()
    if not target:
        raise ValueError("需要 approval_id")
    store = store or ApprovalStore()
    snapshots = snapshots or FileSnapshotStore()
    tokens = store.tokens_for_approval(target)
    patch_ids = {str(item.get("patch_id") or "") for item in tokens if item.get("patch_id")}
    found = _find_snapshot(snapshots, target, patch_ids)
    if found is None and not tokens:
        raise KeyError(f"没有审批链路：{target}")
    snapshot, state = found or ({}, {})
    patch = state.get("business_patch") or state.get("work_order_patch") or {}
    admin_events = [
        event
        for event in store.list_admin_events(200)
        if target in json.dumps(event, ensure_ascii=False, default=str)
    ]
    return {
        "approval_id": target,
        "tokens": tokens,
        "snapshot": {
            "snapshot_id": snapshot.get("snapshot_id"),
            "run_id": snapshot.get("run_id"),
            "created_at": snapshot.get("created_at"),
            "task_id": (state.get("task") or {}).get("task_id"),
        },
        "task": state.get("task") or {},
        "request": state.get("request") or {},
        "patch": _redact(patch),
        "approval_requests": _redact(state.get("approval_requests") or []),
        "tool_calls": state.get("tool_calls") or [],
        "audit_events": state.get("audit_events") or [],
        "trace": state.get("trace") or [],
        "writeback_result": state.get("writeback_result"),
        "compensation_state": state.get("compensation_state"),
        "last_error_type": state.get("last_error_type"),
        "admin_events": admin_events,
    }
