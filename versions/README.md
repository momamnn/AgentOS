# 版本管理

本目录保存 purchase-os 的发布基线与修订记录。每个版本一个子目录；后续所有变化先写进 `versions/`，其他位置的文档只引用这里，避免出现两套记录。

当前基线：[`v0.1.1`](v0.1.1/BASELINE.md)。

最新开发版本：[`v0.2.12`](v0.2.12/CHANGELOG.md)（运行进程与调用链）。

## 1. 版本号规则

版本号固定为 `x.y.z`：

| 段 | 何时变化 | 规则 |
| --- | --- | --- |
| `x` | 明确宣布发布 | 未发布时保持 `0`；发布时 `x + 1`，`y` 归零 |
| `y` | 功能增加 | `y + 1` |
| `z` | 每次提交 | 等于 git 总提交数；每次提交 `z + 1` |

`z` 的口径：

- `z` 等于 `git rev-list --count HEAD`，即仓库总提交数，不按 `y` 重置。
- 首个基线提交是第 1 次提交，所以首个基线版本是 `0.1.1`，不是 `0.1.0`。
- 每次提交前执行一个 bump 命令；`bump patch`、`bump minor`、`bump major` 都会让 `z + 1`。
- `bump minor`：`y + 1`、`z + 1`。
- `bump major`：`x + 1`、`y = 0`、`z + 1`。
- 这是“`z = 总提交数`”的直接结果：`z` 不重置，所以版本号会像 `0.2.3`、`1.0.10` 这样；如果改成传统 SemVer 的“minor 时 z 归零”，就不再满足 `z = 总提交数`。

示例：

| 提交序号 | 场景 | 版本 |
| ---: | --- | --- |
| 1 | 首个基线 | `0.1.1` |
| 2 | 修一个 bug / 改文档 / 调配置 | `0.1.2` |
| 3 | 增加一个功能 | `0.2.3` |
| 4 | 再修一个 bug | `0.2.4` |
| 10 | 明确发布 | `1.0.10` |

## 2. 版本号的三个位置

发布版本的“事实”由三处共同确定，必须一致：

1. `code/backend/pyproject.toml` 的 `[project].version`；
2. `code/backend/src/purchase_os/__init__.py` 的 `__version__`；
3. git tag `vX.Y.Z`。

`pyproject.toml` 是代码侧单一事实源；`__version__` 供运行时和健康检查使用；git tag 是发布指针。

## 3. 版本工具

```powershell
# 查看当前版本与下一个版本
python scripts/dev/version.py show

# 校验 pyproject 与 __version__ 一致，并提示 z 与 git 总提交数的关系
python scripts/dev/version.py check

# CI 只校验两个版本号（不比较分支提交数）
python scripts/dev/version.py check --no-git

# 普通提交：z + 1
python scripts/dev/version.py bump patch

# 功能提交：y + 1，z + 1
python scripts/dev/version.py bump minor

# 发布提交：x + 1，y 归零，z + 1
python scripts/dev/version.py bump major

# 显式设置
python scripts/dev/version.py set 0.1.2
```

生成/刷新清单：

```powershell
python scripts/dev/version_manifest.py
```

它会写入 `versions/v<version>/INVENTORY.md` 和 `manifest.json`。

当前没有默认安装 git hook。建议把 bump 命令放在提交前的固定步骤里；如果需要“每次 commit 自动把 z 对齐总提交数”，下一步可以加一个可选的 `pre-commit` hook，但不要让 hook 取代 `version.py check` 和测试。

## 4. 发布流程

```text
1. 工作区干净，code/var/ 为空，.var-backup/ 被忽略
2. python scripts/dev/version.py check
3. 跑测试，确认基线通过且退出码为 0
4. 按变更类型执行 bump patch / bump minor / bump major
5. 更新 versions/vX.Y.Z/CHANGELOG.md（先写这里）
6. python scripts/dev/version_manifest.py
7. 检查 BASELINE / INVENTORY / manifest 没有密钥和运行数据
8. git add . && git commit
9. 确认 z 与 git 总提交数一致
10. git tag -a vX.Y.Z -m "baseline vX.Y.Z"
11. git push --follow-tags
```

基线文档在发布后只允许改错别字或补 errata；功能变化进入下一个版本。

## 5. 目录结构

```text
versions/
├─ README.md                 # 本文件：规则、流程、索引
├─ TEMPLATE.md               # 基线文档模板
├─ v0.1.1/
│  ├─ BASELINE.md            # 项目基线：架构、功能、流程、数据、配置、测试、差距
│  ├─ CHANGELOG.md           # 相对上一版的变化
│  ├─ INVENTORY.md           # 文件/模块/测试/工具/API/环境变量清单（生成）
│  └─ manifest.json          # 计数、校验和、Python 版本（生成）
├─ v0.1.2/
│  ├─ CHANGELOG.md           # conda 环境
│  ├─ INVENTORY.md           # 生成
│  └─ manifest.json          # 生成
├─ v0.1.3/
│  ├─ CHANGELOG.md           # code/README.md 更新
│  ├─ INVENTORY.md           # 生成
│  └─ manifest.json          # 生成
├─ v0.1.4/
│  ├─ CHANGELOG.md           # 修改完成自动提交规则
│  ├─ INVENTORY.md           # 生成
│  └─ manifest.json          # 生成
├─ v0.1.5/
│  ├─ CHANGELOG.md           # 规则入口重构
│  ├─ INVENTORY.md           # 生成
│  └─ manifest.json          # 生成
├─ v0.1.6/
│  ├─ CHANGELOG.md           # 设置校验递归修复
│  ├─ INVENTORY.md           # 生成
│  └─ manifest.json          # 生成
├─ v0.1.7/
│  ├─ CHANGELOG.md           # 设置校验边界收紧
│  ├─ INVENTORY.md           # 生成
│  └─ manifest.json          # 生成
├─ v0.1.8/
│  ├─ CHANGELOG.md           # 环境变量样例说明
│  ├─ INVENTORY.md           # 生成
│  └─ manifest.json          # 生成
├─ v0.2.9/
│  ├─ CHANGELOG.md           # 密钥与普通配置分离
│  ├─ INVENTORY.md           # 生成
│  └─ manifest.json          # 生成
├─ v0.2.10/
│  ├─ CHANGELOG.md           # 项目框架总结
│  ├─ INVENTORY.md           # 生成
│  └─ manifest.json          # 生成
├─ v0.2.11/
│  ├─ CHANGELOG.md           # 文档全量校准
│  ├─ INVENTORY.md           # 生成
│  └─ manifest.json          # 生成
└─ v0.2.12/
   ├─ CHANGELOG.md           # 运行进程与调用链
   ├─ INVENTORY.md           # 生成
   └─ manifest.json          # 生成
```

## 6. 与现有文档的关系

**从本版本起，所有变化优先写进 `versions/`**：

- `versions/vX.Y.Z/CHANGELOG.md`：本次变化的唯一入口。
- `versions/vX.Y.Z/BASELINE.md`：该版本的项目快照。
- `versions/vX.Y.Z/INVENTORY.md`、`manifest.json`：自动生成的事实清单。

其他位置只做引用，不再复制完整变更记录：

- `code/docs/architecture/`、`code/docs/security/`、`code/docs/配置说明.md`：活文档，可以随代码更新，但版本变化要先记录在 `versions/`。
- `code/docs/changelog/变更总览.md`、`修订记录.md`：历史过程记录，保留；后续以 `versions/` 为准。
- `code/docs/planning/功能收口.md`：范围冻结说明；基线引用它，不复制其全部内容。
- `code/README.md`：可以链接到 `versions/`，不重复版本细节。

## 7. 版本索引

| 版本 | 日期 | 状态 | 说明 |
| --- | --- | --- | --- |
| `v0.1.1` | 2026-12-05 | 基线（未发布，x=0） | 首个基线：项目全量代码、文档、规则与版本管理 |
| `v0.1.2` | 2026-12-05 | 开发补丁（未发布） | 命名 conda 环境 `purchase-os`、环境文件与安装脚本 |
| `v0.1.3` | 2026-12-05 | 开发补丁（未发布） | 更新 `code/README.md`：规则、目录、conda、362 测试与 CI |
| `v0.1.4` | 2026-12-05 | 开发补丁（未发布） | 新增修改完成自动提交规则（中文提交日志） |
| `v0.1.5` | 2026-12-05 | 开发补丁（未发布） | 规则入口重构：`AGENTS.md` 为唯一规则来源 |
| `v0.1.6` | 2026-12-05 | 开发补丁（未发布） | 修复设置校验的互相递归风险，测试 363 |
| `v0.1.7` | 2026-12-05 | 开发补丁（未发布） | 收紧设置缓存/校验分工与配置边界，测试 369 |
| `v0.1.8` | 2026-12-06 | 开发补丁（未发布） | 新增 `.env` 样例逐项说明，同步配置校验文档 |
| `v0.2.9` | 2026-12-06 | 开发版本（未发布） | 密钥与普通配置分离：`.env.secrets` 向上查找，测试 375 |
| `v0.2.10` | 2026-12-07 | 开发补丁（未发布） | 新增 `文档/框架总结/`：13 篇可复用框架文档 |
| `v0.2.11` | 2026-12-07 | 开发补丁（未发布） | 全量校准 `文档/` 到当前实现 |
| `v0.2.12` | 2026-12-10 | 开发补丁（未发布） | 新增 7 个运行进程的调用链文档 |
