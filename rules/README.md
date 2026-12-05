# 项目规则

本目录与 `code/` 同级，用来存放 purchase-os 的项目规则文档，供人和 agent 共同维护。

## 与 DSH 自动加载的关系

DSH 不会自动加载本目录。DSH 自动加载的是项目根到当前工作目录链上的 `AGENTS.md`、`CLAUDE.md`，以及同目录的 `AGENTS.local.md`、`CLAUDE.local.md`。

因此本目录定位为“规则库”：

- 根目录 `AGENTS.md` 作为入口，写必读摘要和本目录索引；
- 长规则、分主题说明放在本目录，由 `AGENTS.md` 指向，需要时再读。

## 当前规则

- [`50-change-management.md`](50-change-management.md)：不考虑兼容、修改记录、整体检查、修改完成自动提交。

## 建议结构

| 文件 | 内容 |
| --- | --- |
| `00-index.md` | 规则索引、必读顺序、更新记录 |
| `10-project.md` | 项目定位、范围、非目标 |
| `20-architecture.md` | 分层、依赖方向、模块边界 |
| `30-workflow.md` | 安装、运行、测试、清理命令 |
| `40-conventions.md` | 编码、文档、提交与评审约定 |
| `50-change-management.md` | 变更管理：兼容、记录、整体检查、自动提交 |

## 维护约定

- 规则用中文，短句、可执行，写清适用范围。
- 一条规则只表达一件事；避免把背景说明写成规则。
- 修改规则时同步更新根 `AGENTS.md` 的索引。
- 本目录不放运行数据、密钥、日志和临时文件。
