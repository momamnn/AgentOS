# 项目规则

本文件是项目规则的**唯一入口**，由 DSH 自动加载。详细操作说明见 [`rules/50-change-management.md`](rules/50-change-management.md)，以本文件为准。

## 1. 不考虑兼容

- 修改默认不为旧接口、旧字段、旧数据格式和旧调用方保留兼容。
- 可以直接改行为、改契约、删旧逻辑。
- 涉及业务逻辑变化时，必须写清旧行为、新行为、影响面、迁移/清理。

## 2. 修改方案必须记录

- 每次修改的方案、影响文件、新旧差异、验证结果，写到根目录 `修改记录/`。
- 命名 `YYYY-MM-DD-主题.md`，模板 `修改记录/TEMPLATE.md`。
- `修改记录/` 是本地记录，**不提交 git**。
- 版本级变化仍先写 `versions/vX.Y.Z/CHANGELOG.md`。

## 3. 每次修改整体完成后做一次检查

至少检查：

- 相关测试通过；完整修改跑全量并确认退出码为 0；
- `python scripts/dev/version.py check` 通过，`z` 与提交数关系正确；
- `git status` 没有意外文件，`code/var/`、`.var-backup/`、`修改记录/` 不被提交；
- 修改过的 Markdown 链接可解析；
- 涉及环境时，环境可创建、可进入、可导入项目。

检查结果写回对应的 `修改记录/YYYY-MM-DD-主题.md`。

## 4. 修改完成自动提交 git

- 代码或受控文档修改完成、整体检查通过后，默认自动执行 `git commit`。
- 提交日志使用中文，概括本次修改的目的；不要只写 `update/fix` 或文件名列表。
- 提交前按版本规则更新版本号，使 `z` 与总提交数一致。
- 默认只 `commit`，不自动 `push`；推送远程需要明确要求。
- 用户明确说“不要提交”“先别提交”或处于草稿阶段时，不自动提交。
- 受控内容：`code/`、`AGENTS.md`、`rules/`、`versions/`、`code/README.md`、`code/docs/`、`文档/`、`environment.yml`、`scripts/`。
- 非受控内容：`修改记录/`、`code/var/`、`.var-backup/`、缓存、密钥、运行数据。

## 版本与基线

版本规则、发布流程和基线文档见 [`versions/README.md`](versions/README.md)。后续变化优先写进 `versions/`，其他位置只引用。
