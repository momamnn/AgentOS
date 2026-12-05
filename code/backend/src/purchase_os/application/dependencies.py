"""业务端口的默认装配。"""

from __future__ import annotations

from purchase_os.application.ports import BusinessPorts
from purchase_os.connectors.local_suite import LocalConnectorSuite
from purchase_os.identity.permissions import SERVICE_PRINCIPAL
from purchase_os.llm.gateway import ModelGateway
from purchase_os.mcp_link.session import lazy_mcp, open_mcp
from purchase_os.persistence.repositories import repositories
from purchase_os.tasks import assistant_queue


def business_ports() -> BusinessPorts:
    """默认端口：任务、快照、助手存储、助手队列、MCP 和模型网关。"""
    found = repositories()
    return BusinessPorts(
        tasks=found.tasks,
        snapshots=found.snapshots,
        assistant=found.assistant,
        assistant_queue=assistant_queue,
        connector=open_mcp,
        assistant_connector=lazy_mcp,
        local_connector=LocalConnectorSuite,
        llm=ModelGateway(),
        principal=SERVICE_PRINCIPAL,
    )
