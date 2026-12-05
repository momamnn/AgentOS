# samples 字段说明

目录是 `功能整合/code/samples`。这些 JSON 是采购入口的输入。`input.py` 只负责按文件名读出字典；读成 JSON 之后才进入业务。

入口按四类文件组合同一笔采购：

| 参数 | 目录或位置 | 作用 |
| --- | --- | --- |
| `--request` | `samples/request` | 采购申请 |
| `--policy` | `samples/policy_context` | 授权范围 |
| `--connector` | `samples/connector` | 外部系统开关 |
| `--patch` | `samples` 根目录 | 待校验的采购补丁 |

申请和补丁必须在物料、供应商、数量、单价上一致，才会继续编排。`--all` 会遍历这四类文件的全部组合。

## 采购申请

文件：`request/normal.json`、`request/low-risk.json`。

| 字段 | 含义 | 作用 |
| --- | --- | --- |
| `request_id` | 采购申请编号 | 编排放进任务后，补丁的目标对象写成 `purchase_request:{request_id}`，幂等键写成 `purchase:{request_id}:{material_id}` |
| `material_id` | 物料编码 | 查询库存、合同、预算时使用。契约要求主数据物料是 `MOTOR-42` |
| `supplier_id` | 供应商编码 | 查询合同和供应商风险时使用。契约要求主数据供应商是 `SUP-ACME` |
| `quantity` | 采购数量 | 写入补丁的 `proposed_change`。必须大于 0，且不能超过 100 |
| `unit_price` | 申请单价 | 和预算单价 100 比较。大于 100 时，编排把风险定为 `high` 并要求审批；否则定为 `medium`，且 `approval_required` 为假 |
| `tenant_id` | 租户 | 默认是 `hy-equipment`。策略用它和授权范围里的租户比较，不一致就拒绝 |
| `requester` | 申请人 | 写入任务的发起人，并作为后续主体编号 |

`normal.json` 是 `PR-2026-0001`，供应商 `SUP-ACME`，数量 10，单价 2850。单价高于 100，走高风险审批后再回写。它和 `motor42_valid_patch.json` 的物料、供应商、数量、单价一致。

`low-risk.json` 是 `PR-2026-LOW`，供应商 `SUP-1007`，数量 2，单价 95。单价不超过 100，编排不把它标成高风险。它和当前三份补丁都对不上，不能和它们组成同一次采购。

## 授权范围

文件：`policy_context/buyer-erp.json`、`policy_context/oa-only.json`。

| 字段 | 含义 | 作用 |
| --- | --- | --- |
| `user_roles` | 申请人角色列表 | 编排策略要求其中至少有 `buyer` 或 `procurement_manager`，否则拒绝 ERP 回写。OPA 还会按工具要求的角色再判一次 |
| `tenant_id` | 授权所属租户 | 必须和申请里的 `tenant_id` 相同。文件里没写时，输入层会用申请的租户补上 |
| `allowed_systems` | 允许写入的系统 | 补丁的 `target_system` 必须在这个列表里。采购补丁的目标系统是 `ERP` |

`buyer-erp.json` 的角色是 `buyer`，允许 `ERP` 和 `OA`，所以可以进入采购回写。

`oa-only.json` 只允许 `OA`。采购补丁要写 `ERP` 时，策略结论是拒绝，原因是目标系统超出授权范围。

## 外部系统开关

文件：`connector/default.json`、`reject-approval.json`、`write-timeout.json`、`erp-conflict.json`、`missing-evidence.json`。

这些字段控制模拟的库存、审批和 ERP，不表示真实系统的返回值。没写出来的开关按假处理。

| 字段 | 含义 | 作用 |
| --- | --- | --- |
| `fail_writeback_once` | 第一次回写是否超时 | 为真时，第一次 ERP 写入报超时，编排用同一个幂等键再写一次 |
| `reject_approval` | 审批是否拒绝 | 为真时，模拟审批人不通过。流程进入拒绝结束，不写 ERP |
| `force_conflict` | 是否模拟单据冲突 | 为真时，ERP 返回冲突。流程进入人工接管，不覆盖已有单据 |
| `missing_evidence` | 库存证据是否缺失 | 为真时，库存查询没有可用数量。四类证据不齐，流程停住等待补证，不生成补丁 |

`default.json` 四个开关都是假。证据齐全；高风险申请会得到通过的审批，然后回写成功。

其余四个文件各打开一个开关，用来单独看拒绝、超时重试、冲突补偿和缺证据。

## 采购补丁

文件：`motor42_valid_patch.json`、`motor42_invalid_patch.json`、`motor42_semantic_invalid_patch.json`。

补丁描述打算写入 ERP 的变更。结构校验先看字段是否齐全、有没有多余字段、枚举是否合法。结构通过后才做语义校验。

### 顶层字段

| 字段 | 含义 | 作用 |
| --- | --- | --- |
| `patch_id` | 补丁编号 | 必填。提升为 `BusinessPatch` 后作为这张补丁的标识 |
| `target_system` | 要写入的系统 | 必填。采购固定是 `ERP`。策略拿它和 `allowed_systems` 比较 |
| `target_object` | 要写入的对象 | 必填。这里是 `purchase_request`，表示采购申请 |
| `operation` | 操作类型 | 必填。只允许 `create`、`update`、`close`。`submit` 会被结构校验拒绝 |
| `proposed_change` | 拟议变更 | 必填，必须是对象。见下一节 |
| `evidence_refs` | 证据列表 | 必填，不能是空列表。见证据字段 |
| `risk_level` | 风险等级 | 必填。只允许 `low`、`medium`、`high`。`urgent` 会被结构校验拒绝。非 `low` 且没有证据时，策略要求先补证据 |
| `approval_required` | 是否要求人工审批 | 必填。为真，或风险是 `high` 时，策略结论是 `approval_required`，审批角色是 `procurement_manager` |
| `idempotency_key` | 幂等键 | 必填，长度至少 8。用来识别同一次回写，避免重复创建单据。这份键属于补丁契约；编排运行时还会按申请编号另生成一条幂等键 |
| `approval_token` | 审批令牌 | 不允许出现在这份外部契约里。`motor42_invalid_patch.json` 带了它，结构校验会把它当成多余字段 |

### proposed_change

| 字段 | 含义 | 作用 |
| --- | --- | --- |
| `material_id` | 变更中的物料 | 必填。语义校验只接受 `MOTOR-42`，否则报 `material_not_found` |
| `supplier_id` | 变更中的供应商 | 必填。语义校验只接受 `SUP-ACME`，否则报 `supplier_not_found` |
| `quantity` | 变更数量 | 必须大于 0。大于 100 时报 `quantity_exceeds_historical_max` |
| `unit_price` | 变更单价 | 和数量相乘。超过 30000 时报 `budget_exceeded` |
| `budget_owner` | 预算负责人 | 随变更一起保存。当前结构校验不单独检查这个字段 |

入口还会用这里的物料、供应商、数量、单价去和申请 JSON 对齐。四项不一致就不是同一笔采购。

### evidence_refs 的每一条

| 字段 | 含义 | 作用 |
| --- | --- | --- |
| `evidence_id` | 证据编号 | 提升为 `EvidenceRef` 时保留 |
| `source_system` | 证据所在系统 | 留在原始 JSON 里，说明证据来自 ERP、合同库或预算中心。提升时不写入领域对象 |
| `source_type` | 证据类型 | 语义校验看它。至少要有 `inventory`、`contract`、`budget` 三类，缺一类就报 `missing_required_evidence_type`。提升时改记到领域对象的 `source` |
| `title` | 证据标题 | 留在原始 JSON 里，便于阅读。提升时不写入领域对象 |
| `version` | 证据版本或时间 | 留在原始 JSON 里。提升时不写入领域对象 |
| `summary` | 证据摘要 | 提升为 `EvidenceRef` 时保留。合法补丁里分别写库存低于安全库存、合同有效且单价 2850、预算可用 |

## 三份补丁各自用来看什么

`motor42_valid_patch.json` 结构合法，物料、供应商、数量、金额和三类证据都符合规则。校验结果是 `semantic_valid`，然后才会提升成状态为 `draft` 的 `BusinessPatch`。

`motor42_invalid_patch.json` 停在结构校验。`operation` 写成了不允许的 `submit`，`quantity` 是 0，`evidence_refs` 是空的，`risk_level` 写成了不允许的 `urgent`，还多了 `approval_token`，并且少了必填的 `idempotency_key`。

`motor42_semantic_invalid_patch.json` 结构可以通过。供应商写成了 `MOTOR-42`，数量 1000 超过 100，单价 3100 乘数量超过 30000，证据只有库存、没有合同和预算。校验结果是 `semantic_invalid`，不会提升成业务补丁。
