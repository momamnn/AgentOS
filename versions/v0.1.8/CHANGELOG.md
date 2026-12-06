# 变更记录

## [0.1.8] - 2026-12-06

开发补丁，未发布；本次提交后 `z = 8`。

### 新增

- `code/docs/环境变量样例说明.md`：
  - 逐项解释 `.env.example` 的运行数据、界面、MCP、worker、模型、助手、Registry、OPA、审批和 CLI 参数；
  - 补充 `.env.container.example` 的容器路径、读写 token、TLS/JWT 差异；
  - 写明默认值、使用场景、校验边界和安全注意事项。

### 变更

- `code/docs/环境变量参考.md`：
  - 链接到新的逐项说明；
  - 修正“零配置启动”的过时说法（审批密钥必填）；
  - 更新配置校验流程为 `settings()`/`_validate_settings()` 的当前分工；
  - 补充 MCP path、worker 退避、user token 空 claims 的边界。
- `code/README.md` 当前版本同步为 `0.1.8`。
- 无代码逻辑变化，测试仍为 369。
- 验证：新增/修改文档相对链接缺失 0；`version.py check` 通过（0.1.8，z=8 待提交）。
