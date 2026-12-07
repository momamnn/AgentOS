# 采购与设备工单

这个目录把采购申请、设备工单和采购意向助手放在一起。采购和工单走同一套收下、入队、执行的路径。助手先把一轮对话收成采购 JSON，用户再单独提交，才会进入采购队列。库存、合同、预算可以由用户在对话里询问，结果不写进采购单；采购流程自己取证时仍由后端查询。

版本基线、修订记录与自动清单见 [versions/](../versions/README.md)；项目规则见 [AGENTS.md](../AGENTS.md) 与 [rules/50-change-management.md](../rules/50-change-management.md)。当前开发版本 `0.2.10`，发布基线 `v0.1.1`。后续变化先写进 `versions/`，本地方案记录放 `修改记录/`（不提交 git）；修改完成后默认自动 commit。

采购会做补丁校验、编排、OPA 授权、MCP 取证、回写 ERP、任务入库和观测。设备工单会做故障取证、人工确认、回写 CRM。工单不调用 OPA。

项目规则见 [AGENTS.md](../AGENTS.md) 与 [rules/50-change-management.md](../rules/50-change-management.md)。旧版业务说明在根目录 [文档/](../文档/)（历史记录）；其中对话怎么变成采购见 `助手对话规则.md`，账号权限见 `登录与采购权限.md`。本仓库的架构说明在 [流程编排](docs/architecture/流程编排.md)，工具调用回路与 ReAct 的对比在 [工具调用回路](docs/architecture/工具调用回路.md)，MCP 集成在 [MCP集成概念与实现](docs/architecture/MCP集成概念与实现.md)，Session 与记忆分层在 [Session与记忆分层](docs/architecture/Session与记忆分层.md)，完整会话与存储说明在 [Session会话管理与记忆分层存储](docs/architecture/Session会话管理与记忆分层存储.md)，多层记忆与自成长策略在 [多层记忆与自成长策略](docs/architecture/多层记忆与自成长策略.md)，模式边界在 [模式边界](docs/architecture/模式边界.md)，模式实现与调用链在 [模式实现与调用链](docs/architecture/模式实现与调用链.md)，工具盘点在 [工具盘点](docs/architecture/工具盘点.md)，工具注册中心在 [工具注册中心](docs/architecture/工具注册中心.md)，注册中心概念与实现在 [工具注册中心概念与实现](docs/architecture/工具注册中心概念与实现.md)，依赖规则在 [依赖关系](docs/architecture/依赖关系.md)，配置层说明在 [配置架构](docs/architecture/配置架构.md)，工具权限规则在 [工具权限](docs/security/工具权限.md)，受控执行与沙盒设计在 [执行沙盒](docs/security/执行沙盒.md)，完整设计说明在 [受控环境与沙盒设计](docs/security/受控环境与沙盒设计.md)，运行时安全与供应链在 [运行时安全](docs/security/运行时安全.md)，完整配置项见 [配置说明](docs/配置说明.md)，配置层设计与取舍见 [配置层设计与优劣](docs/配置层设计与优劣.md)，环境变量参考见 [环境变量参考](docs/环境变量参考.md)，TOML 与打包配置见 [TOML与pyproject配置说明](docs/TOML与pyproject配置说明.md)，登录实现见 [登录功能实现](docs/登录功能实现.md)，使用说明与页面职责见 [使用说明](docs/使用说明.md)，项目学习路线见 [项目学习指南](docs/项目学习指南.md)，生产级差距评估见 [生产级差距评估](docs/生产级差距评估.md)，当前功能收口说明在 [功能收口](docs/planning/功能收口.md)，历史修改与验证清单在 [待办事项](docs/planning/待办事项.md)，执行与验证方法在 [执行与验证](docs/执行与验证.md)。

## 目录

| 路径 | 作用 |
| --- | --- |
| `backend/src/purchase_os/cli/main.py` | 命令行样例入口 |
| `backend/src/purchase_os/cli/clear_tasks.py` | 清空任务库、快照和助手对话 |
| `purchase-os-mcp` | 后台 MCP。库存、合同、预算、供应商风险、ERP、CRM、文档检索 |
| `backend/src/purchase_os/api/server.py` | 界面接口，`127.0.0.1:8780` |
| `backend/src/purchase_os/runtime/queue_worker.py` | 常驻队列。取出任务号后执行采购或工单 |
| `backend/src/purchase_os/assistant/` | 采购意向助手：计划、goal、确认、提交 |
| `frontend/` | 界面。页面在 `index.html`，脚本和样式在 `static/` |
| `../AGENTS.md` | DSH 自动加载的项目规则入口 |
| `../rules/` | 规则库：变更管理、脚本约定等 |
| `../versions/` | 版本基线、CHANGELOG、自动清单 |
| `../修改记录/` | 本地修改记录（gitignore，不提交） |
| `../environment.yml` | 命名 conda 环境 `purchase-os` |
| `../scripts/dev/setup-conda-env.ps1` | 创建/补装 conda 环境 |
| `../.github/workflows/` | CI：测试、版本/清单检查、容器安全 |
| `scripts/dev/run_tests.py` | 全量测试入口（隔离 MCP） |
| `examples/` | 采购申请、授权范围、连接器开关、补丁和工单样例 |
| `backend/src/purchase_os/resources/knowledge/materials/` | RAG 用的文稿 |
| `var/tasks.sqlite3` | 采购和工单任务库（运行数据，gitignore） |
| `var/agently/` | Agently 临时工作区（gitignore） |
| `backend/tests/` | 采购、工单、契约、策略、助手测试 |

## 启动

### 开发环境（conda）

仓库根提供命名环境 `purchase-os`（Python 3.11）：

```powershell
# 在仓库根目录执行；会创建环境并安装 requirements.lock 与 code/backend[dev]
powershell -ExecutionPolicy Bypass -File scripts/dev/setup-conda-env.ps1
conda activate purchase-os
```

也可以手动创建：

```powershell
conda env create -f environment.yml
conda activate purchase-os
python -m pip install -r code/backend/requirements.lock
python -m pip install -e "code/backend[dev]"
```

进入环境后，在 `code/` 目录执行后面的安装与启动命令。当前机器环境位置：`D:\conda_envs\purchase-os`。如果 `conda` 不在 PATH，用 Anaconda Prompt 执行，或直接调用 `C:\ProgramData\Anaconda3\Scripts\conda.exe`。使用 `setup-conda-env.ps1` 时依赖已经装好；只有手动创建环境时才需要执行上面的 `pip install`。

页面和登录由同一个进程提供。不用 conda 时，在 `code/` 目录安装后端包：

```text
python -m pip install -r backend/requirements.lock
python -m pip install -e backend
```

`backend/pyproject.toml` 已包含运行时需要的 YAML/rego 包数据。开发工具：

```text
python -m pip install -e "backend[dev]"
```

首次启动前复制普通配置，并把密钥文件放到仓库外：

```text
Copy-Item .env.example .env
Copy-Item .env.secrets.example ..\..\.env.secrets
```

编辑 `.env` 和 `..\..\.env.secrets`。`.env` 只放普通配置；`OPENAI_API_KEY`、`PURCHASE_OS_APPROVAL_SECRET`、MCP token 等密钥必须放 `.env.secrets`。两个文件都只在真实环境变量未设置时补充，真实环境变量优先；`.env.secrets` 会从 `code/` 一直向上找到磁盘根。

然后：

```text
purchase-os-server
```

浏览器打开 `http://127.0.0.1:8780/index.html`。不要再另开 `python -m http.server`。

查询库存、合同、预算，以及采购和工单真正往下执行时，再各开一个进程：

```text
purchase-os-mcp
```

```text
purchase-os-queue
```

助手对话也是“入队 + worker”：HTTP 只建任务并入队，再开一个助手 worker：

```text
purchase-os-assistant-worker
```

助手队列默认是 `var/assistant/queue.sqlite3`，可用 `PURCHASE_OS_ASSISTANT_QUEUE` 换。

前端不在 Python wheel 里；单独部署时设置 `PURCHASE_OS_FRONTEND_DIR` 指向 `frontend/`。命令行样例在 `examples/`，可用 `PURCHASE_OS_EXAMPLES_DIR` 指定。部署细节见 [docs/部署说明.md](docs/部署说明.md)。

运行数据目录的优先级：

```text
PURCHASE_OS_DATA_DIR
→ 源码树项目根 var/
→ 安装环境的用户数据目录
```

MCP 监听 `http://127.0.0.1:8765/mcp`，端口可用 `AGENTOS_MCP_PORT` 换（跑测试时避开已经开着的 MCP 就改它）。队列为空时后台只等待，不跑业务流程。只点了「确认采购单」、还没点「提交采购单」时，队列里没有这笔采购。

OPA 使用本机 `opa`，确保它在 `PATH` 中。

助手任务、消息和计划快照都落在 `var/assistant/` 与 `var/memory_store/`。重启 `purchase-os-server` 后，同一账号仍能打开旧对话；只有改了计划流程的指纹或清空了快照，旧任务才会无法继续。

## 界面

演示账号是 `admin`、`rd`、`user`，密码与用户名相同。自行注册的账号权限与 `user` 相同。租户就是登录用户名。

| 能力 | admin | rd | 与 user 相同的账号 |
| --- | --- | --- | --- |
| 发起采购、创建工单 | 可以 | 可以 | 可以 |
| 审批采购、确认工单 | 全部，包括自己发起的 | 只能处理别人发起的 | 不可以 |
| 取消未完成的采购或工单 | 任何一笔 | 只能取消自己发起的 | 只能取消自己发起的 |
| 查看流程 | 全部 | 自己的，以及待自己处理、自己已经处理过的 | 只有自己发起的 |
| 采购补证 | 任何一笔 | 只能补自己发起的 | 只能补自己发起的 |

登录后左栏分三组：

- **样例**：按当前单号展示。采购是 `PR-日期-登录用户-0001`，工单是 `WO-日期-登录用户-0001`。设备编号仍是 `EQ-1001`。对话、流程、审批都是写好的画面，输入框禁用。
- **对话**：点「新对话」。还没说出第一句的不留在左栏。消息记在当前浏览器、当前登录账号下，换账号看不到上一个账号的对话。助手任务、消息正文和幂等记录都落在 `var/assistant/`，界面进程重启、换标签页或换浏览器后，同一账号还能看到完整对话；目录可用 `PURCHASE_OS_ASSISTANT_DIR` 换。每轮先出一个计划（最多 3 个 goal，按顺序执行，支持查询后接采购）；物料、供应商、数量和单价齐了给确认卡，确认后生成采购 JSON，再点「提交采购单」才进采购队列。缺信息时直接说话，由 collector 补槽位；查询失败会自动重试一次，MCP 只在真正查询时才连接。计划中途失败时默认保留已完成项（`best_effort`）；请求带 `mode=atomic` 时会取消还没写回的采购，已经写回的标人工处理。提交后助手会按任务库回写状态：排队中、等待审批、等待补证、已完成、已拒绝等。
- **流程**：等待现场，以及已经交进队列、还没有对应等待现场的采购和工单。状态「已收下」表示队列里仍是 `created`。流程页的阶段条按真实检查点推进（旧现场没有检查点时按任务状态显示七个阶段）。补证、通过、拒绝和终止在这条流程自己的审批页提交，由队列后台继续执行。对话页上的「审批」标签不列出这些待办。左栏摘要带一句原因（等待补证、资料过期、单据冲突等），完整原因在选中后显示。页头徽章按任务状态上色，金额和流程成本加粗，证据/轨迹标题带数量。点「流程」里的条目会直接进「流程」或「审批」页；「对话」页只放助手对话，不再显示流程对象。编号优先显示 PR/WO 号，内部任务号单独一行。左栏「流程」按提交顺序排列（先提交的在前），「对话」按最近活动倒序（最近说过话的在最上面）。在「对话」页签选着对话时点「审批」，只说明这是一条对话；如果它已经提交采购，会给一个「查看 PR-… 的审批页」按钮，点了才切到那笔采购。

助手任务状态是 `queued`、`running`、`waiting`、`ready`、`submitted`、`completed`、`partial`、`failed`、`cancelled`。任务库状态是 `created`、`waiting_evidence`、`waiting_approval`、`completed`、`blocked`、`denied`、`failed`、`cancelled`。两边不要混用。

`denied` 表示有人拒绝或策略拒绝；`blocked` 表示流程自己停下，没人拒绝，例如工单信息不足或引用了已废止的手册。两者都不外写。任务行另记一句原因（`reason`），界面在「原因」一行显示；完成的采购会清掉旧原因。

工单的审批页和流程页也用同一套版式：工单号、诊断摘要、故障摘要、备件、证据（可展开）、确认人/确认时间、CRM 写回时间、轨迹和追踪号；阶段条按 `trace` 节点推进。工单起草前会用模型写一句诊断摘要（没有密钥或调用失败时退回宿主摘要），费用同样记入「模型费用 / 流程成本」。

## 一轮对话怎么变成采购

第一句才建立助手任务，编号形如 `intent-…`。每一轮先由计划模型拆成最多 3 个 goal，可以是聊天、查询或采购；goal 按顺序执行，支持查询后接采购。查询只用于答复，不写进采购单。

查询按种类要条件：库存要物料，合同要物料和供应商，预算要物料和单价。采购缺哪项就停在哪项，用户可以直接说话让 collector 补；物料和供应商必须是绑定表中的一对。

助手的计划、意图路由和槽位抽取都走模型网关，选档条件写在 `backend/src/purchase_os/llm/assistant_route.yaml`：质量要求 `high`、数据等级 `confidential`（对话里可能出现客户名和价格）、预算 `1.0`、**不降级**。因此正常走 `private-reviewer` 档；没有可用档（没密钥、开关关闭、超预算、额度用完）时不调用模型，计划退成一个普通 chat goal 并说明原因。

网关的运营开关写在 `backend/src/purchase_os/llm/gateway.yaml`：`quota` 按租户统计当天已生效的调用（`llm_usage` 里 `called = 1` 的行），默认 500 次、50 万 token；`cache` 是进程内短 TTL（默认 60 秒、128 条），键里带租户，只缓存结构化结果。采购摘要超出配额时退回宿主拼接。

判成采购后固定收四项。物料和供应商必须是绑定表里的一对，数量是 1 到 100 的整数，单价大于 0，数量乘单价不超过 30000。

| 物料编码 | 名称 | 供应商 |
| --- | --- | --- |
| MOTOR-42 | 主轴电机 | 艾克美 SUP-ACME |
| SP-FAN-09 | 主轴冷却风扇 | 北衡风机 SUP-BREEZE |
| SP-COOL-17 | 冷却泵 | 澄流泵业 SUP-FLOW |
| FLT-22 | 冷却过滤器 | 澄流泵业 SUP-FLOW |
| CTRL-900 | 控制器 | 衡控电子 SUP-HEX |

物料行上的「查询」列出这张表。点一行会填入这一对，也可以改选另一行。只说了物料时，按绑定填入供应商。物料和供应商都说了但不匹配时，两项都不写入。数量和单价在表格里填写，填成合法数字后按钮立刻出现，不必先失焦。

四项齐了之后，三个按钮按顺序出现，不会叠成同一次点击：

| 按钮 | 什么时候出现 | 做什么 |
| --- | --- | --- |
| 确认采购单 | 四项已齐，还没有采购 JSON | 生成采购 JSON；不启动采购队列。之后进入“已生成”状态 |
| 修改 | 确认前，或采购 JSON 已生成但还没提交 | 打开内联表单改物料、供应商、数量、单价；保存后重新校验并回到确认卡 |
| 提交采购单 | 采购 JSON 已生成，还没提交 | 把这份采购单送进采购队列。同一笔再点一次，不另开任务 |

标题上的「取消对话」只在生成 JSON 之前结束这轮助手任务，不取消已经提交的采购流程。

单价高于 100 记为高风险，提交后需要审批；否则不因单价单独审批。停在审批时，原因会写明触发条件，例如「高风险采购写回：单价 128 元超过 100 元阈值（金额 2560 元），需要采购经理审批」。助手里查过的库存、合同、预算不带进采购流程。库存卡片上的「最低库存量」只是库存查询的显示字段，低于它不会因此停下来补证。

```text
新对话
  → 建立计划任务
  → 计划模型拆 goal（聊天 / 查询 / 采购）
  → 逐个执行 goal
       ├─ 查询：直接答复
       └─ 采购：缺槽位 → 补信息；齐了 → 确认卡
            → 确认采购单：只生成 JSON
            → 修改：内联表单改四项，重新确认
            → 提交采购单：进入采购队列
                 → 受理、检查、取证、起草、决定、外写、收尾
  → 计划完成 / 部分完成 / 失败补偿
```

提交之后要看走到哪一步，打开左栏「流程」里的这笔采购。停在审批时，到它自己的审批页点通过或拒绝。审批页的现场会列出供应商、数量、单价和金额；金额由数量乘单价在服务端算好后返回。现场下方还会按来源列出四份证据的摘要，缺证时直接写缺哪几份；摘要超过 60 字可以点「展开」看全文。审批完成后现场会显示审批人、审批时间、审批意见和写回时间。流程页的阶段条按真实检查点推进，现场还有「轨迹」「追踪」号、这次模型调用的费用，以及汇总后的「流程成本」（可展开看逐笔）。停在补证时，由发起人或 admin 在审批页按缺少的来源提交摘要。合同、预算、供应商风险在当前连接器里都会写出摘要；库存摘要为空，只发生在这张采购单带了 `connector.missing_evidence = true` 的时候。助手提交的采购单不带这个开关，所以正常提交不会停在补证。

## 命令行样例

命令行不入队，在当前进程里直接跑完：

```text
purchase-os-cli
purchase-os-cli --input request/low-risk --policy buyer-erp --connector default --patch motor42_valid_patch
purchase-os-cli --input work_order/normal
purchase-os-cli --all
```

先启动 `purchase-os-mcp`。入口只读一份任务 JSON。有 `material_id`、`supplier_id`、`quantity`、`unit_price` 时走采购；有 `fault_description` 时走设备工单。两边同名时写成 `request/名称` 或 `work_order/名称`。采购还要配套授权范围、外部系统开关和补丁。

采购结果包含任务状态、补丁状态、策略结论、回写情况和轨迹编号。工单结果包含任务状态、工单补丁、确认结果、CRM 回写和轨迹编号。

当前样例补丁 `examples/motor42_valid_patch.json` 写的是低风险且不要求审批。带上这份补丁时，策略按补丁上的风险走，不按单价 2850 再判一次。没有外部补丁时，单价高于 100 才记为高风险并要求审批。命令行样例的租户仍可以是 JSON 里的 `hy-equipment`，和界面登录用户名不是同一套。

## 清空流程和对话

`purchase-os-clear` 清空所有流程和助手对话，保留账号、申请号/工单号和模型用量。

| 位置 | 清掉的内容 |
| --- | --- |
| 任务库 `task_queue` | 还没被后台取走的任务号 |
| 任务库 `purchase_records` | 已经回写的收据编号 |
| 任务库 `task_jobs` | 提交采购单或工单时收下的任务 |
| 任务库 `tasks` | 任务状态，例如已收下、等待审批、已完成 |
| `var/memory_store/snapshots/` | 暂停现场（审批、补证时保存的快照） |
| `var/memory_store/waiting/` | 等待索引（左栏「流程」里的待办） |
| `var/memory_store/facts/` | 审批、写回、策略等结案事实 |
| `var/memory_store/writes/` | 回写收据，用于幂等 |
| `var/memory_store/timeouts/` | 外写超时的第一次标记 |
| `var/memory_store/feedback/` | 现场补证反馈 |
| `var/assistant/tasks/` | 助手对话任务 |
| `var/assistant/idempotency.json` | 助手幂等键 |

表结构保留，下次提交会重新写入。账号（`users.json`）、申请号和工单号（`document_numbers.sqlite3`）、模型用量（`llm_usage.sqlite3`）、知识库（`knowledge/`）都不动。目录可以用 `PURCHASE_OS_TASK_DB`、`PURCHASE_OS_SNAPSHOT_DIR`、`PURCHASE_OS_DATA_DIR`、`PURCHASE_OS_ASSISTANT_DIR` 换。

在本目录执行：

```text
purchase-os-clear
```

终端先打印任务库路径和四张表清空前后的行数，再按目录打印删掉的文件数，最后打印助手对话的任务数和幂等条数。清空后刷新页面，左栏「流程」和「对话」都会空。

## 测试

在 `code/` 目录执行完整测试（会启动隔离 MCP，默认端口 8766）：

```text
python scripts/dev/run_tests.py
```

当前基线：`Ran 375 tests — OK (skipped=1)`，退出码 `0`。Windows 下也可以用：

```text
powershell -ExecutionPolicy Bypass -File scripts/dev/test.ps1
```

直接跑 unittest 时：

```text
python -m unittest discover -s backend/tests -t backend
```

`-t backend` 让 `backend/tests` 作为包导入；`backend/tests/__init__.py` 会把任务库、快照、助手和用量都指到进程级临时目录。直接 `discover -s backend/tests`（不带 `-t backend`）不会执行这层隔离。

代价是同一个 MCP 进程的幂等账本在测试之间保留：同一笔业务键再提交会命中重放，这次不新开单据，收据带 `:replay` 后缀（例如 `erp_write_ab12:replay`）。相关断言按"重放也合法"写，回写次数仍是判断写了几次的依据。

也可以只跑一个文件：`cd backend; python -m unittest tests.test_purchase -v`。

CI 在仓库根 `.github/workflows/tests.yml`：安装 `code/backend`，执行版本/清单检查，再跑 375 个测试。采购、工单和助手查询需要 MCP 已启动；助手的槽位和确认测试不启动 MCP，它们使用进程内连接器。
