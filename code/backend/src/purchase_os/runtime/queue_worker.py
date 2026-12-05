"""常驻后台。队列空时只等待，取出任务号后按统一步骤跑采购或工单。"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from purchase_os.connectors.errors import ConnectorError, EnvironmentUnavailable
from purchase_os.tasks.api import clear_resume, find_job, query, record_outcome
from purchase_os.tasks.database import DEFAULT_DB, dequeue, enqueue
from purchase_os.runtime.task_flows import flow_for
from purchase_os.settings import effective_config, settings, validate_settings


logger = logging.getLogger(__name__)

_TERMINAL = {"completed", "blocked", "denied", "failed", "cancelled"}
_WAITING = {"waiting_evidence", "waiting_approval"}


def run_queued(path: str, task_id: str) -> dict[str, Any]:
    """按任务库状态执行一步。采购和工单走同一顺序，业务函数由种类绑定。"""
    job = find_job(path, task_id)
    current = query(path, task_id)
    status = str(current["status"])
    resume = job.get("resume")
    binding = flow_for(str(job["kind"]))
    if status in _TERMINAL:
        return {"task_id": task_id, "action": "terminal", "status": status}
    if isinstance(resume, dict) and resume.get("type") == "terminated":
        try:
            asyncio.run(binding.stop(job, path))
        except EnvironmentUnavailable:
            raise
        except (KeyError, RuntimeError, ValueError) as exc:
            clear_resume(path, task_id)
            record_outcome(path, task_id, _material(job), "cancelled", reason="人工终止")
            logger.warning("任务 %s 终止时现场不完整，记为取消：%s", task_id, exc)
            return {"task_id": task_id, "action": "terminated", "status": "cancelled"}
        clear_resume(path, task_id)
        logger.info("任务 %s 已终止", task_id)
        return {"task_id": task_id, "action": "terminated", "status": "cancelled"}
    if status == "created":
        result = asyncio.run(binding.start(job, path))
        return _settled(path, task_id, job, result, "start")
    if status in _WAITING and not resume:
        return {"task_id": task_id, "action": "still_waiting", "status": status}
    if status in _WAITING and isinstance(resume, dict):
        result = asyncio.run(binding.resume(job, resume, path))
        # 结论执行成功后才清空。环境不可用会抛给 serve 重投，这一条必须保留才能重放，
        # 否则重投回来的任务只剩空结论，永久停在等待。
        clear_resume(path, task_id)
        return _settled(path, task_id, job, result, "resume")
    return {"task_id": task_id, "action": "ignored", "status": status}


def worker_timing() -> tuple[float, float, float]:
    """队列默认的轮询、重试和最大重试间隔。"""
    worker = settings().worker
    return worker.poll_seconds, worker.retry_seconds, worker.max_retry_seconds


def serve(
    path: str | None = None,
    *,
    poll_seconds: float | None = None,
    retry_seconds: float | None = None,
    max_retry_seconds: float | None = None,
) -> None:
    """一直守着队列。没有任务号时睡眠等待，不调用业务流程。

    默认间隔来自 settings().worker；显式参数仍优先。
    环境暂时不可用时放回队列，等待时间从 retry_seconds 逐次加倍，直到 max_retry_seconds。
    """
    defaults = worker_timing()
    poll_seconds = defaults[0] if poll_seconds is None else poll_seconds
    retry_seconds = defaults[1] if retry_seconds is None else retry_seconds
    max_retry_seconds = defaults[2] if max_retry_seconds is None else max_retry_seconds
    database = str(path or DEFAULT_DB)
    delay = retry_seconds
    while True:
        task_id = dequeue(database)
        if task_id is None:
            time.sleep(poll_seconds)
            delay = retry_seconds
            continue
        try:
            payload = run_queued(database, task_id)
            logger.debug("队列一步完成：%s", payload)
        except Exception as exc:
            if settle_failure(database, task_id, exc) != "retry":
                delay = retry_seconds
                continue
            time.sleep(delay)
            delay = next_retry_delay(
                delay,
                retry_seconds=retry_seconds,
                max_retry_seconds=max_retry_seconds,
            )
            continue
        delay = retry_seconds


def settle_failure(path: str, task_id: str, exc: BaseException) -> str:
    """处理一条已经取出的任务。环境问题只放回队列，业务错误记为失败。"""
    if isinstance(exc, EnvironmentUnavailable):
        enqueue(path, task_id)
        logger.warning("任务 %s 环境不可用，放回队列：%s", task_id, exc)
        return "retry"
    if isinstance(exc, ConnectorError) and exc.retryable:
        enqueue(path, task_id)
        logger.warning("任务 %s 可重试失败，放回队列：%s", task_id, exc)
        return "retry"
    _fail(path, task_id, exc)
    return "failed"


def next_retry_delay(
    current: float,
    *,
    retry_seconds: float,
    max_retry_seconds: float,
) -> float:
    """下一次环境重试的等待时间。不超过上限。"""
    return min(max(current * 2, retry_seconds), max_retry_seconds)


def _outcome(result: dict[str, Any]) -> Any:
    return result.get("task_status") or result.get("waiting")


def _settled(
    path: str,
    task_id: str,
    job: dict[str, Any],
    result: Any,
    action: str,
) -> dict[str, Any]:
    """流程没有给出状态时记为拒绝。队列项已经取出，不能再停在 created。"""
    status = _outcome(result) if isinstance(result, dict) else None
    reason = None
    if status is None:
        reason = _silent_reason(result)
        record_outcome(path, task_id, _material(job), "denied", reason=reason)
        status = "denied"
        logger.warning("任务 %s %s 没有可记账的状态，记 denied：%s", task_id, action, reason)
    else:
        logger.info("任务 %s %s -> %s", task_id, action, status)
    payload: dict[str, Any] = {"task_id": task_id, "action": action, "status": status}
    if reason:
        payload["reason"] = reason
    return payload


def _silent_reason(result: Any) -> str:
    """从契约结果里取出第一个原因。没有契约字段时说明返回本身不可记账。"""
    if not isinstance(result, dict):
        return "采购没有返回可记账的状态"
    contract = result.get("contract")
    if not isinstance(contract, dict):
        return "采购没有返回可记账的状态"
    issues = contract.get("issues") or []
    if issues and isinstance(issues[0], dict) and issues[0].get("code"):
        return str(issues[0]["code"])
    errors = contract.get("errors") or []
    if errors and isinstance(errors[0], dict):
        kind = errors[0].get("type") or errors[0].get("code")
        if kind:
            return str(kind)
    if contract.get("status"):
        return str(contract["status"])
    return "采购没有返回可记账的状态"


def _material(job: dict[str, Any]) -> str:
    body = job.get("body") or {}
    request = body.get("request") if isinstance(body.get("request"), dict) else {}
    order = body.get("order") if isinstance(body.get("order"), dict) else {}
    return str(request.get("material_id") or order.get("equipment_id") or "unknown")


def _fail(path: str, task_id: str, exc: BaseException | None = None) -> None:
    """把业务错误记成失败，并把原因写进任务行，便于事后追查。"""
    try:
        job = find_job(path, task_id)
        material = _material(job)
    except Exception:
        material = "unknown"
    reason = str(exc) if exc is not None else "任务执行失败"
    try:
        record_outcome(path, task_id, material, "failed", reason=reason)
    except Exception:
        logger.exception("任务 %s 记账失败", task_id)
        return
    logger.error("任务 %s 记为失败：%s", task_id, reason)


def main() -> None:
    """从默认任务库启动常驻后台。队列日志走标准错误。"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    found = validate_settings()
    logger.info("有效配置：%s", effective_config(found))
    serve()


if __name__ == "__main__":
    main()
