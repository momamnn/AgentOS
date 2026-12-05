"""界面请求体。只检查字段是否齐全，不执行采购或工单。"""

from __future__ import annotations

from typing import Any

from purchase_os.contract.purchase import purchase_start

__all__ = [
    "purchase_approval",
    "purchase_evidence",
    "purchase_start",
    "terminate_task",
    "work_order_approval",
    "work_order_start",
]


def purchase_evidence(body: dict[str, Any]) -> tuple[str, dict[str, str]]:
    """补证按任务号提交，摘要的键是证据来源。"""
    task_id = str(body.get("task_id") or "").strip()
    summaries = body.get("summaries")
    if not task_id:
        raise ValueError("补证需要 task_id")
    if not isinstance(summaries, dict):
        raise ValueError("summaries 必须是来源到摘要的对象")
    text = {str(key): str(value) for key, value in summaries.items()}
    return task_id, text


def purchase_approval(body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """采购审批按补丁号提交结论。"""
    patch_id = str(body.get("patch_id") or "").strip()
    decision = body.get("decision")
    if not patch_id:
        raise ValueError("采购审批需要 patch_id")
    if not isinstance(decision, dict):
        raise ValueError("decision 必须是审批结论对象")
    return patch_id, decision


def work_order_start(body: dict[str, Any]) -> dict[str, Any]:
    """工单启动只需要工单对象。"""
    order = body.get("order")
    if not isinstance(order, dict):
        raise ValueError("工单需要 order 对象")
    return order


def terminate_task(body: dict[str, Any]) -> str:
    """终止按任务号找到还停着的现场。"""
    task_id = str(body.get("task_id") or "").strip()
    if not task_id:
        raise ValueError("终止需要 task_id")
    return task_id


def work_order_approval(body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """工单确认按补丁号提交结论。"""
    patch_id = str(body.get("patch_id") or "").strip()
    decision = body.get("decision")
    if not patch_id:
        raise ValueError("工单确认需要 patch_id")
    if not isinstance(decision, dict):
        raise ValueError("decision 必须是确认结论对象")
    return patch_id, decision
