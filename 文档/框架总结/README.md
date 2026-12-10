# 采购 OS 可复用框架总结

> 基于 2026-12 当前代码整理。这不是接口手册，而是把项目拆成可复用的工程框架：每个功能点说明“是什么、怎么实现、为什么这样做、离生产级还差什么”。

## 1. 项目定位

当前实现是一个**可运行的模块化单体参考实现**，覆盖：

```text
采购异常处理
设备工单诊断
对话式采购助手
模型网关与工具调用
MCP 能力边界
OPA 策略与一次性审批
任务队列与暂停恢复
Session、长期记忆与上下文预算
Trace、指标、审计和评估
```

成熟度判断：

```text
功能演示：可以
内部试点：有条件可以
正式生产：还不到
```

## 2. 一张图看全链路

```text
浏览器 / CLI
   │
   ▼
HTTP API（登录 Session、权限视图）
   │
   ├── 采购/工单：先写任务库，再把任务号入队
   │        │
   │        ▼
   │   queue-worker（按任务当前状态推进一步）
   │        │
   │        ▼
   │   TriggerFlow 业务流程
   │     ├── 证据采集 / 工单知识
   │     ├── BusinessPatch 契约
   │     ├── OPA 策略
   │     ├── 人工审批（HMAC 一次性令牌）
   │     ├── ERP/CRM 回写（幂等、重试、补偿）
   │     └── Trace / Audit / Eval
   │
   └── 助手：任务入库 + 助手队列
            │
            ▼
      assistant-worker
            ├── 计划 Plan / Goal
            ├── 槽位收集
            ├── ReAct 工具循环
            └── Session / Memory
```

## 3. 分层与依赖方向

```text
api / cli
  └── application（用例、端口、依赖装配）
        └── procurement / work_orders / assistant
              └── domain / contract / identity
                    └── connectors / persistence / llm / observe / policy
```

关键约束：

- 业务层不直接依赖 SQLite、MCP 客户端或具体模型供应商；
- `application/ports.py` 用 Protocol 定义任务、快照、助手、连接器和模型网关；
- `application/dependencies.py` 是默认组合根；
- `api` 只负责 HTTP 解析和错误映射；
- `runtime` 负责进程入口和运行参数；
- `lint-imports` 定义分层边界。

## 4. 文档地图

| 文档 | 功能点 | 重点 |
| --- | --- | --- |
| [01-整体架构与模块边界](01-整体架构与模块边界.md) | 模块化单体、端口与适配器 | 哪些层可以复用，替换点在哪 |
| [02-配置与运行骨架](02-配置与运行骨架.md) | 配置、密钥、启动入口 | 如何复制一套运行环境 |
| [03-任务内核与可靠恢复](03-任务内核与可靠恢复.md) | 任务行、队列、幂等、恢复 | 长任务不丢状态的最小内核 |
| [04-采购异常流程](04-采购异常流程.md) | 证据、补丁、策略、审批、回写 | 高风险写回的完整闭环 |
| [05-工单诊断流程](05-工单诊断流程.md) | 故障分类、知识、工单、反馈 | 诊断型 Agent 的流程模板 |
| [06-助手会话与记忆](06-助手会话与记忆.md) | Session、Plan、槽位、ReAct、Memory | 对话式任务的操作系统 |
| [07-模型网关与工具回路](07-模型网关与工具回路.md) | 路由、模型调用、费用、工具循环 | 把模型关进可控边界 |
| [08-MCP权限审批与策略](08-MCP权限审批与策略.md) | MCP、能力、OPA、一次性审批 | 工具和写操作的治理 |
| [09-可观测性与安全沙盒](09-可观测性与安全沙盒.md) | Trace、指标、审计、评估、沙盒 | 过程可解释、可追责 |
| [10-API前端与交付](10-API前端与交付.md) | HTTP、登录、轮询、页面 | 最小可交付界面 |
| [11-测试版本与工程化](11-测试版本与工程化.md) | 测试、CI、版本、文档 | 项目如何持续演进 |
| [12-生产级差距与复用清单](12-生产级差距与复用清单.md) | 差距、优先级、复用矩阵 | 从试点到生产的路线 |
| [13-运行进程与调用链](13-运行进程与调用链.md) | 7 个 console script | 进程入口、调用关系、共享状态和业务时序 |

## 5. 可直接复用的框架

| 可复用能力 | 代码抽象 | 替换点 | 适用场景 |
| --- | --- | --- | --- |
| 任务持久化 | `tasks/database.py`、`tasks/api.py` | SQLite → PostgreSQL/任务服务 | 长任务、人工审批、可恢复流程 |
| 任务执行绑定 | `runtime/task_flows.py::FlowBinding` | 增加新任务种类 | 多业务共用一套队列 |
| 流程编排 | TriggerFlow 节点 + `when/route` | 换编排引擎 | 有暂停、恢复、补偿的业务 |
| 写操作治理 | `BusinessPatch` + OPA + 审批令牌 | 换策略引擎/审批系统 | ERP/CRM 等高风险写回 |
| 助手计划 | `assistant/plan_service.py`、`plan_flow.py` | 换 Planner | 对话式多步骤任务 |
| 模型网关 | `llm/gateway.py`、`router.py`、`call.py` | 换供应商/路由策略 | 多模型、成本与数据分级 |
| 工具注册 | `tools/registry.py`、`tools/runtime.py` | 换工具目录/租户 | 多工具、多环境发布 |
| MCP 边界 | `mcp_tools/server.py`、`mcp_link/` | 换企业连接器 | 工具进程隔离 |
| 一次性审批 | `identity/approval.py`、`persistence/approval_store.py` | 换审批中心 | 不可重放的写操作 |
| 观测与审计 | `observe/otel_observability.py`、`tool_audit.py` | 接 OTel 后端 | 需要追责和评估的 Agent |

## 6. 最短复用路径

如果要把这套框架复用到另一个业务，建议按下面顺序替换：

1. **保留** `application/ports.py`、`BusinessPorts`、任务内核和 TriggerFlow 骨架；
2. 替换 `procurement` / `work_orders` 为新的领域流程；
3. 替换 `connectors` 或 `mcp_link` 为企业系统适配器；
4. 保留 `BusinessPatch`、OPA、审批令牌和写回幂等；
5. 替换 `assistant` 的槽位、计划和工具目录；
6. 保留 `settings`、`.env.secrets`、Trace、Audit、Eval；
7. 最后再替换 API/前端和部署拓扑。

## 7. 生产级结论

当前最值得复用、也最需要补生产能力的部分：

```text
最成熟：模块边界、任务内核、流程编排、审批契约
中等：助手计划、模型网关、MCP、工具注册
最薄弱：企业身份、租户强隔离、队列可靠性、数据可靠性、真实系统集成、运维观测
```

详细差距、优先级和验收项见 [12-生产级差距与复用清单](12-生产级差距与复用清单.md)。

## 8. 相关文档

- [项目功能](../项目功能.md)
- [完整流程图](../完整流程图.md)
- [生产级差距评估](../../code/docs/生产级差距评估.md)
- [流程编排](../../code/docs/architecture/流程编排.md)
- [Session 与记忆分层](../../code/docs/architecture/Session与记忆分层.md)
- [MCP 集成概念与实现](../../code/docs/architecture/MCP集成概念与实现.md)
- [工具调用回路](../../code/docs/architecture/工具调用回路.md)
- [环境变量参考](../../code/docs/环境变量参考.md)
