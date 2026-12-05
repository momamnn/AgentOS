# Session 与记忆分层

本文说明当前项目的 Session、Task 和记忆分层设计，以及“先分开 Session 和 Task”的 P0 改造。

## 1. 结论

```text
Session：显式会话实体
Task：会话下的执行单元
记忆：按用途分层，但还没有统一 Memory Service
```

关系：

```text
Session
  ├─ TaskRun
  │    ├─ Snapshot
  │    ├─ Waiting
  │    └─ Facts
  └─ 消息历史
```

## 2. P0 改造前的状态

之前：

```text
task_id = 会话 ID
```

- `continue_assistant(task_id)`
- `resume_assistant(task_id)`
- `task_detail(task_id)`

问题：

```text
任务和执行被当成会话
领域 Session 模型没有接入
```

## 3. P0 改造后的模型

### Session

持久化文件：

```text
<assistant_dir>/sessions/<session_id>.json
```

字段：

```text
session_id
tenant_id
user_id
task_ids
status
title
created_at
updated_at
```

### Task

任务文件：

```text
<assistant_dir>/tasks/<task_id>.json
```

新增字段：

```text
session_id
```

关系：

```text
一个 Session 可以有多个 Task
一个 Task 只属于一个 Session
```

## 4. API

### 启动任务

```http
POST /api/assistant/tasks
```

请求可以带：

```json
{
  "text": "采购 10 个 MOTOR-42",
  "session_id": "sess_xxx"
}
```

不传：

```text
自动创建新 Session
```

传了：

```text
任务挂到已有 Session
```

### 会话列表

```http
GET /api/assistant/sessions
```

返回：

```json
{
  "items": [
    {
      "session_id": "sess_xxx",
      "title": "采购 10 个 MOTOR-42",
      "status": "active",
      "task_ids": ["intent_xxx"],
      "task_count": 1,
      "updated_at": 0
    }
  ]
}
```

### 会话详情

```http
GET /api/assistant/sessions/{session_id}
```

返回：

```text
session
tasks
```

### 原任务接口

```text
GET  /api/assistant/tasks
GET  /api/assistant/tasks/{task_id}
POST /api/assistant/tasks/{task_id}/continue
POST /api/assistant/tasks/{task_id}/resume
POST /api/assistant/tasks/{task_id}/cancel
```

保持可用；task 返回值新增：

```text
session_id
```

## 4.1 登录 Session 生产化

登录会话不再只存在内存：

```text
<data>/login_sessions.sqlite3
```

字段：

```text
session_id
token_hash
user_id
created_at
last_seen_at
expires_at
revoked_at
```

特性：

```text
只存 token 哈希
TTL
滑动续期
token 轮换
logout 撤销
多进程共享 SQLite
```

接口：

```text
POST /api/logout
POST /api/session/refresh
GET  /api/admin/sessions
POST /api/admin/sessions/{session_id}/revoke
```

## 4.2 会话并发与幂等

### Session 文件锁

同一 Session 的读改写通过：

```text
sessions/.<session_id>.lock
```

跨进程文件锁串行化。

### 单活跃任务

`AssistantStore.active_task()`：

```text
queued / running
```

存在时：

```text
同一 Session 不允许再创建任务
```

### start 幂等

```text
Idempotency-Key
→ assistant 全局幂等索引
→ 相同 key + 相同文本返回同一 task
→ 不同文本拒绝
```

### continue 幂等

任务内：

```text
operations["continue:<key>"]
```

同一 key：

```text
不重复追加用户消息
不重复增加 turns
```

### resume 幂等

```text
operations["resume:<resume_operation_id>"]
```

重复操作不会再次入队。

### turns

```text
start → 1
continue/resume → +1
```

## 4.3 上下文预算与滚动摘要

[`assistant/context.py`](../../backend/src/purchase_os/assistant/context.py)

配置：

```text
ASSISTANT_CONTEXT_MAX_TOKENS=4000
```

任务字段：

```text
context_summary
context_message_count
context_facts
context_trimmed
history
```

规则：

```text
总预算内 → 全量 messages
超预算   → 重要事实 + 滚动摘要 + 近期窗口
```

重要事实来自：

```text
plan.goals[].slots
purchase_task_id
goal status
business_request_id
```

`messages` 仍保留全量，`history` 只保存给模型的压缩上下文。

## 4.4 任务级 version / CAS

每次任务保存都会：

```text
读取磁盘 version
比较 expected version
一致 → version + 1 写入
不一致 → TaskConflict
```

任务锁：

```text
tasks/.<task_id>.lock
```

保护范围：

```text
读取 version
CAS 比较
写入 task
```

效果：

```text
API 和 worker 同时修改同一 task
→ 后写者得到冲突
→ 不再静默覆盖
```

当前处理：

```text
TaskConflict 向 API 返回 400
```

不自动重试，避免把旧状态重新覆盖到新状态。

## 4.5 长期记忆与可选向量召回

存储：

```text
<data>/assistant_memory.sqlite3
```

作用域：

```text
user_id + tenant_id
```

记录：

```text
memory_id
kind
text
source_session_id
source_task_id
metadata
embedding
```

接口：

```text
GET  /api/assistant/memories
POST /api/assistant/memories
POST /api/assistant/memories/{memory_id}/delete
```

召回：

```text
keyword overlap
+ 可选本地哈希向量 cosine
```

配置：

```text
ASSISTANT_MEMORY_VECTOR=false
ASSISTANT_MEMORY_TOP_K=5
```

召回结果以 system history 注入，不进入 messages 本身。

### 记忆治理

自动提炼：

```text
句子包含 以后 / 默认 / 记住 / 偏好 / 优先 / 习惯
→ 写入 preference
→ review_status = pending
```

P0 收紧：

```text
排除问句
排除否定句
排除价格/合同/审批/权限/库存等交易信息
排除“以后再说”之类泛化短语
rejected 记忆不会被自动提取复活
```

召回最低分：

```text
ASSISTANT_MEMORY_MIN_SCORE=1.0
```

记忆注入使用：

```text
指令性内容过滤
<memory_data> 数据边界
```

P1 记忆治理：

```text
source = manual / auto
reviewed_by / reviewed_at / last_confirmed_at
confidence
topic
supersedes / superseded_by
```

覆盖规则：

```text
同 user + tenant + preference + topic
新偏好 approved
→ 旧偏好 active = 0
→ 记录 superseded_by
```

过期降权：

```text
ASSISTANT_MEMORY_DECAY_DAYS=7
临近过期按剩余时间降低召回分
```

人工确认：

```text
GET  /api/assistant/memories?status=all
POST /api/assistant/memories/{memory_id}/review
POST /api/assistant/memories/review
GET  /api/assistant/memories/stats
```

只有：

```text
review_status = approved
```

才会被召回。

批量审核：

```text
memory_ids + approve
```

审核统计：

```text
pending / approved / rejected
reviewed_last_24h
```

跨租户共享：

```text
visibility = shared
shared_tenants = [...]
ASSISTANT_MEMORY_SHARED_TENANTS=tenant-a,tenant-b
```

只有白名单租户可以接收共享记忆。

前端左栏新增「记忆」入口，可以：

```text
查看待确认偏好
通过 / 拒绝
删除已确认记忆
```

过期：

```text
ASSISTANT_MEMORY_TTL_DAYS=30
```

默认 30 天；过期后：

```text
active = 0
audit event = expired
```

脱敏：

```text
邮箱
手机号
身份证
银行卡
sk- / Bearer 密钥
```

删除审计：

```text
audit event = deleted
GET /api/admin/memory/audit
```

外部 embedding：

```text
ASSISTANT_EMBEDDING_URL
ASSISTANT_EMBEDDING_MODEL
ASSISTANT_EMBEDDING_API_KEY
ASSISTANT_EMBEDDING_TIMEOUT_SECONDS=8
ASSISTANT_EMBEDDING_RETRIES=1
ASSISTANT_EMBEDDING_BATCH_SIZE=32
```

缓存：

```text
assistant_embedding_cache
跨进程 SQLite 缓存
TTL 24h
```

后台补算：

```text
scripts/ops/backfill-memory-embeddings.py
```

失败自动回退本地哈希向量。

### 冲突重试

```text
TaskConflict → API 409
start / continue / resume 最多尝试 3 次
```

指标：

```text
operations
conflicts_409
retries
final_failures
failure_rate
retry_rate
```

按日轮转：

```text
task_conflict_metric_history
task_conflict_alerts
```

告警：

```text
ASSISTANT_CONFLICT_FAILURE_THRESHOLD=0.2
ASSISTANT_CONFLICT_ALERT_MIN_OPERATIONS=20
```

查询：

```text
GET /api/admin/metrics/task-conflicts
GET /api/admin/metrics/task-conflicts/alerts
```

## 5. 持久化

[`persistence/assistant_store.py`](../../backend/src/purchase_os/persistence/assistant_store.py)

新增：

```text
sessions_dir
sessions
create_session()
get_session()
save_session()
visible_sessions()
_ensure_session()
```

### 保存任务

```text
save(task)
→ 找/建 session
→ task_ids 去重加入
→ 保存 session
→ 保存 task
```

### 删除任务

```text
delete(task_id)
→ 从 session.task_ids 移除
```

### 重置

```text
reset()
→ 清 sessions/
→ 清 tasks/
→ 清幂等索引
```

## 6. 领域模型

[`domain/models.py`](../../backend/src/purchase_os/domain/models.py)

```python
class Session:
    session_id
    tenant_id
    user_id
    task_ids
    status
    title
    created_at
    updated_at
```

现在 `AssistantStore.create_session()` 使用这个模型生成会话记录，不再是完全未接入的预留模型。

## 7. 记忆分层

### L1 工作记忆

```text
plan
goals
slots
observations
```

生命周期：

```text
一次执行
```

### L2 会话短期记忆

```text
messages
history
```

存储：

```text
tasks/<task_id>.json
```

生命周期：

```text
任务/会话存在期间
```

### L3 任务执行记忆

```text
snapshots
waiting
facts
writes
timeouts
feedback
```

存储：

```text
memory_store/
```

生命周期：

```text
任务/审批期间
```

### L4 长期知识

```text
resources/knowledge
```

检索：

```text
permission_tags
+ 关键词包含
```

不是向量记忆。

### L5 审计记忆

```text
tool audit
sandbox audit
approval audit
```

不进入模型上下文。

## 8. 当前限制

仍然没有：

```text
分布式会话存储
冲突指标
记忆人工审核
跨租户共享记忆
```

### 跨进程写

Session 读改写有文件锁：

```text
sessions/.<session_id>.lock
```

但任务保存本身没有全局 version/CAS；
worker 长时间执行与 API 修改仍可能竞争。

### `turns` 字段

```text
start → 1
continue/resume → +1
```

已维护。

## 9. 当前合适的场景

```text
本机演示
单实例 API + 单 worker
固定采购/工单流程
短期多轮对话
```

## 10. 后续优先级

```text
P5 冲突指标 / 记忆审核
```

## 11. 验证

```text
backend/tests/test_session_store.py
backend/tests/test_session_concurrency.py
backend/tests/test_task_cas.py
backend/tests/test_context_budget.py
backend/tests/test_memory_store.py
backend/tests/test_assistant_conflict.py
backend/tests/test_assistant_store.py
backend/tests/test_assistant_api.py
backend/tests/test_assistant_plan.py
```

完整：

```text
python scripts/dev/run_tests.py
Ran 360 tests — OK
```

## 12. 相关文档

- [完整会话与记忆存储说明](Session会话管理与记忆分层存储.md)
- [受控环境与沙盒设计](../security/受控环境与沙盒设计.md)
- [MCP 集成概念与实现](MCP集成概念与实现.md)
- [执行与验证](../执行与验证.md)
- [项目学习指南](../项目学习指南.md)
