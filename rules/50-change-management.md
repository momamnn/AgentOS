# 变更管理详细说明

> 本文件是 [`AGENTS.md`](../AGENTS.md) 的详细说明，不是第二份规则入口。规则冲突时以 `AGENTS.md` 为准。

## 1. 旧/新差异怎么写

涉及业务逻辑变化时，在 `修改记录/` 和 `versions/vX.Y.Z/CHANGELOG.md` 中写清四项：

| 项 | 写什么 |
| --- | --- |
| 旧行为 | 修改前系统实际怎么表现 |
| 新行为 | 修改后系统实际怎么表现 |
| 影响面 | 哪些 API、任务状态、数据表、流程节点、页面或调用方会变 |
| 迁移/清理 | 是否需要删除旧数据、旧配置、旧调用；不需要就写“无” |

“不保留兼容”不等于“不说明变化”；可以不写兼容层，但必须写清差异。

## 2. 修改记录

- 位置：仓库根 `修改记录/`。
- 命名：`YYYY-MM-DD-主题.md`；同一天多个主题加序号。
- 模板：`修改记录/TEMPLATE.md`。
- 不提交：根 `.gitignore` 已忽略 `修改记录/`，不要 `git add -f`。
- 建议顺序：先写方案，再改代码/文档，最后把验证结果补回同一文件。

模板字段：

```text
背景与目标
方案与取舍
修改文件
新旧差异
业务逻辑变化
验证
未做事项与风险
```

## 3. 整体检查命令

```powershell
# 1. 版本与提交数
python scripts/dev/version.py check

# 2. 全量测试（在 code/ 目录，purchase-os 环境）
cd code
python scripts/dev/run_tests.py

# 3. 工作区
git status
git status --ignored

# 4. 受控/非受控边界
git ls-files 修改记录
git check-ignore 修改记录/README.md
```

检查结果写回本次 `修改记录/YYYY-MM-DD-主题.md`。检查失败先修，不进入提交。

常见误判：

- `git status --ignored` 里出现 `修改记录/` 是正常的，它本来就不提交；
- `code/var/` 为空时不会出现在 `git status`，运行后生成的数据库应保持 ignored；
- `purchase_os.egg-info/` 是 editable 安装产物，ignored 即可。

## 4. 自动提交细节

### 提交前

- 整体检查已通过；
- 版本号已按 `AGENTS.md` 的版本规则更新；
- `修改记录/` 已写本次方案和验证；
- `git status` 中只有受控改动。

### 提交信息

用中文概括“为什么改”，一行标题即可；必要时加正文列影响和验证。

```text
更新项目 README，补充规则、目录、conda 与 362 测试基线
新增修改完成后自动提交规则
重构规则入口：AGENTS.md 为唯一规则来源
修复测试运行器清理阶段退出码不为 0 的问题
```

避免：

```text
update
fix
修改文件
update README and rules and versions
```

### 提交范围

受控：

```text
code/、AGENTS.md、rules/、versions/、code/README.md、
code/docs/、文档/、environment.yml、scripts/
```

非受控、不要提交：

```text
修改记录/、code/var/、.var-backup/、__pycache__、*.pyc、
*.sqlite3、.env、密钥、临时日志
```

### 例外

- 用户明确说“不要提交/先别提交”：跳过自动提交；
- 处于草稿、方案未定：先不提交；
- 默认只 `commit`，不自动 `push`；需要推送时由用户明确要求。
