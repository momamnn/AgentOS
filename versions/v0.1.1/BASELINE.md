# v0.1.1 基线

> 状态：首个基线，未发布（`x = 0`）
> 日期：2026-12-05
> 版本：`0.1.1`
> Git：工作区基线；首次提交后打 tag `v0.1.1`
> Python：`>=3.11`（本机验证 `3.13.9`）
> 测试基线：362 个测试方法（原有 360 + 版本一致性 2）

本文件描述 `v0.1.1` 这个快照的架构、功能、流程、数据、配置、测试与已知边界。文件级明细见 [`INVENTORY.md`](INVENTORY.md)，机器可读计数见 [`manifest.json`](manifest.json)。

## 1. 版本与校验

| 项 | 值 |
| --- | --- |
| 版本号 | `0.1.1` |
| z 口径 | 等于 git 总提交数；首个基线为 1 |
| 发布状态 | 未发布；`x` 保持 `0` |
| 版本来源 | `code/backend/pyproject.toml` 的 `[project].version` |
| 运行时版本 | `purchase_os.__version__` |
| 健康检查 | `GET /api/health` 返回 `status` 与 `version` |
| Git tag | `v0.1.1`（首次提交后创建） |
| 基线范围 | `D:\GitProject\AgentOS` 整个工作区：`code/`、`rules/`、`文档/`、`versions/` |
| 测试 | 362 个测试方法；Ran 362 tests — OK (skipped=1)，退出码 0 |
| 运行数据 | `code/var/` 已重置为空；基线不包含运行数据 |

版本规则见 [`versions/README.md`](../README.md)：`x` 未发布为 0；`y` 功能增加 +1；`z` 等于 git 总提交数，首个基线提交为 1。

## 2. 项目定位与边界

这是一个**采购申请、设备工单和采购意向助手整合在一起的智能体工程参考实现**，采用模块化单体架构。

它同时包含：

```text
固定业务流程（采购、工单）
队列和后台 worker
HTTP 接口与登录
助手计划与只读 ReAct
工具注册中心与 MCP
模型网关与模型路由
OPA 策略与人工审批
任务库、快照恢复、幂等
长期记忆与上下文预算
观测、审计、指标
容器、出口代理、seccomp/AppArmor
```

它不是：

```text
单纯的聊天机器人
单纯的 CRUD 后台
只调用一次模型的 Demo
多 Agent 框架
生产级 SaaS
```

核心边界：

- 模型负责理解、计划、摘要和只读调查；
- 宿主负责身份、权限、状态、审批、策略、写回和审计；
- 高风险写操作走固定流程，模型不能替代 OPA、审批或回写；
- ReAct 只读，最多 4 步；
- 采购与工单是两条独立业务链，助手只负责把对话收成采购 JSON，提交后才进入采购队列。

当前定位是“演示可以、内部试点有条件、正式生产还不到”；生产级差距见 §12。

## 3. 进程与部署拓扑

| 进程 | 默认端口 | 职责 |
| --- | --- | --- |
| `purchase-os-server` | 8780 | HTTP API、登录、静态页面；接口只收下任务或恢复结论 |
| `purchase-os-mcp` | 8765 | FastMCP 工具与资源；Compose 中拆为 read 8765 / write 8766 |
| `purchase-os-queue` | 无 | 采购/工单任务队列 worker；按任务库状态推进一步 |
| `purchase-os-assistant-worker` | 无 | 助手计划队列 worker；执行 start / continue / resume |
| `purchase-os-registry` | 8770 | 独立工具注册中心 HTTP 服务 |
| OPA | 8181（可选） | 采购写授权；未配置 `OPA_URL` 时走本机 `opa eval` |
| squid egress | 3128（Compose） | 模型出口代理，域名级 allowlist |
| GitHub Actions | — | 根 `.github/workflows/`：`tests`（含版本/清单检查）、`container-security` |

数据目录：

```text
code/var/
  tasks.sqlite3
  assistant/queue.sqlite3
  assistant/sessions/
  assistant/tasks/
  assistant/idempotency.json
  memory_store/{snapshots,waiting,facts,writes,timeouts,feedback}/
  assistant_memory.sqlite3
  approvals.sqlite3
  login_sessions.sqlite3
  llm_usage.sqlite3
  document_numbers.sqlite3
  users.json
  sandbox_audit.jsonl
```

运行数据整体被 `code/.gitignore` 的 `var/` 忽略；根 `.gitignore` 另加 `code/var/` 兜底。

## 4. 代码结构与模块职责

源代码根：`code/backend/src/purchase_os/`。共 21 个包，另有 `settings.py`、`paths.py`、`numbers.py`、`task_ports.py` 等根模块。文件与行数见 [`INVENTORY.md`](INVENTORY.md)。

| 包 | 职责 | 关键文件 |
| --- | --- | --- |
| `api` | HTTP 入口、路由、登录 Session、静态资源；只转接，不写业务 | `server.py`、`routes/`、`session.py` |
| `application` | 用例层：请求校验、采购/工单/助手入口、等待列表、记忆、审批令牌、指标 | `assistant.py`、`purchase.py`、`work_order.py`、`queries.py`、`memory.py` |
| `assistant` | 助手 v2：计划、goal 执行、槽位、确认卡、只读 ReAct、上下文预算 | `plan_flow.py`、`plan_service.py`、`plan.py`、`slots.py`、`assemble.py`、`react.py` |
| `procurement` | 采购 TriggerFlow、四类证据、补丁、OPA 策略、ERP 回写与补偿 | `flow.py`、`service.py`、`nodes/`、`policy.py`、`evidence_summary.py` |
| `work_orders` | 工单 TriggerFlow、故障分类、知识检索、诊断、人工确认、CRM 写回 | `flow.py`、`service.py`、`diagnosis.py`、`knowledge.py`、`patch.py` |
| `contract` | 补丁结构/语义校验、物料-供应商主数据、单价风险阈值、采购启动体 | `contracts.py`、`master_data.py`、`promote.py`、`risk.py`、`purchase.py` |
| `domain` | 共享领域模型、状态枚举、序列化 | `models.py` |
| `identity` | 账号/角色/租户、记录级授权、HMAC 审批令牌 | `accounts.py`、`permissions.py`、`approval.py` |
| `tasks` | 任务库、任务编号队列、助手队列；纯基础设施 | `database.py`、`api.py`、`adapters.py`、`assistant_queue.py` |
| `runtime` | 组合根与常驻 worker | `queue_worker.py`、`assistant_worker.py`、`task_flows.py`、`registry_server.py` |
| `tools` | 工具注册中心的数据、目录、发布、审计、远程客户端 | `registry.py`、`models.py`、`admin.py`、`catalog/tools.yaml` |
| `mcp_tools` | MCP 服务端、工具实现、fixture 脚本化连接器 | `server.py`、`scripted_suite.py`、`fixtures/` |
| `mcp_link` | MCP 客户端、懒连接、多目标路由、地址 | `client.py`、`session.py`、`router.py`、`endpoint.py` |
| `llm` | 模型档位路由、OPA 选档、调用、配额、缓存、用量计费 | `gateway.py`、`router.py`、`adapter.py`、`call.py`、`ops.py`、`usage.py` |
| `policy_opa` | OPA 求值、采购授权输入组装、Rego | `opa_eval.py`、`policy_flow.py`、`policy/procurement.rego` |
| `connectors` | 外部系统协议、错误、进程内桩、场景开关 | `local_suite.py`、`controls.py`、`errors.py` |
| `rag` | 知识文稿读取、切片、权限标签过滤、关键词检索 | `corpus.py`、`retrieve.py` |
| `observe` | OpenTelemetry、评估、工具审计、沙盒审计、轨迹导出 | `otel_observability.py`、`evaluations.py`、`scenario.py`、`tool_audit.py` |
| `persistence` | 仓库入口、文件快照、安全写入、助手/记忆/审批/登录/指标存储 | `repositories.py`、`file_snapshot.py`、`safe_fs.py`、`assistant_store.py` |
| `cli` | 命令行样例、输入读取、清空流程 | `main.py`、`input.py`、`clear_tasks.py` |
| `resources` | 随包发布的提示词、知识文稿、策略资源 | `knowledge/materials/` |

## 5. 领域模型与核心契约

### 5.1 共享模型

Pydantic（`AgentOSModel`，赋值时校验）：

```text
Subject, ResourceRef, Session, Checkpoint,
EvidenceRef, Artifact, ToolCall, BusinessPatch,
PolicyDecision, ApprovalRequest, RetryPolicy,
EvalResult, ScenarioResult
```

dataclass：

```text
AgentDefinition, ToolContract, PolicyRef, PurchaseRequest,
TaskRun, TaskRunRecord, ApprovalResult, WriteBackResult,
AuditEvent, TraceSpan, CostTag
```

### 5.2 状态枚举

```text
Decision        allow | deny | approval_required
PatchStatus     draft | approval_required | approved | rejected | writing | written | compensating | failed
RiskLevel       low | medium | high
TaskStatus      created | running | waiting_approval | blocked | denied | compensating | failed | cancelled | completed
ToolCallStatus  planned | running | ok | error | skipped
ApprovalStatus  requested | approved | rejected | expired
Operation       create | update | close
TargetSystem    ERP | CRM | QA | WOMS
```

采购/工单任务库状态（界面使用）：

```text
created, waiting_evidence, waiting_approval, completed, blocked, denied, failed, cancelled
```

助手任务状态（独立一套，不要与上面混用）：

```text
queued, running, waiting, ready, submitted, completed, partial, failed, cancelled
```

助手 goal 状态：

```text
pending, running, waiting_input, waiting_confirm, ready,
submitted, completed, failed, cancelled, skipped, compensated, manual
```

### 5.3 `BusinessPatch`

核心字段：

```text
patch_id, target_system, target_object, operation,
proposed_change, evidence_refs, risk_level,
idempotency_key, approval_required, status,
approval_id, approval_token, created_by_agent, audit_context
```

结构校验（`contract/contracts.py`）检查必填字段、`operation`、`risk_level`、数量、物料/供应商、证据列表、幂等键长度；语义校验检查物料-供应商绑定、数量上限、金额上限。通过后才 `promote_business_patch` 成 `draft`。

### 5.4 采购约束

物料-供应商绑定（`contract/master_data.py`）：

| 物料 | 名称 | 供应商 |
| --- | --- | --- |
| `MOTOR-42` | 主轴电机 | 艾克美 `SUP-ACME` |
| `SP-FAN-09` | 主轴冷却风扇 | 北衡风机 `SUP-BREEZE` |
| `SP-COOL-17` | 冷却泵 | 澄流泵业 `SUP-FLOW` |
| `FLT-22` | 冷却过滤器 | 澄流泵业 `SUP-FLOW` |
| `CTRL-900` | 控制器 | 衡控电子 `SUP-HEX` |

硬约束：

- 物料与供应商必须是绑定表中的一对；
- 数量为 `1..100` 的整数；
- 单价 `> 0`；
- 数量 × 单价 `<= 30000`；
- 单价 `> 100` 判高风险，需要审批；
- 补丁的物料、供应商、数量、单价必须与申请一致，否则 `semantic_invalid/request_patch_mismatch`。

### 5.5 工单补丁

- 目标系统 `CRM`，操作 `create`；
- 风险固定 `medium`；
- `approval_required = true`；
- 幂等键由 `equipment_id + fault_summary` 的 SHA-256 派生；
- 审批通过后才创建 CRM 工单。

## 6. 采购主链

装配文件：`procurement/flow.py`；节点：`procurement/nodes/`；服务：`procurement/service.py`。

### 6.1 图

```text
accept_request
  -> batch(query_inventory, query_contract, query_budget, query_supplier_risk, concurrency=4)
  -> review_evidence
       ├─ EvidenceMissing -> wait_for_evidence -> apply_supplement
       └─ EvidenceReady   -> summarize_purchase_evidence
                            -> draft_business_patch
                            -> policy_check
                                 ├─ RouteBlocked  -> finish_blocked
                                 ├─ RouteApproval -> request_approval -> apply_approval
                                 │                    ├─ ApprovalRejected -> finish_denied
                                 │                    └─ ApprovalGranted  -> write_back_erp
                                 ├─ RouteWrite    -> write_back_erp
                                 └─ RouteTerminated -> finish_terminated
write_back_erp
  ├─ WriteSucceeded  -> record_audit
  ├─ WriteRetry      -> write_back_erp（同一 chunk，同一幂等键）
  └─ WriteCompensate -> compensate
```

### 6.2 证据

四类必需证据（`REQUIRED_EVIDENCE_SOURCES`）：

```text
erp_inventory, contract_repository, budget_service, supplier_risk
```

`document_platform`（文档检索）只追加，不构成缺证。

“证据齐全”的判定标准是**摘要非空**，不是工具调用成功。缺证时：

- 任务状态 `waiting_evidence`；
- 不允许起草补丁（三处硬校验）；
- 通过 `async_pause_for(type="evidence")` 暂停，等待补证；
- 补证后 `apply_supplement` 重判，仍缺则继续等待。

### 6.3 补丁与策略

- 证据齐后先写采购证据摘要（模型网关，失败回退宿主拼接）；
- `draft_business_patch` 生成补丁，风险由单价决定，`approval_required = risk == high`；
- `policy_check` 把任务、补丁、角色、租户、允许系统交给 OPA `procurement.rego`；
- 结论：
  - `deny`：任务 `denied`，补丁 `failed`，记录 `block_reason`；
  - `approval_required`：任务 `waiting_approval`，暂停；
  - `allow`：补丁 `approved`，进入回写。
- 未注入 OPA 资源时，使用 `procurement/policy.py` 的宿主兜底；集成采购以 OPA 为唯一授权。

### 6.4 审批

- 审批暂停写入快照与等待索引；
- 审批界面提交 `{approved, approval_id, approver, reason}`；
- 批准时签发一次性审批令牌（HMAC v2，默认 TTL 900 秒）；
- 拒绝则 `finish_denied`，不写 ERP；
- 同一审批号重复提交不会再次推进。

### 6.5 回写与补偿

- 回写使用补丁的 `idempotency_key`；
- `claim_write` 按租户 + 键排他建单；命中已有单据返回 `created=false`，任务库记 `{write_id}:replay`；
- 超时最多尝试 2 次（`MAX_WRITE_ATTEMPTS=2`），只重试 `timeout`；
- 重试通过回边再次进入同一 `write_back_erp`，不在节点内循环；
- 冲突/不可重试失败 -> `compensate`，任务 `failed`，只标人工接管，不冲销外部单据；
- 已回写的流程不能终止。

### 6.6 失败分支摘要

| 分支 | 结果 |
| --- | --- |
| 契约结构/语义不通过 | 只返回 `contract`，不进入编排 |
| 申请与补丁不一致 | `semantic_invalid/request_patch_mismatch` |
| 缺证 | `waiting_evidence`，暂停 |
| 策略拒绝 | `denied`，不写回 |
| 审批拒绝 | `denied`，不写回 |
| 回写超时且可重试 | 同键重试一次 |
| 回写冲突/不可重试 | `failed` + `human_takeover_required` |
| 人工终止 | `cancelled`，不写回 |

## 7. 工单主链

装配文件：`work_orders/flow.py`；服务：`work_orders/service.py`。

### 7.1 图

```text
classify_fault
  ├─ InfoMissing -> finish_waiting（blocked / need_more_info）
  └─ InfoReady
       -> retrieve_knowledge
            ├─ KnowledgeStale -> finish_stale（blocked / expert_review_required）
            └─ KnowledgeReady
                 -> summarize_diagnosis -> draft_patch
                 -> human_confirm -> apply_work_approval
                      ├─ ApprovalRejected -> 结束
                      └─ ApprovalGranted  -> create_work_order
                           -> collect_feedback
                                ├─ FeedbackRetry -> collect_feedback
                                └─ 完成
```

### 7.2 关键规则

- `classify_fault`：没有 `equipment_id` 或故障描述短于 8 个字符 -> `need_more_info`，不起草；
- 知识检索：按报警码/关键词查 `documents.search`，再查设备档案和维修历史；
- 知识版本检查：当前实现由连接器开关 `force_stale_knowledge` 触发；过期时追加 `manual://HY-CNC-900/v2025.11`，任务 `blocked/expert_review_required`；
- 诊断摘要：模型可用时用模型；不可用/失败时回退宿主摘要，`source=host`；
- 工单补丁：`risk=medium`，`approval_required=true`，幂等键稳定；
- 人工确认：需要 `approved` 布尔值和 `approval_id`；批准后签发审批令牌；
- CRM 写回：超时最多 2 次；不可重试失败转人工；成功后收集反馈；
- 反馈失败只重试本步，仍失败记 `feedback_warning`，任务仍完成，不重复建单；
- 重复回写：同一幂等键再次执行返回 `created=false`，任务库记 `{write_id}:replay`；
- **工单不调用 OPA**，但同样需要人工确认和审批令牌。

### 7.3 状态

```text
created -> waiting_approval / blocked -> completed / denied / failed / cancelled
```

`blocked` 表示流程自己停下（信息不足、知识过期），不是审批拒绝；两者都不外写。

## 8. 助手主链

入口：`application/assistant.py`；服务：`assistant/plan_service.py`；流程：`assistant/plan_flow.py`。

### 8.1 生命周期

```text
POST /api/assistant/tasks
  -> 建立 assistant 任务（schema_version=2, status=queued）
  -> 入 assistant_queue
  -> assistant worker claim
  -> accept_task -> plan_goal -> validate_plan -> schedule
       -> 逐个 goal：chat / inventory / contract / budget / purchase / react
       -> 需要时暂停：goal_input / goal_confirm / goal_ready
       -> 恢复：async_continue_with(interrupt_id, payload)
       -> 计划完成：completed / partial / failed / cancelled
```

### 8.2 计划契约

- 计划模型最多拆 3 个 goal；
- goal 类型：`chat`、`inventory`、`contract`、`budget`、`purchase`、`react`；
- `depends_on` 构成 DAG；非法依赖整体退化成 chat；
- `mode`：
  - `best_effort`：默认，失败保留已完成项；
  - `atomic`：失败时撤回还没写回的采购，已写回的标人工；
- 计划模型失败不打死任务，退化为一个 chat goal 并说明原因。

### 8.3 槽位与采购

四项槽位：

```text
material_id, supplier_id, quantity, unit_price
```

规则与采购契约一致：绑定对、数量 `1..100`、单价 `>0`、金额 `<=30000`。

按钮语义：

| 动作 | 结果 |
| --- | --- |
| 确认采购单 | 只生成采购 JSON，状态 `ready`；不入队 |
| 修改 | 改四项后重新校验，回到确认卡 |
| 提交采购单 | `accept_job(kind="purchase")`，进入采购队列，状态 `submitted` |
| 取消对话 | 取消助手任务；不取消已提交的采购 |

采购申请号在确认时分配：`PR-日期-用户-0001`。

### 8.4 只读 ReAct

- 最多 4 步；
- 只能用工具目录中 `allowed_in_react=true` 的只读工具；
- 同一工具 + 参数重复调用会被拒绝；
- 观察拆成 `display_summary`（给人看）和 `decision_facts`（给判断）；
- 越权/非法参数记 `contract_issues`，不执行；
- 最终答复做 grounded check，发现数字/编码/证据冲突只记 warning，不阻断。

### 8.5 查询

- 库存：物料；
- 合同：物料 + 供应商；
- 预算：物料 + 单价；
- 查询失败自动重试一次；
- 查询结果只用于答复，不写入采购 JSON。

### 8.6 并发与恢复

- 同一 Session 只允许一个 `queued/running` 助手任务；
- 助手存储用文件锁 + version/CAS；冲突重试 3 次，仍冲突返回 409；
- 暂停时把 TriggerFlow 现场写入快照，宿主只记 `run_id`；
- 恢复用 `interrupt_id` 和 `resume_request_id`；
- 重复 `Idempotency-Key` / `Resume-Operation-Id` 不会重复追加消息或推进。

### 8.7 上下文与记忆

- 上下文预算默认 4000 tokens；
- 滚动摘要 + 近期窗口 + 重要事实；
- 长期记忆只存用户偏好/跨会话引用，不存价格、库存、合同、审批结论；
- 自动偏好进入 `pending`，审核通过后才召回；
- TTL、衰减、覆盖、注入防护；向量召回可选。

## 9. 横切机制

### 9.1 任务库与队列

文件：`code/backend/src/purchase_os/tasks/`；库：`code/var/tasks.sqlite3`。

表：

| 表 | 作用 |
| --- | --- |
| `tasks` | 任务状态、物料、审批结果、原因 |
| `task_jobs` | 任务种类、幂等键、用户、请求体、恢复结论 |
| `task_queue` | 只存任务编号，按 `queue_id` 顺序取 |
| `purchase_records` | 回写收据，按任务唯一 |

语义：

- 任务行是状态源，队列只放编号；
- 提交先写 `tasks` + `task_jobs`，再入队；
- `created` 走 start；
- `waiting_*` 有 `resume` 才走 resume；
- worker 成功后才清空 `resume`；
- 环境不可用/可重试连接器错误 -> 放回队列，指数退避；
- 其他异常 -> `failed`，原因截断 500 字。

已知限制：`dequeue` 先删除再执行，没有 lease/ack；进程崩溃可能丢任务。

### 9.2 快照与恢复

`persistence/file_snapshot.py`：

```text
memory_store/
  snapshots/   完整流程现场
  waiting/     等待索引（tenant 分目录）
  facts/       审批、写回、策略事实
  writes/      回写收据
  timeouts/    第一次超时标记
  feedback/    补证反馈
```

每个现场有 `run_id`；恢复时 `async_load(saved)` 后 `async_continue_with(interrupt_id, ...)`。已回写的流程不能终止。

### 9.3 幂等

| 层 | 机制 |
| --- | --- |
| 任务提交 | `task_jobs.idempotency_key` 唯一；重复返回原任务 |
| 审批/补证 | `resume_json` 内容变化才重新入队 |
| 外部写回 | `claim_write` 排他建单；命中返回 `created=false` |
| 恢复 | `resume_request_id` 固定；重复不推进 |
| 收据 | 重放记 `{write_id}:replay` |

### 9.4 授权与审批

- 采购：OPA `procurement.rego`，输入为任务、补丁、上下文、主体、工具、资源；
- 工单：不走 OPA，走人工确认；
- 审批令牌：`v2:{expires}:{token_id}:{HMAC-SHA256}`，默认 TTL 900 秒；
- MCP 侧一次性 `claim`，分为 `approval_missing` / `invalid` / `replayed`；
- 记录级权限：admin 全部；rd 可审别人发起的；user 只看/取消自己发起的。

### 9.5 模型网关

`llm/gateway.py` + `llm/router.py` + `llm/opa_route.py`。

- 档位：`small-cost-guard`、`high`、`private-reviewer`；
- 助手路由：质量 `high`、数据等级 `confidential`、预算 `1.0`、不降级；
- 没有可用档时不调用模型，退回追问/宿主摘要；
- 配额：按租户按日，默认 500 次 / 50 万 token；
- 缓存：进程内 60 秒 / 128 条，键含租户，只缓存结构化结果；
- 调用：默认 30 秒超时、1 次重试；仅对 408/409/425/429/5xx 和超时/连接错误重试；
- 结构化输出用 validator 校验；用量逐次落 `llm_usage.sqlite3`，按 `record_id` 去重。

### 9.6 工具与 MCP

- 工具目录：`tools/catalog/tools.yaml`，13 个工具；
- 工具注册中心按 capability 过滤，发布/禁用写审计；
- MCP 服务端：FastMCP，默认 `http://127.0.0.1:8765/mcp`；
- 读写拆分：Compose 中 read 8765、write 8766；
- 资源：采购审阅、合同、设备档案、维修历史；
- 客户端懒连接：只有真正调用工具才建立连接；
- ReAct 只看 6 个只读工具；写工具和审批工具永不出现在 ReAct 目录。

### 9.7 观测与安全

- OpenTelemetry：trace/metric/log，默认 Console 导出；
- 评估：补丁证据/幂等键、轨迹覆盖、审计覆盖；
- 审计：工具调用、工具拒绝、沙盒事件；
- 安全：容器只读根、cap_drop、no-new-privileges、seccomp、AppArmor、pids/mem/cpu 限制；
- 出口：squid 域名级 allowlist，不做 TLS 中间人；
- 文件：`safe_fs` 限制根目录、符号链接、路径穿越、单文件 8 MB。

## 10. 数据与存储

| 位置 | 内容 | 是否进 git |
| --- | --- | --- |
| `code/var/tasks.sqlite3` | 任务、任务作业、队列、回写收据 | 否 |
| `code/var/assistant/queue.sqlite3` | 助手任务队列 | 否 |
| `code/var/assistant/sessions/` | 助手会话 | 否 |
| `code/var/assistant/tasks/` | 助手任务与消息 | 否 |
| `code/var/assistant/idempotency.json` | 助手幂等键 | 否 |
| `code/var/memory_store/` | 快照、等待、事实、回写、超时、反馈 | 否 |
| `code/var/assistant_memory.sqlite3` | 长期记忆、审计、embedding 缓存 | 否 |
| `code/var/approvals.sqlite3` | 审批令牌领取/消费/审计 | 否 |
| `code/var/login_sessions.sqlite3` | 登录 Session 哈希、TTL、轮换 | 否 |
| `code/var/llm_usage.sqlite3` | 模型用量与费用 | 否 |
| `code/var/document_numbers.sqlite3` | PR/WO 单号 | 否 |
| `code/var/users.json` | 账号与角色 | 否 |
| `code/var/sandbox_audit.jsonl` | 沙盒事件 | 否 |
| `versions/` | 基线、清单、变更记录 | 是 |
| `rules/` | 项目规则 | 是 |
| `文档/` | 项目文档 | 是 |

清空运行数据：`purchase-os-clear`。它清任务、采购收据、任务作业、任务状态、快照、等待、事实、回写、超时、反馈、助手任务和幂等键；保留账号、单号、模型用量、知识库。

## 11. API 与配置

### 11.1 API 路由（按能力分组）

| 组 | 路径 |
| --- | --- |
| 登录 | `POST /api/login`、`POST /api/logout`、`POST /api/session/refresh`、`GET /api/me` |
| 健康 | `GET /api/health`（含 `version`） |
| 采购 | `POST /api/purchase`、`POST /api/purchase/evidence`、`POST /api/purchase/approval`、`POST /api/purchase/cancel` |
| 工单 | `POST /api/work-order`、`POST /api/work-order/approval`、`POST /api/work-order/cancel` |
| 任务/流程 | `GET /api/task`、`GET /api/waiting` |
| 助手 | `GET/POST /api/assistant/tasks`、`GET /api/assistant/tasks/{id}`、`POST .../continue`、`POST .../resume`、`POST .../cancel`、`GET /api/assistant/sessions`、`GET /api/assistant/sessions/{id}`、`GET/POST /api/assistant/memories`、`GET /api/assistant/material-suppliers` |
| 管理端 | `GET /api/admin/metrics/task-conflicts`、`GET .../alerts`、`GET /api/admin/memory/audit`、`GET /api/admin/sessions`、`GET /api/admin/sandbox/audit`、`GET/POST /api/admin/tools...`、`GET /api/admin/approvals/{id}`、`GET /api/admin/approval-tokens...` |
| 静态 | `/`、`/index.html`、`/static/*` |

完整路径清单由 `version_manifest.py` 扫描 `api/` 生成，见 [`INVENTORY.md`](INVENTORY.md)。

### 11.2 配置

配置加载顺序：真实环境变量 > `PURCHASE_OS_ENV_FILE` > 项目根 `.env` > 当前目录 `.env` > 默认值。

主要分组：

```text
PURCHASE_OS_*   服务、数据目录、worker、审批、Session、MCP 工具集
AGENTOS_MCP_*   MCP 地址、token、TLS/mTLS、JWT、并发/限流
AGENTOS_LLM_*   模型开关、超时、重试
ASSISTANT_*     上下文预算、记忆、embedding、冲突指标
OPA_*           OPA URL 与超时
```

关键默认：

- `PURCHASE_OS_APPROVAL_SECRET` 必须显式设置，否则启动失败；
- `AGENTOS_LLM_LIVE` 未设置/0 时不调用真实模型；
- `OPA_URL` 为空时走本机 `opa eval`；
- MCP 默认 `127.0.0.1:8765/mcp`；
- 服务默认 `127.0.0.1:8780`。

### 11.3 启动与测试

```powershell
python -m pip install -r code/backend/requirements.lock
python -m pip install -e code/backend

purchase-os-server
purchase-os-mcp
purchase-os-queue
purchase-os-assistant-worker
```

测试：

```powershell
cd code
python scripts/dev/run_tests.py
```

## 12. 测试、已知差距与验收

### 12.1 测试基线

- 原有测试 360 个；
- 新增 `tests/test_version.py` 2 个（版本一致性、SemVer 形状）；
- 共 362 个测试方法，61 个 `test_*.py` 文件。

主题覆盖：

```text
采购/工单主链、契约、策略、风险、OPA
助手 plan/react/queue/contracts/gateway
MCP 路由、principal、懒连接、刷新
工具注册中心、权限、审批令牌
队列重试、CAS、等待列表、结案事实
记忆、上下文预算、登录 Session
配置、路径、容器资产、运行时安全
架构依赖边界（import-linter + test_architecture）
```

完整测试结果：**2026-12-05 运行 `Ran 362 tests in 81.935s — OK (skipped=1)`，进程退出码 `0`**（Anaconda Python 3.13.9，隔离 MCP 8766）。

> 备注：此前 `run_tests.py` 在输出 `OK` 后进程退出码为 `1`；已修复清理阶段（`mcp.kill()` 后显式 `wait()`），本次运行退出码为 `0`。

### 12.2 已知差距

**认证与账号**

- 密码为无盐 SHA-256；默认账号密码等于用户名；开放注册；无 MFA/锁定/登录限流。

**队列与任务**

- `dequeue` 先删后执行，无 lease/ack/死信；进程崩溃可能丢任务；无多 worker 租约。

**API**

- 无 TLS；CORS 为 `*`；无请求体上限/安全头/限流/版本化/OpenAPI。

**存储**

- SQLite 无迁移框架、备份、加密、保留策略；`BEGIN IMMEDIATE` 串行化写。

**观测**

- OpenTelemetry 默认 Console，无后端/SLO/告警；`/api/health` 只返回状态和版本。

**部署**

- Compose 只含 MCP/worker/OPA/出口，不含 API/前端；CI 检查非阻塞；无覆盖率/E2E/压测/故障注入验收。

**安全边界**

- 容器 + 应用级沙盒，不是不可信代码沙盒；镜像/容器链路未完整运行验收。

最优先五件事：禁默认账号 + 强哈希；队列 lease/ack；API TLS/CORS/限流；备份恢复 + 迁移；API/前端进 Compose + 探针指标。

### 12.3 基线验收清单

- [x] `python scripts/dev/version.py check` 通过
- [x] 362 个测试方法通过
- [ ] `git status` 干净（提交后）
- [ ] tag `v0.1.1` 已创建
- [x] `INVENTORY.md` / `manifest.json` 已刷新
- [ ] 没有 `code/var/`、`.env`、密钥、运行数据进入提交
- [ ] `BASELINE.md` 的版本、tag、测试数一致

## 13. 版本规则

- `x`：未发布为 0；明确发布时 +1，`y` 归零，`z` 继续 +1。
- `y`：功能增加 +1，`z` 继续 +1（不重置）。
- `z`：等于 git 总提交数；每次提交 +1；首个基线提交为 1。

`z` 不按 `y` 重置，所以功能版本可能是 `0.2.3` 这种形式；这是“`z = 总提交数`”的直接结果。

从本版本起，所有后续变化先写进 `versions/` 下对应版本的 `CHANGELOG.md`，其他位置的文档只引用，不再复制完整变更记录。

完整规则、命令与发布流程见 [`versions/README.md`](../README.md)。

## 14. 附：基线不包含什么

- 不包含 `code/var/` 运行数据、数据库、快照、日志；
- 不包含 `.var-backup/`（已忽略）；
- 不包含 `.env`、真实 token、证书；
- 不包含原始仓库的 git 历史（本仓库是 initial import）；
- 不包含未实现的生产级能力（见 §12.2）。
