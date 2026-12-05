# 变更记录

## [0.1.1] - 2026-12-05

首个基线，未发布（`x = 0`）。

### 新增

- 版本号管理：`x.y.z` 规则、`versions/` 目录、`scripts/dev/version.py`。
- `z` 等于 git 总提交数；首个基线是第 1 次提交，因此版本为 `0.1.1`。
- 运行时版本号：`purchase_os.__version__ = "0.1.1"`；`GET /api/health` 返回 `version`。
- 版本一致性测试：`tests/test_version.py`（2 个测试方法）。
- 版本清单生成器：`scripts/dev/version_manifest.py`，输出 `INVENTORY.md` 与 `manifest.json`。
- 项目基线文档：`versions/v0.1.1/BASELINE.md`、`versions/TEMPLATE.md`、`versions/README.md`。

### 变更

- 补齐根目录与 `code/` 的 `.gitignore`：密钥、SQLite、覆盖率、`node_modules`、`.tmp-*`、本地规则覆盖等。
- 清理运行数据与临时文件：`code/var/` 重置为空，`.tmp-*`、`__pycache__`、`*.pyc`、`*.egg-info` 删除。
- 修复 `run_tests.py` 清理阶段：`mcp.kill()` 后显式 `wait()`，避免测试成功但进程退出码为 1。
- 在 `code/README.md` 与 `code/docs/changelog/` 中声明：后续变化先写进 `versions/`，其他文档只引用。
- 同步 `code/docs/TOML与pyproject配置说明.md` 的版本示例为 `0.1.1`。
- 把 CI workflow 从 `code/.github/` 移到仓库根 `.github/`，路径改为 `code/...`，并加入版本/清单一致性检查。
- 更新 `test_runtime_security.py`，同时兼容根 `.github/` 和 `code/.github/` 两种布局。

### 已知问题

- 生产级差距仍在：密码哈希、队列 lease/ack、API TLS/CORS/限流、SQLite 迁移/备份、可观测后端、Compose 缺 API/前端。详见 `code/docs/生产级差距评估.md`。
- 本基线是 `0.1.1`，`x` 仍为 0；正式发布前不改变 `x`。
- 原始仓库没有 git 历史；本版本是 initial import，不是历史版本的延续。
