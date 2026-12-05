# MCP 集成：功能与实现

本文根据当前项目实现，说明 MCP 在本项目中的位置、实际支持的能力、认证与安全边界，以及从业务调用到 MCP Server 的完整链路。

## 1. 一句话结论

```text
MCP 是工具执行协议，不是权限系统。
项目用 MCP 暴露工具和资源，用 ToolRegistry 管工具元数据，用 capability / approval / audit 管安全。
```

当前实现：

```text
读写分离的 MCP Server 进程
FastMCP + Streamable HTTP
13 个工具 + 4 个只读资源
工具注册来自 ToolRegistry
Client 先发现、后调用
支持 Bearer token、用户 token claims、JWT、TLS、mTLS
支持工具清单 TTL 刷新
```

不是：

```text
完整 OAuth2 授权服务器
多 MCP Server 联邦
运行时热加载 Python handler
模型自由注册工具
```

## 2. MCP 在项目中的位置

```text
业务 API / 队列 / 助手
        │
        ▼
McpFlowConnector 或 LazyMcpConnector
        │
        ▼
MCPToolClient / MCPToolRouter
        │
        ▼
StreamableHttpTransport
        │  HTTP / HTTPS
        ▼
FastMCP Server
        │
        ├─ ToolRegistry → 读 9 / 写 4 个工具
        ├─ Capability / Tenant / Approval
        └─ ScriptedConnectorSuite
```

关键边界：

```text
MCP Server 独立进程
业务进程通过 MCP Client 访问
工具执行不在业务 API 进程内
```

## 3. 为什么使用 MCP

项目使用 MCP 解决：

```text
工具发现
工具调用
工具 schema
只读资源读取
跨进程隔离
统一工具元数据
统一错误返回
```

没有把 MCP 当成：

```text
权限系统
审批系统
业务状态机
模型编排器
```

这些仍由项目自己的能力体系处理。

## 4. MCP Server

### 4.1 启动

```powershell
purchase-os-mcp
```

源码树：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/ops/start-mcp.ps1
```

默认地址：

```text
http://127.0.0.1:8765/mcp
```

配置 TLS 后：

```text
https://127.0.0.1:8765/mcp
```

### 4.2 创建流程

[`backend/src/purchase_os/mcp_tools/server.py`](../../backend/src/purchase_os/mcp_tools/server.py)

```text
create_tool_server()
├─ ToolRegistry.from_file()
├─ _tool_handlers(suite)
├─ ToolRuntime(registry, handlers)
├─ _build_auth()
├─ FastMCP(SERVER_NAME, auth=...)
├─ _register_tools(mcp, runtime)
└─ _register_resources(mcp, suite)
```

### 4.3 工具注册

工具不再手写 `@mcp.tool` 清单。

```python
for tool in runtime.registry.active_tools():
    mcp.tool(
        name=tool.mcp_name,
        description=tool.description,
        tags={tool.domain},
        meta={
            "risk_level": tool.risk_level,
            "permission_tags": list(tool.capabilities),
            "tool_id": tool.tool_id,
            "version": tool.version,
        },
        timeout=tool.timeout_seconds,
    )(handler)
```

所以：

```text
MCP 工具名来自 tools.yaml
描述、风险、权限、版本、超时来自 tools.yaml
handler 由 ToolRuntime 绑定
draft / disabled 工具不会注册
```

### 4.4 当前工具

13 个：

```text
query_inventory
query_material_suppliers
retrieve_contract
check_budget
supplier_risk
request_approval
write_back_erp
query_equipment_profile
retrieve_repair_history
search_documents
query_spare_parts
create_work_order
record_field_feedback
```

其中：

```text
6 个只读工具可进入 ReAct
4 个写/审批工具必须走审批或业务流程
```

### 4.5 资源

当前注册 4 个只读资源：

```text
manual://procurement/review
contract://{supplier_id}/{material_id}
equipment://{equipment_id}
service-history://{equipment_id}
```

资源只返回正文：

```text
不执行审批
不回写 ERP
不创建工单
```

### 4.6 MCP 能力覆盖

当前使用：

```text
tools/list
tools/call
resources/list
resources/read
```

没有使用：

```text
prompts
sampling
roots
elicitation
notifications
```

这不是缺陷。当前项目不需要这些能力。

## 5. MCP Client

### 5.1 入口

[`backend/src/purchase_os/mcp_link/client.py`](../../backend/src/purchase_os/mcp_link/client.py)

```text
MCPToolClient / MCPToolRouter
```

职责：

```text
连接 Server
拉取工具
按 registry 过滤
缓存 catalog
调用工具
拉取资源
读取资源
```

### 5.2 工具发现

```text
list_tools()
→ Server 返回全部工具
→ 转成 ToolDescriptor
→ registry.visible_to_principal(principal)
→ 只保留当前主体可用工具
→ 更新 _catalog
```

`ToolDescriptor` 包含：

```text
name
description
input_schema
permission_tags
risk_level
tool_id
version
capabilities
```

### 5.3 调用约束

```python
await client.call_tool(name, arguments)
```

规则：

```text
name 必须在 _catalog
调用前检查 catalog 是否过期
过期先 list_tools()
刷新后仍不存在则拒绝
```

这是客户端的第一道边界，服务端仍是最终边界。

### 5.4 清单刷新

新增配置：

```text
AGENTOS_MCP_TOOLS_TTL
```

默认：

```text
30 秒
```

流程：

```text
catalog 为空
或
距上次加载超过 TTL
→ list_tools()
```

当前没有：

```text
后台定时轮询
list_changed 推送
```

是：

```text
按需 TTL 刷新
```

### 5.5 资源读取

```text
list_resources()
→ 具体资源 + URI 模板
→ 更新 _resources

read_resource(uri)
→ URI 必须来自清单或匹配模板
→ 返回文本
```

### 5.6 会话封装

[`backend/src/purchase_os/mcp_link/session.py`](../../backend/src/purchase_os/mcp_link/session.py)

两种连接方式：

```text
open_mcp()
```

进入上下文就连接 MCP 并读取工具清单。采购、工单等固定流程使用它。

```text
lazy_mcp()
```

第一次真正调用工具时才连接。助手对话使用它，避免 MCP 没启动就整轮失败。

### 5.7 多 Server 路由与故障切换

```text
MCPToolRouter
```

支持：

```text
按工具名路由
同名工具多副本
健康检查
连接失败切换副本
部分 Server 不可用时继续使用其他 Server
```

配置：

```text
AGENTOS_MCP_ROUTES
```

格式：

```json
[
  {
    "name": "read-a",
    "url": "http://mcp-read-a:8765/mcp",
    "token": "..."
  },
  {
    "name": "read-b",
    "url": "http://mcp-read-b:8765/mcp",
    "token": "..."
  }
]
```

未配置时仍使用：

```text
AGENTOS_MCP_READ_URL
AGENTOS_MCP_WRITE_URL
```

## 6. 身份与认证

### 6.1 最重要的原则

工具不再接受调用方传入的 `principal`。

服务端从 FastMCP 认证上下文取主体：

```python
_principal()
_claims()
_caller()
```

### 6.2 静态 token

```text
AGENTOS_MCP_TOKEN
```

映射到：

```text
purchase-os-service
```

### 6.3 多调用方 token

```text
AGENTOS_MCP_TOKENS
```

格式：

```json
{
  "service-token": "purchase-os-service",
  "admin-token": "admin"
}
```

映射：

```text
token → principal
```

### 6.4 用户级 token

```text
AGENTOS_MCP_USER_TOKENS
```

格式：

```json
{
  "user-token": {
    "principal": "admin",
    "user_id": "buyer_001",
    "tenant_id": "hy-equipment"
  }
}
```

服务端把 claims 放进 `AccessToken.claims`。

工具里：

```text
principal  ← claims.principal
user_id    ← claims.user_id 或 claims.sub
tenant_id  ← claims.tenant_id
```

优先级：

```text
token claims
> 工具参数
> 本机默认值
```

有 token 时，调用方不能通过 `user_id` / `tenant_id` 参数覆盖身份。

### 6.5 OAuth2 / OIDC JWT

```text
AGENTOS_MCP_JWT_JWKS_URI
AGENTOS_MCP_JWT_PUBLIC_KEY
AGENTOS_MCP_JWT_ISSUER
AGENTOS_MCP_JWT_AUDIENCE
AGENTOS_MCP_JWT_ALGORITHM
```

使用 FastMCP：

```text
JWTVerifier
```

支持：

```text
JWKS 自动拉取
静态公钥 / HMAC 密钥
issuer
audience
算法
```

注意：

```text
当前实现是资源服务器验证
不是完整 OAuth2 授权服务器
```

### 6.6 TLS

```text
AGENTOS_MCP_TLS_CERT
AGENTOS_MCP_TLS_KEY
AGENTOS_MCP_TLS_CA
```

规则：

```text
Server cert/key → HTTPS
Client CA → 校验服务端证书
CERT/KEY 必须成对
```

### 6.7 mTLS

```text
AGENTOS_MCP_MTLS_CA     Server 信任的客户端 CA
AGENTOS_MCP_MTLS_CERT   Client 证书
AGENTOS_MCP_MTLS_KEY    Client 私钥
```

Server：

```text
ssl_ca_certs = MTLS_CA
ssl_cert_reqs = CERT_REQUIRED
```

Client：

```text
httpx client cert = (CERT, KEY)
```

### 6.8 认证优先级

```text
配置 JWT
→ JWTVerifier

否则配置静态 token
→ StaticTokenVerifier

都没有
→ 本机无认证模式，固定服务主体
```

## 7. 工具执行安全

### 7.1 服务端授权

每个工具调用：

```text
_principal()
→ capabilities_for_principal()
→ capabilities_for_tool()
→ required ⊆ allowed
```

不足：

```text
ConnectorError(permission_denied)
```

### 7.2 租户

```text
token tenant_id
或本机 tenant_id 参数
→ 与资源 tenant_id 比较
→ 不一致拒绝
```

### 7.3 审批

高风险写工具：

```text
request_approval
write_back_erp
create_work_order
```

需要审批上下文。

写操作失败转成结构化结果：

```json
{
  "ok": false,
  "error_type": "conflict",
  "retryable": false,
  "message": "..."
}
```

`McpFlowConnector._unwrap_write()` 再转回：

```text
ConnectorError
```

### 7.4 幂等

写工具带：

```text
idempotency_key
```

重复调用返回旧单据：

```text
created=false
```

### 7.5 追踪

业务调用带：

```text
traceparent
```

MCP Server 用 `tool_span` 记录工具调用。

### 7.6 审计

工具调用、权限拒绝、审批和回写结果进入项目审计链路。

MCP 不是审计系统，审计仍由项目自己的存储和事件完成。

## 8. 端到端调用链

### 8.1 固定流程

```text
采购/工单 Application
→ open_mcp()
→ MCPToolRouter
→ list_tools()
→ McpFlowConnector.query_inventory()
→ MCP Server tools/call
→ query_inventory handler
→ _principal()
→ _authorize()
→ _caller()
→ ScriptedConnectorSuite
→ 返回 dict
```

### 8.2 助手

```text
Assistant
→ lazy_mcp()
→ 第一次读工具
→ 建立 MCP 连接
→ 工具调用
→ 对话结束关闭
```

### 8.3 写操作

```text
业务 patch
→ MCP write_back_erp
→ 审批上下文
→ 幂等键
→ 写结果
→ ok/result 或结构化错误
→ _unwrap_write()
→ 流程继续/补偿
```

## 9. 错误处理

### Client 侧

```text
MCP 未启动
→ EnvironmentUnavailable

工具不在 catalog
→ RuntimeError

调用超时/连接失败
→ 上层转 ConnectorError 或任务失败
```

### Server 侧

```text
权限不足
→ permission_denied

租户不一致
→ permission_denied

写冲突
→ conflict

外部系统错误
→ external_system_error
```

### 写操作

```text
ok=false, retryable=true
→ 可重试

ok=false, retryable=false
→ 人工补偿
```

## 10. 配置清单

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `AGENTOS_MCP_HOST` | `127.0.0.1` | MCP 地址 |
| `AGENTOS_MCP_PORT` | `8765` | MCP 端口 |
| `AGENTOS_MCP_PATH` | `/mcp` | MCP 路径 |
| `AGENTOS_MCP_TOKEN` | 空 | 单 Server token |
| `AGENTOS_MCP_READ_URL` | 空 | 只读 MCP 地址 |
| `AGENTOS_MCP_WRITE_URL` | 空 | 写/审批 MCP 地址 |
| `AGENTOS_MCP_READ_TOKEN` | 空 | 只读 token |
| `AGENTOS_MCP_WRITE_TOKEN` | 空 | 写 token |
| `AGENTOS_MCP_ROUTES` | 空 | 多 Server 路由 JSON |
| `PURCHASE_OS_MCP_TOOL_SET` | `all` | Server 注册 all/read/write |
| `AGENTOS_MCP_TOKENS` | 空 | token → principal |
| `AGENTOS_MCP_USER_TOKENS` | 空 | token → user/tenant/principal claims |
| `AGENTOS_MCP_JWT_JWKS_URI` | 空 | OAuth2/OIDC JWKS |
| `AGENTOS_MCP_JWT_PUBLIC_KEY` | 空 | 静态 JWT 公钥/HMAC |
| `AGENTOS_MCP_JWT_ISSUER` | 空 | JWT issuer |
| `AGENTOS_MCP_JWT_AUDIENCE` | 空 | JWT audience |
| `AGENTOS_MCP_JWT_ALGORITHM` | `RS256` | JWT 算法 |
| `AGENTOS_MCP_TLS_CERT` | 空 | Server 证书 |
| `AGENTOS_MCP_TLS_KEY` | 空 | Server 私钥 |
| `AGENTOS_MCP_TLS_CA` | 空 | Client 校验 CA |
| `AGENTOS_MCP_MTLS_CA` | 空 | Server 信任的 Client CA |
| `AGENTOS_MCP_MTLS_CERT` | 空 | Client 证书 |
| `AGENTOS_MCP_MTLS_KEY` | 空 | Client 私钥 |
| `AGENTOS_MCP_TOOLS_TTL` | `30` | 工具清单刷新秒数 |

## 11. 当前边界

已有：

```text
读写分离 MCP Server
多 Server 工具路由与故障切换
工具/资源发现
ToolRegistry 注册
capability 授权
租户校验
审批与幂等
traceparent
Bearer token
用户级 token claims
JWT/JWKS
TLS
mTLS
工具清单 TTL 刷新
```

没有：

```text
跨网关统一策略
工具清单 list_changed
后台定时刷新
完整 OAuth2 授权码流程
token 自动签发/刷新/吊销
证书自动轮换
运行时热加载 Python handler
MCP prompts/sampling/roots
```

特别说明：

```text
MCP Server 启动时注册 active 工具
运行中的工具列表不会因为 registry 变化自动重载
需要重启 MCP Server 或重新建立 Server
客户端 TTL 刷新只能看到 Server 当前暴露的清单
```

## 12. 测试与验证

相关测试：

```text
test_mcp_principal.py
test_mcp_refresh.py
test_mcp_lazy.py
test_tool_permissions.py
test_tool_registry.py
test_work_order.py
```

完整：

```text
python scripts/dev/run_tests.py
Ran 305 tests — OK
```

## 13. 运维检查

### 启动

```powershell
powershell -ExecutionPolicy Bypass -File scripts/ops/start-mcp.ps1
```

### TLS + token

```powershell
$env:AGENTOS_MCP_TLS_CERT = "certs/server.crt"
$env:AGENTOS_MCP_TLS_KEY = "certs/server.key"
$env:AGENTOS_MCP_TLS_CA = "certs/ca.crt"
$env:AGENTOS_MCP_TOKEN = "service-token"
```

### 用户级 token

```powershell
$env:AGENTOS_MCP_USER_TOKENS = '{"user-token":{"principal":"admin","user_id":"buyer_001","tenant_id":"hy-equipment"}}'
```

### 检查项

```text
MCP 进程在线
TLS 证书未过期
token/issuer/audience 正确
token claims 覆盖参数
mTLS 客户端证书有效
工具清单 TTL 生效
权限拒绝有日志
写操作有审批和幂等键
```

## 14. 后续演进

### MCP P4：多 MCP Server 路由（已完成）

```text
AGENTOS_MCP_ROUTES
MCPToolRouter
健康检查
故障切换
同名工具副本
```

### 其他可选方向

```text
list_changed 推送
后台 TTL 刷新
OAuth2 授权服务器
证书自动轮换
用户级客户端 token 选择器
```

## 15. 相关文档

- [工具调用回路](./工具调用回路.md)
- [工具注册中心概念与实现](./工具注册中心概念与实现.md)
- [工具注册中心](./工具注册中心.md)
- [配置架构](./配置架构.md)
- [执行与验证](../执行与验证.md)
- [待办事项](../planning/待办事项.md)
