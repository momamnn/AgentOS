# 变更记录

## [0.1.3] - 2026-12-05

开发补丁，未发布；本次提交后 `z = 3`。

### 变更

- 更新 `code/README.md`：
  - 顶部补充当前开发版本、项目规则入口、`修改记录/` 说明；
  - 目录表加入 `AGENTS.md`、`rules/`、`versions/`、`修改记录/`、`environment.yml`、conda 安装脚本、根级 CI；
  - 明确 conda 环境与手动 pip 安装的先后关系；
  - 测试章节改为 `scripts/dev/run_tests.py`，基线更新为 `Ran 362 tests — OK (skipped=1)`；
  - 补充 CI 使用根 `.github/workflows/tests.yml`。
- 无业务逻辑变化。
- 验证：`code/README.md` 相对链接缺失 0；在 `purchase-os` 环境跑全量 `Ran 362 tests in 59.264s — OK (skipped=1)`，退出码 `0`。
