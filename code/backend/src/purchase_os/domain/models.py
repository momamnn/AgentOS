"""采购场景共用的领域对象。契约、工具、授权和观测都使用这一份。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from time import time
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field as ModelField

# 策略、决定
Decision = Literal["allow", "deny", "approval_required"]
# 补丁状态
PatchStatus = Literal[
    "draft",
    "approval_required",
    "approved",
    "rejected",
    "writing",
    "written",
    "compensating",
    "failed",
]
RiskLevel = Literal["low", "medium", "high"]
TaskStatus = Literal[
    "created",
    "running",
    "waiting_approval",
    "blocked",
    "denied",
    "compensating",
    "failed",
    "cancelled",
    "completed",
]
ToolCallStatus = Literal["planned", "running", "ok", "error", "skipped"]
ApprovalStatus = Literal["requested", "approved", "rejected", "expired"]
Operation = Literal["create", "update", "close"]
TargetSystem = Literal["ERP", "CRM", "QA", "WOMS"]


class AgentOSModel(BaseModel):
    """对象契约的基类。赋值时继续按字段类型校验。"""

    model_config = ConfigDict(arbitrary_types_allowed=True, validate_assignment=True)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


@dataclass(slots=True)
class AgentDefinition:
    agent_id: str
    name: str
    role: str
    allowed_tools: list[str]
    policy_refs: list[str]
    model_profile: str


@dataclass(slots=True)
class ToolContract:
    tool_id: str
    name: str
    input_schema: dict[str, str]
    risk_level: RiskLevel
    idempotency_required: bool
    audit_policy: str


@dataclass(slots=True)
class PolicyRef:
    policy_id: str
    scope: str
    approval_required: bool


class Subject(AgentOSModel):
    """动作主体，可以是用户、智能体或服务。"""

    subject_id: str
    subject_type: Literal["user", "agent", "service"]
    roles: list[str] = ModelField(default_factory=list)
    tenant_id: str


class ResourceRef(AgentOSModel):
    """被访问的外部资源。"""

    system: str
    object_ref: str
    tenant_id: str
    permission_tags: list[str] = ModelField(default_factory=list)


class Session(AgentOSModel):
    """一次会话，以及它下面的任务编号。"""

    session_id: str
    tenant_id: str
    user_id: str
    task_ids: list[str] = ModelField(default_factory=list)
    status: str = "active"
    title: str = ""
    created_at: float = ModelField(default_factory=time)
    updated_at: float = ModelField(default_factory=time)


class Checkpoint(AgentOSModel):
    """任务走到某一步时留下的检查点。"""

    checkpoint_id: str
    task_id: str
    step: str
    state_summary: str
    timestamp: float = ModelField(default_factory=time)


@dataclass(slots=True)
class PurchaseRequest:
    request_id: str
    material_id: str
    supplier_id: str
    quantity: int
    unit_price: float
    tenant_id: str = "hy-equipment"
    requester: str = "buyer_001"


class EvidenceRef(AgentOSModel):
    """一条可引用的证据。来源、摘要和权限标签在赋值时继续校验。"""

    evidence_id: str
    source: str
    summary: str
    permission_tags: list[str] = ModelField(default_factory=list)
    uri: str | None = None


class Artifact(AgentOSModel):
    """任务产物。"""

    artifact_id: str
    task_id: str
    artifact_type: str
    title: str
    data: dict[str, Any] = ModelField(default_factory=dict)
    evidence_refs: list[EvidenceRef] = ModelField(default_factory=list)


class ToolCall(AgentOSModel):
    """一次工具调用及其证据。"""

    tool_call_id: str
    task_id: str
    tool_id: str
    input_summary: str
    principal: str = ""
    output_summary: str = ""
    decision_facts: dict[str, Any] = ModelField(default_factory=dict)
    risk_level: RiskLevel = "low"
    status: ToolCallStatus = "planned"
    evidence_refs: list[EvidenceRef] = ModelField(default_factory=list)
    error_type: str | None = None


class BusinessPatch(AgentOSModel):
    """一次可审查的业务写入提议。状态从 draft 出发。"""

    patch_id: str
    target_system: TargetSystem
    target_object: str
    operation: Operation = "create"
    proposed_change: dict[str, Any]
    evidence_refs: list[EvidenceRef]
    risk_level: RiskLevel
    idempotency_key: str
    approval_required: bool
    status: PatchStatus = "draft"
    approval_id: str | None = None
    approval_token: str | None = None
    created_by_agent: str | None = None
    audit_context: dict[str, Any] = ModelField(default_factory=dict)


@dataclass(slots=True)
class TaskRun:
    task_id: str
    goal: str
    requester: str
    tenant_id: str
    status: TaskStatus = "created"
    current_step: str = "created"
    patch_id: str | None = None
    checkpoints: list[str] = field(default_factory=list)

    def checkpoint(self, step: str) -> None:
        self.current_step = step
        self.checkpoints.append(step)


@dataclass(slots=True)
class TaskRunRecord:
    task_id: str
    agent_id: str
    status: TaskStatus
    patch_id: str | None
    audit_event_ids: list[str] = field(default_factory=list)


class PolicyDecision(AgentOSModel):
    """允许、拒绝或要求审批的策略结论。"""

    decision_id: str
    decision: Decision
    reason: str
    approval_required: bool = False
    approver_role: str | None = None
    expires_at: float | None = None


class ApprovalRequest(AgentOSModel):
    """针对一张补丁的审批请求。"""

    approval_request_id: str
    patch_id: str
    requester: str
    approver_role: str
    status: ApprovalStatus = "requested"
    approval_token: str | None = None
    reason: str = ""
    expires_at: float | None = None
    requested_at: float | None = None
    decided_at: float | None = None
    decided_by: str | None = None


@dataclass(slots=True)
class ApprovalResult:
    approval_id: str
    approved: bool
    approver: str
    reason: str


@dataclass(slots=True)
class WriteBackResult:
    write_id: str
    target_system: str
    target_object: str
    idempotency_key: str
    created: bool
    message: str
    written_at: float | None = None


class RetryPolicy(AgentOSModel):
    """超时重试上限。can_retry 只判断，不执行补偿。"""

    max_attempts: int = 2
    retryable_error_types: list[str] = ModelField(default_factory=lambda: ["timeout"])
    compensation: str = "human_takeover_required"

    def can_retry(self, error_type: str | None, attempts: int) -> bool:
        return bool(
            error_type in self.retryable_error_types and attempts < self.max_attempts
        )


@dataclass(slots=True)
class AuditEvent:
    event_id: str
    task_id: str
    actor: str
    action: str
    resource: str
    decision: str
    principal: str = ""
    timestamp: float = field(default_factory=time)


@dataclass(slots=True)
class TraceSpan:
    span_id: str
    task_id: str
    node: str
    status: str
    input_hash: str = "stub"
    output_hash: str = "stub"
    latency_ms: int = 0
    cost: float = 0.0
    error_type: str | None = None


@dataclass(slots=True)
class CostTag:
    task_id: str
    tenant_id: str
    scenario: str
    model_profile: str
    tool_cost: float = 0.0
    model_cost: float = 0.0


class EvalResult(AgentOSModel):
    """一次评估结论。"""

    name: str
    passed: bool
    reason: str
    task_id: str | None = None
    severity: Literal["info", "warning", "error"] = "info"


class ScenarioResult(AgentOSModel):
    """同一次场景里收集到的领域记录。"""

    scenario: str
    session: Session | None = None
    task: TaskRun | None = None
    checkpoints: list[Checkpoint] = ModelField(default_factory=list)
    tool_calls: list[ToolCall] = ModelField(default_factory=list)
    approval_requests: list[ApprovalRequest] = ModelField(default_factory=list)
    business_patches: list[BusinessPatch] = ModelField(default_factory=list)
    artifacts: list[Artifact] = ModelField(default_factory=list)
    policy_decisions: list[PolicyDecision] = ModelField(default_factory=list)
    writeback_results: list[WriteBackResult] = ModelField(default_factory=list)
    audit_events: list[AuditEvent] = ModelField(default_factory=list)
    trace_spans: list[TraceSpan] = ModelField(default_factory=list)
    cost_tags: list[CostTag] = ModelField(default_factory=list)
    retry_policy: RetryPolicy | None = None
    eval_results: list[EvalResult] = ModelField(default_factory=list)
    summary: dict[str, Any] = ModelField(default_factory=dict)


# 继承 AgentOSModel 的对象。数据类不在这份清单里。
PYDANTIC_MODELS: dict[str, type[AgentOSModel]] = {
    "Subject": Subject,
    "ResourceRef": ResourceRef,
    "Session": Session,
    "Checkpoint": Checkpoint,
    "EvidenceRef": EvidenceRef,
    "Artifact": Artifact,
    "ToolCall": ToolCall,
    "BusinessPatch": BusinessPatch,
    "PolicyDecision": PolicyDecision,
    "ApprovalRequest": ApprovalRequest,
    "RetryPolicy": RetryPolicy,
    "EvalResult": EvalResult,
    "ScenarioResult": ScenarioResult,
}


def pydantic_object_schemas() -> dict[str, dict[str, Any]]:
    """导出每个 Pydantic 对象的 JSON Schema。"""
    return {
        name: model.model_json_schema()
        for name, model in PYDANTIC_MODELS.items()
    }


def to_plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if is_dataclass(value) and not isinstance(value, type):
        return to_plain(asdict(value))
    if isinstance(value, list):
        return [to_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: to_plain(item) for key, item in value.items()}
    return value
