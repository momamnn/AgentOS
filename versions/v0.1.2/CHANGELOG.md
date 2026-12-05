# 变更记录

## [0.1.2] - 2026-12-05

开发补丁，未发布；本次提交后 `z = 2`。

### 新增

- 命名 conda 环境 `purchase-os`（Python 3.11.18），用于项目开发与测试。
- 仓库根 [environment.yml](../../environment.yml)：环境名与 Python 版本。
- [scripts/dev/setup-conda-env.ps1](../../scripts/dev/setup-conda-env.ps1)：创建/补装依赖，自动安装 `requirements.lock` 与 `code/backend[dev]`。
- `code/README.md` 增加 conda 开发环境说明。
- 根 `AGENTS.md` 与 `rules/50-change-management.md`：不考虑兼容、修改记录、整体检查规则。
- `修改记录/` 本地目录：记录修改方案与检查结果，不提交 git。
- 验证：`conda run -n purchase-os python --version` 返回 `Python 3.11.18`；`import purchase_os` 返回 `0.1.2`。
- 在 `purchase-os` 环境跑全量：`Ran 362 tests in 131.114s — OK (skipped=1)`，退出码 `0`。

### 变更

- 版本号 `0.1.1` → `0.1.2`（`x=0`、`y=1`、`z=2，本次提交`）。
- 根 `.gitignore` 忽略 `修改记录/`；`version_manifest.py` 生成清单时排除该目录。
- 未改采购、工单、助手等业务逻辑。
