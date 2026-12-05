# 变更记录

## [0.1.5] - 2026-12-05

开发补丁，未发布；本次提交后 `z = 5`。

### 变更

- 重构规则入口：
  - `AGENTS.md` 作为唯一规则入口，保留完整但简短的规则；
  - `rules/50-change-management.md` 降为详细说明和操作清单，以 `AGENTS.md` 为准；
  - `rules/README.md` 明确两者关系和“先改 AGENTS、再同步详细说明”。
- `code/README.md` 当前版本同步为 `0.1.5`。
- 无业务逻辑变化。
- 验证：规则相关文档链接缺失 0；在 `purchase-os` 环境跑全量 `Ran 362 tests in 70.954s — OK (skipped=1)`，退出码 `0`。
