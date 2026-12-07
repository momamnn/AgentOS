# 10 API、前端与交付

## 1. 含义

这一层是“人能操作的入口”：

```text
HTTP JSON API
  → 登录/会话
  → 采购/工单/助手
  → 审批/补证/终止
  → 管理端观测
  → 静态前端
```

它不承载业务规则，只做传输、鉴权、错误映射和展示。

## 2. 实现方法

### 2.1 HTTP 服务

`api/server.py`：

- 基于标准库 `BaseHTTPRequestHandler`；
- `do_GET` / `do_POST` / `do_OPTIONS`；
- JSON 请求/响应；
- `Authorization: Bearer <token>`；
- 静态文件由 `api/routes/static.py` 提供；
- `/api/health` 返回状态和版本。

### 2.2 API 分组

| 分组 | 主要路径 |
| --- | --- |
| 登录/会话 | `/api/login`、`/api/logout`、`/api/me`、`/api/session/refresh` |
| 采购 | `/api/purchase`、`/api/purchase/evidence`、`/api/purchase/approval`、`/api/purchase/cancel` |
| 工单 | `/api/work-order`、`/api/work-order/approval`、`/api/work-order/cancel` |
| 任务查询 | `/api/task`、`/api/waiting` |
| 助手 | `/api/assistant/tasks`、`/api/assistant/sessions`、`/api/assistant/memories`、`/api/assistant/material-suppliers` |
| 管理端 | `/api/admin/sessions`、`/api/admin/approvals/*`、`/api/admin/approval-tokens/*`、`/api/admin/metrics/*`、`/api/admin/sandbox/audit`、`/api/admin/memory/audit`、`/api/admin/tools` |

### 2.3 登录 Session

`persistence/login_session_store.py`：

- token 只存哈希；
- 有过期时间；
- 每次有效请求滑动续期；
- 支持 rotate/revoke；
- 管理员可列出/撤销；
- 前端把 token 放在 `sessionStorage`，不落 localStorage。

### 2.4 权限视图

`/api/me` 返回用户、角色、能力、工具权限；前端据此显示/隐藏审批、管理入口。

### 2.5 前端

`frontend/`：

- 原生 HTML/CSS/JS，无需构建；
- 登录门；
- 左侧会话/任务栏；
- “对话 / 流程 / 审批 / 令牌”标签；
- 助手计划面板、槽位表单、审批/补证/终止；
- 轮询 `/api/assistant/tasks/<id>`（约 1 秒）；
- 管理端令牌/记忆/会话/审计页面。

### 2.6 交付

- `Dockerfile`；
- `docker-compose.yml`；
- `.env.container` + `.env.container.secrets`；
- `scripts/ops/start-containers.ps1`；
- 静态资源由 API 进程直接提供。

## 3. 实现目的

- **最小可交付**：一个进程即可打开页面；
- **低依赖**：前端不需要 Node 构建；
- **可操作**：对话、审批、补证、终止、管理；
- **可诊断**：健康检查、任务查询、审计页面；
- **可分离**：API/前端/MCP/worker 可拆进程。

## 4. 可复用的框架

### 4.1 JSON API 模板

```text
router
  → auth
  → permission
  → use case
  → error mapping
  → JSON response
```

### 4.2 登录 Session 模板

```text
login → random token → hash 存库 → Bearer
  → sliding TTL
  → revoke/rotate
```

### 4.3 轮询式任务 UI

```text
POST 创建任务 → 返回 queued/task_id
GET 轮询状态 → 渲染计划/审批/结果
```

适合还没有 SSE/WebSocket 的试点版本。

## 5. 生产级不足

| 不足 | 影响 | 生产要求 |
| --- | --- | --- |
| 标准库 HTTP server | 性能/生态有限 | ASGI/反向代理 |
| 没有 TLS/CORS/CSP 完整策略 | 浏览器安全边界不足 | HTTPS、CSP、CORS |
| 没有 OpenAPI schema | 客户端难集成 | OpenAPI/契约测试 |
| 轮询而非流式 | 延迟和资源消耗 | SSE/WebSocket |
| 前端单文件较大 | 维护/测试困难 | 组件化、构建、E2E |
| 没有分页/限流/审计全链路 | 大数据量不稳 | 分页、限流、审计 |
| 管理端权限较粗 | 生产治理不足 | RBAC/审批/双人复核 |
| 没有移动端/国际化 | 使用范围有限 | 响应式/i18n |

## 6. 关键文件

- `code/backend/src/purchase_os/api/server.py`
- `code/backend/src/purchase_os/api/routes/`
- `code/backend/src/purchase_os/persistence/login_session_store.py`
- `code/frontend/index.html`
- `code/frontend/static/js/api.js`
- `code/frontend/static/js/app.js`
- `code/frontend/设计说明.md`
- `code/docs/登录功能实现.md`
- `code/docs/使用说明.md`
