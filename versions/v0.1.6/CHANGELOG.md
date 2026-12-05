# 变更记录

## [0.1.6] - 2026-12-05

开发补丁，未发布；本次提交后 `z = 6`。

### 修复

- `settings.py`：
  - `settings()` 改为调用纯校验函数 `_validate_settings(load_settings())`，不再回调 `validate_settings()`；
  - `validate_settings()` 改为显式 `value is None` 判断，不再依赖 `value or settings()` 的真值短路；
  - `effective_config()` 同样改为显式 `None` 判断。
- 新增 `test_settings.py::test_settings_validation_does_not_recurse`，覆盖有参/无参校验和缓存复用。
- 测试基线从 362 增加到 363。
- 无业务逻辑变化。
- 验证：链接缺失 0；在 `purchase-os` 环境跑全量 `Ran 363 tests in 68.717s — OK (skipped=1)`，退出码 `0`。
