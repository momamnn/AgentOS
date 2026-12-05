/** 计划/结果/文案的纯渲染辅助，不依赖界面状态。 */

import { h, textOrEmpty } from "./dom.js";

function planGoal(body) {
  const goals = body && body.plan && Array.isArray(body.plan.goals) ? body.plan.goals : [];
  if (!goals.length) return null;
  if (body.waiting && body.waiting.goal_id) {
    const waiting = goals.find((goal) => goal.goal_id === body.waiting.goal_id);
    if (waiting) return waiting;
  }
  const cursor = body.plan && Number.isInteger(body.plan.cursor) ? body.plan.cursor : 0;
  if (cursor >= 0 && cursor < goals.length) return goals[cursor];
  return goals[goals.length - 1];
}

const PLAN_STATUS_LABELS = {
  pending: "待执行",
  running: "执行中",
  waiting_input: "待补充",
  waiting_confirm: "待确认",
  ready: "已生成",
  submitted: "已提交",
  failed: "失败",
  partial: "部分完成",
  compensated: "已补偿",
  manual: "需人工",
  skipped: "已跳过",
  cancelled: "已取消",
};

const PURCHASE_STATUS_LABELS = {
  created: "排队中",
  running: "处理中",
  waiting_approval: "等待审批",
  waiting_evidence: "等待补证",
  completed: "已完成",
  denied: "已拒绝",
  blocked: "已阻断",
  failed: "失败",
  cancelled: "已取消",
};

const PLAN_MARKS = {
  done: "✓",
  current: "▶",
  waiting: "…",
  failed: "✕",
  skipped: "–",
  pending: "○",
};

function planItemTone(goal, currentId) {
  const status = String((goal && goal.status) || "pending");
  if (["completed", "submitted"].includes(status)) return "done";
  if (["failed", "compensated", "manual"].includes(status)) return "failed";
  if (["skipped", "cancelled"].includes(status)) return "skipped";
  if (["waiting_input", "waiting_confirm", "ready"].includes(status)) return "waiting";
  if (goal && goal.goal_id === currentId) return "current";
  return "pending";
}

function planPanel(body) {
  const goals = body && body.plan && Array.isArray(body.plan.goals) ? body.plan.goals : [];
  if (!goals.length) return "";
  const current = planGoal(body);
  const currentId = current ? current.goal_id : "";
  const tones = goals.map((goal) => planItemTone(goal, currentId));
  const activeSingle = tones.some((tone) => ["current", "waiting", "failed"].includes(tone));
  if (goals.length === 1 && !activeSingle) return "";
  const mode = body.plan && body.plan.mode === "atomic" ? "严格" : body.plan && body.plan.mode === "best_effort" ? "尽力" : "";
  return h("div", { class: "plan-todo", "aria-label": "执行计划" },
    h("div", { class: "plan-todo-head" },
      h("strong", null, "计划"),
      h("span", { class: "plan-todo-count" }, `${goals.length} 项${mode ? ` · ${mode}` : ""}`),
    ),
    ...goals.map((goal, index) => {
      const tone = tones[index];
      const purchaseStatus = goal.purchase_status ? (PURCHASE_STATUS_LABELS[goal.purchase_status] || goal.purchase_status) : "";
      const status = PLAN_STATUS_LABELS[goal.status] || goal.status || "待执行";
      const deps = Array.isArray(goal.depends_on) && goal.depends_on.length
        ? `依赖 ${goal.depends_on.join("、")}`
        : "";
      const label = [status, purchaseStatus, deps].filter(Boolean).join(" · ");
      return h("div", {
        class: `plan-todo-item ${tone}`,
        "aria-current": tone === "current" ? "step" : null,
      },
        h("span", { class: "plan-todo-mark", "aria-hidden": "true" }, PLAN_MARKS[tone] || PLAN_MARKS.pending),
        h("div", { class: "plan-todo-body" },
          h("div", { class: "plan-todo-title" }, `${goal.text || goal.kind || "goal"}`),
          h("div", { class: "plan-todo-meta" }, `${goal.goal_id || `g${index + 1}`} · ${label}`),
        ),
      );
    }),
  );
}

function stageLabel(body) {
  if (!body) return "尚未开始";
  if (body.status === "queued") return "排队中";
  if (body.status === "running") return "处理中";
  const goal = planGoal(body);
  if (goal) {
    if (body.status === "waiting") {
      if (body.waiting && body.waiting.type === "goal_confirm") return "可确认采购单";
      if (body.waiting && body.waiting.type === "goal_ready") return "采购单已生成";
      return "待补充信息";
    }
    if (body.status === "ready") return "采购单已生成";
    if (body.status === "submitted") return "采购处理中";
    if (body.status === "partial") return "部分完成";
    if (body.status === "completed") return "已完成";
    if (body.status === "failed") return "未能继续";
    if (body.status === "partial") return "部分完成";
    if (body.status === "cancelled") return "已取消";
    if (goal.status === "submitted") return "采购已提交";
    return "执行中";
  }
  if (body.status === "cancelled") return "已取消";
  if (body.status === "failed") return "未能继续";
  if (body.status === "succeeded" && body.artifact && body.purchase_task_id) return "采购已提交";
  if (body.status === "succeeded" && body.artifact) return "采购单已生成";
  if (body.status === "succeeded" && body.query) return "查询已完成";
  if (body.subtype === "intent.confirm_needed") return "可确认采购单";
  if (body.subtype === "intent.clarify_needed") return "需要澄清";
  if (body.subtype === "intent.model_unavailable") return "模型不可用";
  if (body.subtype === "query.retry_needed") return "查询失败，可重试";
  if (body.subtype === "query.slot_needed") return "补齐查询条件";
  if (body.kind === "inventory") return "查询库存";
  if (body.kind === "contract") return "查询合同";
  if (body.kind === "budget") return "查询预算";
  if (body.kind === "chat") return "普通对话";
  if (body.kind === "other") return "其他";
  if (body.kind === "purchase") return "收集采购信息";
  return "判断意图";
}

function intentTitle(body) {
  const goal = planGoal(body);
  if (goal) {
    if (goal.kind === "chat") return "普通对话";
    if (goal.kind === "purchase") return "采购";
    if (goal.kind === "inventory") return "查询库存";
    if (goal.kind === "contract") return "查询合同";
    if (goal.kind === "budget") return "查询预算";
    if (goal.kind === "react") return "只读调查";
    return "其他";
  }
  if (!body || !body.kind) return "尚未判断";
  if (body.kind === "chat") return "普通对话";
  if (body.kind === "purchase") return "采购";
  return "其他";
}

function resultRows(body) {
  if (!body) return [];
  const goal = planGoal(body);
  if (goal) {
    const request = goal.artifact && goal.artifact.body && goal.artifact.body.request;
    if (request) {
      return [
        ["申请", textOrEmpty(request.request_id)],
        ["物料", textOrEmpty(request.material_id)],
        ["供应商", textOrEmpty(request.supplier_id)],
        ["数量", textOrEmpty(request.quantity)],
        ["单价", textOrEmpty(request.unit_price)],
        ["采购", goal.purchase_task_id ? "已提交" : "尚未提交"],
      ];
    }
    if (goal.card) {
      return [
        ["物料", textOrEmpty(goal.card.material_id)],
        ["供应商", textOrEmpty(goal.card.supplier_id)],
        ["数量", textOrEmpty(goal.card.quantity)],
        ["单价", textOrEmpty(goal.card.unit_price)],
        ["风险", textOrEmpty(goal.card.risk_text)],
      ];
    }
    if (goal.result && goal.result.kind) return queryRows(goal.result);
    if (goal.react) {
      const observations = Array.isArray(goal.react.observations) ? goal.react.observations : [];
      const rows = [["调查", `${observations.length} 步`]];
      for (const item of observations) {
        rows.push([
          `第 ${item.step || "-"} 步`,
          `${item.tool_id || ""} · ${item.summary || item.status || ""}`,
        ]);
      }
      if (goal.error) rows.push(["原因", goal.error]);
      return rows;
    }
    if (goal.error) return [["状态", "失败"], ["原因", goal.error]];
    if (goal.kind === "chat") return [["意图", "普通对话"]];
    if (goal.kind === "purchase") return slotRows(goal.slots);
    return [["目标", goal.text || "尚未判断"]];
  }
  const request = body.artifact && body.artifact.body && body.artifact.body.request;
  if (body.status === "succeeded" && request) {
    return [
      ["申请", textOrEmpty(request.request_id)],
      ["物料", textOrEmpty(request.material_id)],
      ["供应商", textOrEmpty(request.supplier_id)],
      ["数量", textOrEmpty(request.quantity)],
      ["单价", textOrEmpty(request.unit_price)],
      ["采购", body.purchase_task_id ? "已提交" : "尚未提交"],
    ];
  }
  if (body.card) {
    return [
      ["物料", textOrEmpty(body.card.material_id)],
      ["供应商", textOrEmpty(body.card.supplier_id)],
      ["数量", textOrEmpty(body.card.quantity)],
      ["单价", textOrEmpty(body.card.unit_price)],
      ["风险", textOrEmpty(body.card.risk_text)],
    ];
  }
  if (body.clarify && body.clarify.question) return [["问题", body.clarify.question], ["候选", (body.clarify.options || []).join(" / ")]];
  if (body.query_error) return [["查询", "失败"], ["原因", body.query_error]];
  if (body.query) return queryRows(body.query);
  if (body.kind === "purchase") return slotRows(body.slots);
  if (body.kind === "chat") return [["意图", "普通对话"]];
  if (body.kind === "inventory" || body.kind === "contract" || body.kind === "budget" || body.kind === "other") {
    const filled = slotRows(body.slots).filter((pair) => pair[1] !== "尚未产生");
    return filled.length ? filled : [["意图", "其他"]];
  }
  return [["意图", "尚未判断"]];
}

function queryRows(query) {
  if (query.kind === "inventory") {
    return [
      ["物料", textOrEmpty(query.material_id)],
      ["可用量", query.missing ? "未查到" : textOrEmpty(query.available)],
      ["最低库存量", query.missing ? "尚未产生" : textOrEmpty(query.reorder_point)],
    ];
  }
  if (query.kind === "contract") {
    return [
      ["物料", textOrEmpty(query.material_id)],
      ["供应商", textOrEmpty(query.supplier_id)],
      ["摘要", textOrEmpty(query.summary)],
      ["地址", textOrEmpty(query.uri)],
    ];
  }
  return [
    ["物料", textOrEmpty(query.material_id)],
    ["申请单价", textOrEmpty(query.unit_price)],
    ["预算单价", textOrEmpty(query.budget_price)],
    ["比较", query.over_budget ? "超过预算" : "未超过预算"],
  ];
}

function slotRows(slots) {
  const labels = [
    ["material_id", "物料"],
    ["supplier_id", "供应商"],
    ["quantity", "数量"],
    ["unit_price", "单价"],
  ];
  return labels.map(([key, label]) => [label, textOrEmpty(slots ? slots[key] : "")]);
}

function draftSteps(body) {
  const query = body && (body.kind === "inventory" || body.kind === "contract" || body.kind === "budget" || body.query);
  const undecided = !body || !body.kind || body.kind === "chat" || body.kind === "other";
  const names = query ? ["受理", "查询", "答复"] : undecided ? ["受理", "判断", "答复"] : ["受理", "收集", "确认", "生成"];
  let index = 0;
  if (!body) index = 0;
  else if (undecided) index = body.task_id ? 2 : 1;
  else if (query && body.status === "succeeded") index = names.length - 1;
  else if (query) index = 1;
  else if (body.artifact) index = 3;
  else if (body.subtype === "intent.confirm_needed") index = 2;
  else if (body.task_id) index = 1;
  const stopped = body && (body.status === "failed" || body.status === "cancelled");
  return names.map((name, step) => {
    let mark = "pending";
    if (step < index) mark = "done";
    else if (step === index) mark = stopped ? "ended" : "current";
    const label = { done: "已完成", current: "当前", ended: "已结束", pending: "未到" }[mark];
    return { name, state: mark, label };
  });
}

function assistantClosed(body) {
  if (!body) return false;
  if (["cancelled", "ready", "submitted"].includes(body.status)) return true;
  const goal = planGoal(body);
  if (goal) return Boolean(goal.purchase_task_id);
  return Boolean(body.purchase_task_id);
}

export {
  planGoal,
  planPanel,
  stageLabel,
  intentTitle,
  resultRows,
  queryRows,
  slotRows,
  draftSteps,
  assistantClosed,
};
