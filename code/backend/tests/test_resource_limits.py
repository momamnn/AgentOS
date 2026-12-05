"""MCP 资源限制测试：请求体、租户键和工具并发。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastmcp.server.auth.auth import AccessToken

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.runtime.resource_limits import (  # noqa: E402
    BodyLimitMiddleware,
    TenantConcurrencyMiddleware,
    tenant_key,
)


class ResourceLimitTests(unittest.TestCase):
    def test_content_length_over_limit_is_rejected(self) -> None:
        called = False

        async def app(scope, receive, send):
            nonlocal called
            called = True
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        messages = []

        async def send(message):
            messages.append(message)

        middleware = BodyLimitMiddleware(app, max_bytes=10)
        scope = {
            "type": "http",
            "headers": [(b"content-length", b"100")],
        }
        asyncio.run(middleware(scope, receive, send))
        self.assertFalse(called)
        self.assertEqual(messages[0]["status"], 413)

    def test_chunked_body_over_limit_is_rejected(self) -> None:
        async def app(scope, receive, send):
            while True:
                message = await receive()
                if not message.get("more_body"):
                    break
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        chunks = [
            {"type": "http.request", "body": b"12345", "more_body": True},
            {"type": "http.request", "body": b"12345", "more_body": False},
        ]
        messages = []

        async def receive():
            return chunks.pop(0)

        async def send(message):
            messages.append(message)

        middleware = BodyLimitMiddleware(app, max_bytes=8)
        asyncio.run(middleware({"type": "http", "headers": []}, receive, send))
        self.assertEqual(messages[0]["status"], 413)

    def test_tenant_key_prefers_tenant_claim(self) -> None:
        token = AccessToken(
            token="t",
            client_id="client",
            scopes=[],
            claims={"tenant_id": "hy-equipment", "principal": "admin"},
        )
        with patch(
            "purchase_os.runtime.resource_limits.get_access_token",
            return_value=token,
        ):
            self.assertEqual(tenant_key(), "hy-equipment")

    def test_tool_concurrency_is_bounded(self) -> None:
        active = 0
        peak = 0

        async def call_next(context):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.02)
            active -= 1
            return "ok"

        token = AccessToken(
            token="t",
            client_id="client",
            scopes=[],
            claims={"tenant_id": "tenant-a"},
        )
        middleware = TenantConcurrencyMiddleware(max_global=1, max_per_tenant=1)

        async def run() -> None:
            with patch(
                "purchase_os.runtime.resource_limits.get_access_token",
                return_value=token,
            ):
                await asyncio.gather(
                    *(middleware.on_call_tool(None, call_next) for _ in range(3))
                )

        asyncio.run(run())
        self.assertEqual(peak, 1)


if __name__ == "__main__":
    unittest.main()
