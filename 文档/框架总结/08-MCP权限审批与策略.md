# 08 MCP、权限、审批与策略

## 1. 含义

这一层解决三个问题：

```text
谁能调用工具？
调用哪个工具？
高风险写操作有没有经过策略和人工审批？
```

对应四个组件：

```text
MCP Server      工具边界
ToolRegistry    工具目录/能力
OPA             策略判定
Approval        一次性审批令牌
```

## 2. 实现方法

### 2.1 MCP Server

`mcp_tools/server.py`：

- 用 FastMCP 创建 `agentos-contracts`；
- 从 `ToolRegistry` 加载 active 工具；
- 绑定 handler；
- 注册资源（合同/知识）；
- 安装请求体、响应体、并发、限流中间件；
- 支持 HTTP 启动。

认证：

- 静态 token → principal/claims；
- JWT（public key 或 JWKS）；
- 没有认证时只能是本机服务主体。

### 2.2 工具目录

`tools/catalog/tools.yaml` 当前登记 13 个工具：

```text
procurement.inventory.query
procurement.material.suppliers
procurement.contract.retrieve
procurement.budget.check
procurement.supplier.risk
procurement.approval.request
procurement.erp.write
work_order.equipment.profile
work_order.equipment.history
knowledge.documents.search
work_order.spare_parts.query
work_order.create
work_order.feedback.record
```

每个工具包含：

- `tool_id`、`mcp_name`、`react_alias`；
- 版本、状态、owner、domain；
- 输入 schema；
- 能力标签；
- 风险/审计策略。

### 2.3 角色与能力

`identity/permissions.py`：

```text
角色：admin / rd / user / purchase-os-service
能力：procurement:read/write/approve、finance:read、document:read...
```

工具能力从 `ToolRegistry` 投影，不在权限文件里手写工具名。

### 2.4 OPA 策略

`policy_opa/policy_flow.py` 组装：

```text
task / patch / context / subject / agent / tool / resource / tenant_id
```

`policy_opa/opa_eval.py`：

- 有 `OPA_URL` 时走 `opa run --server`；
- 否则调用本机 `opa eval`；
- 返回 `decision/reason/approval_required/approver_role`。

Python 不重复实现 allow/deny/approval 分支。

### 2.5 审批令牌

`identity/approval.py`：

```text
token = v2:expires_at:token_id:HMAC-SHA256(payload)
payload = [approval_id, patch_id, tenant_id, expires_at, token_id]
```

特点：

- 宿主签发，MCP 校验；
- 两边共享 `PURCHASE_OS_APPROVAL_SECRET`；
- 有期限；
- 绑定 approval/patch/tenant；
- 一次性消费。

`persistence/approval_store.py`：

- `claim()` 原子领取；
- `release()` 可重试失败释放；
- `consume()` 写成功后消费；
- `revoke()` 管理端撤销；
- 领取超时回收；
- 管理审计。

### 2.6 写入时的审批上下文

MCP 写工具在真正写入前检查：

- 审批令牌签名/期限；
- approval_id/patch_id/tenant_id 是否匹配；
- token 是否已领取/消费；
- 失败可重试时释放；
- 成功消费。

### 2.7 沙盒与资源限制

- 工具调用记录 `ToolCall`/拒绝审计；
- 沙盒审计 JSONL；
- MCP 请求体/响应体/并发/限流；
- Docker：只读根文件系统、非 root、cap_drop、seccomp、tmpfs。

## 3. 实现目的

- **最小权限**：工具能力显式登记；
- **策略外置**：OPA 可独立修改/审计；
- **审批不可重放**：一次性令牌；
- **写操作可追责**：approval + audit + trace；
- **工具不裸奔**：MCP + 资源限制。

## 4. 可复用的框架

### 4.1 工具治理模板

```text
ToolRegistry（目录/能力/版本）
  → MCP（传输/认证/限流）
  → ToolRuntime（参数/能力/执行）
  → Connector（真实系统）
```

### 4.2 审批模板

```text
policy decision
  → approval token (HMAC, ttl, binding)
  → claim (atomic)
  → execute
  → consume
  → audit
```

### 4.3 策略模板

```text
input = subject + action + resource + context
OPA → allow/deny/approval_required
Python 只执行结论，不复制规则
```

## 5. 生产级不足

| 不足 | 影响 | 生产要求 |
| --- | --- | --- |
| 静态 token 为主 | 不适合企业身份 | OIDC/SAML/SCIM、短期凭证 |
| 租户隔离靠字段/权限过滤 | 强隔离不足 | 租户级存储/密钥/配额 |
| OPA 规则覆盖有限 | 复杂组织授权不足 | 组织级策略、职责分离 |
| 审批 UI/流程简单 | 缺会签/转办/撤回 | 企业审批流/IM |
| 审批密钥是共享文件 | 轮换/泄露风险 | KMS/Vault、轮换 |
| mTLS/TLS 未完整运行验证 | 容器链路风险 | 证书生命周期、联调 |
| 工具目录与真实系统可能漂移 | 注册了但不可用 | 探活/契约测试 |

## 6. 关键文件

- `code/backend/src/purchase_os/mcp_tools/server.py`
- `code/backend/src/purchase_os/tools/catalog/tools.yaml`
- `code/backend/src/purchase_os/tools/registry.py`
- `code/backend/src/purchase_os/identity/permissions.py`
- `code/backend/src/purchase_os/identity/approval.py`
- `code/backend/src/purchase_os/persistence/approval_store.py`
- `code/backend/src/purchase_os/policy_opa/`
- `code/docs/security/工具权限.md`
- `code/docs/architecture/MCP集成概念与实现.md`
