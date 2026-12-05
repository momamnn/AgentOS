# 变更记录

## [0.1.7] - 2026-12-05

开发补丁，未发布；本次提交后 `z = 7`。

### 变更

- `settings.py` 收紧缓存与校验分工：
  - `validate_settings()` 无参且无注入时直接返回已校验的环境快照，不再重复创建目录/写探测文件；
  - 注入对象仍不在 `settings()` 中校验，只在显式 `validate_settings()` 时校验；
  - 更新 `load_settings()`、`settings()`、`set_settings()`、`_validate_settings()` 说明。
- 新增配置边界：
  - `ASSISTANT_CONFLICT_FAILURE_THRESHOLD` 在 `_float` 限制 `maximum=1.0`；
  - `PURCHASE_OS_WORKER_MAX_RETRY >= PURCHASE_OS_WORKER_RETRY`；
  - `AGENTOS_MCP_PATH` 必须以 `/` 开头；
  - `AGENTOS_MCP_USER_TOKENS` 空 claim/claim 字典直接报错。
- 测试基线从 363 增加到 369（新增 6 个测试方法）。
- 无业务逻辑变化。
- 验证：在 `purchase-os` 环境跑全量 `Ran 369 tests in 70.909s — OK (skipped=1)`，退出码 `0`。
