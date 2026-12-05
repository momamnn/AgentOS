# AEF：智能体工程参考框架 v1.0

> 从 `lessons` 目录 25 课、918 个文件、323 个 Python 实现中提炼出的**可复用智能体应用框架**。
> 目标：把这套课程里出现过的所有功能点，收敛成一套有边界、有契约、可替换、可验收的工程骨架——换业务只需改配置、Prompt 与领域包，换模型/换平台/换执行环境只动一层。

---

## 0. 这份框架是什么，不是什么

**是**：一张分层架构图、一套数据契约、一组 Protocol 接口、七个标准运行时链路、一份配置模型、一套质量与门禁机制、一张"课程功能点 → 框架落点"的覆盖矩阵、一条分阶段落地路线。

**不是**：一个已发布的 pip 包。它是**规范 + 参考实现骨架**。第 5 节的接口用 Python Protocol 写，第 6 节用课内已验证的 Agently 调用面作为参考实现；你也可以把 L4 编排换成 LangGraph、把 L6 消息换成 Kafka，只要不破坏契约。

**同时可用作课程骨架**：每一层对应一组课（见第 12 节覆盖矩阵的"来源"列），适合做培训、评审或团队能力盘点。

---

## 1. 设计目标（从 25 课反推出来的硬约束）

| # | 目标 | 来自哪课 | 具体含义 |
|---|---|---|---|
| G1 | **契约先行** | 05、08、25 | 每个能力先有输入/输出/错误语义，再谈实现；调用方代码里不允许出现框架名 |
| G2 | **模型管语义，宿主管身份** | 07、11、15、25 | 模型只做理解与判断，服务身份、权限、候选集合、真实对象永远在宿主 |
| G3 | **声明与执行分离** | 04、06、09、16 | 定义（flow 图、schema、注册）与运行（start、call、activate）分开 |
| G4 | **fail-closed** | 12、15、16、22、24 | 缺能力、未知 handler、指纹不符、队列满、证据缺失，一律拒绝而不是降级糊过去 |
| G5 | **渐进式披露** | 14、15、16、19、23 | 元数据常驻、正文按需、资源用到才读；装 10 个和装 100 个开销一样 |
| G6 | **事实与判断分离** | 23、24 | Trace 只记事实，Eval 才下判断；同一批事实可换规则反复回放 |
| G7 | **单变量可演进** | 05、08、13、16、25 | 每个版本只加一种能力，s01→s07 / v0→v5 都是这个节奏 |
| G8 | **一次只改一类变量** | 25 压测 | 客户端压力 / 服务容量 / 任务耗时三组参数分开调，否则结论不可解释 |

---

## 2. 总体架构

```text
                         ┌──────────────────────────────────────────────┐
  用户 / IM / Web / CLI  │  L1 接入层  channels                          │
                         │  HTTP·SSE  |  企业微信  |  Slack  |  CLI      │
                         └───────────────┬──────────────────────────────┘
                                         │ RuntimeEvent（唯一事件契约）
                         ┌───────────────▼──────────────────────────────┐
                         │  L2 控制面  governance                        │
                         │  会话注册表 · 后端路由 · 配额/队列 · 租户隔离   │
                         │  /agent /session 指令 · 幂等键 · 背压          │
                         └───────────────┬──────────────────────────────┘
                                         │ TaskRequest
                         ┌───────────────▼──────────────────────────────┐
                         │  L3 编排层  orchestration                     │
                         │  Flow 图 · 信号 · for_each · 子流程            │
                         │  Plan/Execute Loop · Step-DAG · 预算/收敛      │
                         └───────┬───────────────────────┬──────────────┘
                                 │ ActionCall            │ PlanNode
                 ┌───────────────▼──────────┐  ┌─────────▼──────────────┐
                 │ L4 能力层 actions/skills  │  │ L5 状态层 state        │
                 │ 函数 · MCP · 沙盒 · 文档   │  │ Workspace · Session    │
                 │ Skill 装载/选择/执行/校验  │  │ Memory · Checkpoint    │
                 └───────────────┬──────────┘  └─────────┬──────────────┘
                                 │                       │
                 ┌───────────────▼───────────────────────▼──────────────┐
                 │  L6 模型层  model                                     │
                 │  ModelGateway · Prompt Registry · 结构化输出 · instant │
                 └───────────────┬──────────────────────────────────────┘
                                 │ ArtifactRef / Answer / ChartSpec
                 ┌───────────────▼──────────────────────────────────────┐
                 │  L7 交付层  delivery                                  │
                 │  ArtifactStore · 下载鉴权 · 素材上传 · 图表投影         │
                 └──────────────────────────────────────────────────────┘

   横切 A：policy（风险分级 · 审批 · 来源闸 · 权限 · 脱敏）
   横切 B：observe（Trace · 事件 · 指标 · 回放）
   横切 C：config/contracts（配置三层 · 密钥 · 所有 dataclass/Protocol）
```

**分层判据（可直接用于评审）**：

1. 上层可以依赖下层的 Protocol，下层不得 import 上层。
2. L4 不知道 L2 存在；L6 不知道 L1 存在；L7 只知道 `ArtifactRef`。
3. 任何一层换实现，其它层的测试不应改动。
4. 调用方代码里出现 `Agently` / `TriggerFlow` / `FastAPI` 即为泄漏（05 课的验收法）。

---

## 3. 工程骨架

```text
aef/
├── core/                        # 契约与运行时基础设施
│   ├── contracts.py             # ★ 全部 dataclass / Enum / Protocol（唯一真源）
│   ├── context.py               # RunContext、ID 生成、时钟注入
│   ├── errors.py                # 错误码与异常树
│   ├── registry.py              # 泛型注册表（action/skill/backend/channel）
│   └── ports.py                 # 存储与外部系统的出站端口
├── config/
│   ├── settings.py              # 三层覆盖：默认值 < .env < 环境变量
│   ├── schema.py                # Pydantic 校验 + 启动期 fail-fast
│   └── secrets.py               # SecretRef，禁止明文进代码/git
├── model/
│   ├── gateway.py               # ModelGateway：统一请求面
│   ├── prompts.py               # PromptRegistry（yaml 外置 + 版本号）
│   ├── structured.py            # 结构化输出 L2/L3：schema 注入 + ensure + 重试
│   └── instant.py               # 字段级流式（type="instant"）
├── orchestration/
│   ├── flow.py                  # Flow 图：to/when/for_each/batch/side_branch
│   ├── subflow.py               # 子流程组合、capture/write_back
│   ├── loop.py                  # Plan/Execute Loop、步数预算、Grace Call
│   ├── dag.py                   # Step-DAG：校验/拓扑/执行/并发
│   └── patterns/                # route / todo / plan / confirm / reflect
├── actions/
│   ├── registry.py              # ActionRegistry：注册与激活分离
│   ├── spec.py                  # ActionSpec / 副作用级别
│   ├── handlers.py              # PlanHandler / ExecutionHandler 可替换
│   ├── mcp.py                   # MCP 客户端、批量注册、鉴权透传
│   └── sandbox/
│       ├── base.py              # prepare/run/collect/cleanup 四段接口
│       ├── local.py             # realpath + 白名单 + timeout
│       ├── docker.py            # 只读挂载 + network none + 限额
│       └── e2b.py               # 云 microVM
├── skills/
│   ├── package.py               # SkillPackage 解析（SKILL.md + frontmatter）
│   ├── library.py               # install → 不可变 revision → resolve
│   ├── loader.py                # 三层披露加载
│   ├── selector.py              # required / model_decision / 来源闸
│   ├── planner.py               # 决策卡 → step-DAG → 校验 → 重试
│   ├── executor.py              # 拓扑执行 + 能力门控
│   └── verifier.py              # 确定性溯源 + 语义验收 + 修复轮
├── state/
│   ├── workspace.py             # Record/File/ref/渐进披露/检索
│   ├── session.py               # 全量 vs 窗口、analysis/resize handler
│   ├── memory.py                # 三层记忆 + 召回预算 + 升格治理
│   └── checkpoint.py            # 快照、指纹、资源声明、resume 账本
├── channels/
│   ├── http_api.py              # 202 / 快照 / events?after= / health
│   ├── sse.py                   # 事件编码、心跳、重放
│   ├── wecom.py                 # 累计快照 + reply_stream + 素材上传
│   ├── slack.py                 # Events API + 3s ACK + stream
│   └── cli.py                   # 本地调试通道
├── delivery/
│   ├── artifacts.py             # ArtifactStore：不透明 ID、清洗、防穿越
│   ├── charts.py                # EvidenceBlock → ChartSpec
│   └── media.py                 # init/chunk/finish、20MB、重试
├── policy/
│   ├── risk.py                  # 结构分级 + 语义评估（只走本地模型）
│   ├── approval.py              # 三档策略、pause_for、超时默认拒绝
│   ├── trust.py                 # 来源闸（纯策略，不调模型）
│   └── tenant.py                # scope 由代码绑定
├── observe/
│   ├── trace.py                 # TraceLog：两类来源、四层、有界、白名单
│   ├── events.py                # 事件仓库：sequence、notify、replay
│   └── views.py                 # 六个投影视图
├── evaluate/
│   ├── cases.py                 # 测试集与规则分离
│   ├── checks.py                # owner=host 的确定性判定
│   ├── judge.py                 # AI 裁判 + normalize
│   ├── report.py                # 五张表 + SHA256 + 人工复核栏
│   └── gate.py                  # 门禁：allowed = not failed and not unknown
└── app/
    ├── composition.py           # 组装根：唯一允许 import 全部实现的地方
    ├── server.py                # FastAPI app + 生命周期
    ├── worker.py                # 有界队列 + N Worker
    └── bootstrap.py             # 配置/密钥/迁移/自检
```

---

## 4. 数据契约（`core/contracts.py`）

> 这一节是框架的"唯一真源"。所有层之间只通过这些类型通信；新增业务字段只能加默认值，不能改语义。

### 4.1 身份与上下文

```python
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Literal, Mapping, Sequence

TaskId = str
RunId = str
SessionId = str
EvidenceId = str
ArtifactId = str


@dataclass(frozen=True)
class TenantScope:
    """归属维度。由宿主代码绑定，模型无权回显或改写。"""
    tenant_id: str
    user_id: str
    channel: str                  # web | wecom | slack | cli
    thread_id: str | None = None
    session_id: SessionId | None = None


@dataclass(frozen=True)
class RunContext:
    """一次运行的不可变上下文：谁、在哪、什么时候、用什么预算。"""
    run_id: RunId
    task_id: TaskId
    scope: TenantScope
    started_at: datetime
    deadline_at: datetime | None = None
    budget: "Budget | None" = None
    trace_ref: str | None = None      # file:// 或 store://
    data_snapshot_id: str | None = None


@dataclass(frozen=True)
class Budget:
    max_model_calls: int = 12
    max_tool_calls: int = 30
    max_wall_seconds: float = 180.0
    max_tokens: int | None = None
    grace_call: bool = True           # 预算耗尽后允许一次"用现有信息给最佳答案"
```

### 4.2 任务与事件

```python
class TaskStatus(str, Enum):
    SUBMITTED = "submitted"
    RUNNING = "running"
    WAITING_HUMAN = "waiting_human"
    COMPLETED = "completed"
    FAILED = "failed"                 # 唯一失败终态
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class TaskRequest:
    question: str
    requested_backend: str | None = None     # 显式 /agent xxx
    attachments: Sequence["AttachmentRef"] = ()
    idempotency_key: str | None = None       # 平台 message id，禁止用文本哈希


@dataclass(frozen=True)
class RuntimeEvent:
    """对外唯一事件契约。L1 的所有通道都只消费它。"""
    sequence: int
    type: str        # 见 9.1 事件命名规范
    data: Mapping[str, Any]
    task_id: TaskId | None = None


@dataclass(frozen=True)
class TaskSnapshot:
    task_id: TaskId
    status: TaskStatus
    result: "TaskResult | None" = None
    error: "Failure | None" = None
    updated_at: datetime | None = None
```

### 4.3 路由与能力

```python
@dataclass(frozen=True)
class RouteDecision:
    backend_key: str
    reason_code: str = "semantic_match"   # 被拒绝也要留 reason_code
    confidence: Literal["high", "medium", "low"] = "medium"


@dataclass(frozen=True)
class BackendSpec:
    key: str
    description: str                 # 给模型读的能力说明，不是关键词表
    auto_selectable: bool = True     # codex 这类高权限后端必须 False
    required_permission: str | None = None


class SideEffect(str, Enum):
    READ = "read"
    WRITE = "write"
    EXEC = "exec"


@dataclass(frozen=True)
class ActionSpec:
    name: str                        # 全限定：hr-service:query_leave
    description: str                 # 写给模型看的，决定选对率
    input_schema: Mapping[str, Any]
    side_effect: SideEffect = SideEffect.READ
    timeout_s: float = 30.0
    idempotent: bool = False
    source: Literal["function", "mcp", "sandbox", "builtin"] = "function"


@dataclass(frozen=True)
class ActionCall:
    name: str
    arguments: Mapping[str, Any]
    call_id: str


@dataclass(frozen=True)
class ActionResult:
    call_id: str
    ok: bool
    data: Any = None
    error: str | None = None         # 失败也必须回填进历史，避免模型重复踩坑
    evidence_refs: Sequence[str] = ()
    duration_ms: int = 0
```

### 4.4 Skills 与计划

```python
@dataclass(frozen=True)
class SkillPackage:
    skill_id: str                    # 与目录同名，动名词
    name: str
    description: str                 # 广告位：做什么 + 何时用 + 用户话术
    root: str
    revision: str                    # install 时生成的不可变 revision
    resources: Sequence[str] = ()    # references/ scripts/ assets/
    trust_level: Literal["local", "remote", "untrusted"] = "local"


@dataclass(frozen=True)
class SkillBinding:
    skill_id: str
    revision_ref: str                # 宿主据此回查真实 Skill，模型不能伪造


@dataclass(frozen=True)
class CapabilityRequirement:
    name: str
    required: bool = True


@dataclass(frozen=True)
class CapabilityGate:
    status: Literal["ready", "degraded", "blocked"]
    missing: Sequence[str] = ()
    degraded_notes: Sequence[str] = ()


@dataclass(frozen=True)
class PlanNode:
    id: str
    kind: Literal["skill", "evidence", "model_request", "action", "human"]
    depends_on: Sequence[str] = ()
    binding: Mapping[str, Any] = field(default_factory=dict)  # 具体哪一个
    topic: str | None = None


@dataclass(frozen=True)
class StepPlan:
    schema_version: str = "task_dag/v1"    # 校验时 strict
    goal: str = ""
    nodes: Sequence[PlanNode] = ()
    revision: int = 0
```

### 4.5 证据、答案与产物

```python
@dataclass(frozen=True)
class EvidenceBlock:
    evidence_id: EvidenceId
    analysis_goal: str
    query_id: str                     # "query-" + sha256(sql)[:16]
    result_ref: str                   # sqlite-result://<snapshot>/<query_id>
    rows_preview: Sequence[Mapping[str, Any]] = ()
    column_semantics: Mapping[str, str] = {}   # currency | ratio | count
    sql_fingerprint: str | None = None
    data_snapshot_id: str | None = None
    truncated: bool = False


@dataclass(frozen=True)
class Claim:
    claim_id: str
    text: str
    evidence_ids: Sequence[EvidenceId]     # 必须非空且真实存在


@dataclass(frozen=True)
class ChartSeries:
    name: str
    values: Sequence[float]


@dataclass(frozen=True)
class ChartSpec:
    chart_type: Literal["bar", "line"]
    categories: Sequence[str]          # ≤12
    series: Sequence[ChartSeries]      # ≤4
    unit: str                          # 万元 / %
    evidence_ids: Sequence[EvidenceId]
    title: str = ""


@dataclass(frozen=True)
class ArtifactRef:
    artifact_id: str                   # 不透明 uuid hex
    filename: str                      # 白名单清洗后
    mime_type: str
    size_bytes: int
    sha256: str
    download_path: str                 # /v1/artifacts/{id}/{filename}


@dataclass(frozen=True)
class Answer:
    text: str
    claims: Sequence[Claim] = ()
    charts: Sequence[ChartSpec] = ()
    status: Literal["completed", "partial", "failed"] = "completed"
    trace_ref: str | None = None
```

### 4.6 状态：Session / Memory / Checkpoint

```python
@dataclass
class SessionState:
    session_id: SessionId
    full_context: list[dict] = field(default_factory=list)   # 事实：永不裁剪
    context_window: list[dict] = field(default_factory=list) # 模型输入：可压缩
    memo: dict = field(default_factory=dict)                 # 摘要/关键字段
    strategy: str = "sliding_window"


@dataclass(frozen=True)
class MemoryRecord:
    record_id: str
    layer: Literal["session", "task", "namespace"]
    collection: str          # inputs | observations | decisions | outputs
    kind: str
    scope: TenantScope
    summary: str
    body: str = ""
    vector: Sequence[float] = ()
    priority: float = 0.0
    evidence_refs: Sequence[str] = ()
    source_turn: int | None = None
    status: Literal["active", "pending", "superseded", "tombstone"] = "active"
    expires_on: datetime | None = None


@dataclass(frozen=True)
class ResourceRequirement:
    name: str
    kind: str                # workspace | agent_factory | writer | clock
    fail_closed: bool = True
    version: str | None = None


@dataclass(frozen=True)
class Checkpoint:
    """保存事实，不保存对象。"""
    task_id: TaskId
    flow_fingerprint: str                 # 代码/图指纹，不匹配即 invalid_snapshot
    position: str                         # 图上位置
    interrupts: Sequence[Mapping[str, Any]] = ()
    resume_ledger: Mapping[str, Any] = {}   # resume_request_id -> 已处理
    resources: Sequence[ResourceRequirement] = ()
    state: Mapping[str, Any] = {}         # 只放 JSON 基本值 + ISO 8601
    saved_at: datetime | None = None
```

### 4.7 Trace 与 Eval

```python
@dataclass(frozen=True)
class TraceEvent:
    trace_id: str
    task_id: TaskId
    execution_id: str | None
    subject_id: str | None
    source: Literal["business", "framework"]
    level: Literal["task", "stage", "operation", "attempt"]
    event_type: str
    attrs: Mapping[str, Any]
    started_at: datetime
    ended_at: datetime | None = None


@dataclass(frozen=True)
class EvalRule:
    rule_id: str
    stage: Literal["rewrite", "sql_generate", "sql_execute",
                   "normalize", "final", "end_to_end"]
    owner: Literal["host", "model"]       # host 走确定性代码，model 走裁判
    statement: str


@dataclass(frozen=True)
class Verdict:
    rule_id: str
    level: Literal["pass", "fail", "unknown"]
    detail: str = ""
    evidence_refs: Sequence[str] = ()


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    quality_gate: Literal["pass", "fail", "unknown"]
    cost_gate: Literal["pass", "fail", "unknown"]
    reasons: Sequence[str] = ()
```

---

## 5. 核心接口（Protocols）

> 全部定义在 `core/contracts.py`。实现类放在各层，组装根负责注入。

```python
from typing import AsyncIterator, Protocol, runtime_checkable

# ---------- 模型 ----------
@runtime_checkable
class ModelGateway(Protocol):
    async def structured(self, *, prompt_key: str, inputs: Mapping[str, Any],
                         schema: Mapping[str, Any], ensure_keys: Sequence[str] = (),
                         max_retries: int = 2) -> dict: ...
    async def text(self, *, prompt_key: str, inputs: Mapping[str, Any]) -> str: ...
    def instant(self, *, prompt_key: str, inputs: Mapping[str, Any],
                schema: Mapping[str, Any]) -> "InstantResponse": ...


class InstantResponse(Protocol):
    def fields(self) -> AsyncIterator[tuple[str, Any]]: ...   # path, value
    async def final(self) -> dict: ...                        # 兜底补漏


# ---------- 编排 ----------
@runtime_checkable
class Planner(Protocol):
    async def plan(self, *, goal: str, context: "PlanContext") -> "StepPlan | None": ...


@runtime_checkable
class Executor(Protocol):
    async def execute(self, *, plan: "StepPlan", ctx: RunContext) -> "ExecutionResult": ...


@runtime_checkable
class FlowRuntime(Protocol):
    def define(self) -> Any: ...                                  # 声明
    async def run(self, *, input: Any, ctx: RunContext) -> Any: ...
    def stream(self, *, input: Any) -> AsyncIterator[RuntimeEvent]: ...
    async def resume(self, *, checkpoint: Checkpoint, decision: Any) -> Any: ...


# ---------- 能力 ----------
@runtime_checkable
class ActionProvider(Protocol):
    def list_specs(self) -> Sequence[ActionSpec]: ...
    async def call(self, call: ActionCall, ctx: RunContext) -> ActionResult: ...


@runtime_checkable
class SandboxExecutor(Protocol):
    async def prepare(self, *, workdir: str, limits: Mapping[str, Any]) -> str: ...
    async def run(self, *, handle: str, command: Sequence[str],
                  timeout_s: float) -> "SandboxResult": ...
    async def collect(self, *, handle: str) -> "SandboxResult": ...
    async def cleanup(self, *, handle: str) -> None: ...


@runtime_checkable
class SkillRuntime(Protocol):
    async def load(self, *, skill_id: str, task: str) -> "LoadedSkill": ...
    async def gate(self, *, skill: "LoadedSkill", task: str) -> CapabilityGate: ...
    async def plan(self, *, skill: "LoadedSkill", task: str) -> StepPlan: ...
    async def execute(self, *, plan: StepPlan, ctx: RunContext) -> "ExecutionResult": ...
    async def verify(self, *, skill: "LoadedSkill", result: "ExecutionResult",
                     max_repair: int = 2) -> "VerdictSet": ...


# ---------- 状态 ----------
@runtime_checkable
class WorkspacePort(Protocol):
    async def put(self, *, collection: str, kind: str, body: Any,
                  summary: str, scope: TenantScope) -> str: ...      # 返回 ref
    async def get(self, ref: str) -> Any: ...
    async def retrieve(self, *, query: str, scope: TenantScope,
                       budget_tokens: int) -> "ContextPackage": ...
    async def grep(self, *, pattern: str, paths: Sequence[str] = ()) -> Sequence[str]: ...


@runtime_checkable
class CheckpointStore(Protocol):
    async def save(self, ckpt: Checkpoint) -> str: ...
    async def inspect(self, task_id: TaskId) -> "LoadInspection": ...
    async def load(self, ckpt_id: str, resources: Sequence[ResourceRequirement]) -> Checkpoint: ...


# ---------- 交付与观测 ----------
@runtime_checkable
class ArtifactPort(Protocol):
    async def register(self, *, path: str, filename: str, mime: str,
                       sha256: str) -> ArtifactRef: ...
    def download_url(self, ref: ArtifactRef, *, base_url: str) -> str: ...


@runtime_checkable
class ChannelAdapter(Protocol):
    def verify(self, raw: Mapping[str, Any]) -> bool: ...            # 签名/防重放
    def normalize(self, raw: Mapping[str, Any]) -> TaskRequest: ...
    async def emit(self, *, scope: TenantScope, event: RuntimeEvent) -> None: ...
    async def final(self, *, scope: TenantScope, answer: Answer) -> None: ...


@runtime_checkable
class TraceSink(Protocol):
    def log(self, event: TraceEvent) -> None: ...
    async def flush_run(self, *, task_id: TaskId) -> Mapping[str, str]: ...
```

---

## 6. 七个标准运行时链路

### 6.1 入口 → 路由 → 受理 → SSE（第 18/25 课）

```text
平台回调
→ ChannelAdapter.verify（签名 / 5 分钟窗口 / 幂等键）
→ 指令解析（/agent xxx、/session new）──是→ 改会话状态，回执
→ 否 → IntentResolver（模型只看 AUTO_BACKENDS 候选）
→ 宿主校验 key ∈ 候选集合（否则拒绝，不 import 不创建）
→ TaskService.submit → 有界队列
      ├─ 队列满 → 503 + Retry-After（不留下等待任务）
      └─ 受理 → 202 + task_id + task_url + events_url
→ Worker 执行，阶段节点 publish 事件
→ SSE：after= 断点重放 + 15s keep-alive
→ 唯一终态：task.completed 或 task.failed
```

**不变量**：`accepted + rejected_503 = request_count`；SSE 终态唯一；客户端断开 ≠ 任务取消。

### 6.2 Skill 五阶段执行（第 14/15/16 课）

```text
load_skill        元数据索引 → 命中才读 SKILL.md → 模型挑支持资源（不按目录名猜）
capability_gate   模型抽 required/optional → host 确定性判定
                  required 缺 → blocked（禁止硬编事实）；optional 缺 → degraded
plan_dag          模型出 step-DAG → host 规整 + 边界（白名单/topic 校验）
execute_dag       拓扑序 → 收上游产物 → 按 kind 分发 → 解锁下游
verify            L1 确定性溯源（evidence_id 集合判断，不塞质量阈值）
                  L2 语义验收（按 SKILL.md 自己的 review 标准逐条判）
                  不过 → 用同一批证据修一版 → 最多 2 轮
```

**铁律**：说明书给流程、工具给事实；自然语言不是证据。

### 6.3 Action Loop / ReAct（第 06/09/13 课）

```text
loop:
  reason   模型输出 {thought, action|final, arguments}
  budget   calls >= max → grace_call（不再截断，要求用现有信息给最佳答案）
  act      ActionProvider.call（超时/异常 → ActionResult(ok=False) 回填历史）
  observe  结果写入 runtime_data，事件推 stream
  until    模型给出 final 或 预算/步数上限
```

**事件**：`tool.progress`（前后各一条，带 side_effect 与耗时）。

### 6.4 Step-DAG 分发到多 Agent（第 17 课）

```text
StepPlan → TaskDAGValidator(handlers).validate(strict_schema_version=True)
        → 拓扑序 → 分层就绪集
每节点：
  AgentSpec(command/args/kind) → launcher_available? 否 → 直接暴露失败（不静默降级）
  → ACP: initialize → authenticate(如需) → session/new → session/prompt
  → session/update* 收集文本/工具/计划；权限请求默认 reject
回收：拓扑序汇总 + 依赖齐全校验（确定性代码）
注意：上下文隔离 ≠ 沙盒隔离
```

### 6.5 沙盒执行（第 12 课）

```text
策略层：结构分级（规则，多数直通）→ 仅 MEDIUM 调本地模型语义评估
        LOW 直通 / MEDIUM 依 verdict / HIGH 升级人工 / 异常 fail-closed
执行层：prepare(workdir, limits) → run(cmd 列表, timeout) → collect → cleanup
四条红线：realpath + 前缀断言 / 永不 shell=True / 超时 + 内存 / 默认 network none
```

### 6.6 主动任务 → 审批 → 恢复（第 22 课）

```text
业务规则（日期/事件）→ 扫描脚本（cron 只唤醒，不承载长任务）
→ task_id = uuid5(source:event_id)（重复投递不产生第二张卡）
→ 执行到 request_approval → data.async_pause_for(type, payload)
→ Checkpoint.save（业务事实 + 图位置 + interrupt + 账本 + 资源要求 + 指纹）
→ 关闭 execution（原 Worker 可退出）
→ 回调（可能重复/乱序/越权）：
   verify 身份与关联 → inspect_load（指纹不符 → invalid_snapshot）
   → 新 Worker 重建资源 → async_load → continue_with
   → 同一 resume_request_id 命中账本 → 业务只写一次
→ finalize
```

### 6.7 Eval 回放 → 门禁（第 23/24 课）

```text
Trace（事实）→ run.json / events.jsonl / summary.json
→ EvalCase（20 题 × 5 切片）+ EvalRule（15 条 × 6 阶段，标 owner）
→ owner=host：只读/执行完成/真值比对/证据血缘四元组一致
→ owner=model：独立 SETTINGS + 语义裁判 → normalize（缺失/重复/非法 → unknown）
→ 五张表报告（含 SHA256、双模型名、人工复核栏）
→ Gate：allowed = (quality != fail) and (quality != unknown)
                and (cost != fail) and (cost != unknown)
           pass_rate = passed / total（unknown 留在分母）
```

---

## 7. 配置模型

```yaml
# settings.yaml —— 代码默认值 < .env < 环境变量，三层覆盖
app:
  name: aef
  env: ${ENV.AEF_ENV:-dev}
  timezone: Asia/Shanghai

model:
  default_provider: openai_compatible
  providers:
    openai_compatible:
      base_url: ${ENV.DEEPSEEK_BASE_URL}
      model: ${ENV.DEEPSEEK_DEFAULT_MODEL}
      auth: ${SECRET.DEEPSEEK_API_KEY}
    local_judge:                 # 语义风险评估只能走本地……
      base_url: http://127.0.0.1:11434/v1
      model: qwen2.5:7b
  prompts_root: ./prompts        # 外置 yaml，带 version 字段
  structured:
    max_retries: 2
    ensure_keys_default: [answer]

orchestration:
  max_rounds: 15
  max_model_calls: 12
  max_tool_calls: 30
  grace_call: true
  subflow_concurrency: 3

state:
  workspace_root: ./workspace
  checkpoint_backend: sqlite     # 框架不绑定后端，只要求 CheckpointStore
  session:
    auto_resize: false           # 显式 async_resize，避免隐式裁剪
    max_length: 500

actions:
  registry: builtin
  mcp:
    servers:
      - name: amap
        transport: stdio
        command: [npx, -y, "@amap/mcp"]
        auth: ${SECRET.AMAP_API_KEY}
  sandbox:
    default: docker
    docker: { mem_limit: 256m, network: none, read_only_mount: true }
    risk:
      evaluator: local_judge
      fail_closed: true

channels:
  http: { host: 0.0.0.0, port: 8000, sse_keepalive_s: 15 }
  wecom: { bot_id: ${SECRET.WECOM_BOT_ID}, secret: ${SECRET.WECOM_BOT_SECRET},
           flush_interval_s: 0.25, flush_chars: 32, idle_timeout_s: 90 }
  slack: { signing_secret: ${SECRET.SLACK_SIGNING_SECRET}, ack_deadline_s: 3 }

delivery:
  artifact_base_url: ${ENV.PUBLIC_BASE_URL}   # 必须客户端可达，不能是 127.0.0.1
  max_upload_mb: 20
  chart: { max_charts: 3, max_categories: 12, max_series: 4 }

observe:
  trace:
    string_limit: 2000
    container_limit: 50
    depth_limit: 8
    redact: [authorization, api_key, chain_of_thought]
    framework_events_whitelist: true

evaluate:
  cases_path: ./eval_cases/cases.xlsx
  rules_path: ./eval/rules.yaml
  judge: { provider: openai_compatible, temperature: 0 }
  gate: { allow_unknown: false, min_pass_rate: 0.0 }

governance:
  queue_capacity: 16
  worker_count: 4
  auto_backends: [search, question, documents]   # codex 永不入列
  rate_limit_per_tenant: 60/min
```

**密钥纪律**：`${SECRET.*}` 只能来自环境/Secret Manager；`.env` 进 `.gitignore`，`.env.example` 进 git；key 进过 git 历史即吊销并重写历史。

---

## 8. 错误模型与不变量

### 8.1 错误码

| 码 | 语义 | HTTP | 是否留下任务 | 客户端动作 |
|---|---|---|---|---|
| `AEF-4001` | 输入不合法（Pydantic） | 422 | 否 | 修正后重试 |
| `AEF-4010` | 未认证 / 签名失败 | 401 | 否 | 重新鉴权 |
| `AEF-4030` | 越权（scope / key 不在候选 / 文件名穿越） | 403 | 否 | 不要重试 |
| `AEF-4040` | 资源不存在（任务/产物） | 404 | 否 | 检查 ID |
| `AEF-4090` | 幂等冲突（同 ID 不同 payload） | 409 | 否 | 换幂等键 |
| `AEF-4290` | 背压（队列满） | 503 + `Retry-After` | **否** | 退避重试 |
| `AEF-5000` | 内部错误 | 500 | 已受理→`task.failed` | 上报 trace_ref |
| `AEF-5010` | 上游模型超时/限流 | 503 | 已受理→`task.failed` | 退避或降级模型 |
| `AEF-5020` | 能力缺失（required） | — | 任务内 `blocked` | 补充能力或换 Skill |
| `AEF-5030` | 计划非法（环/未知 handler/越界） | — | fail-closed | 修计划 |
| `AEF-5040` | 快照失效（指纹不符） | — | 拒绝恢复 | 重新发起 |
| `AEF-5050` | 验收不通过（可修复） | — | `partial` 或修复轮 | 看修复建议 |

### 8.2 必须成立的不变量

| # | 不变量 | 断言点 |
|---|---|---|
| I1 | `accepted + rejected_503 = request_count` | 压测报告 |
| I2 | `sse_completed = accepted` | 压测报告 |
| I3 | `observed_peak_workers <= worker_count` | Worker 池 |
| I4 | 终态唯一（completed 或 failed） | 事件仓库 |
| I5 | 每个 claim 的 `evidence_ids` 非空且真实存在 | 验收 |
| I6 | 路由返回的 key ∈ offered 集合 | Router |
| I7 | Skill binding 数 == 1 且 revision_ref 可回查 | document_skills |
| I8 | 产物 sha256 == 登记 sha256，路径在 root 内 | ArtifactStore |
| I9 | 队列满时不留等待任务记录 | TaskService |
| I10 | 恢复前资源必须齐全（`ready == true`） | CheckpointStore.inspect |
| I11 | 同一 `resume_request_id` 业务副作用只发生一次 | resume ledger |
| I12 | `unknown` 计入分母，且门禁不放行 | gate |
| I13 | Trace 不含密钥/鉴权头/思维过程 | TraceLog.bounded |
| I14 | 模型从未持有文件权限（只有 Action 能写） | ActionRuntime |
| I15 | 每次运行都有 trace_ref 与 data_snapshot_id | RunContext |

---

## 9. 可观测与评测规范

### 9.1 事件命名（唯一清单）

```text
生命周期   run.created | run.completed | run.failed
任务       task.submitted | task.accepted | task.completed | task.failed
阶段       stage.started | stage.completed
证据       evidence.ready
答案       answer.ready
图表       chart.ready
产物       artifact.ready
模型/工具  message.delta | tool.progress | thinking.delta
控制面     route.selected | session.changed | queue.rejected
```

规则：**只记录对象状态变化点**；事件带 `sequence`；`after=` 可重放；终态唯一；不得把完整答案切碎伪造流式。

### 9.2 Trace 四层与白名单

| 层级 | 记什么 | 不记什么 |
|---|---|---|
| task | 任务身份、终态、耗时 | — |
| stage | 阶段起止、输入摘要、输出 ref | 循环变量 |
| operation | 一次模型/工具/SQL 调用 | 逐行日志 |
| attempt | 重试与修复轮次 | 原始 Prompt |

白名单订阅 15 类框架事件（execution / chunk / model.*）；内部 signal、delta、原始 Prompt 不入库。有界化：字符串 2000 字符、容器 50 项、递归 8 层。

### 9.3 Eval 规则分布（示例基线）

| 阶段 | 规则数 | owner |
|---|---|---|
| rewrite | 2 | host + model |
| sql_generate | 2 | host + model |
| sql_execute | 2 | host |
| normalize | 2 | host + model |
| final | 3 | model |
| end_to_end | 4 | host + model |

排序改进优先级：**P0 rewrite → P1 sql_generate / final → 观察 sql_execute / normalize**；依据 = 通过率 + 首个偏离位置 + 对下游影响。

---

## 10. 测试策略

| 层级 | 类型 | 断言什么 | 对应课 |
|---|---|---|---|
| L1 | 契约测试 | 请求/响应/错误码三件套；404 构造（非法 ID、越权文件名、不存在产物） | 05、25 |
| L2 | 路由测试 | 只用 offered 集合；codex 必须显式；`/agent auto` 恢复 | 25 |
| L3 | 编排测试 | 分支三路径、`when(and)` 汇聚、`emit=False` 不误触发、子流程 return | 04、08 |
| L4 | 能力测试 | 工具失败回填、MCP 名称发现、沙盒四红线（逃逸/注入/超时/网络） | 06、10、12 |
| L5 | Skill 测试 | required 缺→blocked；证据缺失→fail；xlsx 非特化验证 | 16 |
| L6 | 状态测试 | Session 归属隔离、窗口不剪全量、记忆 scope 由代码绑定 | 20、21 |
| L7 | 恢复测试 | 指纹不符、缺资源、回调重放、时钟边界（18 用例基线） | 22 |
| L8 | 回放测试 | 同一 run 三份产物 → 同一结论 | 23、24 |
| L9 | 压测 | 三不变量 + 四轮单变量 + p50/p95 | 25 |
| L10 | 验收 | 44 项清单（见附录 C） | 25 |

**测试替身规范**：所有外部依赖（模型、MCP、IM、时钟、沙盒）都必须是可注入端口；测试默认不联网、不调真模型；AI 裁判的结果要能被打桩（`ScriptedProtocolRequester` 一类）。

---

## 11. 部署与运行

**进程模型**：

```text
[aef-api]      无状态，N 副本，只做鉴权/路由/受理/SSE
[aef-worker]   有状态（内存队列），副本数 = worker_count，队列可有界
[aef-scheduler] cron/K8s CronJob，只扫描并投递任务
[aef-eval]     离线任务，回放 + 报告 + 门禁
```

| 关注点 | 做法 |
|---|---|
| 背压 | 有界队列 + 503 + `Retry-After`；不要无限 202 |
| 幂等 | 平台 message id 作幂等键；任务 id 用 uuid5 |
| 断线 | SSE `after=` 重放 + 状态接口取快照 |
| 恢复 | Checkpoint 存外部存储；新 Worker 重建资源后 `async_load` |
| 多租户 | `TenantScope` 贯穿 Workspace/Session/Memory/Trace；查询必带 scope 过滤 |
| 密钥 | Secret Manager 注入；启动期 fail-fast |
| 网络 | 沙盒默认 `none`；评估器限定本机 |
| 产物 | 公开副本进 ArtifactStore；`artifact_base_url` 必须客户端可达 |
| 观测 | 每次运行落 trace_ref；告警看 503 率、失败率、首个失败阶段 |

**容量换算**：`worker_count` 决定并发执行上限，`queue_capacity` 决定等待上限；整轮受理量不固定等于 `workers + queue_capacity`（Worker 持续取走任务），所以不要用静态加法预测。

---

## 12. 功能点覆盖矩阵（25 课 → 框架落点）

> 每一行都是课内出现过的具体功能点。"落点"是框架里的模块，"约束"是该功能不可丢的关键。

### 12.1 架构与配置（01、02、05）

| ID | 功能点 | 来源 | 落点 / 约束 |
|---|---|---|---|
| F-01 | 控制面 / 执行面 / 状态层 / 治理层坐标 | 01 | 第 2 节分层图；新增模块必须归层 |
| F-02 | 交互-行为-数据三层重写 | 01 | L1 / L3 / L5 |
| F-03 | 模型是"不完全可预测计算单元" | 01 | 所有外部可见行为都要有确定性校验 |
| F-04 | 环境自检（命令存在 + 版本 + 焦点检查） | 02 | `app/bootstrap.py` 自检；`[OK]/[MISSING]/[WARN]` |
| F-05 | 协议形状转换（Responses/Messages/Chat） | 02 | `model.gateway` provider 适配；不要混用端口 |
| F-06 | 本地 Ollama 兜底 | 02 | provider 配置；embedding 与对话分开 |
| F-07 | DevTools/ObservationBridge 观测 | 02、03 | `observe` 可选桥接 |
| F-08 | 服务化 = 接口化约束 | 05 | 每个能力先写 Request/Response/Error |
| F-09 | 分层"不该做什么" | 05 | 接入层不调模型、业务层不感知 HTTP |
| F-10 | 配置三层覆盖 + 密钥纪律 | 05 | `config.settings` / `secrets` |
| F-11 | Prompt 外置 + 版本号 | 05 | `model.prompts`；换措辞不动代码 |
| F-12 | `/health` 不碰业务、`/v1` 前缀、4xx/5xx 语义 | 05、08 | `channels.http_api` |

### 12.2 编排（04、06、07、08、13、16、22）

| ID | 功能点 | 来源 | 落点 / 约束 |
|---|---|---|---|
| F-13 | Flow/Chunk/EventData/Execution 四对象 | 04 | `orchestration.flow` |
| F-14 | `data.value` 管道 vs `runtime_data` 黑板 | 04 | 二者语义不可混用 |
| F-15 | `to` / `when` / `and-or` 汇聚 | 04 | 汇聚读 `{"runtime_data": {...}}` |
| F-16 | `for_each` / `batch` 并发 | 04、07 | 并发上限可配；只按 return 收集 |
| F-17 | `side_branch` 非阻断副作用 | 04 | 副作用不影响主链 |
| F-18 | 循环（emit_nowait 自触发） | 04、06 | 循环内 `emit=False` 防误入汇聚 |
| F-19 | 阶段级流式（`put_into_stream`） | 04、13 | `orchestration.flow.stream` |
| F-20 | 字段级流式（instant） | 13 | `model.instant`；`final()` 兜底 |
| F-21 | 生命周期（auto_close / pending_interrupts） | 04、22 | `create_execution(auto_close=False)` |
| F-22 | 状态序列化（save/load） | 04、22 | 只序列化可 JSON 的值 |
| F-23 | 人工介入（pause_for / continue_with） | 04、08、22 | 生产禁用 `input()` |
| F-24 | 运行时资源注入（flow / start / execution 三级） | 04 | 稳定依赖挂 flow，请求级挂 start |
| F-25 | 子流程（capture/write_back/concurrency） | 04、08 | 子流程状态隔离，末 chunk 必须 return |
| F-26 | 流程可视化（Mermaid/JSON/YAML/Blueprint） | 04 | 导出不含函数体，需重注册 chunk |
| F-27 | ReAct 四节点 + 工具 schema 三字段 | 06 | `actions.spec`；description 是选对率主变量 |
| F-28 | 原生 FC 不可用时的结构化替代 | 06 | 用 `.output()` + 信号路由复现 |
| F-29 | 多工具并行 + 异常回填 `{"error"}` | 06、13 | `ActionResult(ok=False)` 必须进历史 |
| F-30 | 步数预算 + Grace Call | 06、13 | `Budget.grace_call`；禁止硬截断 |
| F-31 | 工具调用审计（tool_logs） | 06 | Trace operation 层 |
| F-32 | 路由 + 置信度语义等级 | 07 | `RouteDecision.confidence` |
| F-33 | To-Do List + depends_on 并发 | 07 | 列表 → DAG 的前身 |
| F-34 | Plan 模式（Assess/Clarify/MakePlan） | 07、08 | 只出计划不执行；`max_rounds` 防无限问 |
| F-35 | Confirm 模式（risk_level + reversible 三档） | 07 | `policy.approval` |
| F-36 | Reflection（issues 给人 / suggestions 给模型） | 07、08 | 修复轮上限 |
| F-37 | 子流程组装 + 动态任务模板 | 08 | `orchestration.subflow` |
| F-38 | 声明式依赖 `when(and)` 优于显式调度 | 08 | 计划静态校验 `validate_plan` |
| F-39 | FastAPI 服务化 + Pydantic 契约 + 验收脚本 | 08 | `channels.http_api` + `verify_api` |
| F-40 | 主动任务 + 三生命周期分离 | 22 | `app.scheduler` / `state.checkpoint` |
| F-41 | uuid5 稳定任务 ID | 22 | 重复投递不产生第二张卡 |
| F-42 | Checkpoint 存/不存清单 | 22 | 见 4.6；`dump_json`/`validate_json` 成对 |
| F-43 | 资源声明 + 新 Worker 重建 + inspect_load | 22 | `ResourceRequirement.fail_closed` |
| F-44 | resume 账本去重 + 业务幂等 | 22 | I11 |
| F-45 | 宿主时钟权威（回调自报时间无效） | 22 | expiry 用 `>` |

### 12.3 能力：Action / MCP / 沙盒（09、10、11、12）

| ID | 功能点 | 来源 | 落点 / 约束 |
|---|---|---|---|
| F-46 | 工具注册中心（id/desc/schema/func/side_effect） | 09 | `actions.registry` |
| F-47 | 注册与激活分离（按请求注入子集） | 09、15 | `use_actions(subset)` |
| F-48 | PlanHandler / ExecutionHandler 可替换 | 09 | `actions.handlers` |
| F-49 | 四种组合（模型/规则 × 真实/mock） | 09 | 测试替身基础 |
| F-50 | 执行层归一化（函数/HTTP/MCP/沙盒） | 09 | 规划层只认 ActionSpec |
| F-51 | MCP 三角色（Server/Client/Host） | 10 | `actions.mcp`；Host = 我们的 Runtime |
| F-52 | Tools/Resources/Prompts 三类能力 | 10 | 主力是 Tools，不要假设都有 |
| F-53 | 鉴权透传（stdio env / HTTP header） | 10 | 敏感头需显式 include |
| F-54 | 传输方式 = 运行位置（stdio / Streamable HTTP） | 10 | 只换传输不改业务 |
| F-55 | 语言无关（Python/Go 同一契约） | 10 | 契约是协议不是 SDK |
| F-56 | 批量注册（list_tools → registry） | 11 | executor 内收敛 MCP 细节 |
| F-57 | 按身份裁剪可见工具集 | 11 | 不裁剪 = 模型空转 |
| F-58 | 结果后置脱敏 | 11 | 进上下文前完成 |
| F-59 | 审计分工（Server 记访问 / Host 记决策） | 11 | Trace + 审计日志 |
| F-60 | 沙盒泛称与"subprocess ≠ 沙盒" | 12 | `actions.sandbox` |
| F-61 | 三路线同接口（自建/Docker/e2b） | 12 | `prepare/run/collect/cleanup` |
| F-62 | 四决策（realpath+前缀、白名单、timeout、Context Manager） | 12 | local 实现 |
| F-63 | 结构分级 + 本地模型语义评估 | 12 | `policy.risk`；仅 MEDIUM 调模型 |
| F-64 | 评估器不越信任边界 | 12 | base_url 固定本机 |
| F-65 | Skills 不能作为第四种执行类型 | 12 | Skill 是资产层，不是执行器 |

### 12.4 Skills（14、15、16）

| ID | 功能点 | 来源 | 落点 / 约束 |
|---|---|---|---|
| F-66 | 标准 Skill 结构（SKILL.md + frontmatter） | 14 | `skills.package`；name 与目录同名 |
| F-67 | 渐进式披露（元数据/正文/资源） | 14、16 | `skills.loader`；正文 ≤500 行 |
| F-68 | description 当广告位（第三人称 + 触发词） | 14 | 用真实用户话术自测 |
| F-69 | 按自由度给指引（高/中/低） | 14 | 决定正文写法 |
| F-70 | 按用法归类（非按业务） | 14 | 目录组织 |
| F-71 | 脚本纪律（运行不读入、自处理错误、不碰沙盒 API） | 14 | 运行时负责隔离/超时/权限 |
| F-72 | 风险评级给可数阈值 | 14 | 否则模型各判各的 |
| F-73 | 装载决策卡（只读 frontmatter + keywords） | 15 | `skills.selector` |
| F-74 | required / model_decision 两模式 | 15 | `SkillBinding` 数量校验 |
| F-75 | 来源闸（trust gate，纯策略） | 15 | `policy.trust`；记 `trust_level_blocked` |
| F-76 | 规划成 DAG（根/汇聚/跨层并发/查环） | 15 | `skills.planner` + Kahn 校验 |
| F-77 | 节点四字段 + 两级路由（kind / binding） | 15 | `PlanNode` |
| F-78 | 规划器 = 出图 + 校验 + 带错重试 | 15 | `plan_with_retry(3)` |
| F-79 | TaskDAG 校验/编译（只编译不执行） | 15、16 | `TaskDAGResolver/Validator` |
| F-80 | 五阶段执行链 | 16 | `skills.executor` |
| F-81 | 能力门控 ready/degraded/blocked | 16 | 缺必需即停，禁止硬编事实 |
| F-82 | 执行器四步（拓扑/收产物/分发/解锁） | 16 | 生产交 TaskDAG，不手搓调度器 |
| F-83 | 两层验收（确定性溯源 + 语义验收） | 16 | `skills.verifier` |
| F-84 | 修复轮（同一批证据，最多 2 轮） | 16 | 反馈不达标点 |
| F-85 | 非特化验证（换真实 xlsx Skill） | 16 | 不写死资源清单，模型自选 |
| F-86 | 自进化 Skill（候选 → 人工评审 → 写回） | 16、21 | `MemoryRecord.status=pending` |

### 12.5 状态：Workspace / Session / Memory（19、20、21）

| ID | 功能点 | 来源 | 落点 / 约束 |
|---|---|---|---|
| F-87 | 三层责任（内容面/控制面/召回面） | 19 | `state.workspace` |
| F-88 | Record vs File 两条路径 | 19 | 同源材料可双写 |
| F-89 | state 只留 ref + 摘要 | 19 | 正文外置 |
| F-90 | 三档披露（catalog/snippet/readback） | 19 | 与 Skills 同构 |
| F-91 | grep / retrieve / ContextPackage | 19 | 先 scope → 候选 → 过滤 → 排序 → 预算 |
| F-92 | 生命周期（分类/引用/瘦身/召回/披露） | 19 | 不只是读写 |
| F-93 | Session 三职责 + 全量 vs 窗口 | 20 | `state.session` |
| F-94 | analysis / resize handler 两段 | 20 | `async_resize` 才是触发点 |
| F-95 | 策略插件化（滑动/角色/摘要/证据保留…） | 20 | 按业务注册 |
| F-96 | 归属维度（tenant/user/channel/thread/session） | 20 | `TenantScope` |
| F-97 | 快照显式持久化（不自动） | 20 | `to_serializable_session_data` |
| F-98 | 三层记忆（session/task/namespace） | 21 | `state.memory`；namespace 门槛最高 |
| F-99 | 各层压缩目标不同 | 21 | session 留约束、task 留 facts+ref |
| F-100 | scope 由代码绑定，模型不可改写 | 21 | 安全边界 |
| F-101 | embedding 写入/召回 + 预算截断 | 21 | 只带正文与分数，不带向量 |
| F-102 | 规则先占预算（must_follow） | 21 | 规则优先于证据 |
| F-103 | 三档升格裁决 + 遗忘策略 | 21 | tombstone/supersedes/expires_on |

### 12.6 交付：流式与 IM（18、25）

| ID | 功能点 | 来源 | 落点 / 约束 |
|---|---|---|---|
| F-104 | 双契约（平台收发 / Runtime 事件） | 18 | 核心不 import 任何 IM SDK |
| F-105 | 累计快照 + 合并节流 | 18 | 可少发中间帧，不可丢 final |
| F-106 | 企微 `reply_stream` 帧语义 | 18 | 中间 `finish=False`、末帧 `True` |
| F-107 | 四层架构（IM/适配/路由/核心） | 18 | 换平台只动适配层 |
| F-108 | `/agent` 与 `/session` 两个控制面 | 18、25 | 会话不被动重置 |
| F-109 | 幂等键用平台 message id | 18 | 不用文本哈希 |
| F-110 | 长连接重连 / 保最新快照 | 18 | 背压时丢过期帧 |
| F-111 | 失败必给可理解消息并明确 final | 18 | 异常也要收口 |
| F-112 | Slack：3s ACK + HMAC 5min + stream API | 18 | 失败降级 postMessage |
| F-113 | 统一路由（AUTO_BACKENDS / 宿主 key 校验） | 25 | codex 仅显式 |
| F-114 | 202 + 快照 + 可重放 SSE 三件套 | 25 | 三接口不合并 |
| F-115 | 图表契约（EvidenceBlock → ChartSpec） | 25 | 后端说"画什么"，客户端决定"怎么画" |
| F-116 | 文件两层分离（TaskWorkspace → ArtifactStore） | 25 | 先可信文件，再按客户端投影 |
| F-117 | 素材上传 init/chunk/finish | 25 | 20MB、失败重试、地址可达 |
| F-118 | 压测五参数三组 + 三不变量 | 25 | 一次只改一类变量 |
| F-119 | 44 项上线验收清单 | 25 | 附录 C |

### 12.7 质量：Trace / Eval / 门禁（23、24）

| ID | 功能点 | 来源 | 落点 / 约束 |
|---|---|---|---|
| F-120 | 交付物三层分离（answer/claims/evidence） | 23 | `Answer` 契约 |
| F-121 | 两类来源 + 四观察层级 | 23 | 同一 task_id 投影，不是四套日志 |
| F-122 | 只记状态变化点 + 白名单 | 23 | 15 类框架事件 |
| F-123 | 有界化 + 脱敏 | 23 | 2000/50/8；密钥禁止入库 |
| F-124 | 业务事实归数据库，Trace 只存引用 | 23 | `data_snapshot_id` / `result_ref` |
| F-125 | Catalog 确定性生产（不靠 Prompt 猜） | 23 | `utils.catalog` |
| F-126 | SQL 两层预检 + 只读执行 | 23 | 正则 + `query_only` + `EXPLAIN` |
| F-127 | 三态结果（completed/partial/failed） | 23 | 任一子任务失败即 partial |
| F-128 | 三份稳定产物（run/events/summary） | 23、24 | 回放入口 |
| F-129 | 测试集与规则分离 | 24 | `evaluate.cases` |
| F-130 | 规则标 owner（host/model） | 24 | 确定性归 host |
| F-131 | 真值查询 + 容差 + 关键列 | 24 | 不进被测上下文 |
| F-132 | AI 裁判 + normalize（缺失=unknown） | 24 | 独立 SETTINGS，温度 0 |
| F-133 | 人工复核覆盖 AI-pass | 24 | 报告留栏 |
| F-134 | 分段调优 + 优先级排序 | 24 | P0/P1 + 首个偏离位置 |
| F-135 | 门禁公式（unknown 不放行） | 24 | `evaluate.gate` |
| F-136 | 三轮独立运行才谈稳定性 | 24 | 换 trial_id 重读目录不算 |

### 12.8 多 Agent 与治理（17、25）

| ID | 功能点 | 来源 | 落点 / 约束 |
|---|---|---|---|
| F-137 | ACP 会话协议（init/auth/new/prompt/update/cancel） | 17 | `orchestration.multi_agent` |
| F-138 | `stop_reason` 只表示轮次结束 | 17 | 不等于业务验收 |
| F-139 | AgentSpec 执行矩阵 + launcher 检查 | 17 | 默认不连，失败暴露 |
| F-140 | DAG 分发 + 确定性回收 | 17 | 拓扑序 + 依赖齐全 |
| F-141 | Adapter 模式（业务模块协议无关） | 17 | 字符串转发不算完整接入 |
| F-142 | 权限请求默认拒绝 | 17 | 副作用默认 false |
| F-143 | 上下文隔离 ≠ 沙盒隔离 | 17 | 共享工作目录/环境变量 |
| F-144 | 有界队列 + Worker 池 + 背压 | 25 | 503 而非无限 202 |
| F-145 | 租户限流与配额 | 25 | `governance.rate_limit_per_tenant` |

**统计**：145 个功能点，覆盖 25 课全部内容。任何一个功能点在框架里都有明确落点，没有"讲了但没地方放"的悬空项。

---

## 13. 落地路线图（每阶段都可独立验收）

| 里程碑 | 范围 | 交付物 | 验收标准 |
|---|---|---|---|
| **M0 骨架** | core/config/model | 契约、配置三层、ModelGateway | 一次结构化请求成功；配置错误启动即失败 |
| **M1 单任务** | orchestration.flow + channels.http | 两步流程 + `/health` + `/run` | 三条分支用例通过；契约测试绿 |
| **M2 行动** | actions + sandbox + policy.risk | ActionRegistry、四决策沙盒 | 逃逸/注入/超时/网络四红线全拦 |
| **M3 资产** | skills 全链路 | 五阶段执行 + 两层验收 | travel-planner 跑通；换 xlsx 不特化也通过 |
| **M4 状态** | workspace/session/memory/checkpoint | 三层状态 + 恢复 | 18 个恢复用例通过；串话测试通过 |
| **M5 交付** | channels.wecom/slack + delivery | SSE/IM/产物/图表 | 44 项验收通过；断线重放正确 |
| **M6 质量** | observe + evaluate + gate | Trace 四层 + Eval + 门禁 | 回放可复现；门禁在 unknown 时拒绝 |
| **M7 集成** | app.composition | 完整服务 + 压测 | 三不变量成立；四轮单变量报告完整 |

**推进纪律**：M0–M6 每阶段只加一层；不允许"先把所有层搭起来再联调"（这就是 25 课 v1→v5 的反面）。

---

## 14. 反模式（课程里反复出现、必须避免）

1. **把 Skill 当工具**：Skill 是多阶段行为指引，不是一次函数调用；也不该被强制成 required 来"保证执行"。
2. **用关键词表代替意图模型**：`AUTO_BACKENDS` 是给模型读的说明，不是本地字符串匹配规则。
3. **把完整答案切碎伪装流式**：要 token 级流，源头必须是最终模型请求的 instant。
4. **无限 202**：没有有界队列就没有背压，最终一定是内存里堆满等待任务。
5. **模型伪造身份**：轮到的 key 不在候选集合、Skill binding 数不为 1、产物路径越界，都必须拒绝。
6. **让模型决定权限**：`required` 能力缺失时"编一个事实"是最危险的降级；必须 blocked。
7. **在 `/health` 里调模型**：探活会被超时误杀，触发级联重启。
8. **`input()` 做人工审批**：阻塞事件循环；必须 `async_pause_for` + 回调。
9. **把 `model_dump(mode="json")` 直接喂给 `model_validate`**：strict 模式下 datetime 已是字符串；dump_json / validate_json 成对。
10. **只换 trial_id 重读同一目录当"多轮评估"**：通过率必须来自独立运行。
11. **门禁把 unknown 当 pass**：未知就是未知，不放行。
12. **一次改五个参数做压测**：结论不可解释，也复现不了。

---

## 附录 A：框架概念 ↔ Agently 参考实现对照

> 名称来自课内可运行代码；Agently 版本升级后需按依赖锁定版本复核。

| 框架概念 | Agently 调用面 | 出处 |
|---|---|---|
| 模型请求 | `agent.input(...).info(...).instruct(...).output(schema)` | 03、05 |
| 结构化输出 | `.start(ensure_keys=..., max_retries=2)` | 03 |
| 字段级流式 | `get_async_generator(type="instant")` / `async_get_data()` | 13 |
| 编排 | `TriggerFlow()` + `.to()/.when()/.for_each()/.to_sub_flow()` | 04 |
| 运行时数据 | `TriggerFlowRuntimeData`：`async_set_state` / `async_emit` / `async_pause_for` / `async_put_into_stream` | 04、22 |
| 执行与恢复 | `flow.create_execution(auto_close=False)`、`execution.save()/load()`、`continue_with()` | 04、22 |
| Action 注册 | `@agent.action_func`、`agent.action.register_action(...)` | 09 |
| Action 激活 | `agent.use_actions([...])` | 09 |
| Plan/Exec 替换 | `register_action_planning_handler` / `register_action_execution_handler` | 09 |
| 内置能力 | `from agently.builtins.actions import Browse, Search` | 13、18 |
| MCP 接入 | `ClientSession` + `list_tools` + `call_tool`（executor 内收敛） | 10、11 |
| Skill 安装 | `SkillLibrary(root).install(...)` → 不可变 revision | 25 |
| Skill 选择 | `use_skills(..., mode="model_decision" / "required")` | 15、25 |
| Skill 回连 | `binding.revision_ref` → `SkillLibrary.resolve(...)` | 25 |
| TaskDAG | `TaskDAGResolver(handlers)` + `TaskDAGValidator(...).validate(strict_schema_version=True)` | 15、16 |
| 动态任务 | `Agently.create_dynamic_task(target=..., plan=..., handlers=...)` | 16 |
| Workspace | `agent.use_workspace(path)`、`workspace.put/get_data/retrieve/grep` | 19 |
| Session | `agent.activated_session`、`register_analysis_handler` / `register_resize_handler`、`async_resize()` | 20 |
| 记忆 | `use_memory(mode="AgentlyMemory")`、`memory.workspace` | 20、21 |
| 任务工作区 | `TaskWorkspace.materialize_file(...)` → path/bytes/SHA-256 | 25 |
| 观测 | `ObservationBridge(app_id=..., group_id=...)`（`agently_devtools`） | 02、03 |

---

## 附录 B：TriggerFlow API 速查

```python
flow = TriggerFlow(name="demo")
flow.to(chunk_a).to(chunk_b)                       # 顺序；return → 下一步 data.value
flow.when({"runtime_data": ["a", "b"]}, mode="and").to(join)
flow.batch([c1, c2]).to(join)                      # 命名并行
flow.for_each(worker, concurrency=3).to(join)      # 列表并发
flow.side_branch(fn)                               # 非阻断副作用
flow.to_sub_flow(sub, concurrency=2)               # 子流程
flow.end()                                         # deprecated → 改用 async_set_state

data.async_set_state(x, emit=False)                # 黑板写入；emit 控制是否触发
data.async_emit_nowait("Signal", payload)          # 自定义信号
data.async_pause_for("approval", payload)          # 等待人工
data.async_put_into_stream(item)                   # 阶段流式

execution = flow.create_execution(auto_close=False)
await execution.async_start(input=...)
saved = execution.save()                           # dict，自己存
await execution.async_load(saved)
await execution.async_continue_with(interrupt_id, decision)
async for ev in flow.get_async_runtime_stream(input): ...
```

---

## 附录 C：上线验收清单（44 项，分组可直接勾选）

**A 消息路由（6）**
1. 明确指令 `/agent question` 固定当前会话后端
2. `/agent auto` 恢复自动模式
3. 自动模式只返回 offered 集合内的 key
4. codex 不出现在自动候选
5. 未知 key 被拒绝且不可 import
6. 会话状态按 session 隔离，互不串台

**B 任务受理（7）**
7. `POST /v1/tasks` 返回 202 + task_id + 两个 URL
8. 队列满返回 503 + `Retry-After`，且不留下任务记录
9. 同幂等键重复提交不产生第二个任务
10. 非法 JSON / 缺字段返回 422
11. `GET /v1/tasks/{id}` 返回完整快照
12. 非法 ID 返回 404
13. 越权访问他人任务返回 403

**C SSE 过程（7）**
14. 事件按 sequence 递增
15. `after=` 可从断点重放
16. 15s 无事件发 keep-alive
17. `task.completed` / `task.failed` 唯一
18. 客户端断开不取消任务
19. 重连后能补齐缺失事件
20. 事件 data 不含密钥/思维过程

**D Web/IM 展示（7）**
21. Web 页面能渲染答案、证据、图表
22. 图表 = ChartSpec 投影，不绑定前端库
23. 企业微信收到累计文本且末帧 final
24. 文件以原生 file 气泡交付（不暴露本机地址）
25. 上传失败有明确错误
26. 产物下载需鉴权且文件名清洗
27. 越权文件名（`../`）返回 403

**E 并发与背压（7）**
28. `accepted + rejected_503 = request_count`
29. `sse_completed = accepted`
30. `observed_peak_workers <= worker_count`
31. 基线轮全绿
32. 并发轮延迟上升可解释
33. 队列轮 503 起点可复现
34. 报告落盘（含 p50/p95）

**F 恢复与幂等（5）**
35. 暂停后快照可读
36. 指纹不符拒绝恢复
37. 缺资源 `ready=false`
38. 回调重放业务只写一次
39. 过期回调被拒（宿主时钟）

**G 运行配置（5）**
40. 配置错误启动即失败
41. 密钥仅来自环境/Secret Manager
42. `/health` 不依赖业务模块
43. `/ready` 反映真实依赖
44. 回滚演练可用旧版本快照

---

## 附录 D：术语表

| 术语 | 含义 |
|---|---|
| Chunk | 流程里的一个执行单元，return 即触发下游 |
| Flow / Execution | 流程定义 / 一次执行实例（可多次 start，互不干扰） |
| runtime_data / state | 本次执行的黑板，跨步骤读写 |
| ActionSpec | 工具的声明：名称、描述、schema、副作用级别 |
| SkillRevision | Skill 安装后的不可变版本，模型只能引用不能伪造 |
| CapabilityGate | 能力门控结果：ready / degraded / blocked |
| Step-DAG | 任务执行计划图，节点有 kind 与 binding |
| EvidenceBlock | 一次取证的完整事实包（含 query_id / result_ref / 快照） |
| Claim | 结论的最小单元，必须挂 evidence_ids |
| ChartSpec | 图表契约：类别、系列、单位、证据引用 |
| Artifact | 产物：不透明 ID + 文件名 + SHA-256 + 下载路径 |
| Trace | 运行事实记录（只记事实，不下判断） |
| Gate | 上线门禁：fail 与 unknown 都不放行 |
| Checkpoint | 可恢复快照：业务事实 + 图位置 + 账本 + 资源要求 |
| Resume Ledger | 恢复去重账本，保证副作用只发生一次 |
| Backpressure | 消费者无容量时的显式拒绝（503） |
| Grace Call | 预算耗尽后允许一次"用现有信息给最佳答案" |

---

*本文所有 Agently API、事件名、字段名、阈值与不变量均取自 `lessons` 目录内的讲义与可运行代码；框架分层、契约与接口为在其之上的归纳设计。若 Agently 升级导致 API 变化，只需改 `app/composition.py` 的适配层，各层契约保持不变。*
