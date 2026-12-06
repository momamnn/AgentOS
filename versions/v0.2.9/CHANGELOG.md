# 变更记录

## [0.2.9] - 2026-12-06

开发版本，未发布；本次提交后 `z = 9`（总提交数 9）。

### 新增

- 密钥与普通配置分离：
  - 普通配置继续用 `.env`；
  - 密钥改用 `.env.secrets`，从 `settings.py` 所在目录一直向上找到磁盘根，取第一个存在的文件；
  - 支持 `PURCHASE_OS_SECRETS_FILE` 显式指定；
  - 测试可用 `PURCHASE_OS_SECRETS_DISABLE=1` 禁止加载。
- 统一加载入口 `load_environment_files()`：
  - 先加载 `.env.secrets`，再加载 `.env`；
  - 真实环境变量始终优先；
  - 普通 `.env` 出现密钥名直接报 `SettingsError`。
- `api_key_available()` 改为复用统一加载器，不再自己向上找 `.env`。
- 新增样例：
  - `code/.env.secrets.example`
  - `code/.env.container.secrets.example`
- 新增测试：密钥优先级、向上查找、普通 `.env` 拒绝密钥、显式文件缺失、禁用开关、API key 读取。

### 变更

- `code/.env.example`：移除所有密钥，只保留普通配置。
- `code/.env.container.example`：移除密钥，普通容器配置单独一份。
- `code/docs/环境变量参考.md`、`环境变量样例说明.md`、`配置说明.md`、`部署说明.md`：同步 `.env.secrets` 和 Compose 双 env 文件用法。
- `scripts/ops/start-containers.ps1`：改为同时加载 `.env.container` 与 `.env.container.secrets`。
- `.gitignore` / `.dockerignore`：保留密钥样例文件，忽略真实密钥文件。
- 测试基线从 369 增加到 375。
- 无业务逻辑变化。
- 验证：文档链接缺失 0；在 `purchase-os` 环境跑全量 `Ran 375 tests in 107.054s — OK (skipped=1)`，退出码 `0`；Compose 双 env 文件 `config --quiet` 退出码 `0`。
