"""项目运行路径入口。目录规则由 ``settings.DataSettings`` 统一计算。"""

from __future__ import annotations

import os
from pathlib import Path

from purchase_os.settings import settings


def data_dir() -> Path:
    return settings().data.dir


def task_db() -> Path:
    return settings().data.task_db


def number_db() -> Path:
    return settings().data.number_db


def usage_db() -> Path:
    return settings().data.usage_db


def assistant_dir() -> Path:
    return settings().data.assistant_dir


def assistant_queue() -> Path:
    return settings().data.assistant_queue


def snapshot_dir() -> Path:
    return settings().data.snapshot_dir


def approval_db() -> Path:
    return settings().data.approval_db


def users_file() -> Path:
    return settings().data.users_file


def knowledge_dir() -> Path:
    configured = os.environ.get("PURCHASE_OS_KNOWLEDGE_DIR", "").strip()
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parent / "resources" / "knowledge"
