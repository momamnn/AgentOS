"""独立注册中心服务的客户端。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from purchase_os.tools.registry import ToolRegistry, ToolRegistryError


def fetch_registry(
    url: str,
    *,
    token: str = "",
    timeout: float = 5.0,
) -> dict[str, Any]:
    """从注册中心读取工具清单。"""
    request = urllib.request.Request(str(url).rstrip("/") + "/api/tools")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise ToolRegistryError(f"读取注册中心失败：{exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("tools"), list):
        raise ToolRegistryError("注册中心返回的不是工具清单")
    return payload


def registry_from_url(
    url: str,
    *,
    token: str = "",
    environment: str = "dev",
    timeout: float = 5.0,
) -> ToolRegistry:
    payload = fetch_registry(url, token=token, timeout=timeout)
    return ToolRegistry.from_payload(payload, environment=environment)
