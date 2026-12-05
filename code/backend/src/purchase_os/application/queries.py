"""采购/工单任务事实与左栏等待列表。"""

from __future__ import annotations

import json
from typing import Any

from purchase_os.application.gate_facts import (
    procurement_gate_facts,
    work_order_gate_facts,
)
from purchase_os.identity import can_view_decided
from purchase_os.persistence.repositories import SnapshotRepository, repositories


def _patch_job_facts(item: dict[str, Any]) -> None:
    """没有快照的已完成采购，从任务载荷补幂等键和采购要素。"""
    if str(item.get("kind") or "") != "purchase":
        return
    if item.get("idempotency_key") and item.get("request_id"):
        return
    try:
        job = repositories().tasks.find_job( str(item.get("task_id") or ""))
    except Exception:
        return
    if not isinstance(job, dict):
        return
    body = job.get("body") or {}
    request = body.get("request") or {}
    patch = body.get("patch") or {}
    if not isinstance(request, dict) or not isinstance(patch, dict):
        return
    wanted = {
        "request_id": request.get("request_id"),
        "material_id": request.get("material_id"),
        "supplier_id": request.get("supplier_id"),
        "quantity": request.get("quantity"),
        "unit_price": request.get("unit_price"),
        "idempotency_key": patch.get("idempotency_key"),
        "patch_id": patch.get("patch_id"),
        "target_system": patch.get("target_system"),
    }
    for key, value in wanted.items():
        if value is not None and not item.get(key):
            item[key] = value
    quantity = item.get("quantity")
    price = item.get("unit_price")
    if item.get("amount") is None and _is_number(quantity) and _is_number(price):
        item["amount"] = round(float(quantity) * float(price), 2)


def list_waiting(user_id: str | None, tenant_id: str | None) -> dict[str, Any]:
    """按权限列出等待中的采购与工单，并带上该用户已经处理过的流程。

    每一项都带一句“原因”：等待现场先读任务行；还没有任务行时按缺少的来源拼一句。
    采购再多带供应商、数量、单价和金额，取自暂停现场里的 request。
    已处理过的流程由 ``list_jobs`` 带上自己的原因。"""
    store = repositories().snapshots
    items = store.list_waiting(user_id, tenant_id)
    snapshots = _snapshot_index(store)
    seen: set[str] = set()
    for item in items:
        task_id = str(item.get("task_id") or "")
        seen.add(task_id)
        item["reason"] = _reason_of_record(task_id, item)
        item["seq"] = _job_seq(task_id)
        item.update(_item_facts(snapshots.get(task_id), item, _read_facts(store, task_id)))
        _patch_job_facts(item)
    for row in repositories().tasks.list_jobs():
        if not can_view_decided(user_id, str(row["user_id"]), row.get("decided_by")):
            continue
        if row["task_id"] in seen:
            continue
        row.update(
            _item_facts(
                snapshots.get(str(row["task_id"])),
                row,
                _read_facts(store, str(row["task_id"])),
            )
        )
        _patch_job_facts(row)
        items.append(row)
    return {"items": items}


def _snapshot_index(store: SnapshotRepository) -> dict[str, dict[str, Any]]:
    """按任务号索引快照，同一任务取最新的一份。读不到时返回空。"""
    snapshots = getattr(store, "snapshots", None)
    if snapshots is None or not snapshots.is_dir():
        return {}
    found: dict[str, tuple[float, dict[str, Any]]] = {}
    for path in snapshots.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        runtime = payload.get("runtime_data")
        task = runtime.get("task") if isinstance(runtime, dict) else None
        task_id = str(task.get("task_id") or "") if isinstance(task, dict) else ""
        if not task_id:
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        current = found.get(task_id)
        if current is None or mtime >= current[0]:
            found[task_id] = (mtime, payload)
    return {task_id: payload for task_id, (_mtime, payload) in found.items()}


def _cost_facts(runtime: dict[str, Any]) -> dict[str, Any] | None:
    """把 cost_tags 汇总成总成本和逐笔。没有可计费用的条目时返回 None。"""
    tags = runtime.get("cost_tags")
    if not isinstance(tags, list) or not tags:
        return None
    items: list[dict[str, Any]] = []
    total = 0.0
    for tag in tags:
        if not isinstance(tag, dict):
            continue
        value = tag.get("model_cost")
        if value is None:
            value = tag.get("actual_cost")
        if value is None:
            value = tag.get("estimated_cost")
        if not _is_number(value):
            continue
        amount = round(float(value), 4)
        items.append(
            {
                "scenario": tag.get("scenario"),
                "profile": tag.get("model_profile"),
                "cost": amount,
                "estimated": tag.get("actual_cost") is None
                and not bool(tag.get("called")),
            }
        )
        total += amount
    if not items:
        return None
    return {"total": round(total, 4), "count": len(items), "items": items}


def _purchase_facts(
    snapshot: dict[str, Any] | None,
    item: dict[str, Any],
    stored: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """从快照补采购要素、证据、策略；审批和写回优先用按任务号记的事实。"""
    if str(item.get("kind") or "") != "purchase":
        return {}
    runtime = snapshot.get("runtime_data") if isinstance(snapshot, dict) else {}
    runtime = runtime if isinstance(runtime, dict) else {}
    request = runtime.get("request")
    if not isinstance(request, dict) or not request:
        recorded = stored if isinstance(stored, dict) else {}
        request = {
            "request_id": recorded.get("request_id"),
            "material_id": recorded.get("material_id"),
            "supplier_id": recorded.get("supplier_id"),
            "quantity": recorded.get("quantity"),
            "unit_price": recorded.get("unit_price"),
        }
        if not any(value is not None for value in request.values()):
            return {}
    facts: dict[str, Any] = {
        "supplier_id": request.get("supplier_id"),
        "quantity": request.get("quantity"),
        "unit_price": request.get("unit_price"),
    }
    material_id = request.get("material_id")
    if isinstance(material_id, str) and material_id:
        facts["material_id"] = material_id
    request_id = request.get("request_id")
    if isinstance(request_id, str) and request_id:
        facts["request_id"] = request_id
    quantity = request.get("quantity")
    price = request.get("unit_price")
    if _is_number(quantity) and _is_number(price):
        facts["amount"] = round(float(quantity) * float(price), 2)
    facts["evidence"] = [
        {"source": entry.get("source"), "summary": _clip_text(entry.get("summary"), 4000)}
        for entry in runtime.get("evidence_refs") or []
        if isinstance(entry, dict)
    ]
    facts["gate_facts"] = procurement_gate_facts(runtime)
    llm = runtime.get("evidence_summary")
    if isinstance(llm, dict):
        facts["llm"] = {
            "called": llm.get("called"),
            "source": llm.get("source"),
            "alias": llm.get("alias"),
            "profile": llm.get("profile"),
            "route_status": llm.get("route_status"),
            "estimated_cost": llm.get("estimated_cost"),
            "actual_cost": llm.get("actual_cost"),
            "prompt_tokens": llm.get("prompt_tokens"),
            "completion_tokens": llm.get("completion_tokens"),
            "grounding": list(llm.get("grounding") or []),
            "error_type": llm.get("error_type"),
        }
    cost = _cost_facts(runtime)
    if cost:
        facts["cost"] = cost
    decision = runtime.get("policy_decision")
    if isinstance(decision, dict):
        facts["policy"] = {
            "decision": decision.get("decision"),
            "reason": decision.get("reason"),
            "approver_role": decision.get("approver_role"),
            "decision_id": decision.get("decision_id"),
        }
    recorded = stored if isinstance(stored, dict) else {}
    if isinstance(recorded.get("policy"), dict):
        facts["policy"] = dict(recorded["policy"])
    trace_id = runtime.get("trace_id")
    if isinstance(trace_id, str) and trace_id:
        facts["trace_id"] = trace_id
    checkpoints = runtime.get("checkpoints")
    if isinstance(checkpoints, list) and checkpoints:
        facts["checkpoints"] = [
            {
                "step": entry.get("step"),
                "summary": _clip_text(entry.get("state_summary"), 120),
                "timestamp": entry.get("timestamp"),
            }
            for entry in checkpoints
            if isinstance(entry, dict)
        ]
    if isinstance(recorded.get("approval"), dict):
        facts["approval"] = dict(recorded["approval"])
    elif item.get("interrupt_type"):
        # 还没审批过的等待现场；已处理任务没有这份事实时不猜。
        approvals = runtime.get("approval_requests")
        if isinstance(approvals, list) and approvals and isinstance(approvals[-1], dict):
            latest = approvals[-1]
            facts["approval"] = {
                "status": latest.get("status"),
                "approver_role": latest.get("approver_role"),
                "requested_at": latest.get("requested_at"),
                "decided_at": latest.get("decided_at"),
                "decided_by": latest.get("decided_by"),
                "reason": latest.get("reason"),
            }
    if isinstance(recorded.get("writeback"), dict):
        facts["writeback"] = dict(recorded["writeback"])
    if not facts.get("evidence") and isinstance(recorded.get("evidence"), list):
        facts["evidence"] = [
            {
                "source": entry.get("source"),
                "summary": _clip_text(entry.get("summary"), 4000),
            }
            for entry in recorded["evidence"]
            if isinstance(entry, dict)
        ]
    if not facts.get("llm") and isinstance(recorded.get("evidence_summary"), dict):
        summary = recorded["evidence_summary"]
        facts["llm"] = {
            "called": summary.get("called"),
            "source": summary.get("source"),
            "alias": summary.get("alias"),
            "profile": summary.get("profile"),
            "route_status": summary.get("route_status"),
            "estimated_cost": summary.get("estimated_cost"),
            "actual_cost": summary.get("actual_cost"),
            "prompt_tokens": summary.get("prompt_tokens"),
            "completion_tokens": summary.get("completion_tokens"),
            "grounding": list(summary.get("grounding") or []),
            "error_type": summary.get("error_type"),
        }
    if not facts.get("cost") and isinstance(recorded.get("cost_tags"), list):
        cost = _cost_facts({"cost_tags": recorded["cost_tags"]})
        if cost:
            facts["cost"] = cost
    if not facts.get("trace_id") and recorded.get("trace_id"):
        facts["trace_id"] = recorded["trace_id"]
    if not facts.get("checkpoints") and isinstance(recorded.get("checkpoints"), list):
        facts["checkpoints"] = [
            {
                "step": entry.get("step"),
                "summary": _clip_text(entry.get("state_summary"), 120),
                "timestamp": entry.get("timestamp"),
            }
            for entry in recorded["checkpoints"]
            if isinstance(entry, dict)
        ]
    if recorded.get("idempotency_key"):
        facts["idempotency_key"] = recorded["idempotency_key"]
    return facts


def _item_facts(
    snapshot: dict[str, Any] | None,
    item: dict[str, Any],
    stored: dict[str, Any] | None,
) -> dict[str, Any]:
    """按种类取事实。已处理任务没有 sidecar 时退回快照。"""
    if str(item.get("kind") or "") == "work_order":
        return _work_order_facts(snapshot, item, stored)
    return _purchase_facts(snapshot, item, stored)


def _work_order_facts(
    snapshot: dict[str, Any] | None,
    item: dict[str, Any],
    stored: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """从快照补工单要素、证据和轨迹；审批与写回优先用按任务号记的事实。"""
    if str(item.get("kind") or "") != "work_order" or not isinstance(snapshot, dict):
        return {}
    runtime = snapshot.get("runtime_data")
    if not isinstance(runtime, dict):
        return {}
    facts: dict[str, Any] = {}
    patch = runtime.get("work_order_patch")
    change = patch.get("proposed_change") if isinstance(patch, dict) else None
    if isinstance(change, dict):
        facts["work_order_id"] = change.get("work_order_id")
        facts["equipment_id"] = change.get("equipment_id")
        facts["fault_summary"] = _clip_text(change.get("fault_summary"), 120)
        facts["spare_parts"] = [str(part) for part in change.get("spare_parts") or []]
    facts["evidence"] = [
        {"source": entry.get("source"), "summary": _clip_text(entry.get("summary"), 4000)}
        for entry in runtime.get("evidence_refs") or []
        if isinstance(entry, dict)
    ]
    facts["gate_facts"] = work_order_gate_facts(runtime)
    trace_id = runtime.get("trace_id")
    if isinstance(trace_id, str) and trace_id:
        facts["trace_id"] = trace_id
    trace = runtime.get("trace")
    if isinstance(trace, list) and trace:
        facts["checkpoints"] = [
            {
                "step": entry.get("node"),
                "summary": _clip_text(entry.get("status"), 40),
                "timestamp": entry.get("timestamp"),
            }
            for entry in trace
            if isinstance(entry, dict)
        ]
    diagnosis_summary = runtime.get("diagnosis_summary")
    if isinstance(diagnosis_summary, str) and diagnosis_summary:
        facts["diagnosis_summary"] = diagnosis_summary
    diagnosis = runtime.get("diagnosis")
    if isinstance(diagnosis, dict):
        facts["llm"] = {
            "called": diagnosis.get("called"),
            "source": diagnosis.get("source"),
            "alias": diagnosis.get("alias"),
            "profile": diagnosis.get("profile"),
            "route_status": diagnosis.get("route_status"),
            "estimated_cost": diagnosis.get("estimated_cost"),
            "actual_cost": diagnosis.get("actual_cost"),
            "prompt_tokens": diagnosis.get("prompt_tokens"),
            "completion_tokens": diagnosis.get("completion_tokens"),
            "grounding": list(diagnosis.get("grounding") or []),
            "error_type": diagnosis.get("error_type"),
        }
    cost = _cost_facts(runtime)
    if cost:
        facts["cost"] = cost
    recorded = stored if isinstance(stored, dict) else {}
    if isinstance(recorded.get("approval"), dict):
        facts["approval"] = dict(recorded["approval"])
    elif item.get("interrupt_type"):
        status = str(runtime.get("approval_status") or "not_requested")
        facts["approval"] = {
            "status": "requested" if status == "not_requested" else status,
            "approver_role": "service_manager",
            "requested_at": runtime.get("approval_requested_at"),
            "decided_at": runtime.get("approval_decided_at"),
            "decided_by": runtime.get("approval_decided_by"),
            "reason": runtime.get("approval_reason") or "",
        }
    if isinstance(recorded.get("writeback"), dict):
        facts["writeback"] = dict(recorded["writeback"])
    return facts


def _job_seq(task_id: str) -> int | None:
    """任务库里的提交顺序。读不到时返回 None，由前端排到最后。"""
    if not task_id:
        return None
    try:
        seq = int(repositories().tasks.find_job( task_id).get("seq") or 0)
    except (ValueError, KeyError):
        return None
    return seq or None


def _read_facts(store: SnapshotRepository, task_id: str) -> dict[str, Any] | None:
    """读按任务号记的审批/写回事实。旧数据没有这份文件时返回 None。"""
    reader = getattr(store, "read_facts", None)
    if not callable(reader):
        return None
    try:
        return reader(task_id)
    except (OSError, ValueError):
        return None


def _clip_text(value: Any, limit: int = 300) -> str:
    text = str(value or "").strip()
    return text if len(text) <= limit else f"{text[:limit]}…"


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _reason_of_record(task_id: str, item: dict[str, Any]) -> str | None:
    """等待现场的原因。任务行优先，读不到时用现场里的缺失来源。"""
    if task_id:
        try:
            found = repositories().tasks.query( task_id).get("reason")
        except (ValueError, KeyError):
            found = None
        if found:
            return str(found)
    sources = [str(source) for source in item.get("missing_evidence_sources") or []]
    if item.get("interrupt_type") == "evidence":
        return "缺证：" + "、".join(sources) if sources else "等待补证"
    return None
