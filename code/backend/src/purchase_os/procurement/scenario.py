"""按申请、授权范围和外部系统结果运行采购编排。"""

from __future__ import annotations

from typing import Any

from purchase_os.connectors.controls import ScenarioControls
from purchase_os.connectors.local_suite import LocalConnectorSuite
from .flow import run_purchase_once


def connector_from_json(settings: dict[str, Any]) -> LocalConnectorSuite:
    """外部系统 JSON 进入编排前，转成连接器对象。"""
    return LocalConnectorSuite(controls=ScenarioControls.from_mapping(settings))


async def run_scenario(
    request: dict[str, Any],
    connector: LocalConnectorSuite,
    policy: dict[str, Any],
) -> dict[str, Any]:
    """用已经读好的申请、连接器和授权范围运行采购编排。"""
    return await run_purchase_once(
        request,
        connector=connector,
        policy_context=policy,
    )
