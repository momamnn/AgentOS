"""一次采购或工单的样例开关。不进入连接器的长期状态。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class ScenarioControls:
    """这一轮调用如何假装缺证、拒绝、冲突或超时。默认全部关闭。"""

    missing_evidence: bool = False
    reject_approval: bool = False
    force_conflict: bool = False
    fail_writeback_once: bool = False
    fail_work_order_once: bool = False
    force_work_order_failure: bool = False
    force_stale_knowledge: bool = False

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any] | None) -> ScenarioControls:
        """只读取这七个键。缺省或空映射表示正常应答。"""
        data = values or {}
        return cls(
            missing_evidence=bool(data.get("missing_evidence", False)),
            reject_approval=bool(data.get("reject_approval", False)),
            force_conflict=bool(data.get("force_conflict", False)),
            fail_writeback_once=bool(data.get("fail_writeback_once", False)),
            fail_work_order_once=bool(data.get("fail_work_order_once", False)),
            force_work_order_failure=bool(data.get("force_work_order_failure", False)),
            force_stale_knowledge=bool(data.get("force_stale_knowledge", False)),
        )

    def to_dict(self) -> dict[str, bool]:
        """交给 MCP 工具参数。键与字段一致。"""
        return asdict(self)
