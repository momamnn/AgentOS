"""助手 worker：从 assistant_jobs 取一条，执行 start 或 resume。

HTTP 不再等模型；它只建任务、入队并返回 queued。worker 单独进程跑计划。

运行约束：当前只支持单个 worker，没有租约/心跳；多个 worker 同时跑可能重复抢任务。
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import threading
from typing import Any

from purchase_os.tasks import assistant_queue
from purchase_os.assistant.plan_service import run_task_continue, run_task_resume, run_task_start
from purchase_os.persistence.repositories import repositories
from purchase_os.settings import effective_config, validate_settings

logger = logging.getLogger(__name__)
_STOP = threading.Event()


async def run_once(
    *,
    planner: Any | None = None,
    collector: Any | None = None,
    connector: Any | None = None,
    store: Any | None = None,
) -> dict[str, Any] | None:
    job = assistant_queue.claim()
    if job is None:
        return None
    job_id = int(job["id"])
    task_id = str(job["task_id"])
    repositories().assistant.reload()
    task = repositories().assistant.get(task_id)
    if task is None or str(task.get("status")) == "cancelled":
        assistant_queue.finish(job_id, "cancelled")
        logger.info("job=%s task=%s cancelled", job_id, task_id)
        return {"job_id": job_id, "task_id": task_id, "status": "cancelled"}

    logger.info("claim job=%s task=%s action=%s", job_id, task_id, job.get("action"))
    try:
        if job["action"] == "start":
            result = await run_task_start(
                task_id,
                planner=planner,
                collector=collector,
                connector=connector,
                store=store,
            )
        elif job["action"] == "continue":
            result = await run_task_continue(
                task_id,
                planner=planner,
                collector=collector,
                connector=connector,
                store=store,
            )
        elif job["action"] == "resume":
            payload = dict(job.get("payload") or {})
            result = await run_task_resume(
                task_id,
                dict(payload.get("payload") or {}),
                str(payload.get("user_id") or ""),
                resume_operation_id=str(payload.get("resume_operation_id") or ""),
                planner=planner,
                collector=collector,
                connector=connector,
                store=store,
            )
        else:
            raise ValueError(f"未知助手作业：{job['action']}")
        assistant_queue.finish(job_id, "done")
        logger.info("done job=%s task=%s status=%s", job_id, task_id, result.get("status"))
        return {"job_id": job_id, "task_id": task_id, "status": result.get("status")}
    except Exception as exc:
        logger.exception("failed job=%s task=%s: %s", job_id, task_id, exc)
        repositories().assistant.reload()
        failed = repositories().assistant.get(task_id)
        if failed is not None and str(failed.get("status")) in {"queued", "running"}:
            failed["status"] = "failed"
            failed["failure"] = str(exc)
            messages = list(failed.get("messages") or [])
            messages.append({"who": "assistant", "text": f"执行失败：{exc}"})
            failed["messages"] = messages
            repositories().assistant.save(failed)
        assistant_queue.finish(job_id, "failed", str(exc))
        return {"job_id": job_id, "task_id": task_id, "status": "failed", "error": str(exc)}


def run_once_sync(**kwargs: Any) -> dict[str, Any] | None:
    return asyncio.run(run_once(**kwargs))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="助手队列 worker")
    parser.add_argument("--once", action="store_true", help="只处理一条作业后退出")
    parser.add_argument("--poll", type=float, default=0.5, help="空闲轮询秒数，默认 0.5")
    parser.add_argument("--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    parser.add_argument("--no-recover", action="store_true", help="启动时不回收上次 running 作业")
    return parser


def _install_stop_handlers() -> None:
    def _stop(signum: int, _frame: Any) -> None:
        logger.info("收到信号 %s，当前作业结束后退出", signum)
        _STOP.set()

    for name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _stop)
        except (ValueError, OSError):
            logger.warning("无法安装信号处理器：%s", name)


def main(argv: list[str] | None = None) -> None:
    """常驻 worker；--once 用于调试/定时单步执行。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.poll <= 0:
        parser.error("--poll 必须大于 0")
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    found = validate_settings()
    logger.info("有效配置：%s", effective_config(found))

    if args.once:
        job = run_once_sync()
        logger.info("once result=%s", job if job is not None else "empty")
        return

    if not args.no_recover:
        recovered = assistant_queue.recover_running()
        if recovered:
            logger.warning("恢复上次残留 running 作业：%s 条", recovered)
    _STOP.clear()
    _install_stop_handlers()
    while not _STOP.is_set():
        try:
            job = run_once_sync()
        except Exception:
            logger.exception("worker 单步异常")
            _STOP.wait(args.poll)
            continue
        if job is None:
            _STOP.wait(args.poll)
        else:
            logger.info("job=%s finished", job.get("job_id"))


if __name__ == "__main__":
    main()
