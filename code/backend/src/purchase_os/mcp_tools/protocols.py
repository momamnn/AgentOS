"""MCP 工具描述，以及合同检索在连接器缺省时使用的摘要。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class ToolDescriptor:
    name: str
    description: str
    input_schema: dict[str, str]
    permission_tags: list[str]
    risk_level: str
    tool_id: str = ""
    version: str = ""
    capabilities: list[str] = field(default_factory=list)


def contract_search_stub(supplier_id: str, material_id: str) -> dict[str, str]:
    """连接器没有合同正文时，返回可引用的框架合同摘要。"""
    return {
        "source": "contract_repository",
        "summary": (
            f"Supplier {supplier_id} has a framework contract for {material_id}; "
            "price variance requires procurement review."
        ),
        "uri": f"contract://{supplier_id}/{material_id}",
    }
