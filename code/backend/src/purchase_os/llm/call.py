"""按别名发起一次结构化模型调用。

网关入口在这一层：能不能调、超时多久、重试几次、这次调用写了什么信号，
都集中在这里。业务侧只提供别名、材料和输出结构。
"""

from __future__ import annotations

import asyncio
import inspect
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from purchase_os.llm import ops
from purchase_os.llm.adapter import SETTINGS_FILE, api_key_available
from purchase_os.settings import settings
from purchase_os.observe.otel_observability import (
    current_traceparent,
    model_call_span,
    record_llm_cache_hit,
)

DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_RETRIES = 1
MAX_RETRIES = 3
_BACKOFF_SECONDS = 0.2
# 这些状态码和连接类错误按瞬时故障处理；其余异常不重试。
_TRANSIENT_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}

_settings_loaded = False


@dataclass(frozen=True, slots=True)
class GatewayStatus:
    """网关能不能真的请求供应商，以及原因。"""

    enabled: bool
    reason: str


def gateway_status(live: bool | None = None) -> GatewayStatus:
    """开关和密钥的判断只在这里做。live 显式给出时以它为准。"""
    allowed = live
    if allowed is None:
        allowed = settings().llm.live
    if allowed is False:
        return GatewayStatus(False, "live_disabled")
    if not api_key_available():
        return GatewayStatus(False, "missing_api_key")
    return GatewayStatus(True, "ok")


def provider_call_enabled(live: bool | None = None) -> bool:
    """兼容旧调用点：等价于 `gateway_status(live).enabled`。"""
    return gateway_status(live).enabled


def call_timeout_seconds() -> float:
    """单次调用最长等待秒数；由配置层校验正数。"""
    return settings().llm.timeout_seconds


def call_retry_times() -> int:
    """首次失败后最多再试几次；配置层限制在 0 到 3。"""
    return settings().llm.retries


def configure_agently_paths() -> None:
    """把 Agently 的临时工作区放到运行数据目录，而不是模块目录。"""
    from agently import Agently

    from purchase_os.paths import data_dir

    Agently.set_settings("task_workspace.default_parent", str(data_dir() / "agently"))


def ensure_settings() -> None:
    """加载供应商地址、别名和密钥。密钥来自环境变量。"""
    global _settings_loaded
    if _settings_loaded:
        return
    from agently import Agently

    api_key_available()
    Agently.load_settings(
        "yaml_file",
        str(SETTINGS_FILE),
        auto_load_env=True,
    )
    configure_agently_paths()
    _settings_loaded = True


async def request_data(
    *,
    alias: str,
    agent_name: str,
    model_input: dict[str, Any],
    info: dict[str, Any],
    instruct: str,
    output: dict[str, Any],
    validate: Any,
    timeout: float | None = None,
    retries: int | None = None,
    traceparent: str = "",
    model_profile: str | None = None,
    route_status: str | None = None,
    provider_model: str | None = None,
    degraded: bool = False,
    cost_per_1k_tokens: float | None = None,
    tenant_id: str = "",
) -> tuple[Any, dict[str, Any]]:
    """用别名请求一次结构化结果，返回数据与用量。

    调用前先看进程内缓存，再按租户查当日配额；都没有问题时才请求供应商。
    每次真正请求写一个 `agentos.llm.call` Span 和调用/用量/耗时/费用指标。
    超时按 `AGENTOS_LLM_TIMEOUT`，重试按 `AGENTOS_LLM_RETRIES`，只对瞬时错误重试。
    """
    ensure_settings()
    runtime = ops.load_runtime()
    cache_key = ""
    if runtime.cache.enabled:
        cache_key = ops.cache_key(
            tenant_id=tenant_id,
            alias=alias,
            agent_name=agent_name,
            instruct=instruct,
            model_input=model_input,
            output=output,
        )
        cached = ops.cache_get(cache_key, settings=runtime.cache)
        if cached is not None:
            if await _cached_is_valid(cached, validate):
                record_llm_cache_hit(alias)
                return deepcopy(cached), {
                    "cached": True,
                    "attempts": 0,
                    "prompt_tokens": None,
                    "completion_tokens": None,
                    "actual_cost": 0.0,
                }
            ops.cache_delete(cache_key)
    ops.check_quota(tenant_id, settings=runtime)
    timeout_s = call_timeout_seconds() if timeout is None else float(timeout)
    max_retries = call_retry_times() if retries is None else max(int(retries), 0)
    parent = traceparent or current_traceparent()
    with model_call_span(
        parent,
        alias=alias,
        profile=model_profile,
        route_status=route_status,
        provider_model=provider_model,
        degraded=degraded,
    ) as observed:
        attempts = 0
        prompt_total = 0
        completion_total = 0
        while True:
            attempts += 1
            observed["attempts"] = attempts
            try:
                data, usage = await asyncio.wait_for(
                    _call_once(
                        alias=alias,
                        agent_name=agent_name,
                        model_input=model_input,
                        info=info,
                        instruct=instruct,
                        output=output,
                        validate=validate,
                    ),
                    timeout=timeout_s,
                )
                prompt_total += _token_count(usage, "prompt_tokens") or 0
                completion_total += _token_count(usage, "completion_tokens") or 0
                break
            except Exception as exc:
                # 重试算两次：上一次如果拿得到用量，也计入这次调用的总量。
                prompt_total += _token_count(getattr(exc, "usage", None) or {}, "prompt_tokens") or 0
                completion_total += (
                    _token_count(getattr(exc, "usage", None) or {}, "completion_tokens") or 0
                )
                if not _is_transient(exc) or attempts > max_retries:
                    raise
                await asyncio.sleep(_retry_backoff(attempts))
        prompt_tokens = prompt_total if prompt_total else None
        completion_tokens = completion_total if completion_total else None
        observed["prompt_tokens"] = prompt_tokens
        observed["completion_tokens"] = completion_tokens
        actual_cost = None
        if (
            cost_per_1k_tokens is not None
            and prompt_tokens is not None
            and completion_tokens is not None
        ):
            actual_cost = round(
                cost_per_1k_tokens * (prompt_tokens + completion_tokens) / 1000,
                4,
            )
        observed["actual_cost"] = actual_cost
        if cache_key:
            ops.cache_put(cache_key, data, settings=runtime.cache)
        return data, {
            **usage,
            "cached": False,
            "attempts": attempts,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "actual_cost": actual_cost,
        }


async def _call_once(
    *,
    alias: str,
    agent_name: str,
    model_input: dict[str, Any],
    info: dict[str, Any],
    instruct: str,
    output: dict[str, Any],
    validate: Any,
) -> tuple[Any, dict[str, Any]]:
    """请求一次。重试时重新建请求对象，不复用已经取过结果的那个。"""
    from agently import Agently

    configure_agently_paths()
    agent = Agently.create_agent(name=agent_name)
    result = (
        agent.create_request(
            name=agent_name,
            inherit_agent_prompt=False,
            inherit_extension_handlers=False,
            model_key=alias,
        )
        .input(model_input)
        .info(info)
        .instruct(instruct)
        .output(output, format="json")
        .validate(validate)
        .get_result()
    )
    data = await _read_data(result)
    meta = await result.async_get_meta()
    return data, _usage_from_meta(meta)


async def _cached_is_valid(data: Any, validate: Any) -> bool:
    """缓存命中也要过当前输出契约；失败时丢弃旧缓存并重新请求。"""
    try:
        outcome = validate(deepcopy(data))
        if inspect.isawaitable(outcome):
            outcome = await outcome
    except Exception:
        return False
    if isinstance(outcome, bool):
        return outcome
    if isinstance(outcome, dict):
        return bool(outcome.get("ok", False))
    return False


async def _read_data(result: Any) -> Any:
    """取结果。失败时把能读到的用量挂到异常上，供重试累计。"""
    try:
        return await result.async_get_data()
    except Exception as exc:
        usage: dict[str, Any] = {}
        try:
            usage = _usage_from_meta(await result.async_get_meta())
        except Exception:
            usage = {}
        if usage:
            try:
                exc.usage = usage  # type: ignore[attr-defined]
            except Exception:
                pass
        raise


def _is_transient(exc: BaseException) -> bool:
    """连接类错误、超时和常见可重试状态码算瞬时故障。"""
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError)):
        return True
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(exc, "status", None)
    return status in _TRANSIENT_STATUS


def _retry_backoff(attempts: int) -> float:
    """重试间隔逐次加倍，最长 1 秒。"""
    return min(_BACKOFF_SECONDS * (2 ** max(attempts - 1, 0)), 1.0)


def _token_count(usage: dict[str, Any], key: str) -> int | None:
    value = usage.get(key)
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _usage_from_meta(meta: Any) -> dict[str, Any]:
    if not isinstance(meta, dict):
        return {}
    usage = meta.get("usage")
    if isinstance(usage, dict):
        return usage
    response = meta.get("response")
    if isinstance(response, dict) and isinstance(response.get("usage"), dict):
        return response["usage"]
    return {}
