# TOML 文件功能、用法与字段说明

本文以项目里的：

```text
backend/pyproject.toml
```

为样本，说明 TOML 是什么、怎么用，以及这个文件每一段、每个字段的含义。

先给结论：

```text
TOML 是配置文件格式
pyproject.toml 是 Python 项目的构建、依赖、脚本和工具配置入口
它不是应用运行时配置
```

项目运行时配置主要来自：

```text
.env
环境变量
backend/src/purchase_os/**/*.yaml
```

---

## 1. TOML 是什么

TOML 全称：

```text
Tom's Obvious Minimal Language
```

它是一种可读的配置格式，常用于：

```text
Python 项目配置
构建系统
静态检查工具
格式化工具
CI 工具配置
```

特点：

```text
键值对
表（table）
表数组
字符串、数字、布尔、日期
注释
大小写敏感
```

TOML 不是：

```text
Python 代码
JSON
YAML
运行时数据库
```

---

## 2. 本项目中的 TOML 文件

当前仓库只有一个 TOML 文件：

```text
backend/pyproject.toml
```

它负责：

```text
包名和版本
Python 版本要求
运行时依赖
开发依赖
命令行入口
构建后端
打包包含哪些文件
ruff 配置
mypy 配置
pyright 配置
import-linter 架构约束
```

它不负责：

```text
数据库路径
登录密钥
MCP token
OPA 地址
模型 API Key
运行端口
```

这些在 `.env` 或环境变量中。

---

## 3. TOML 基本语法

### 3.1 键值对

```toml
name = "purchase-os"
version = "0.1.1"
```

规则：

```text
键 = 值
字符串用双引号
```

### 3.2 布尔

```toml
include-package-data = true
check-untyped-defs = false
```

TOML 布尔只有：

```text
true
false
```

### 3.3 数字

```toml
line-length = 100
```

### 3.4 数组

```toml
dependencies = [
    "agently>=4.1.4,<4.2",
    "pydantic>=2.10,<3",
]
```

也可以单行：

```toml
select = ["E", "F", "I"]
```

TOML 数组可以跨行书写；本项目里的数组都是字符串数组。

### 3.5 表

```toml
[project]
name = "purchase-os"

[build-system]
requires = ["setuptools>=68"]
```

`[project]` 下面的键属于 `project` 表。

### 3.6 嵌套表

```toml
[tool.ruff.lint]
select = ["E", "F", "I"]
ignore = ["E501"]
```

等价于：

```text
tool.ruff.lint.select
tool.ruff.lint.ignore
```

### 3.7 表数组

```toml
[[tool.importlinter.contracts]]
name = "tasks-is-pure"
type = "forbidden"
```

`[[...]]` 表示数组里的一个表。

可以有多个：

```toml
[[tool.importlinter.contracts]]
name = "contract-a"

[[tool.importlinter.contracts]]
name = "contract-b"
```

解析后是：

```text
contracts = [
  {name = "contract-a"},
  {name = "contract-b"}
]
```

### 3.8 注释

```toml
# 这是注释
name = "purchase-os"  # 行尾注释
```

### 3.9 不能有重复键

同一张表不能写两次同名键：

```toml
name = "a"
name = "b"   # 错误
```

### 3.10 TOML 没有 null

不能写：

```toml
value = null
```

需要表达“没有”时，用：

```text
不写这个键
空字符串
空数组
```

---

## 4. pyproject.toml 的标准结构

Python 的 `pyproject.toml` 通常包含：

```toml
[build-system]
# 怎么构建

[project]
# 包元数据、依赖、脚本

[project.optional-dependencies]
# 可选依赖

[project.scripts]
# 命令行入口

[tool.*]
# 各工具的配置
```

项目文件就是按这个结构组织的。

---

## 5. `[project]`

```toml
[project]
name = "purchase-os"
version = "0.1.1"
description = "采购场景：契约、编排、策略、MCP 工具、观测和长任务"
requires-python = ">=3.11"
dependencies = [...]
```

### 5.1 `name`

```toml
name = "purchase-os"
```

含义：

```text
Python 分发包名
```

它决定：

```text
pip install 的包名
wheel 文件名的一部分
```

注意：

```text
分发包名 purchase-os
导入包名 purchase_os
```

两者不同。

### 5.2 `version`

```toml
version = "0.1.1"
```

含义：

```text
包版本
```

用于：

```text
wheel 文件名
pip 元数据
发布记录
```

当前项目运行代码里没有单独的 `__version__`。

### 5.3 `description`

```toml
description = "采购场景：..."
```

含义：

```text
包的一句话描述
```

出现在：

```text
pip show
wheel 元数据
PyPI 页面
```

### 5.4 `requires-python`

```toml
requires-python = ">=3.11"
```

含义：

```text
运行这个包需要 Python 3.11 或更高
```

如果环境低于 3.11：

```text
pip 会拒绝安装
```

### 5.5 `dependencies`

```toml
dependencies = [
    "agently>=4.1.4,<4.2",
    ...
]
```

含义：

```text
运行时必须安装的依赖
```

每一项是：

```text
包名 + 版本范围
```

示例：

```text
agently>=4.1.4,<4.2
```

表示：

```text
>= 4.1.4
< 4.2
```

为什么用范围：

```text
允许补丁和安全更新
避免跨大版本破坏
```

### 5.6 依赖列表逐项

| 依赖 | 作用 |
| --- | --- |
| `agently` | 模型调用、结构化输出、流程能力 |
| `pydantic` | 领域模型、请求/响应校验 |
| `PyYAML` | 读取 YAML 配置、策略、Prompt |
| `python-dotenv` | 加载 `.env` |
| `fastmcp` | MCP 服务端 |
| `opentelemetry-api` | 观测 API |
| `opentelemetry-sdk` | 观测 SDK |

---

## 6. `[project.optional-dependencies]`

```toml
[project.optional-dependencies]
dev = [
    "ruff>=0.6",
    "mypy>=1.10",
    "build>=1.2",
    "import-linter>=2.0",
]
```

含义：

```text
可选依赖组
```

安装：

```powershell
python -m pip install -e "backend[dev]"
```

`[dev]` 表示安装 `dev` 组。

### 6.1 `ruff`

```text
Python lint / format 工具
```

### 6.2 `mypy`

```text
静态类型检查
```

### 6.3 `build`

```text
构建 wheel / sdist
```

### 6.4 `import-linter`

```text
检查模块依赖方向
```

### 6.5 为什么不放进 dependencies

因为这些只在开发/CI 使用：

```text
ruff
mypy
build
import-linter
```

生产运行不需要。

---

## 7. `[project.scripts]`

```toml
[project.scripts]
purchase-os-server = "purchase_os.api.server:serve"
purchase-os-mcp = "purchase_os.mcp_tools.server:serve_http"
purchase-os-queue = "purchase_os.runtime.queue_worker:main"
purchase-os-assistant-worker = "purchase_os.runtime.assistant_worker:main"
purchase-os-registry = "purchase_os.runtime.registry_server:main"
purchase-os-cli = "purchase_os.cli.main:main"
purchase-os-clear = "purchase_os.cli.clear_tasks:clear_all"
```

含义：

```text
安装包时生成命令行入口
```

格式：

```text
命令名 = "模块:函数"
```

### 7.1 入口逐项

| 命令 | 模块:函数 | 作用 |
| --- | --- | --- |
| `purchase-os-server` | `purchase_os.api.server:serve` | 启动 API/前端服务 |
| `purchase-os-mcp` | `purchase_os.mcp_tools.server:serve_http` | 启动 MCP 服务 |
| `purchase-os-queue` | `purchase_os.runtime.queue_worker:main` | 采购/工单队列 worker |
| `purchase-os-assistant-worker` | `purchase_os.runtime.assistant_worker:main` | 助手队列 worker |
| `purchase-os-registry` | `purchase_os.runtime.registry_server:main` | 独立工具注册中心 |
| `purchase-os-cli` | `purchase_os.cli.main:main` | 命令行样例 |
| `purchase-os-clear` | `purchase_os.cli.clear_tasks:clear_all` | 清空运行数据 |

### 7.2 安装后使用

```powershell
purchase-os-server
purchase-os-mcp
purchase-os-queue
purchase-os-assistant-worker
purchase-os-registry
purchase-os-cli
purchase-os-clear
```

源码树也可以：

```powershell
python -m purchase_os.api.server
python -m purchase_os.mcp_tools.server
```

---

## 8. `[build-system]`

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"
```

含义：

```text
构建 wheel/sdist 时使用 setuptools
```

### 8.1 `requires`

```text
构建环境需要 setuptools >= 68
```

### 8.2 `build-backend`

```text
setuptools.build_meta
```

这是 setuptools 的 PEP 517 构建后端。

### 8.3 使用

```powershell
python -m pip wheel ./backend --no-deps -w .tmp-wheel
```

或：

```powershell
python -m build backend
```

---

## 9. `[tool.setuptools]`

```toml
[tool.setuptools]
include-package-data = true
```

含义：

```text
把 package-data 指定的非 Python 文件打进 wheel
```

如果没有它，YAML、Rego、JSON、Markdown 可能不会进入 wheel。

### 9.1 `[tool.setuptools.packages.find]`

```toml
[tool.setuptools.packages.find]
where = ["src"]
```

含义：

```text
在 backend/src 下查找 Python 包
```

项目采用 src 布局：

```text
backend/src/purchase_os/
```

所以安装包不会把仓库根目录误当包。

### 9.2 `[tool.setuptools.package-data]`

```toml
[tool.setuptools.package-data]
"*" = ["*.yaml", "*.yml", "*.rego", "*.md", "*.json"]
"purchase_os.resources" = ["knowledge/**/*"]
```

含义：

```text
所有包默认包含这些后缀的文件
purchase_os.resources 额外包含 knowledge 下的资源
```

为什么需要：

```text
Prompt YAML
策略 Rego
配置 JSON
知识文稿
```

这些不是 `.py`，默认不会自动进入 wheel。

---

## 10. `[tool.pyright]`

```toml
[tool.pyright]
extraPaths = ["src"]
```

含义：

```text
编辑器/类型检查器在 src 下找模块
```

## 11. `[tool.ruff]`

```toml
[tool.ruff]
target-version = "py311"
line-length = 100
exclude = ["__pycache__", ".tmp-test", "build", "dist"]
```

| 字段 | 含义 |
| --- | --- |
| `target-version` | 按 Python 3.11 语法检查 |
| `line-length` | 行宽 100 |
| `exclude` | 不检查这些目录 |

### 11.1 `[tool.ruff.lint]`

```toml
[tool.ruff.lint]
select = ["E", "F", "I"]
ignore = ["E501"]
```

含义：

```text
E：pycodestyle 错误
F：pyflakes
I：import 排序
E501：忽略行宽超限
```

因为行宽已由格式化处理，lint 不重复报 E501。

---

## 12. `[tool.mypy]`

```toml
[tool.mypy]
python_version = "3.11"
ignore_missing_imports = true
check_untyped_defs = false
files = ["src/purchase_os"]
```

| 字段 | 含义 |
| --- | --- |
| `python_version` | 按 3.11 检查 |
| `ignore_missing_imports` | 第三方库没有类型时跳过 |
| `check_untyped_defs` | 不强制检查无类型函数 |
| `files` | 检查 src/purchase_os |

这是偏宽松的配置：

```text
先能跑
不是严格类型门禁
```

CI 中 mypy 也是非阻塞的。

---

## 13. `[tool.importlinter]`

```toml
[tool.importlinter]
root_package = "purchase_os"
include_external_packages = true
```

### 13.1 `root_package`

```text
以 purchase_os 为根分析导入关系
```

### 13.2 `include_external_packages`

```text
把外部包也纳入分析范围
```

---

## 14. `[[tool.importlinter.contracts]]`

这是数组表。每一项是一份依赖约束。

字段：

```text
name                  约束名
type                  约束类型
source_modules        发起导入的模块
forbidden_modules     禁止被导入的模块
```

当前全部是：

```text
type = "forbidden"
```

含义：

```text
source_modules 不能 import forbidden_modules
```

### 14.1 `tasks-is-pure`

```toml
source_modules = ["purchase_os.tasks"]
forbidden_modules = [
    "purchase_os.assistant",
    "purchase_os.procurement",
    "purchase_os.work_orders",
]
```

含义：

```text
任务基础设施不能依赖业务包
```

### 14.2 `business-does-not-import-storage`

```toml
source_modules = [
    "purchase_os.assistant",
    "purchase_os.procurement",
    "purchase_os.work_orders",
]
forbidden_modules = [
    "purchase_os.tasks",
    "purchase_os.persistence",
]
```

含义：

```text
业务层不能直接依赖任务库和持久化实现
```

依赖应通过 `BusinessPorts` 注入。

### 14.3 `identity-does-not-import-paths`

```toml
source_modules = ["purchase_os.identity"]
forbidden_modules = ["purchase_os.paths"]
```

含义：

```text
身份模块不能依赖路径配置
```

### 14.4 `assistant-does-not-import-procurement`

```toml
source_modules = ["purchase_os.assistant"]
forbidden_modules = [
    "purchase_os.procurement",
    "purchase_os.work_orders",
]
```

含义：

```text
助手不能直接 import 采购/工单业务实现
```

### 14.5 `contract-does-not-import-mcp-tools`

```toml
source_modules = ["purchase_os.contract"]
forbidden_modules = ["purchase_os.mcp_tools"]
```

含义：

```text
契约层不能依赖 MCP 工具实现
```

### 14.6 `business-does-not-import-api`

```toml
source_modules = [
    "purchase_os.assistant",
    "purchase_os.procurement",
    "purchase_os.work_orders",
]
forbidden_modules = [
    "purchase_os.api",
    "purchase_os.cli",
]
```

含义：

```text
业务层不能依赖 HTTP/CLI 入口
```

### 14.7 `api-does-not-import-storage`

```toml
source_modules = ["purchase_os.api"]
forbidden_modules = [
    "purchase_os.tasks",
    "purchase_os.persistence",
    "purchase_os.identity",
    "purchase_os.assistant",
    "purchase_os.procurement",
    "purchase_os.work_orders",
]
```

含义：

```text
API 层只通过 application 层工作
不能直接抓存储、业务或身份实现
```

---

## 15. 如何使用这个文件

### 15.1 安装运行时依赖

```powershell
python -m pip install -e backend
```

这会读取：

```text
[project].dependencies
```

### 15.2 安装开发依赖

```powershell
python -m pip install -e "backend[dev]"
```

这会额外读取：

```text
[project.optional-dependencies].dev
```

### 15.3 安装后运行命令

```powershell
purchase-os-server
purchase-os-assistant-worker
purchase-os-queue
```

### 15.4 检查 TOML 是否合法

Python 3.11 自带 `tomllib`：

```powershell
python -c "import tomllib, pathlib; print(tomllib.loads(pathlib.Path('backend/pyproject.toml').read_text(encoding='utf-8'))['project']['name'])"
```

### 15.5 运行 lint

```powershell
ruff check backend/src backend/tests
```

读取：

```text
[tool.ruff]
[tool.ruff.lint]
```

### 15.6 运行类型检查

```powershell
mypy backend/src/purchase_os
```

读取：

```text
[tool.mypy]
```

### 15.7 运行依赖边界检查

```powershell
cd backend
lint-imports
```

读取：

```text
[tool.importlinter]
[[tool.importlinter.contracts]]
```

### 15.8 构建 wheel

```powershell
python -m pip wheel ./backend --no-deps -w .tmp-wheel
```

读取：

```text
[build-system]
[tool.setuptools]
```

### 15.9 检查 wheel 里的数据文件

```powershell
python -c "import glob, zipfile; w = glob.glob('.tmp-wheel/*.whl')[0]; print('\n'.join(n for n in zipfile.ZipFile(w).namelist() if n.endswith(('.yaml','.rego','.md','.json'))))"
```

---

## 16. `pyproject.toml` 与 `requirements.lock`

项目同时有：

```text
backend/pyproject.toml
backend/requirements.lock
```

两者的区别：

| 文件 | 作用 |
| --- | --- |
| `pyproject.toml` | 声明依赖范围和项目元数据 |
| `requirements.lock` | 固定当前验证过的具体版本 |

`pyproject.toml`：

```toml
agently>=4.1.4,<4.2
```

`requirements.lock`：

```text
agently==4.1.4.3
```

安装顺序：

```powershell
python -m pip install -r backend/requirements.lock
python -m pip install -e "./backend[dev]"
```

为什么需要两份：

```text
范围：表达兼容性
锁定：保证 CI 和本地可重复
```

---

## 17. `pyproject.toml` 与 Docker

Dockerfile 会：

```text
COPY backend/requirements.lock backend/pyproject.toml ./
RUN pip install -r requirements.lock
COPY backend/src ./src
RUN pip install --no-deps .
```

因此：

```text
依赖来自 lock
项目安装来自 pyproject
package-data 决定资源是否进镜像
```

如果新增资源文件：

```text
要放进 package-data
否则 wheel/镜像可能缺文件
```

---

## 18. `pyproject.toml` 与 CI

[`tests.yml`](../../.github/workflows/tests.yml)：

```text
pip install -r code/backend/requirements.lock
pip install -e "./code/backend[dev]"
python scripts/dev/version.py check --no-git
ruff check code/backend/src code/backend/tests
mypy code/backend/src/purchase_os
(cd code/backend && lint-imports)
python -m unittest discover -s code/backend/tests -t code/backend
```

当前：

```text
版本/清单检查、测试是阻塞的
ruff / mypy / import-linter 是 continue-on-error
```

也就是说：

```text
lint 失败不阻断合并
版本不一致或测试失败阻断
```

---

## 19. 常见修改场景

### 19.1 新增运行时依赖

修改 `[project].dependencies`：

```toml
dependencies = [
    "新包>=1.0,<2",
]
```

同时更新：

```text
backend/requirements.lock
```

然后跑：

```powershell
python scripts/dev/run_tests.py
```

### 19.2 新增开发工具

修改：

```toml
[project.optional-dependencies].dev
```

### 19.3 新增命令

修改：

```toml
[project.scripts]
```

格式：

```toml
my-command = "purchase_os.module:function"
```

### 19.4 新增资源类型

修改：

```toml
[tool.setuptools.package-data]
```

否则构建后可能丢文件。

### 19.5 调整 lint

修改：

```toml
[tool.ruff]
[tool.ruff.lint]
```

### 19.6 增加架构约束

新增：

```toml
[[tool.importlinter.contracts]]
name = "..."
type = "forbidden"
source_modules = [...]
forbidden_modules = [...]
```

---

## 20. 常见坑

### 坑 1：把 pyproject 当运行时配置

不会。

运行时看：

```text
.env
环境变量
YAML
```

### 坑 2：只改 pyproject 不改 lock

CI 会安装 lock 里的版本，可能和 pyproject 不一致。

### 坑 3：新增资源但没加 package-data

本地源码能跑，wheel 里缺文件。

### 坑 4：命令名重复

`[project.scripts]` 的键是全局命令名，不能和已有命令冲突。

### 坑 5：TOML 重复键

同一表下不能重复定义同一个键。

### 坑 6：字符串没加引号

```toml
name = purchase-os   # 错误
```

应该：

```toml
name = "purchase-os"
```

### 坑 7：把 import-linter 约束理解反了

```text
source_modules 不能 import forbidden_modules
```

不是反过来。

---

## 21. 一句话总结

```text
TOML 是配置格式
pyproject.toml 是 Python 项目的构建与工具入口
```

本项目里它负责：

```text
包名、版本、依赖
开发依赖
命令行入口
setuptools 构建
资源打包
ruff、mypy、pyright
import-linter 架构约束
```

它不负责：

```text
端口
数据库
密钥
模型 Key
业务流程
```

---

## 22. 相关文档

- [项目学习指南](项目学习指南.md)
- [配置说明](配置说明.md)
- [依赖关系](architecture/依赖关系.md)
- [执行与验证](执行与验证.md)
- [部署说明](部署说明.md)
