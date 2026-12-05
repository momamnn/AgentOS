/** 写好的对照画面。单号按当前规则用登录用户名演示，发送不会产生新消息。 */

export const STAGES = ["受理", "检查", "取证", "起草", "决定", "外写", "收尾"];

const SAMPLE_DAY = "20260527";

export function documentNumber(prefix, user) {
  const name = String(user || "user").trim() || "user";
  return `${prefix}-${SAMPLE_DAY}-${name}-0001`;
}

export function samplesFor(user) {
  const owner = String(user || "user").trim() || "user";
  const purchaseNo = documentNumber("PR", owner);
  const workOrderNo = documentNumber("WO", owner);
  const purchaseKey = `purchase:${purchaseNo}:MOTOR-42`;
  return {
    pr: {
      title: purchaseNo,
      kind: "采购申请",
      summary: "MOTOR-42 · 已外写",
      flowSummary: "低风险 · 已到「收尾」",
      stageNow: "收尾 · 已外写",
      currentIndex: 6,
      mode: "done",
      ask: `帮我看 ${purchaseNo} 走到哪了。`,
      answer: "检查已通过。补丁没有自带依据，四类依据由连接器取齐，并附有 MOTOR-42 规格说明。补丁写明低风险、不要求审批，策略允许，已经外写。",
      after: "库存、合同、预算、供应商风险都已取到。规格说明缺了也不停在补证。预算线是 100，本对象单价 2850。有外部补丁时不按单价再判风险。",
      next: "下一步：没有待审批。同一单号再提交不另开一张单据。",
      card: [
        ["任务", "completed"],
        ["补丁", "written"],
        ["决定", "allow"],
        ["申请号", purchaseNo],
      ],
      facts: [
        ["申请号", purchaseNo],
        ["物料", "MOTOR-42"],
        ["供应商", "SUP-ACME"],
        ["数量", "10"],
        ["单价", "2850"],
        ["发起人", owner],
      ],
      decisionTitle: "决定",
      decision: [
        "策略 allow",
        "补丁不要求审批，没有处理人",
        `允许 → 已进入外写，申请号 ${purchaseNo}`,
      ],
      results: [
        ["受理", "已收下。物料 MOTOR-42，供应商 SUP-ACME，数量 10，单价 2850"],
        ["检查", "已通过。补丁原文没有证据条目"],
        ["取证", "库存、合同、预算、供应商风险都在，并附有 MOTOR-42 规格说明。预算线 100，单价 2850"],
        ["起草", `生成采购 JSON，申请号 ${purchaseNo}，目标系统 ERP`],
        ["决定", "允许，未请求审批"],
        ["外写", "已写入 ERP"],
        ["收尾", "已记下回写和轨迹"],
      ],
      branches: [
        ["检查未通过", "结束，不取证（本对象未走）"],
        ["取证缺少来源", "暂停等待补充。补齐后起草（本对象未走）"],
        ["策略拒绝", "结束，不外写（本对象未走）"],
        ["补丁要求审批", "停在决定，通过后才外写（本对象未走）"],
        ["决定为拒绝", "结束，不外写（本对象未走）"],
        ["外写超时", "同一单号再写（本对象未走）"],
        ["外写冲突", "人工接管，不覆盖已有单据（本对象未走）"],
      ],
      approval: {
        open: false,
        waiting: "没有待审批。已按申请号外写。",
        rows: [
          ["状态", "allow"],
          ["处理角色", "无"],
          ["发起人", owner],
          ["原因", "补丁写明低风险，不要求审批"],
          ["拟写入", "已写入 ERP。物料 MOTOR-42，供应商 SUP-ACME，数量 10，单价 2850"],
          ["依据", "库存、合同、预算、供应商风险，并附有 MOTOR-42 规格说明"],
          ["申请号", purchaseNo],
          ["幂等键", purchaseKey],
        ],
      },
    },
    wo: {
      title: workOrderNo,
      kind: "设备工单",
      summary: "主轴报警",
      flowSummary: "停在「决定」",
      stageNow: "决定 · 等待确认",
      currentIndex: 4,
      mode: "running",
      ask: "设备 EQ-1001 报警 E42，能往下写吗？",
      answer: `检查已完成，资料未过期。手册和报警说明已引用，依据够起草。工单 JSON 已生成，工单号 ${workOrderNo}。停在决定：还差人工确认。通过后才写入 CRM；拒绝则结束。`,
      after: "若外写超时且仍可重试，沿用这个工单号，不另开一张。",
      next: "",
      card: [
        ["任务", "等待确认"],
        ["补丁", "待确认"],
        ["资料", "未过期"],
        ["外写", "尚未发生"],
      ],
      facts: [
        ["工单号", workOrderNo],
        ["设备", "EQ-1001"],
        ["发起人", owner],
        ["现象", "暖机后报警 E42，间歇停机"],
      ],
      decisionTitle: "决定",
      decision: [
        "等待人工确认",
        "通过 → 沿用工单号写入 CRM",
        "拒绝 → 结束，不外写",
      ],
      results: [
        ["受理", "已收下。设备 EQ-1001，暖机后报警 E42，间歇停机"],
        ["检查", "已分类，资料未过期"],
        ["取证", "现场信息足够。已引用现行手册、报警说明、BOM 和保养指导；v2025.11 只作对照"],
        ["起草", `工单 JSON 已生成，工单号 ${workOrderNo}，目标系统 CRM`],
        ["决定", "等待确认"],
        ["外写", "未到。通过后才写入 CRM"],
        ["收尾", "未到。外写成功后才记反馈"],
      ],
      branches: [
        ["资料过期", "停在检查并结束（本对象未走）"],
        ["取证信息不足", "结束，不起草（本对象未走）"],
        ["决定为拒绝", "结束，不外写（本对象未走）"],
        ["外写超时", "沿用已有工单号再写（未到）"],
        ["外写失败", "人工接管（未到）"],
      ],
      approval: {
        open: true,
        waiting: "等待确认",
        rows: [
          ["状态", "待确认"],
          ["确认人", "其他 admin 或 rd"],
          ["发起人", owner],
          ["原因", "资料未过期，现场信息足够，工单 JSON 已生成"],
          ["拟写入", `沿用工单号 ${workOrderNo} 写入 CRM。设备 EQ-1001，暖机后报警 E42，间歇停机`],
          ["依据", "设备档案、维修记录，以及手册、报警说明、BOM 和保养指导。旧版手册未拦截"],
          ["工单号", workOrderNo],
        ],
        pass: `结论记为通过。之后沿用工单号 ${workOrderNo} 写入 CRM。本页不外写。`,
        reject: "结论记为拒绝。停在决定，不创建工单。",
      },
    },
  };
}

export function markStages(currentIndex, mode) {
  return STAGES.map((name, step) => {
    let state = "pending";
    if (mode === "done") state = step === STAGES.length - 1 ? "current" : "done";
    else if (step < currentIndex) state = "done";
    else if (step === currentIndex) state = mode === "stopped" ? "ended" : "current";
    const label = { done: "已完成", current: "当前", ended: "已结束", pending: "未到" }[state];
    return { name, state, label };
  });
}

export function purchaseBranches() {
  return [
    ["检查未通过", "结束，不取证"],
    ["取证缺少来源", "暂停等待补充。补齐后起草，不重新查询"],
    ["决定为拒绝", "结束，不外写"],
    ["外写超时", "同一幂等键再写一次"],
    ["外写冲突", "人工接管，不覆盖已有单据"],
  ];
}

export function workOrderBranches() {
  return [
    ["资料过期", "停在检查并结束"],
    ["取证信息不足", "结束，不起草"],
    ["决定为拒绝", "结束，不外写"],
    ["外写超时", "沿用已有单据再写"],
    ["外写失败", "人工接管"],
  ];
}
