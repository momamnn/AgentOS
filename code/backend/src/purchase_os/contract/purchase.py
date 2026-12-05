"""采购启动体：只检查申请、授权范围和补丁是否齐全，不执行采购。"""

from __future__ import annotations

from typing import Any


def purchase_start(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """采购启动需要申请、授权范围和补丁。连接器可以省略。"""
    request = body.get("request")
    policy = body.get("policy")
    patch = body.get("patch")
    if not isinstance(request, dict) or not isinstance(policy, dict) or not isinstance(patch, dict):
        raise ValueError("采购需要 request、policy、patch 三个对象")
    connector = body.get("connector") or {}
    if not isinstance(connector, dict):
        raise ValueError("connector 必须是对象")
    return request, connector, policy, patch
