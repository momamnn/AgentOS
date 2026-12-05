"""业务用例依赖的端口集合。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, AsyncContextManager, Callable, Protocol

from purchase_os.llm.call import GatewayStatus
from purchase_os.llm.gateway import (
    ModelProfile,
    ModelRequest,
    ModelResult,
    ModelRoute,
)
from purchase_os.llm.router import RouteDecision
from purchase_os.persistence.repositories import AssistantRepository, SnapshotRepository
from purchase_os.task_ports import TaskPort


class ConnectorOpener(Protocol):
    def __call__(self, *args: Any, **kwargs: Any) -> AsyncContextManager[Any]: ...


class AssistantQueuePort(Protocol):
    def enqueue(self, *args: Any, **kwargs: Any) -> int: ...

    def claim(self) -> dict[str, Any] | None: ...

    def finish(self, *args: Any, **kwargs: Any) -> None: ...

    def cancel_task(self, task_id: str) -> int: ...

    def reset(self) -> None: ...

    def recover_running(self) -> int: ...


class LlmGatewayPort(Protocol):
    def status(self) -> GatewayStatus: ...

    def route(self, route: ModelRoute) -> RouteDecision: ...

    def profile_for(self, decision: RouteDecision) -> ModelProfile | None: ...

    def ensure_ready(self) -> None: ...

    async def invoke(self, request: ModelRequest) -> ModelResult: ...

    def with_live(self, live: bool | None) -> "LlmGatewayPort": ...


@dataclass(frozen=True)
class BusinessPorts:
    tasks: TaskPort
    snapshots: SnapshotRepository
    assistant: AssistantRepository
    assistant_queue: AssistantQueuePort
    connector: ConnectorOpener
    assistant_connector: ConnectorOpener
    local_connector: Callable[..., Any]
    llm: LlmGatewayPort
    principal: str
