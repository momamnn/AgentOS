"""独立工具注册中心 HTTP 服务。"""

from __future__ import annotations

import hmac
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlparse

from purchase_os.settings import effective_config, settings, validate_settings
from purchase_os.tools.registry import ToolRegistry


class RegistryHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        *,
        registry: ToolRegistry,
        token: str = "",
    ) -> None:
        self.registry = registry
        self.token = str(token or "")
        super().__init__(address, RegistryHandler)


class RegistryHandler(BaseHTTPRequestHandler):
    server: RegistryHTTPServer

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/health":
            self._send(200, {"status": "ok"})
            return
        if not self._authorized():
            self._send(401, {"error": "注册中心需要 Bearer token"})
            return
        if path == "/api/tools":
            self._send(
                200,
                self.server.registry.catalog.model_dump(mode="json"),
            )
            return
        prefix = "/api/tools/"
        if path.startswith(prefix):
            tool_id = unquote(path[len(prefix) :]).strip("/")
            tool = self.server.registry.get(tool_id)
            if tool is None:
                self._send(404, {"error": f"工具不存在：{tool_id}"})
                return
            self._send(200, {"tool": tool.model_dump(mode="json")})
            return
        self._send(404, {"error": "未知路径"})

    def _authorized(self) -> bool:
        if not self.server.token:
            return True
        header = str(self.headers.get("Authorization") or "")
        if not header.startswith("Bearer "):
            return False
        return hmac.compare_digest(header[len("Bearer ") :].strip(), self.server.token)

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if status != 204:
            self.wfile.write(raw)

    def log_message(self, format: str, *args: Any) -> None:
        return


def create_registry_server(
    host: str = "127.0.0.1",
    port: int = 8770,
    *,
    token: str = "",
    environment: str = "dev",
    registry: ToolRegistry | None = None,
) -> RegistryHTTPServer:
    """创建服务；port=0 时由系统分配端口，便于测试。"""
    found = registry or ToolRegistry.from_file(environment=environment)
    return RegistryHTTPServer((host, port), registry=found, token=token)


def serve() -> None:
    found = validate_settings()
    registry_settings = found.registry
    if not registry_settings.token:
        print("警告：PURCHASE_OS_REGISTRY_TOKEN 未设置，注册中心仅适合本机调试。", flush=True)
    server = create_registry_server(
        registry_settings.host,
        registry_settings.port,
        token=registry_settings.token,
    )
    print(
        f"有效配置：{effective_config(found)}",
        flush=True,
    )
    print(
        f"工具注册中心监听 http://{registry_settings.host}:{registry_settings.port}",
        flush=True,
    )
    server.serve_forever()


def main() -> None:
    serve()


if __name__ == "__main__":
    sys.exit(main())
