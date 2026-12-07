# examples 字段说明

目录是：

```text
code/examples/
```

旧文档把它叫 `samples`，当前代码统一使用 `examples`；`PURCHASE_OS_EXAMPLES_DIR` 可以覆盖。

CLI 入口会按文件名读取 JSON，读成字典后才进入业务；它不把文件内容直接当模型输入。

## 1. 入口组合

| 参数 | 目录 | 作用 |
| --- | --- | --- |
| `--input` | `request/` 或 `work_order/` | 采购申请或设备工单 |
| `--policy` | `policy_context/` | 授权范围 |
| `--connector` | `connector/` | 外部系统开关 |
| `--patch` | `examples/` 根 | 采购补丁 |
| `--all` | 全部 | 遍历采购组合和全部工单 |

采购申请和补丁的物料、供应商、数量、单价必须一致；不一致只保留错误，不进入业务。

## 2. 采购申请

文件：

```text
request/normal.json
request/low-risk.json
```

| 字段 | 含义 |
| --- | --- |
| `request_id` | 业务申请号；编排放进任务后用于补丁目标对象和幂等键 |
| `material_id` | 物料编码；必须是主数据绑定表里的物料 |
| `supplier_id` | 供应商编码；必须与物料绑定 |
| `quantity` | 数量；> 0 且 ≤ 100 |
| `unit_price` | 单价；> 0，且数量 × 单价 ≤ 30000 |
| `tenant_id` | 租户 |
| `requester` | 发起人 |

当前值：

```text
normal:    PR-2026-0001，MOTOR-42，SUP-ACME，10，2850，hy-equipment
low-risk:  PR-2026-LOW，MOTOR-42，SUP-1007，2，95，hy-equipment
```

`normal` 与 `motor42_valid_patch` 四项一致；`low-risk` 与当前三份补丁都对不上，不能组成同一次采购。

## 3. 授权范围

文件：

```text
policy_context/buyer-erp.json
policy_context/oa-only.json
```

| 字段 | 作用 |
| --- | --- |
| `user_roles` | 角色；采购外写至少要 `buyer` 或 `procurement_manager` |
| `tenant_id` | 授权租户；必须和申请一致 |
| `allowed_systems` | 允许写入的系统；采购要包含 `ERP` |

`oa-only` 只允许 `OA`，采购补丁写 `ERP` 会被策略拒绝。

## 4. 外部系统开关

文件：

```text
connector/default.json
connector/reject-approval.json
connector/write-timeout.json
connector/erp-conflict.json
connector/missing-evidence.json
```

这些字段只控制本地/模拟连接器：

| 字段 | 作用 |
| --- | --- |
| `fail_writeback_once` | 第一次回写超时，用同一幂等键再写一次 |
| `reject_approval` | 模拟审批拒绝，不写 ERP |
| `force_conflict` | 模拟 ERP 单据冲突，转人工接管 |
| `missing_evidence` | 库存证据缺失，流程停在补证 |

未写出的开关按 `false` 处理。

## 5. 采购补丁

文件：

```text
motor42_valid_patch.json
motor42_valid_patch_v1.json
motor42_invalid_patch.json
motor42_semantic_invalid_patch.json
```

### 顶层字段

| 字段 | 含义 |
| --- | --- |
| `patch_id` | 补丁编号 |
| `target_system` | 目标系统；采购是 `ERP` |
| `target_object` | 目标对象；采购是 `purchase_request` |
| `operation` | `create` / `update` / `close` |
| `proposed_change` | 变更内容 |
| `evidence_refs` | 证据数组；结构校验只要求是数组，语义校验不要求非空 |
| `risk_level` | `low` / `medium` / `high` |
| `approval_required` | 是否需要人工审批 |
| `idempotency_key` | 幂等键，至少 8 字符 |

不允许出现 `approval_token` 等外部契约外字段；`task_id`、`title`、`status`、`summary`、`metadata`、`schema_version` 是允许的可选字段。

### proposed_change

| 字段 | 校验 |
| --- | --- |
| `material_id` | 必须在主数据绑定表 |
| `supplier_id` | 必须与物料绑定 |
| `quantity` | > 0 且 ≤ 100 |
| `unit_price` | > 0；数量 × 单价 ≤ 30000 |
| `budget_owner` | 随变更保存，当前不单独校验 |

### 当前四份补丁

- `motor42_valid_patch.json`：结构合法，风险 `low`，`approval_required=false`，证据为空；用于演示“契约允许空证据，证据由后续流程查询”。
- `motor42_valid_patch_v1.json`：结构合法，风险 `high`，`approval_required=true`，带库存/合同/预算三类证据；用于演示带证据补丁。
- `motor42_invalid_patch.json`：`operation=submit`、`quantity=0`、`risk_level=urgent`、`approval_token` 多余、缺少 `idempotency_key`，停在结构校验。
- `motor42_semantic_invalid_patch.json`：结构与部分字段可见，但供应商写成 `MOTOR-42`、数量 1000、金额超 30000，停在语义校验。

### 风险由谁决定

- 外部补丁：下游沿用补丁上的 `risk_level` / `approval_required`。
- 助手生成的补丁：宿主按单价规则重新写入风险，单价高于阈值写 `high` 并要求审批。

不要用 `motor42_valid_patch.json` 的 `low` 去推断助手也会写 `low`。

## 6. 设备工单

目录：

```text
work_order/
```

| 文件 | 场景 |
| --- | --- |
| `normal.json` | 正常工单 |
| `missing-info.json` | 设备号为空、故障描述不足，停在等待 |
| `stale-knowledge.json` | 强制知识过期，停在专家复核 |
| `write-timeout.json` | 第一次 CRM 写入超时，重试 |
| `write-failure.json` | CRM 不可重试失败，补偿 |
| `approval-rejected.json` | 人工确认拒绝 |
| `idempotent-replay.json` | 重复执行，复用已有工单 |

字段：

| 字段 | 作用 |
| --- | --- |
| `equipment_id` | 设备编号 |
| `fault_description` | 故障描述 |
| `tenant_id` | 租户 |
| `requester` | 报修人 |
| `force_stale_knowledge` | 强制知识过期 |
| `fail_work_order_once` | 第一次写入超时 |
| `force_work_order_failure` | 强制不可重试失败 |
| `reject_approval` | 拒绝确认 |
| `replay` | 重复执行 |

## 7. 常用命令

```powershell
purchase-os-cli --input request/normal --policy buyer-erp --connector default --patch motor42_valid_patch
purchase-os-cli --input work_order/normal
purchase-os-cli --all
```

`--user` 默认 `admin`；CLI 不走登录，只用于本地样例。
