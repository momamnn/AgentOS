"""MCP 资源限制：请求体、工具并发、租户配额、响应大小和限流。"""

from __future__ import annotations

import json
from typing import Any

import anyio
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.server.middleware.rate_limiting import (
    RateLimitError,
    RateLimitingMiddleware,
)
from fastmcp.server.middleware.response_limiting import ResponseLimitingMiddleware

from purchase_os.observe.sandbox_audit import record as record_sandbox_event
from purchase_os.settings import settings


def _audit(action: str, detail: dict[str, Any]) -> None:
    try:
        tenant = tenant_key()
    except Exception:
        tenant = ""
    record_sandbox_event(
        action,
        source="mcp.resource",
        tenant_id=tenant,
        detail=detail,
    )


class BodyTooLarge(Exception):
    pass


class BodyLimitMiddleware:
    """ASGI 请求体上限；Content-Length 和实际分块都检查。"""

    def __init__(self, app: Any, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max(1, int(max_bytes))

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers") or []
        }
        raw_length = headers.get("content-length")
        if raw_length:
            try:
                if int(raw_length) > self.max_bytes:
                    _audit(
                        "resource.request_too_large",
                        {"limit": self.max_bytes, "content_length": int(raw_length)},
                    )
                    await _send_too_large(send, self.max_bytes)
                    return
            except ValueError:
                pass
        received = 0
        started = False

        async def limited_receive() -> Any:
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body") or b"")
                if received > self.max_bytes:
                    _audit(
                        "resource.request_too_large",
                        {"limit": self.max_bytes, "received": received},
                    )
                    raise BodyTooLarge
            return message

        async def tracked_send(message: Any) -> None:
            nonlocal started
            if message.get("type") == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except BodyTooLarge:
            if started:
                raise
            await _send_too_large(send, self.max_bytes)


def body_limit_middleware(max_bytes: int) -> Any:
    """给 FastMCP 的 Starlette app 使用的 ASGI middleware。"""
    from starlette.middleware import Middleware as StarletteMiddleware

    return StarletteMiddleware(BodyLimitMiddleware, max_bytes=max_bytes)


def tenant_key() -> str:
    access = get_access_token()
    claims = dict(access.claims or {}) if access is not None else {}
    return str(
        claims.get("tenant_id")
        or claims.get("principal")
        or (access.client_id if access is not None else "")
        or "shared"
    )


class TenantConcurrencyMiddleware(Middleware):
    """全局和租户级工具并发上限。"""

    def __init__(
        self,
        max_global: int,
        max_per_tenant: int,
        wait_seconds: float = 5.0,
    ) -> None:
        self._global = anyio.Semaphore(max(1, int(max_global)))
        self._max_per_tenant = max(1, int(max_per_tenant))
        self._wait_seconds = float(wait_seconds)
        self._tenant_semaphores: dict[str, anyio.Semaphore] = {}
        self._lock = anyio.Lock()

    async def _tenant_semaphore(self, key: str) -> anyio.Semaphore:
        async with self._lock:
            semaphore = self._tenant_semaphores.get(key)
            if semaphore is None:
                semaphore = anyio.Semaphore(self._max_per_tenant)
                self._tenant_semaphores[key] = semaphore
            return semaphore

    async def on_call_tool(
        self,
        context: MiddlewareContext[Any],
        call_next: CallNext[Any, Any],
    ) -> Any:
        semaphore = await self._tenant_semaphore(tenant_key())
        try:
            with anyio.fail_after(self._wait_seconds):
                async with self._global:
                    async with semaphore:
                        return await call_next(context)
        except TimeoutError:
            _audit(
                "resource.concurrency_denied",
                {"wait_seconds": self._wait_seconds},
            )
            raise


class AuditedRateLimitingMiddleware(RateLimitingMiddleware):
    async def on_request(
        self,
        context: MiddlewareContext[Any],
        call_next: CallNext[Any, Any],
    ) -> Any:
        try:
            return await super().on_request(context, call_next)
        except RateLimitError:
            _audit("resource.rate_limited", {"limit": self.max_requests_per_second})
            raise


class AuditedResponseLimitingMiddleware(ResponseLimitingMiddleware):
    async def on_call_tool(
        self,
        context: MiddlewareContext[Any],
        call_next: CallNext[Any, Any],
    ) -> Any:
        result = await super().on_call_tool(context, call_next)
        content = getattr(result, "content", None) or []
        if any(
            self.truncation_suffix in str(getattr(item, "text", ""))
            for item in content
        ):
            _audit(
                "resource.response_truncated",
                {"max_size": self.max_size},
            )
        return result


def install_resource_limits(mcp: FastMCP) -> None:
    """安装限流、并发和响应大小限制。"""
    found = settings().mcp
    mcp.add_middleware(
        AuditedRateLimitingMiddleware(
            max_requests_per_second=float(getattr(found, "rate_per_second", 20.0)),
            burst_capacity=int(getattr(found, "rate_burst", 40)),
            get_client_id=lambda _context: tenant_key(),
        )
    )
    mcp.add_middleware(
        TenantConcurrencyMiddleware(
            max_global=int(getattr(found, "max_concurrency", 8)),
            max_per_tenant=int(getattr(found, "max_tenant_concurrency", 2)),
            wait_seconds=float(getattr(found, "concurrency_wait_seconds", 5.0)),
        )
    )
    mcp.add_middleware(
        AuditedResponseLimitingMiddleware(
            max_size=int(getattr(found, "max_response_bytes", 1_000_000))
        )
    )


async def _send_too_large(send: Any, limit: int) -> None:
    body = json.dumps(
        {"error": "request_too_large", "limit": limit},
        ensure_ascii=False,
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
