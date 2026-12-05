"""工具注册中心的数据模型。

R1 只负责定义和校验，不改变 MCP 注册或运行时调用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ToolStatus = Literal["draft", "active", "deprecated", "disabled"]
SideEffect = Literal["read", "approval", "write"]
RiskLevel = Literal["low", "medium", "high"]


class ToolDefinition(BaseModel):
    """一个工具的完整定义。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tool_id: str = Field(pattern=r"^[a-z][a-z0-9_.]*$")
    display_name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    owner: str = Field(min_length=1)
    domain: str = Field(min_length=1)
    mcp_name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    react_alias: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_.]*$")
    react_required: tuple[str, ...] = ()
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    status: ToolStatus
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    capabilities: tuple[str, ...] = Field(min_length=1)
    risk_level: RiskLevel
    side_effect: SideEffect
    requires_approval: bool
    allowed_in_react: bool
    environments: tuple[str, ...] = Field(min_length=1)
    timeout_seconds: float = Field(gt=0)
    handler: str = Field(pattern=r"^[a-z_][a-z0-9_]*$")

    @field_validator("input_schema", "output_schema")
    @classmethod
    def _schema_object(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("schema 必须是对象")
        if value.get("type") not in {None, "object"}:
            raise ValueError("schema.type 必须是 object")
        required = value.get("required", [])
        properties = value.get("properties", {})
        if not isinstance(required, list) or not isinstance(properties, dict):
            raise ValueError("schema 的 required 和 properties 结构不合法")
        if any(item not in properties for item in required):
            raise ValueError("schema.required 必须出现在 properties 中")
        return value

    @field_validator("capabilities")
    @classmethod
    def _capabilities(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or len(set(value)) != len(value):
            raise ValueError("capabilities 不能为空或重复")
        for item in value:
            if ":" not in item:
                raise ValueError(f"capability 格式不合法：{item}")
        return value

    @field_validator("environments")
    @classmethod
    def _environments(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        allowed = {"dev", "staging", "prod"}
        if not value or any(item not in allowed for item in value):
            raise ValueError("environments 只能包含 dev/staging/prod")
        return value

    @model_validator(mode="after")
    def _react_contract(self) -> "ToolDefinition":
        if self.allowed_in_react:
            if self.side_effect != "read":
                raise ValueError("只有只读工具可以进入 ReAct")
            if not self.react_alias:
                raise ValueError("ReAct 工具必须有 react_alias")
        elif self.react_alias is not None:
            raise ValueError("非 ReAct 工具不能有 react_alias")
        if self.side_effect == "write" and self.allowed_in_react:
            raise ValueError("写工具不能进入 ReAct")
        return self


class ToolCatalog(BaseModel):
    """tools.yaml 的根对象。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int
    catalog_version: str
    common_inputs: dict[str, Any] = Field(default_factory=dict)
    tools: list[ToolDefinition] = Field(min_length=1)


@dataclass(frozen=True, slots=True)
class McpToolDescriptor:
    """R1 生成给 MCP 层的描述；执行仍由现有 MCP Server 负责。"""

    name: str
    description: str
    input_schema: dict[str, Any]
    permission_tags: list[str]
    risk_level: str
    tool_id: str
    version: str
    capabilities: list[str]
