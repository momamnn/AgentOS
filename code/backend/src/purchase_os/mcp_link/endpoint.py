"""后台 MCP 服务的地址。脚本监听这里，客户端只连接这里。

默认 127.0.0.1:8765；`AGENTOS_MCP_HOST` / `AGENTOS_MCP_PORT` 可以换地址，
用来和已经开着的 MCP 错开端口（例如跑测试时）。
"""

from __future__ import annotations

from purchase_os.settings import settings


def mcp_server_url() -> str:
    """采购和工单连接的地址；TLS 配置存在时使用 https。"""
    mcp = settings().mcp
    scheme = "https" if mcp.tls_cert and mcp.tls_key else "http"
    return f"{scheme}://{mcp.host}:{mcp.port}{mcp.path}"


def mcp_targets() -> list[tuple[str, str, str]]:
    """返回 (name, url, token)。显式 routes 优先，其次读写拆分。"""
    mcp = settings().mcp
    if mcp.routes:
        return [
            (item["name"], item["url"], item.get("token", ""))
            for item in mcp.routes
        ]
    base = mcp_server_url()
    if not mcp.read_url and not mcp.write_url:
        return [("all", base, mcp.token)]
    return [
        ("read", mcp.read_url or base, mcp.read_token or mcp.token),
        ("write", mcp.write_url or base, mcp.write_token or mcp.token),
    ]
