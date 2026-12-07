# 运行数据目录说明

当前默认数据目录是：

```text
code/var/
```

由 `PURCHASE_OS_DATA_DIR` 覆盖。测试和容器会指向临时目录或 `/data`，不要把这里的路径当成唯一位置。

## 1. 目录总览

```text
code/var/
├── users.json
├── tasks.sqlite3
├── document_numbers.sqlite3
├── llm_usage.sqlite3
├── login_sessions.sqlite3
├── approvals.sqlite3
├── assistant_memory.sqlite3
├── task_conflict_metrics.sqlite3
├── sandbox_audit.jsonl
├── assistant/
│   ├── tasks/<task_id>.json
│   ├── sessions/<session_id>.json
│   ├── idempotency.json
│   └── queue.sqlite3
└── memory_store/
    ├── snapshots/<run_id>.json
    ├── waiting/<tenant>/<key>.json
    ├── facts/<task_id>.json
    ├── writes/<tenant>/<key>.json
    ├── timeouts/<tenant>/<key>.json
    └── feedback/<tenant>/<key>.json
```

这些文件都是运行时数据，已在 `.gitignore` 中忽略。

## 2. users.json

登录账号。默认有三个账号：

| 用户名 | 角色 |
| --- | --- |
| `admin` | admin |
| `rd` | rd |
| `user` | user |

默认账号的密码与用户名相同，只用于本机演示。新用户名首次登录会自动注册，权限为 `user`。

每个账号：

| 字段 | 作用 |
| --- | --- |
| `user_id` | 登录用户名，也是租户 |
| `role` | `admin`、`rd`、`user` |
| `password` | `sha256("purchase-os:" + 密码)`，不是明文 |

用户名规则：2–32 位字母、数字、下划线或中文；保留用户名 `admin`、`rd`、`user` 不能注册。

## 3. 任务与单号

### tasks.sqlite3

采购/工单任务库：

| 表 | 作用 |
| --- | --- |
| `tasks` | 任务主状态、物料、审批、原因 |
| `task_queue` | 待处理任务号 |
| `task_jobs` | 任务种类、幂等键、用户、请求体、恢复输入 |
| `purchase_records` | 完成任务与外部回写收据 |

任务行是状态来源；队列只存任务号。

### document_numbers.sqlite3

`numbers` 表，按 `PR/WO + 用户 + 日期` 计数。

```text
PR-20261121-zhangsan-0007
WO-20261121-zhangsan-0003
```

采购申请号和工单号分开计数，至少 4 位序号。

### llm_usage.sqlite3

模型调用用量与费用记录。

### login_sessions.sqlite3

登录 Session。只存 token 哈希，支持过期、滑动续期、撤销。

### approvals.sqlite3

审批令牌：

- `approval_tokens`：一次性领取/消费记录；
- `approval_admin_audit`：管理端撤销/恢复审计。

### task_conflict_metrics.sqlite3

任务冲突指标与告警历史。

## 4. assistant/

助手任务和队列：

```text
assistant/tasks/<task_id>.json     任务、消息、计划、幂等记录
assistant/sessions/<session_id>.json 会话
assistant/idempotency.json         请求幂等索引
assistant/queue.sqlite3            助手作业队列
```

助手任务落盘失败只记警告，不把对话请求打成 500。

## 5. memory_store/

采购和工单的现场账本。连接器本身不写这些文件。

### snapshots

每次运行一份流程快照，文件名是运行号；包含当时申请/工单、补丁、证据、任务状态和轨迹。

### waiting

暂停现场。左栏「进行中」读这里。

常见字段：

| 字段 | 作用 |
| --- | --- |
| `kind` | `purchase` / `work_order` |
| `interrupt_type` | `evidence` 补证；`approval` 审批/确认 |
| `task_id` | 任务号 |
| `patch_id` | 补丁号 |
| `run_id` | 对应快照文件名 |
| `user_id` / `tenant_id` | 发起人和租户 |
| `missing_evidence_sources` | 采购还缺哪些证据 |

恢复后等待文件会删除；只删 `waiting` 不删快照，快照会变成无法恢复的孤儿。

### facts

按任务号保存最新审批/写回事实；快照在恢复后不会更新，这里单独落一份。

### writes

回写幂等账。一个租户 + 一个幂等键一个文件；记录回写编号、目标系统、目标对象、用户和是否首次写入。

### timeouts

外写超时记录。同一租户、种类、幂等键只保留第一次。

### feedback

工单写入 CRM 成功后的现场反馈，按租户和工单号保存。

## 6. knowledge

知识文稿不在 `var/`，默认在：

```text
code/backend/src/purchase_os/resources/knowledge/materials/
```

可用 `PURCHASE_OS_KNOWLEDGE_DIR` 覆盖。文稿带版本、权限标签和废止标记。

## 7. 清理与测试

- 测试使用进程级临时目录，不读写 `code/var/`；
- 清空界面的「进行中」应删除 `memory_store/waiting/` 下对应 JSON；
- 不要只删快照或只删等待索引，否则恢复链会断；
- 不要提交 `var/`、`assistant/`、`memory_store/`、SQLite 或密钥。
