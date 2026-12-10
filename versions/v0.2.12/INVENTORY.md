# v0.2.12 版本清单

> 由 `scripts/dev/version_manifest.py` 生成，不要手工修改。
> 生成时间：2026-12-10T01:13:13+00:00
> Python：3.13.9

## 1. 汇总

| 指标 | 数量 |
| --- | ---: |
| Python 源文件 | 147 |
| Python 源代码行 | 23917 |
| Python 测试文件 | 61 |
| 测试方法 | 375 |
| Markdown 文档（不含 versions/） | 78 |
| 工具目录条目 | 13 |
| API 路径 | 36 |
| 环境变量名 | 86 |

## 2. 包与职责

| 包 | 文件数 | 行数 | 职责 |
| --- | ---: | ---: | --- |
| `(root)` | 5 | 982 | 包根：版本、路径、配置、任务端口等 |
| `api` | 10 | 925 | 界面调用层。只放路由和请求响应，业务仍在 purchase_os。 |
| `application` | 20 | 1979 | 应用层：编排查询、表单校验和助手用例，不处理 HTTP。 |
| `assistant` | 16 | 3827 | 采购意向助手 v2：计划、goal 执行和查询，不启动采购队列。 |
| `cli` | 4 | 398 | 命令行入口。 |
| `connectors` | 4 | 318 | 外部系统调用面。 |
| `contract` | 6 | 244 | 补丁契约。校验外部补丁，并把通过的补丁收成领域对象。 |
| `domain` | 2 | 374 | 领域对象包。类定义在 models.py。 |
| `identity` | 4 | 413 | 调用身份。界面用户来自登录令牌；进程内调用未传入用户时仍视为 admin。 |
| `llm` | 8 | 1440 | 模型调用。别名、路由、成本和版本由适配器负责，业务材料由调用方传入。 |
| `mcp_link` | 5 | 780 | MCP 连接。只负责地址、客户端和一次会话，不注册采购或工单工具。 |
| `mcp_tools` | 4 | 1109 | 采购和工单的 MCP 工具。长期连接器在 scripted_suite，客户端在 mcp_link。 |
| `observe` | 7 | 1347 | 观测。记录这次授权、回写和评估，不另跑一笔采购。 |
| `persistence` | 9 | 2791 | 采购和工单共用的文件账本。 |
| `policy_opa` | 3 | 285 | OPA 授权。回写前给出允许、拒绝或需要审批。 |
| `procurement` | 12 | 2580 | 采购业务。入口、流程、证据摘要和宿主策略放在这里。外部系统桩在 connectors。 |
| `rag` | 3 | 262 | 文稿检索。读取、切片和权限过滤在这里完成，业务查询词由调用方传入。 |
| `resources` | 1 | 1 | 随包发布的静态资源。 |
| `runtime` | 6 | 851 | 组合根：把任务基础设施和采购/工单业务服务接起来，不放业务规则。 |
| `tasks` | 6 | 712 | 任务库和队列表的纯基础设施；业务流程绑定在 purchase_os.runtime。 |
| `tools` | 6 | 639 | 工具注册中心的数据与目录。P0 只提供盘点清单。 |
| `work_orders` | 6 | 1660 | 设备工单。入口、流程和补丁放在这里。故障查询词在 knowledge.py，文稿检索在 rag。 |

## 3. 源文件

| 文件 | 行数 | 模块说明 |
| --- | ---: | --- |
| `code/backend/src/purchase_os/__init__.py` | 3 | 采购与设备工单应用包：api、assistant、llm、mcp_link 和领域子包都在这里。 |
| `code/backend/src/purchase_os/api/__init__.py` | 1 | 界面调用层。只放路由和请求响应，业务仍在 purchase_os。 |
| `code/backend/src/purchase_os/api/routes/__init__.py` | 1 | HTTP 路由模块：解析请求、调用应用入口，不承载业务流程。 |
| `code/backend/src/purchase_os/api/routes/admin_tools.py` | 82 | 管理端工具注册中心 HTTP 路由。 |
| `code/backend/src/purchase_os/api/routes/assistant.py` | 118 | 助手接口路由：把 HTTP action 映射到助手应用服务。 |
| `code/backend/src/purchase_os/api/routes/common.py` | 11 | HTTP 路由共用参数；任务用例在 application.tasks。 |
| `code/backend/src/purchase_os/api/routes/purchase.py` | 9 | 采购 HTTP 路由别名：实际用例在 application.purchase。 |
| `code/backend/src/purchase_os/api/routes/static.py` | 55 | 静态页面与资源定位。 |
| `code/backend/src/purchase_os/api/routes/work_order.py` | 8 | 工单 HTTP 路由别名：实际用例在 application.work_order。 |
| `code/backend/src/purchase_os/api/server.py` | 619 | 界面路由。接口只收下任务或恢复结论，流程由常驻后台取队列执行。 |
| `code/backend/src/purchase_os/api/session.py` | 21 | 登录会话入口：具体持久化在 application.login_sessions。 |
| `code/backend/src/purchase_os/application/__init__.py` | 1 | 应用层：编排查询、表单校验和助手用例，不处理 HTTP。 |
| `code/backend/src/purchase_os/application/approval_tokens.py` | 71 | 审批令牌的管理入口。只有 admin 可以查看、撤销和回收。 |
| `code/backend/src/purchase_os/application/approval_trace.py` | 124 | 按 approval_id 聚合审批令牌、补丁、工具调用和补偿结果。 |
| `code/backend/src/purchase_os/application/assistant.py` | 324 | 助手 v2 入口：对话直接进计划，不再有旧的单轮状态机。 |
| `code/backend/src/purchase_os/application/auth.py` | 24 | 应用层的登录与角色入口。 |
| `code/backend/src/purchase_os/application/dependencies.py` | 27 | 业务端口的默认装配。 |
| `code/backend/src/purchase_os/application/errors.py` | 5 | 应用层可识别的冲突异常。 |
| `code/backend/src/purchase_os/application/gate_facts.py` | 57 | 采购/工单的少量 gate facts。 |
| `code/backend/src/purchase_os/application/grounding.py` | 197 | 摘要的轻量 grounded check。 |
| `code/backend/src/purchase_os/application/login_sessions.py` | 72 | 登录会话应用服务：持久化 token、TTL、轮换、撤销。 |
| `code/backend/src/purchase_os/application/memory.py` | 265 | 长期记忆 API：用户偏好和跨会话引用。 |
| `code/backend/src/purchase_os/application/metrics.py` | 40 | 任务冲突指标门面。 |
| `code/backend/src/purchase_os/application/ports.py` | 62 | 业务用例依赖的端口集合。 |
| `code/backend/src/purchase_os/application/purchase.py` | 55 | 采购应用的收单、补证和审批入口。 |
| `code/backend/src/purchase_os/application/queries.py` | 427 | 采购/工单任务事实与左栏等待列表。 |
| `code/backend/src/purchase_os/application/requests.py` | 66 | 界面请求体。只检查字段是否齐全，不执行采购或工单。 |
| `code/backend/src/purchase_os/application/sandbox.py` | 14 | 管理端沙盒事件查询。 |
| `code/backend/src/purchase_os/application/tasks.py` | 47 | 任务查看、归属和终止的应用入口。 |
| `code/backend/src/purchase_os/application/tools.py` | 59 | 管理端工具注册中心用例。 |
| `code/backend/src/purchase_os/application/work_order.py` | 42 | 工单应用的收单和确认入口。 |
| `code/backend/src/purchase_os/assistant/__init__.py` | 19 | 采购意向助手 v2：计划、goal 执行和查询，不启动采购队列。 |
| `code/backend/src/purchase_os/assistant/assemble.py` | 91 | 把已确认槽位收成采购启动 JSON。风险由单价决定，不读取模型。 |
| `code/backend/src/purchase_os/assistant/context.py` | 114 | 会话上下文预算：滚动摘要、近期窗口和重要事实。 |
| `code/backend/src/purchase_os/assistant/contracts.py` | 40 | 助手契约里的枚举单一来源。 |
| `code/backend/src/purchase_os/assistant/identity.py` | 45 | 助手使用的调用身份。租户和角色只来自这里，不来自模型。 |
| `code/backend/src/purchase_os/assistant/lookup.py` | 173 | 库存、合同、预算和物料供应商绑定的只读查询。结果只用于答复，不写入采购 JSON。 |
| `code/backend/src/purchase_os/assistant/model.py` | 331 | 模型输出只保留约定字段。口语编码不在这里翻译成主数据。 |
| `code/backend/src/purchase_os/assistant/observations.py` | 27 | 把工具结果拆成展示字段和决策字段。 |
| `code/backend/src/purchase_os/assistant/pilot.py` | 79 | ReAct 试点评估：只统计已有任务，不改变运行时。 |
| `code/backend/src/purchase_os/assistant/plan.py` | 329 | v2 助手计划：一个任务拆成最多 N 个 goal，先支持单个 goal。 |
| `code/backend/src/purchase_os/assistant/plan_flow.py` | 925 | v2 助手 TriggerFlow：计划 → 逐个 goal 执行 → 暂停/恢复/补偿。 |
| `code/backend/src/purchase_os/assistant/plan_service.py` | 891 | v2 助手计划服务：启动、恢复、取消和对外视图。 |
| `code/backend/src/purchase_os/assistant/provider.py` | 193 | 助手抽取的模型网关：按配置路由、按次计费，拿不到可用档时交给流程追问。 |
| `code/backend/src/purchase_os/assistant/publish.py` | 18 | 发布采购 JSON。同一份内容得到稳定摘要，供以后下载。 |
| `code/backend/src/purchase_os/assistant/react.py` | 308 | 助手只读 ReAct：模型选工具，宿主校验、调用和记录观察。 |
| `code/backend/src/purchase_os/assistant/slots.py` | 244 | 宿主槽位。只接受当前采购契约里的物料、供应商、数量和单价。 |
| `code/backend/src/purchase_os/cli/__init__.py` | 1 | 命令行入口。 |
| `code/backend/src/purchase_os/cli/clear_tasks.py` | 135 | 清空所有流程和助手对话，保留账号、申请号和模型用量。 |
| `code/backend/src/purchase_os/cli/input.py` | 191 | 从 samples 取得文件并读成 JSON。到这里为止都是输入，不进入业务对象。 |
| `code/backend/src/purchase_os/cli/main.py` | 71 | 运行 samples 中的一份任务。申请和设备工单共用入口，按字段区分。 |
| `code/backend/src/purchase_os/connectors/__init__.py` | 12 | 外部系统调用面。 |
| `code/backend/src/purchase_os/connectors/controls.py` | 37 | 一次采购或工单的样例开关。不进入连接器的长期状态。 |
| `code/backend/src/purchase_os/connectors/errors.py` | 32 | 连接器失败。retryable 只表示调用方可以按策略重试，不代表已经重试。 |
| `code/backend/src/purchase_os/connectors/local_suite.py` | 237 | 不启动 MCP 时使用的进程内外部系统桩。一轮编排持有一个对象。 |
| `code/backend/src/purchase_os/contract/__init__.py` | 1 | 补丁契约。校验外部补丁，并把通过的补丁收成领域对象。 |
| `code/backend/src/purchase_os/contract/contracts.py` | 137 | 采购补丁的结构校验和业务语义校验。规则由宿主执行，不交给模型。 |
| `code/backend/src/purchase_os/contract/master_data.py` | 39 | 采购主数据。 |
| `code/backend/src/purchase_os/contract/promote.py` | 34 | 校验通过后，把外部补丁收成领域里的 BusinessPatch。 |
| `code/backend/src/purchase_os/contract/purchase.py` | 18 | 采购启动体：只检查申请、授权范围和补丁是否齐全，不执行采购。 |
| `code/backend/src/purchase_os/contract/risk.py` | 15 | 采购风险的共享判定：单价阈值只在这里出现一次。 |
| `code/backend/src/purchase_os/domain/__init__.py` | 1 | 领域对象包。类定义在 models.py。 |
| `code/backend/src/purchase_os/domain/models.py` | 373 | 采购场景共用的领域对象。契约、工具、授权和观测都使用这一份。 |
| `code/backend/src/purchase_os/identity/__init__.py` | 75 | 调用身份。界面用户来自登录令牌；进程内调用未传入用户时仍视为 admin。 |
| `code/backend/src/purchase_os/identity/accounts.py` | 114 | 登录账号。租户就是用户名，权限只有 admin、rd、user 三档。 |
| `code/backend/src/purchase_os/identity/approval.py` | 110 | 审批令牌的签发、校验和一次性消费。 |
| `code/backend/src/purchase_os/identity/permissions.py` | 114 | 工具能力标签和工具映射。 |
| `code/backend/src/purchase_os/llm/__init__.py` | 29 | 模型调用。别名、路由、成本和版本由适配器负责，业务材料由调用方传入。 |
| `code/backend/src/purchase_os/llm/adapter.py` | 256 | 模型调用适配器。别名、路由、成本记录和版本都在调用供应商之前定下来。 |
| `code/backend/src/purchase_os/llm/call.py` | 316 | 按别名发起一次结构化模型调用。 |
| `code/backend/src/purchase_os/llm/gateway.py` | 257 | 模型网关门面：业务只描述任务，路由、调用、费用和缓存留在 llm。 |
| `code/backend/src/purchase_os/llm/opa_route.py` | 39 | 把模型路由的合格判断交给本机 OPA。费用仍由宿主事先算好。 |
| `code/backend/src/purchase_os/llm/ops.py` | 201 | 网关的运营能力：按租户的当日配额，以及进程内的短 TTL 缓存。 |
| `code/backend/src/purchase_os/llm/router.py` | 187 | 模型路由。费用由宿主计算；合格档、降级档和状态交给 OPA。 |
| `code/backend/src/purchase_os/llm/usage.py` | 155 | 模型用量与费用的落库。一次调用一行，按 record_id 去重。 |
| `code/backend/src/purchase_os/mcp_link/__init__.py` | 1 | MCP 连接。只负责地址、客户端和一次会话，不注册采购或工单工具。 |
| `code/backend/src/purchase_os/mcp_link/client.py` | 272 | MCP Client。连接已经在后台运行的服务，先获取工具和资源清单，再按清单访问。 |
| `code/backend/src/purchase_os/mcp_link/endpoint.py` | 33 | 后台 MCP 服务的地址。脚本监听这里，客户端只连接这里。 |
| `code/backend/src/purchase_os/mcp_link/router.py` | 124 | MCP 多目标路由：按工具名分发、健康检查和故障切换。 |
| `code/backend/src/purchase_os/mcp_link/session.py` | 350 | 编排通过 MCP 访问外部系统。异常返回如何对上流程分支，写在各方法注释里。 |
| `code/backend/src/purchase_os/mcp_tools/__init__.py` | 1 | 采购和工单的 MCP 工具。长期连接器在 scripted_suite，客户端在 mcp_link。 |
| `code/backend/src/purchase_os/mcp_tools/protocols.py` | 29 | MCP 工具描述，以及合同检索在连接器缺省时使用的摘要。 |
| `code/backend/src/purchase_os/mcp_tools/scripted_suite.py` | 424 | 按 fixture 脚本模拟外部系统。长期 MCP 服务持有这个对象。 |
| `code/backend/src/purchase_os/mcp_tools/server.py` | 655 | MCP Server。企业连接器留在本进程，由单独脚本在固定地址上后台运行。 |
| `code/backend/src/purchase_os/numbers.py` | 40 | 采购申请号和设备工单号。按用户、日期、单据种类独占递增。 |
| `code/backend/src/purchase_os/observe/__init__.py` | 1 | 观测。记录这次授权、回写和评估，不另跑一笔采购。 |
| `code/backend/src/purchase_os/observe/evaluations.py` | 101 |  |
| `code/backend/src/purchase_os/observe/otel_observability.py` | 514 | 在采购业务动作执行时写入 OpenTelemetry Trace、Metric 和 Log。 |
| `code/backend/src/purchase_os/observe/sandbox_audit.py` | 79 | 沙盒事件审计：文件拒绝、资源拒绝和运行边界事件。 |
| `code/backend/src/purchase_os/observe/scenario.py` | 244 | 采购观测场景：在策略检查和回写当时写入 OpenTelemetry。 |
| `code/backend/src/purchase_os/observe/tool_audit.py` | 149 | 跨业务共用的工具调用记录。 |
| `code/backend/src/purchase_os/observe/trace_export.py` | 259 |  |
| `code/backend/src/purchase_os/paths.py` | 51 | 项目运行路径入口。目录规则由 ``settings.DataSettings`` 统一计算。 |
| `code/backend/src/purchase_os/persistence/__init__.py` | 1 | 采购和工单共用的文件账本。 |
| `code/backend/src/purchase_os/persistence/approval_store.py` | 302 | 审批令牌的一次性消费记录和管理审计。 |
| `code/backend/src/purchase_os/persistence/assistant_memory_store.py` | 1007 | 长期记忆：用户偏好、跨会话引用、脱敏、过期和可选向量。 |
| `code/backend/src/purchase_os/persistence/assistant_store.py` | 505 | 助手自己的任务记录。状态用规范六态，不写入采购队列。 |
| `code/backend/src/purchase_os/persistence/file_snapshot.py` | 321 | 把暂停现场写成 JSON 文件，便于直接打开查看，也便于进程退出后恢复。 |
| `code/backend/src/purchase_os/persistence/login_session_store.py` | 188 | 持久化登录 Session：哈希 token、TTL、轮换和撤销。 |
| `code/backend/src/purchase_os/persistence/repositories.py` | 143 | 统一持久化入口：任务、快照和助手存储都从这里取。 |
| `code/backend/src/purchase_os/persistence/safe_fs.py` | 143 | 受限文件写入：根目录、符号链接、路径穿越和大小限制。 |
| `code/backend/src/purchase_os/persistence/task_conflict_metrics.py` | 181 | 任务冲突指标：跨进程计数、按日轮转和失败率告警。 |
| `code/backend/src/purchase_os/policy_opa/__init__.py` | 1 | OPA 授权。回写前给出允许、拒绝或需要审批。 |
| `code/backend/src/purchase_os/policy_opa/opa_eval.py` | 115 | 调用本机 OPA，对 policy/procurement.rego 求值。 |
| `code/backend/src/purchase_os/policy_opa/policy_flow.py` | 169 | 组装采购授权输入，结论交给 OPA。 |
| `code/backend/src/purchase_os/procurement/__init__.py` | 1 | 采购业务。入口、流程、证据摘要和宿主策略放在这里。外部系统桩在 connectors。 |
| `code/backend/src/purchase_os/procurement/evidence_summary.py` | 331 | 根据库存、合同、预算和供应商风险写采购证据摘要。 |
| `code/backend/src/purchase_os/procurement/flow.py` | 450 | 采购异常处理的 TriggerFlow。证据不足先补证，策略拒绝单独阻断。 |
| `code/backend/src/purchase_os/procurement/nodes/__init__.py` | 52 | Procurement TriggerFlow node package. |
| `code/backend/src/purchase_os/procurement/nodes/approval.py` | 142 | Approval request, pause, resume and decision nodes. |
| `code/backend/src/purchase_os/procurement/nodes/evidence.py` | 360 | Evidence intake, queries, review, pause and supplement nodes. |
| `code/backend/src/purchase_os/procurement/nodes/policy.py` | 116 | Draft the business patch and evaluate the control-plane policy. |
| `code/backend/src/purchase_os/procurement/nodes/writeback.py` | 154 | ERP writeback, compensation and terminal nodes. |
| `code/backend/src/purchase_os/procurement/policy.py` | 68 | 采购补丁的宿主策略。允许、拒绝和需要审批都在这里判定，不交给模型。 |
| `code/backend/src/purchase_os/procurement/risk.py` | 48 | 采购的审批文案。 |
| `code/backend/src/purchase_os/procurement/scenario.py` | 27 | 按申请、授权范围和外部系统结果运行采购编排。 |
| `code/backend/src/purchase_os/procurement/service.py` | 831 | 一次采购。校验通过后，同一张补丁完成编排、授权、回写、记账和观测。 |
| `code/backend/src/purchase_os/rag/__init__.py` | 10 | 文稿检索。读取、切片和权限过滤在这里完成，业务查询词由调用方传入。 |
| `code/backend/src/purchase_os/rag/corpus.py` | 214 | 读取原始文稿并切片。没有文稿时退回内置手册和 BOM。 |
| `code/backend/src/purchase_os/rag/retrieve.py` | 38 | 按权限标签和查询词筛选文稿切片，返回可引用的证据。 |
| `code/backend/src/purchase_os/resources/__init__.py` | 1 | 随包发布的静态资源。 |
| `code/backend/src/purchase_os/runtime/__init__.py` | 1 | 组合根：把任务基础设施和采购/工单业务服务接起来，不放业务规则。 |
| `code/backend/src/purchase_os/runtime/assistant_worker.py` | 162 | 助手 worker：从 assistant_jobs 取一条，执行 start 或 resume。 |
| `code/backend/src/purchase_os/runtime/queue_worker.py` | 212 | 常驻后台。队列空时只等待，取出任务号后按统一步骤跑采购或工单。 |
| `code/backend/src/purchase_os/runtime/registry_server.py` | 119 | 独立工具注册中心 HTTP 服务。 |
| `code/backend/src/purchase_os/runtime/resource_limits.py` | 227 | MCP 资源限制：请求体、工具并发、租户配额、响应大小和限流。 |
| `code/backend/src/purchase_os/runtime/task_flows.py` | 130 | 采购和工单共用的队列步骤。具体业务仍在各自的 service。 |
| `code/backend/src/purchase_os/settings.py` | 823 | 运行时配置层。 |
| `code/backend/src/purchase_os/task_ports.py` | 65 | 业务侧使用的任务端口。 |
| `code/backend/src/purchase_os/tasks/__init__.py` | 1 | 任务库和队列表的纯基础设施；业务流程绑定在 purchase_os.runtime。 |
| `code/backend/src/purchase_os/tasks/adapters.py` | 79 | 任务端口的 SQLite 适配器：业务侧不直接 import 本模块。 |
| `code/backend/src/purchase_os/tasks/api.py` | 258 | 接收请求：先写任务库，再把任务编号放进队列。 |
| `code/backend/src/purchase_os/tasks/assistant_queue.py` | 138 | 助手任务队列：HTTP 只入队，worker 负责跑计划和恢复。 |
| `code/backend/src/purchase_os/tasks/database.py` | 164 | 任务库和任务编号队列共用一个 SQLite 文件。 |
| `code/backend/src/purchase_os/tasks/worker.py` | 72 | 任务库演示推进。只改任务表状态，不执行采购或工单。正式执行在 runtime.queue_worker。 |
| `code/backend/src/purchase_os/tools/__init__.py` | 1 | 工具注册中心的数据与目录。P0 只提供盘点清单。 |
| `code/backend/src/purchase_os/tools/admin.py` | 193 | 工具注册中心的管理端存储和变更审计。 |
| `code/backend/src/purchase_os/tools/models.py` | 113 | 工具注册中心的数据模型。 |
| `code/backend/src/purchase_os/tools/registry.py` | 239 | 工具注册中心。 |
| `code/backend/src/purchase_os/tools/remote.py` | 41 | 独立注册中心服务的客户端。 |
| `code/backend/src/purchase_os/tools/runtime.py` | 52 | 工具注册表到实际 handler 的绑定。 |
| `code/backend/src/purchase_os/work_orders/__init__.py` | 1 | 设备工单。入口、流程和补丁放在这里。故障查询词在 knowledge.py，文稿检索在 rag。 |
| `code/backend/src/purchase_os/work_orders/diagnosis.py` | 224 | 工单诊断摘要：模型可用时用模型，不可用时保留宿主摘要。 |
| `code/backend/src/purchase_os/work_orders/flow.py` | 812 | 设备工单的 TriggerFlow。信息不足或知识过期时不起草，确认后才写 CRM。 |
| `code/backend/src/purchase_os/work_orders/knowledge.py` | 28 | 从工单故障描述整理查询词。文稿检索由 MCP 的 search_documents 完成。 |
| `code/backend/src/purchase_os/work_orders/patch.py` | 57 | 把诊断结果收成 CRM 工单补丁。 |
| `code/backend/src/purchase_os/work_orders/service.py` | 538 | 一次设备工单。跑完流程后记账，并在已有补丁时做观测。 |

## 4. 测试文件

| 文件 | 行数 | 测试方法 |
| --- | ---: | ---: |
| `code/backend/tests/test_accounts.py` | 77 | 6 |
| `code/backend/tests/test_approval_admin.py` | 95 | 3 |
| `code/backend/tests/test_approval_trace.py` | 90 | 2 |
| `code/backend/tests/test_architecture.py` | 191 | 10 |
| `code/backend/tests/test_assistant_api.py` | 274 | 8 |
| `code/backend/tests/test_assistant_conflict.py` | 48 | 1 |
| `code/backend/tests/test_assistant_contracts.py` | 161 | 5 |
| `code/backend/tests/test_assistant_gateway.py` | 195 | 9 |
| `code/backend/tests/test_assistant_http_queue.py` | 121 | 2 |
| `code/backend/tests/test_assistant_plan.py` | 543 | 16 |
| `code/backend/tests/test_assistant_queue.py` | 87 | 4 |
| `code/backend/tests/test_assistant_react.py` | 194 | 5 |
| `code/backend/tests/test_assistant_store.py` | 72 | 4 |
| `code/backend/tests/test_clear_tasks.py` | 69 | 1 |
| `code/backend/tests/test_conflict_metrics.py` | 62 | 4 |
| `code/backend/tests/test_container_assets.py` | 83 | 6 |
| `code/backend/tests/test_context_budget.py` | 66 | 3 |
| `code/backend/tests/test_contract.py` | 60 | 5 |
| `code/backend/tests/test_environment_retry.py` | 209 | 7 |
| `code/backend/tests/test_gate_facts.py` | 67 | 2 |
| `code/backend/tests/test_gateway.py` | 377 | 18 |
| `code/backend/tests/test_grounding.py` | 79 | 5 |
| `code/backend/tests/test_llm.py` | 411 | 15 |
| `code/backend/tests/test_llm_gateway.py` | 252 | 7 |
| `code/backend/tests/test_local_ledger.py` | 57 | 2 |
| `code/backend/tests/test_login_session.py` | 60 | 3 |
| `code/backend/tests/test_mcp_lazy.py` | 91 | 3 |
| `code/backend/tests/test_mcp_principal.py` | 102 | 6 |
| `code/backend/tests/test_mcp_refresh.py` | 73 | 2 |
| `code/backend/tests/test_mcp_router.py` | 131 | 4 |
| `code/backend/tests/test_memory_store.py` | 481 | 23 |
| `code/backend/tests/test_observe.py` | 32 | 1 |
| `code/backend/tests/test_opa_eval.py` | 79 | 4 |
| `code/backend/tests/test_ops.py` | 295 | 14 |
| `code/backend/tests/test_orchestration.py` | 50 | 2 |
| `code/backend/tests/test_paths.py` | 74 | 5 |
| `code/backend/tests/test_pilot.py` | 76 | 2 |
| `code/backend/tests/test_policy.py` | 73 | 6 |
| `code/backend/tests/test_purchase.py` | 249 | 12 |
| `code/backend/tests/test_purchase_start.py` | 35 | 3 |
| `code/backend/tests/test_registry_service.py` | 77 | 2 |
| `code/backend/tests/test_resource_limits.py` | 122 | 4 |
| `code/backend/tests/test_retrieve.py` | 29 | 1 |
| `code/backend/tests/test_risk.py` | 56 | 4 |
| `code/backend/tests/test_runtime_security.py` | 63 | 3 |
| `code/backend/tests/test_safe_fs.py` | 87 | 6 |
| `code/backend/tests/test_sandbox_audit.py` | 48 | 2 |
| `code/backend/tests/test_session_concurrency.py` | 80 | 3 |
| `code/backend/tests/test_session_store.py` | 55 | 3 |
| `code/backend/tests/test_settings.py` | 672 | 31 |
| `code/backend/tests/test_task_cas.py` | 64 | 3 |
| `code/backend/tests/test_task_identity.py` | 237 | 7 |
| `code/backend/tests/test_tasks.py` | 150 | 6 |
| `code/backend/tests/test_tool_admin.py` | 126 | 3 |
| `code/backend/tests/test_tool_inventory.py` | 67 | 2 |
| `code/backend/tests/test_tool_permissions.py` | 403 | 19 |
| `code/backend/tests/test_tool_registry.py` | 110 | 5 |
| `code/backend/tests/test_version.py` | 21 | 2 |
| `code/backend/tests/test_waiting_list.py` | 408 | 9 |
| `code/backend/tests/test_work_order.py` | 413 | 14 |
| `code/backend/tests/test_work_order_diagnosis.py` | 183 | 6 |

## 5. 工具目录

| tool_id | 副作用 | ReAct | 风险 |
| --- | --- | --- | --- |
| `procurement.inventory.query` | read | 是 | low |
| `procurement.material.suppliers` | read | 是 | low |
| `procurement.contract.retrieve` | read | 是 | low |
| `procurement.budget.check` | read | 是 | low |
| `procurement.supplier.risk` | read | 是 | low |
| `procurement.approval.request` | approval | 否 | medium |
| `procurement.erp.write` | write | 否 | high |
| `work_order.equipment.profile` | read | 否 | low |
| `work_order.equipment.history` | read | 否 | low |
| `knowledge.documents.search` | read | 是 | low |
| `work_order.spare_parts.query` | read | 否 | low |
| `work_order.create` | write | 否 | high |
| `work_order.feedback.record` | write | 否 | low |

## 6. API 路径

- `/api/admin/approval-tokens`
- `/api/admin/approval-tokens/`
- `/api/admin/approval-tokens/audit`
- `/api/admin/approval-tokens/recover`
- `/api/admin/approval-tokens/stats`
- `/api/admin/approvals/`
- `/api/admin/memory/audit`
- `/api/admin/metrics/task-conflicts`
- `/api/admin/metrics/task-conflicts/alerts`
- `/api/admin/sandbox/audit`
- `/api/admin/sessions`
- `/api/admin/sessions/`
- `/api/admin/tools`
- `/api/assistant/material-suppliers`
- `/api/assistant/memories`
- `/api/assistant/memories/`
- `/api/assistant/memories/review`
- `/api/assistant/memories/stats`
- `/api/assistant/sessions`
- `/api/assistant/sessions/`
- `/api/assistant/tasks`
- `/api/assistant/tasks/`
- `/api/health`
- `/api/login`
- `/api/logout`
- `/api/me`
- `/api/purchase`
- `/api/purchase/approval`
- `/api/purchase/cancel`
- `/api/purchase/evidence`
- `/api/session/refresh`
- `/api/task`
- `/api/waiting`
- `/api/work-order`
- `/api/work-order/approval`
- `/api/work-order/cancel`

## 7. 环境变量

- `AGENTOS_LLM_LIVE`
- `AGENTOS_LLM_RETRIES`
- `AGENTOS_LLM_TIMEOUT`
- `AGENTOS_MCP_CONCURRENCY_WAIT`
- `AGENTOS_MCP_HOST`
- `AGENTOS_MCP_JWT_ALGORITHM`
- `AGENTOS_MCP_JWT_AUDIENCE`
- `AGENTOS_MCP_JWT_ISSUER`
- `AGENTOS_MCP_JWT_JWKS_URI`
- `AGENTOS_MCP_JWT_PUBLIC_KEY`
- `AGENTOS_MCP_MAX_CONCURRENCY`
- `AGENTOS_MCP_MAX_CONNECTIONS`
- `AGENTOS_MCP_MAX_REQUEST_BYTES`
- `AGENTOS_MCP_MAX_RESPONSE_BYTES`
- `AGENTOS_MCP_MAX_TENANT_CONCURRENCY`
- `AGENTOS_MCP_MTLS_CA`
- `AGENTOS_MCP_MTLS_CERT`
- `AGENTOS_MCP_MTLS_KEY`
- `AGENTOS_MCP_PATH`
- `AGENTOS_MCP_PORT`
- `AGENTOS_MCP_RATE_BURST`
- `AGENTOS_MCP_RATE_PER_SECOND`
- `AGENTOS_MCP_READ_TOKEN`
- `AGENTOS_MCP_READ_URL`
- `AGENTOS_MCP_ROUTES`
- `AGENTOS_MCP_TLS_CA`
- `AGENTOS_MCP_TLS_CERT`
- `AGENTOS_MCP_TLS_KEY`
- `AGENTOS_MCP_TOKEN`
- `AGENTOS_MCP_TOKENS`
- `AGENTOS_MCP_TOOLS_TTL`
- `AGENTOS_MCP_USER_TOKENS`
- `AGENTOS_MCP_WRITE_TOKEN`
- `AGENTOS_MCP_WRITE_URL`
- `ASSISTANT_CONFLICT_ALERT_MIN_OPERATIONS`
- `ASSISTANT_CONFLICT_FAILURE_THRESHOLD`
- `ASSISTANT_CONFLICT_HISTORY_DAYS`
- `ASSISTANT_CONTEXT_MAX_TOKENS`
- `ASSISTANT_EMBEDDING_API_KEY`
- `ASSISTANT_EMBEDDING_BATCH_SIZE`
- `ASSISTANT_EMBEDDING_MODEL`
- `ASSISTANT_EMBEDDING_RETRIES`
- `ASSISTANT_EMBEDDING_TIMEOUT_SECONDS`
- `ASSISTANT_EMBEDDING_URL`
- `ASSISTANT_MEMORY_DECAY_DAYS`
- `ASSISTANT_MEMORY_MIN_SCORE`
- `ASSISTANT_MEMORY_SHARED_TENANTS`
- `ASSISTANT_MEMORY_TOP_K`
- `ASSISTANT_MEMORY_TTL_DAYS`
- `ASSISTANT_MEMORY_VECTOR`
- `ASSISTANT_REACT_REFLECTION`
- `OPA_TIMEOUT`
- `OPA_URL`
- `PURCHASE_OS_APPROVAL_CLAIM_TTL_SECONDS`
- `PURCHASE_OS_APPROVAL_DB`
- `PURCHASE_OS_APPROVAL_SECRET`
- `PURCHASE_OS_APPROVAL_TTL_SECONDS`
- `PURCHASE_OS_ASSISTANT_DIR`
- `PURCHASE_OS_ASSISTANT_QUEUE`
- `PURCHASE_OS_DATA_DIR`
- `PURCHASE_OS_ENV_FILE`
- `PURCHASE_OS_EXAMPLES_DIR`
- `PURCHASE_OS_FRONTEND_DIR`
- `PURCHASE_OS_HOST`
- `PURCHASE_OS_KNOWLEDGE_DIR`
- `PURCHASE_OS_MAX_WRITE_BYTES`
- `PURCHASE_OS_MCP_TOOL_SET`
- `PURCHASE_OS_MEMORY_DB`
- `PURCHASE_OS_METRICS_DB`
- `PURCHASE_OS_NUMBER_DB`
- `PURCHASE_OS_PORT`
- `PURCHASE_OS_PROJECT_ROOT`
- `PURCHASE_OS_REGISTRY_HOST`
- `PURCHASE_OS_REGISTRY_PORT`
- `PURCHASE_OS_REGISTRY_TOKEN`
- `PURCHASE_OS_SANDBOX_AUDIT`
- `PURCHASE_OS_SECRETS_DISABLE`
- `PURCHASE_OS_SECRETS_FILE`
- `PURCHASE_OS_SESSION_DB`
- `PURCHASE_OS_SESSION_TTL_SECONDS`
- `PURCHASE_OS_SNAPSHOT_DIR`
- `PURCHASE_OS_TASK_DB`
- `PURCHASE_OS_USAGE_DB`
- `PURCHASE_OS_WORKER_MAX_RETRY`
- `PURCHASE_OS_WORKER_POLL`
- `PURCHASE_OS_WORKER_RETRY`

## 8. 校验和

| 对象 | SHA-256 |
| --- | --- |
| `code/backend/pyproject.toml` | `f4c512e20ad7a8a7fd3965e77b1fe050603fd82f63482b382312851b40bbae0d` |
| `code/backend/requirements.lock` | `a78cd9370d160e58370454f405fc86f82bcb0fd129e747b5d4be224931221836` |
| 源码与测试树 | `b72b551efecf6f181f7e1ebfa70cce6f54f3db51b7560890bc33dbc906e98148` |
