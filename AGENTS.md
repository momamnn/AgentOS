# 项目规则

本文件是 DSH 自动加载的项目入口。详细规则见 [`rules/50-change-management.md`](rules/50-change-management.md)。

## 1. 不考虑兼容

- 所有修改默认**不为旧接口、旧字段、旧数据格式和旧调用方保留兼容**。
- 可以直接改行为、改契约、删旧逻辑。
- 涉及业务逻辑变化时，必须在修改记录和版本 `CHANGELOG.md` 中写清：
  - 旧行为是什么；
  - 新行为是什么；
  - 影响哪些入口、数据或流程。

## 2. 修改方案必须记录

- 每次修改的方案、影响文件、新旧差异、验证结果，写到仓库根目录 `修改记录/`。
- 文件命名：`YYYY-MM-DD-主题.md`；模板见 `修改记录/TEMPLATE.md`。
- `修改记录/` 是本地记录，**不提交 git**，已在根 `.gitignore` 中忽略。
- 版本级变更仍先写 `versions/vX.Y.Z/CHANGELOG.md`，`修改记录/` 记录实现方案与检查过程。

## 3. 每次修改整体完成后做一次检查

至少检查：

- 代码测试通过，退出码为 0；
- `python scripts/dev/version.py check` 通过，`z` 与提交数关系正确；
- `git status` 没有意外文件，`code/var/`、`.var-backup/`、`修改记录/` 不被提交；
- 修改过的文档链接可解析；
- 涉及环境时，环境可创建、可进入、可导入项目。

检查结果写回对应的 `修改记录/YYYY-MM-DD-主题.md`。

## 4. 修改完成自动提交 git

- **代码或受控文档修改完成、且上面的整体检查通过后，默认自动执行 `git commit`**，不需要用户再次提醒。
- 提交日志使用中文，概括本次修改的目的；不要只写“update”“fix”或一串文件名。例如：
  - `更新项目 README，补充规则、目录、conda 与 362 测试基线`
  - `新增修改完成后自动提交规则`
- 提交前按版本规则更新版本号，保证 `z` 与总提交数一致。
- 只提交受控内容；`修改记录/`、`code/var/`、`.var-backup/`、缓存、密钥不提交。
- 默认只 `commit`，不自动 `push`；推送远程需要用户明确要求。
- 用户明确说“不要提交”“先别提交”或处于草稿阶段时，不自动提交。

受控内容包括：

```text
code/backend/src、code/backend/tests、code/frontend、code/scripts、scripts、
environment.yml、code/backend/pyproject.toml 等项目代码与配置；
AGENTS.md、rules/、versions/、code/README.md、code/docs/、文档/ 等受控文档。
```

## 版本与基线

版本规则、发布流程和基线文档见 [`versions/README.md`](versions/README.md)。后续变化优先写进 `versions/`，其他位置只引用。
