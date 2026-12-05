"""网关的运营能力：按租户的当日配额，以及进程内的短 TTL 缓存。

配额从 `llm_usage` 里已记录的调用算，不另立计数器；缓存只活在当前进程，键里带租户，
不会跨租户复用同一份结果。两个开关都写在 `llm/gateway.yaml`。
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from purchase_os.llm import usage

CONFIG_FILE = Path(__file__).resolve().parent / "gateway.yaml"
_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, tuple[float, Any]] = {}
_runtime: "RuntimeSettings | None" = None


@dataclass(frozen=True, slots=True)
class QuotaLimits:
    enabled: bool
    daily_calls: int
    daily_tokens: int


@dataclass(frozen=True, slots=True)
class CacheSettings:
    enabled: bool
    ttl_seconds: float
    max_entries: int


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    quota: QuotaLimits
    cache: CacheSettings


class QuotaExceeded(RuntimeError):
    """当日额度用完。reason 用配额的字段名，便于换成一句人话。"""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


def load_runtime(path: Path | None = None) -> RuntimeSettings:
    """读运营配置。显式传入路径时总是重新解析；否则进程内只读一次。"""
    global _runtime
    if path is not None:
        return _parse(path)
    if _runtime is None:
        _runtime = _parse(CONFIG_FILE)
    return _runtime


def reset_runtime() -> None:
    """丢掉已解析的配置。测试改过配置文件后调用。"""
    global _runtime
    _runtime = None


def _parse(path: Path) -> RuntimeSettings:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("网关运营配置必须是映射")
    quota = raw.get("quota") or {}
    cache = raw.get("cache") or {}
    if not isinstance(quota, dict) or not isinstance(cache, dict):
        raise ValueError("网关运营配置的 quota 和 cache 必须是映射")
    limits = QuotaLimits(
        enabled=bool(quota.get("enabled", False)),
        daily_calls=int(quota.get("daily_calls") or 0),
        daily_tokens=int(quota.get("daily_tokens") or 0),
    )
    if limits.daily_calls < 0 or limits.daily_tokens < 0:
        raise ValueError("配额不能是负数")
    settings = CacheSettings(
        enabled=bool(cache.get("enabled", False)),
        ttl_seconds=float(cache.get("ttl_seconds") or 0),
        max_entries=int(cache.get("max_entries") or 0),
    )
    if settings.ttl_seconds < 0 or settings.max_entries < 0:
        raise ValueError("缓存的 ttl_seconds 和 max_entries 不能是负数")
    return RuntimeSettings(quota=limits, cache=settings)


def check_quota(
    tenant_id: str,
    *,
    settings: RuntimeSettings | None = None,
    usage_path: str | Path | None = None,
    now: datetime | None = None,
) -> None:
    """调用前检查当日额度。超了抛 QuotaExceeded，调用方据此追问或退回宿主。"""
    runtime = settings or load_runtime()
    limits = runtime.quota
    if not limits.enabled:
        return
    moment = now or datetime.now(timezone.utc)
    start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    totals = usage.summary_since(start, tenant_id or None, usage_path)
    if limits.daily_calls and totals["calls"] >= limits.daily_calls:
        raise QuotaExceeded(
            "daily_calls",
            f"该租户今天的模型调用已达 {limits.daily_calls} 次",
        )
    if limits.daily_tokens and totals["tokens"] >= limits.daily_tokens:
        raise QuotaExceeded(
            "daily_tokens",
            f"该租户今天的模型用量已达 {limits.daily_tokens} token",
        )


def cache_key(
    *,
    tenant_id: str,
    alias: str,
    agent_name: str,
    instruct: str,
    model_input: dict[str, Any],
    output: Any | None = None,
) -> str:
    """缓存键：租户、别名、提示、输入和输出契约一起哈希。"""
    payload = json.dumps(
        {
            "tenant": tenant_id,
            "alias": alias,
            "agent": agent_name,
            "instruct": instruct,
            "input": model_input,
            "output": output,
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def cache_get(key: str, *, settings: CacheSettings | None = None) -> Any | None:
    """取缓存。过期或没有时返回 None。"""
    active = settings or load_runtime().cache
    if not active.enabled or not key:
        return None
    now = time.monotonic()
    with _CACHE_LOCK:
        found = _CACHE.get(key)
        if found is None:
            return None
        stored_at, value = found
        if active.ttl_seconds and now - stored_at > active.ttl_seconds:
            _CACHE.pop(key, None)
            return None
        return value


def cache_delete(key: str) -> None:
    """丢弃一条缓存；校验失败或结构过期时使用。"""
    if not key:
        return
    with _CACHE_LOCK:
        _CACHE.pop(key, None)


def cache_put(key: str, value: Any, *, settings: CacheSettings | None = None) -> None:
    """写缓存。超过条数上限时先清过期，再按写入顺序丢最旧的。"""
    active = settings or load_runtime().cache
    if not active.enabled or not key or active.max_entries <= 0:
        return
    now = time.monotonic()
    with _CACHE_LOCK:
        _CACHE[key] = (now, value)
        if len(_CACHE) <= active.max_entries:
            return
        expired = [
            item
            for item, (stored_at, _value) in _CACHE.items()
            if active.ttl_seconds and now - stored_at > active.ttl_seconds
        ]
        for item in expired:
            _CACHE.pop(item, None)
        while len(_CACHE) > active.max_entries:
            oldest = next(iter(_CACHE))
            _CACHE.pop(oldest, None)


def clear_cache() -> None:
    """清空进程内缓存。测试用。"""
    with _CACHE_LOCK:
        _CACHE.clear()
