/** 智能助手界面。样例只对照；对话和流程走 Python 接口。 */

import { apiGet, apiSend, checkHealth, clearSession, offlineMessage, operationId, setSession, setUnauthorizedHandler } from "./api.js";
import { h, pairs, stageTrack, textOrEmpty } from "./dom.js";
import { documentNumber, markStages, purchaseBranches, samplesFor, workOrderBranches } from "./samples.js";
import { assistantClosed, draftSteps, intentTitle, planGoal, planPanel, queryRows, resultRows, slotRows, stageLabel } from "./assistant.js";

const TASK_STATUS = {
  created: "已收下",
  waiting_evidence: "等待补证",
  waiting_approval: "等待审批",
  completed: "已完成",
  blocked: "无法继续",
  denied: "已拒绝",
  failed: "未能完成",
  cancelled: "已取消",
};

const SOURCE_LABEL = {
  erp_inventory: "库存",
  contract_repository: "合同",
  budget_service: "预算",
  supplier_risk: "供应商风险",
  document_platform: "文档",
  summary: "摘要",
};

const PROMPTS = [
  "采购 10 台 MOTOR-42，供应商 SUP-ACME，单价 2850",
];

const state = {
  token: sessionStorage.getItem("purchase-os-token") || "",
  user: sessionStorage.getItem("purchase-os-user") || "",
  role: sessionStorage.getItem("purchase-os-role") || "",
  permissions: null,
  view: "chat",
  selection: { type: "sample", id: "pr" },
  assistantItems: [],
  waitingItems: [],
  memoryItems: [],
  memoryStats: null,
  threads: loadThreads(),
  activeThread: null,
  decisions: { wo: null },
  drafts: {},
  notes: { login: "", rail: "", action: "" },
  tokenItems: [],
  tokenAudit: [],
  tokenStats: null,
  tokenLoading: false,
  approvalTrace: null,
  traceLoading: false,
  traceNote: "",  tokenNote: "",
  sending: false,
  online: null,
  loadingRail: false,
  focusComposer: false,
  poll: 0,
  materialLookup: { open: false, loading: false, error: "", items: null, taskId: null },
  filling: false,
  planEdit: null,
  assistantPoll: {},
};

let mainSig = "";

function threadStorageKey(userId) {
  const user = userId || sessionStorage.getItem("purchase-os-user") || "";
  return `purchase-os-threads:${user || "anon"}`;
}

function loadThreads(userId) {
  try {
    const parsed = JSON.parse(sessionStorage.getItem(threadStorageKey(userId)) || "{}");
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch (_error) {
    return {};
  }
}

function persistThreads() {
  if (!state.user) return;
  sessionStorage.setItem(threadStorageKey(state.user), JSON.stringify(state.threads));
}

const threadLoading = {};
const threadFailed = {};

function historyRows(entry, view) {
  const goal = planGoal(view);
  if (!goal) return [];
  const text = String(entry.text || "");
  if (text.includes("请确认采购单")) {
    if (goal.card || goal.artifact) return resultRows({ plan: { goals: [goal] } });
    return slotRows(goal.slots);
  }
  if (text.includes("采购单已生成") || text.includes("采购已提交")) {
    return resultRows({ plan: { goals: [goal] } });
  }
  if (text.includes("已整理为采购需求")) {
    if (goal.artifact || goal.card) return resultRows({ plan: { goals: [goal] } });
    return slotRows(goal.slots);
  }
  return [];
}

function threadFromDetail(taskId, body) {
  const view = (body && body.task) || null;
  const messages = (Array.isArray(body && body.messages) ? body.messages : []).map((entry) => {
    if (entry.who === "user") {
      return {
        who: state.user || "我",
        mine: true,
        text: String(entry.text || ""),
        confirm: false,
        rows: null,
      };
    }
    const rows = entry.view ? resultRows(entry.view) : historyRows(entry, view);
    const intentOnly = rows.length === 1 && rows[0][0] === "意图";
    return {
      who: "助手",
      mine: false,
      text: String(entry.text || ""),
      confirm: Boolean(entry.confirm) || String(entry.text || "").includes("请确认采购单"),
      rows: intentOnly ? null : rows,
    };
  });
  return { taskId, sessionId: (view && view.session_id) || "", key: `loaded-${taskId}`, messages, view };
}

async function loadAssistantHistory(taskId) {
  if (!taskId || threadLoading[taskId] || threadFailed[taskId]) return;
  threadLoading[taskId] = true;
  try {
    const body = await apiGet(`/api/assistant/tasks/${encodeURIComponent(taskId)}`);
    const thread = threadFromDetail(taskId, body);
    state.threads[taskId] = thread;
    delete threadFailed[taskId];
    if (state.selection.type === "assistant" && state.selection.id === taskId) {
      state.activeThread = thread;
      state.stickToBottom = true;
    }
    if (body.task && ["queued", "running"].includes(body.task.status)) {
      state.sending = true;
      pollAssistant(taskId);
    }
    persistThreads();
  } catch (error) {
    threadFailed[taskId] = true;
    if (state.selection.type === "assistant" && state.selection.id === taskId) {
      state.notes.action = offlineMessage(error);
    }
  } finally {
    threadLoading[taskId] = false;
    render();
  }
}

function resetThreadView() {
  state.threads = {};
  state.activeThread = null;
  state.materialLookup = { open: false, loading: false, error: "", items: null, taskId: null };
  if (state.selection.type !== "sample") state.selection = { type: "sample", id: "pr" };
}

function uid() {
  return operationId();
}

function statusText(status) {
  if (!status) return "尚未读到";
  return TASK_STATUS[status] || String(status);
}

const BADGE_STATE = {
  completed: "done",
  waiting_approval: "wait",
  waiting_evidence: "wait",
  denied: "stop",
  failed: "stop",
  blocked: "stop",
  cancelled: "muted",
};

function statusBadge(item) {
  const record = state.taskRecordsValue(item) || {};
  const status = String(record.status || item.status || "");
  const cls = BADGE_STATE[status] || "live";
  return h("span", { class: `badge ${cls}` }, status ? statusText(status) : "流程");
}

function waitingKey(item) {
  return `waiting:${item.task_id || item.patch_id || item.request_id || "task"}`;
}

function railSeq(item) {
  const seq = Number(item && item.seq);
  return Number.isFinite(seq) && seq > 0 ? seq : Number.MAX_SAFE_INTEGER;
}

function railActivity(item) {
  const value = Number(item && item.updated_at);
  return Number.isFinite(value) ? value : 0;
}

function waitingTitle(item) {
  const order = item.kind === "work_order" && item.connector && typeof item.connector === "object"
    ? item.connector
    : {};
  return item.request_id || item.work_order_id || order.equipment_id || item.equipment_id || item.task_id || "任务";
}

const RAIL_REASON_LIMIT = 14;

function railReason(item) {
  const reason = item && item.reason ? String(item.reason).trim() : "";
  if (!reason) return "";
  return reason.length > RAIL_REASON_LIMIT ? `${reason.slice(0, RAIL_REASON_LIMIT)}…` : reason;
}

function moneyText(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "";
  return `¥${number.toFixed(2)}`;
}

function clipText(value, limit) {
  const text = value == null ? "" : String(value).trim();
  if (!text) return "";
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}

const POLICY_LABEL = { allow: "允许", deny: "拒绝", approval_required: "需审批" };
const ROLE_LABEL = {
  admin: "管理员",
  rd: "研发/审批",
  user: "普通用户",
  procurement_manager: "采购经理",
  business_owner: "业务负责人",
  service_manager: "服务经理",
};

const TOKEN_STATUS_LABEL = {
  claimed: "已领取",
  consumed: "已消费",
  revoked: "已撤销",
};

function isAdmin() {
  const role = (state.permissions && state.permissions.role) || state.role;
  return role === "admin";
}

function tokenStatusText(value) {
  return TOKEN_STATUS_LABEL[value] || (value ? String(value) : "");
}

function money(value) {
  return Number(value || 0).toLocaleString("zh-CN", { maximumFractionDigits: 2 });
}

function shortId(value, length = 12) {
  const text = String(value || "");
  return text.length > length ? `${text.slice(0, length)}…` : text;
}

function renderTokens() {
  const section = h("section", { class: "flow token-admin" });
  section.append(h("div", { class: "token-head" },
    h("div", null,
      h("h1", null, "审批令牌"),
      h("p", { class: "muted" }, "查看一次性审批令牌、撤销未使用令牌或回收超时 claimed 记录。"),
    ),
    h("div", { class: "token-actions" },
      h("input", {
        id: "approval-search",
        placeholder: "approval_id",
        onKeyDown: (event) => {
          if (event.key === "Enter") searchApprovalTrace();
        },
      }),
      h("button", { type: "button", onClick: searchApprovalTrace }, "查链路"),
      h("button", { type: "button", onClick: () => loadTokens(true) }, "刷新"),
      h("button", { type: "button", onClick: recoverTokens }, "回收超时 claimed"),
    ),
  ));
  if (state.traceNote) {
    section.append(h("p", { class: "token-note" }, state.traceNote));
  }
  if (state.tokenNote) {
    section.append(h("p", { class: "token-note" }, state.tokenNote));
  }
  if (state.tokenStats) section.append(renderTokenStats());
  if (state.tokenLoading) {
    section.append(h("div", { class: "empty" }, h("p", null, "正在读取审批令牌。")));
    return section;
  }
  if (!state.tokenItems.length) {
    section.append(h("div", { class: "empty" }, h("p", null, "暂无审批令牌记录。")));
    return section;
  }
  const table = h("table", { class: "token-table" },
    h("thead", null, h("tr", null,
      h("th", null, "令牌"),
      h("th", null, "审批号 / 补丁"),
      h("th", null, "租户"),
      h("th", null, "状态"),
      h("th", null, "领取时间"),
      h("th", null, "操作"),
    )),
  );
  const body = h("tbody");
  for (const item of state.tokenItems) {
    const status = String(item.status || "");
    const revoke = status === "claimed"
      ? h("button", { type: "button", class: "danger", onClick: () => revokeToken(item.token_id) }, "撤销")
      : null;
    body.append(h("tr", null,
      h("td", { title: item.token_id }, shortId(item.token_id)),
      h("td", null,
        item.approval_id
          ? h("button", { type: "button", class: "link", onClick: () => loadApprovalTrace(item.approval_id) }, textOrEmpty(item.approval_id))
          : h("div", null, textOrEmpty(item.approval_id)),
        h("div", { class: "muted" }, shortId(item.patch_id)),
      ),
      h("td", null, textOrEmpty(item.tenant_id)),
      h("td", null, h("span", { class: `token-status ${status}` }, tokenStatusText(status))),
      h("td", null, item.claimed_at ? new Date(item.claimed_at * 1000).toLocaleString("zh-CN") : "—"),
      h("td", null, revoke),
    ));
  }
  table.append(body);
  section.append(table);
  if (state.tokenAudit.length) {
    section.append(h("h2", { class: "token-audit-title" }, "最近管理操作"));
    const auditTable = h("table", { class: "token-table" },
      h("thead", null, h("tr", null,
        h("th", null, "时间"),
        h("th", null, "管理员"),
        h("th", null, "动作"),
        h("th", null, "对象"),
        h("th", null, "结果"),
      )),
    );
    const auditBody = h("tbody");
    for (const event of state.tokenAudit) {
      auditBody.append(h("tr", null,
        h("td", null, event.created_at ? new Date(event.created_at * 1000).toLocaleString("zh-CN") : "—"),
        h("td", null, textOrEmpty(event.actor)),
        h("td", null, textOrEmpty(event.action)),
        h("td", null, shortId(event.resource, 24)),
        h("td", null, textOrEmpty(event.decision)),
      ));
    }
    auditTable.append(auditBody);
    section.append(auditTable);
  }
  if (state.approvalTrace) section.append(renderApprovalTrace());
  return section;
}

function renderTokenStats() {
  const stats = state.tokenStats;
  const totals = stats.tokens || {};
  const byStatus = totals.by_status || {};
  const cards = [
    ["登记令牌", totals.total || 0],
    ["已领取", byStatus.claimed || 0],
    ["已消费", byStatus.consumed || 0],
    ["已撤销", byStatus.revoked || 0],
  ];
  const box = h("div", { class: "token-stats" },
    ...cards.map(([label, value]) => h("div", { class: "token-stat" },
      h("div", { class: "token-stat-value" }, String(value)),
      h("div", { class: "token-stat-label" }, label),
    )),
  );
  const daily = Array.isArray(stats.daily) ? stats.daily : [];
  if (daily.length) {
    const table = h("table", { class: "token-table token-daily" },
      h("thead", null, h("tr", null,
        h("th", null, "日期"),
        h("th", null, "领取"),
        h("th", null, "消费"),
        h("th", null, "撤销"),
        h("th", null, "管理操作"),
      )),
    );
    const body = h("tbody");
    for (const row of daily) {
      const admin = row.admin || {};
      const adminText = Object.keys(admin).length
        ? Object.entries(admin).map(([name, count]) => `${name}:${count}`).join(" ")
        : "—";
      body.append(h("tr", null,
        h("td", null, row.date),
        h("td", null, String(row.claimed || 0)),
        h("td", null, String(row.consumed || 0)),
        h("td", null, String(row.revoked || 0)),
        h("td", null, adminText),
      ));
    }
    table.append(body);
    box.append(table);
  }
  return box;
}

function renderApprovalTrace() {
  const trace = state.approvalTrace;
  const task = trace.task || {};
  const patch = trace.patch || {};
  const tokens = Array.isArray(trace.tokens) ? trace.tokens : [];
  const toolCalls = Array.isArray(trace.tool_calls) ? trace.tool_calls : [];
  const box = h("div", { class: "token-trace" },
    h("div", { class: "token-head" },
      h("div", null,
        h("h2", null, `链路：${trace.approval_id}`),
        h("p", { class: "muted" }, `任务 ${textOrEmpty(task.task_id)} · 快照 ${textOrEmpty(trace.snapshot && trace.snapshot.snapshot_id)}`),
      ),
      h("button", { type: "button", onClick: () => { state.approvalTrace = null; render(); } }, "关闭"),
    ),
    pairs("token-trace-pairs", [
      ["任务状态", textOrEmpty(task.status)],
      ["补丁", `${textOrEmpty(patch.patch_id)} / ${textOrEmpty(patch.status)}`],
      ["令牌", tokens.map((item) => `${tokenStatusText(item.status)}:${shortId(item.token_id)}`).join("、") || "无"],
      ["补偿", textOrEmpty(trace.compensation_state)],
      ["写回", trace.writeback_result ? textOrEmpty(trace.writeback_result.write_id) : "无"],
      ["错误类型", textOrEmpty(trace.last_error_type)],
    ]),
  );
  if (state.traceLoading) {
    box.append(h("p", { class: "muted" }, "正在读取链路。"));
    return box;
  }
  box.append(h("h3", null, `工具调用（${toolCalls.length}）`));
  if (!toolCalls.length) {
    box.append(h("p", { class: "muted" }, "没有工具调用记录。"));
  } else {
    const table = h("table", { class: "token-table" },
      h("thead", null, h("tr", null,
        h("th", null, "工具"),
        h("th", null, "主体"),
        h("th", null, "状态"),
        h("th", null, "错误"),
        h("th", null, "输入"),
      )),
    );
    const body = h("tbody");
    for (const call of toolCalls) {
      body.append(h("tr", null,
        h("td", null, textOrEmpty(call.tool_id)),
        h("td", null, textOrEmpty(call.principal)),
        h("td", null, textOrEmpty(call.status)),
        h("td", null, textOrEmpty(call.error_type)),
        h("td", null, textOrEmpty(call.input_summary)),
      ));
    }
    table.append(body);
    box.append(table);
  }
  return box;
}

async function searchApprovalTrace() {
  const input = document.getElementById("approval-search");
  await loadApprovalTrace(input ? input.value : "");
}

async function loadApprovalTrace(approvalId) {
  const target = String(approvalId || "").trim();
  if (!target) {
    state.traceNote = "请输入 approval_id。";
    render();
    return;
  }
  state.traceLoading = true;
  state.traceNote = "";
  render();
  try {
    state.approvalTrace = await apiGet(`/api/admin/approvals/${encodeURIComponent(target)}`);
  } catch (error) {
    state.traceNote = offlineMessage(error);
    state.approvalTrace = null;
  } finally {
    state.traceLoading = false;
    render();
  }
}

async function loadTokens(force = false) {
  if (!isAdmin() || (state.tokenLoading && !force)) return;
  state.tokenLoading = true;
  state.tokenNote = "";
  render();
  try {
    const body = await apiGet("/api/admin/approval-tokens?limit=100");
    state.tokenItems = Array.isArray(body.tokens) ? body.tokens : [];
    state.tokenStats = await apiGet("/api/admin/approval-tokens/stats?days=7");
    const audit = await apiGet("/api/admin/approval-tokens/audit?limit=50");
    state.tokenAudit = Array.isArray(audit.events) ? audit.events : [];
  } catch (error) {
    state.tokenNote = offlineMessage(error);
  } finally {
    state.tokenLoading = false;
    render();
  }
}

async function revokeToken(tokenId) {
  if (!window.confirm("撤销后这个审批令牌不能再次使用，确认撤销？")) return;
  state.tokenNote = "";
  try {
    await apiSend(`/api/admin/approval-tokens/${encodeURIComponent(tokenId)}/revoke`, {});
    await loadTokens(true);
  } catch (error) {
    state.tokenNote = offlineMessage(error);
    render();
  }
}

async function recoverTokens() {
  state.tokenNote = "";
  try {
    const body = await apiSend("/api/admin/approval-tokens/recover", {});
    state.tokenNote = `已回收 ${body.recovered || 0} 条超时 claimed 记录。`;
    await loadTokens(true);
  } catch (error) {
    state.tokenNote = offlineMessage(error);
    render();
  }
}

const TOOL_LABEL = {
  query_inventory: "库存查询",
  query_material_suppliers: "物料供应商",
  retrieve_contract: "合同检索",
  check_budget: "预算检查",
  supplier_risk: "供应商风险",
  search_documents: "文档检索",
  query_equipment_profile: "设备档案",
  retrieve_repair_history: "维修历史",
  query_spare_parts: "备件查询",
  request_approval: "采购审批",
  write_back_erp: "ERP 回写",
  create_work_order: "创建工单",
  record_field_feedback: "记录反馈",
};

function policyText(value) {
  return POLICY_LABEL[value] || (value ? String(value) : "尚未产生");
}

function roleText(value) {
  return ROLE_LABEL[value] || (value ? String(value) : "");
}

const APPROVAL_LABEL = { requested: "等待审批", approved: "已通过", rejected: "已拒绝" };

const SCENARIO_LABEL = {
  purchase_evidence_summary: "证据摘要",
  purchase_exception: "策略摘要",
  work_order_diagnosis: "诊断摘要",
};

const STEP_LABEL = {
  wait_for_evidence: "等待补证",
  collect_evidence: "收集证据",
  summarize_purchase_evidence: "证据摘要",
  draft_business_patch: "起草补丁",
  policy_check: "策略判定",
  request_approval: "发起审批",
  write_back_erp: "写回 ERP",
  finish_denied: "结束（拒绝）",
  finish_terminated: "结束（终止）",
  finish_blocked: "结束（阻断）",
  record_audit: "收尾审计",
  classify_fault: "故障分类",
  ask_for_more_info_or_continue: "补充信息",
  finish_waiting: "等待补充",
  retrieve_equipment_knowledge: "检索资料",
  finish_stale_knowledge: "资料过期",
  draft_work_order_patch: "起草工单",
  human_confirm: "提交确认",
  create_work_order: "创建工单",
  collect_feedback: "现场回访",
  compensate: "转人工接管",
};

const CHECKPOINT_STAGE = {
  collect_evidence: 2,
  wait_for_evidence: 2,
  summarize_purchase_evidence: 2,
  draft_business_patch: 3,
  policy_check: 4,
  request_approval: 4,
  write_back_erp: 5,
  finish_denied: 4,
  finish_terminated: 4,
  finish_blocked: 1,
  record_audit: 6,
  classify_fault: 1,
  ask_for_more_info_or_continue: 1,
  finish_waiting: 1,
  retrieve_equipment_knowledge: 2,
  finish_stale_knowledge: 2,
  draft_work_order_patch: 3,
  human_confirm: 4,
  apply_work_approval: 4,
  create_work_order: 5,
  collect_feedback: 6,
  compensate: 5,
};

function timeText(value) {
  const number = Number(value);
  if (!Number.isFinite(number) || number <= 0) return "";
  return new Date(number * 1000).toLocaleString("zh-CN", { hour12: false });
}

function approvalText(approval) {
  if (!approval || typeof approval !== "object") return "";
  const state = APPROVAL_LABEL[approval.status] || (approval.status ? String(approval.status) : "等待审批");
  const parts = [state];
  if (approval.decided_by) parts.push(String(approval.decided_by));
  if (approval.decided_at) {
    parts.push(timeText(approval.decided_at));
  } else if (approval.requested_at) {
    parts.push(`发起 ${timeText(approval.requested_at)}`);
  }
  return parts.join(" · ");
}

function waitingSummary(item) {
  const kind = item.kind === "work_order" ? "工单" : "采购";
  const amount = item.kind !== "work_order" && item.amount != null ? ` · ${moneyText(item.amount)}` : "";
  if (item.status && item.interrupt_type == null && item.status !== "waiting_evidence" && item.status !== "waiting_approval") {
    return `${kind} · ${statusText(item.status)}${amount}`;
  }
  const stateName = item.interrupt_type === "evidence"
    ? "等待补证"
    : item.interrupt_type === "approval"
      ? (item.kind === "work_order" ? "等待确认" : "等待审批")
      : "等待处理";
  return `${kind} · ${stateName}${amount}`;
}

function canDecide(item) {
  if (state.role === "admin") return true;
  return state.role === "rd" && item.user_id !== state.user;
}

function canCancel(item) {
  return state.role === "admin" || item.user_id === state.user;
}

function canEvidence(item) {
  return state.role === "admin" || item.user_id === state.user;
}

function findWaiting(key) {
  return state.waitingItems.find((item) => waitingKey(item) === key) || null;
}

function currentWaiting() {
  if (state.selection.type !== "waiting") return null;
  return findWaiting(state.selection.id);
}

function readHash() {
  const raw = (location.hash || "").replace(/^#/, "");
  if (!raw) return;
  const [view, ...rest] = raw.split("/");
  if (view === "chat" || view === "flow" || view === "approve" || view === "tokens") state.view = view;
  const kind = rest[0];
  if (kind === "pr" || kind === "wo") {
    state.selection = { type: "sample", id: kind };
  } else if (kind === "draft") {
    state.selection = { type: "draft", id: "draft" };
  } else if (kind === "assistant" && rest[1]) {
    const id = decodeURIComponent(rest.slice(1).join("/"));
    state.selection = { type: "assistant", id };
    state.activeThread = state.threads[id] || null;
  } else if (kind === "waiting" && rest[1]) {
    state.selection = { type: "waiting", id: decodeURIComponent(rest.slice(1).join("/")) };
  }
}

function writeHash() {
  const sel = state.selection;
  let id = "pr";
  if (sel.type === "sample") id = sel.id;
  else if (sel.type === "draft") id = "draft";
  else if (sel.type === "assistant") id = `assistant/${encodeURIComponent(sel.id)}`;
  else if (sel.type === "waiting") id = `waiting/${encodeURIComponent(sel.id)}`;
  const next = `#${state.view}/${id}`;
  if (location.hash !== next) history.replaceState(null, "", next);
}

function signature() {
  const thread = state.activeThread;
  const waiting = currentWaiting();
  const record = waiting ? state.taskRecordsValue(waiting) : null;
  return JSON.stringify({
    token: Boolean(state.token),
    view: state.view,
    selection: state.selection,
    notes: state.notes,
    sending: state.sending,
    decisions: state.decisions,
    online: state.online,
    planEdit: state.planEdit,
    tokens: state.view === "tokens" ? [state.tokenItems, state.tokenAudit, state.tokenStats, state.tokenLoading, state.tokenNote, state.approvalTrace, state.traceLoading, state.traceNote] : null,
    messages: thread ? thread.messages.map((item) => [item.who, item.text, Boolean(item.confirm)]) : null,
    assistant: thread ? thread.view : null,
    materialLookup: state.materialLookup,
    waiting: waiting ? [waiting.kind, waiting.interrupt_type, waiting.patch_id, record, waiting.task_id ? state.taskErrors[waiting.task_id] : ""] : state.selection,
  });
}

state.taskRecords = {};
state.taskErrors = {};
state.taskRecordsValue = (item) => (item.task_id ? state.taskRecords[item.task_id] || null : null);

let loginBubbleTimer = 0;

function showLoginError(message) {
  state.notes.login = message || "";
  if (loginBubbleTimer) window.clearTimeout(loginBubbleTimer);
  loginBubbleTimer = 0;
  const node = document.getElementById("login-error");
  if (node) node.textContent = state.notes.login;
  if (!state.notes.login) return;
  loginBubbleTimer = window.setTimeout(() => {
    state.notes.login = "";
    loginBubbleTimer = 0;
    const current = document.getElementById("login-error");
    if (current) current.textContent = "";
  }, 3000);
}

function renderPermissions(loggedIn) {
  const menu = document.getElementById("permission-menu");
  menu.hidden = !loggedIn;
  if (!loggedIn) return;
  const role = (state.permissions && state.permissions.role) || state.role;
  const tools = (state.permissions && state.permissions.tools) || [];
  document.getElementById("permission-role").textContent = `角色：${roleText(role)}`;
  const list = document.getElementById("permission-tools");
  list.replaceChildren();
  if (!tools.length) {
    const empty = document.createElement("span");
    empty.className = "permission-empty";
    empty.textContent = "当前账号没有可用工具";
    list.appendChild(empty);
    return;
  }
  for (const name of tools) {
    const chip = document.createElement("span");
    chip.className = "permission-chip";
    chip.textContent = TOOL_LABEL[name] || name;
    list.appendChild(chip);
  }
}

function renderSession() {
  const loggedIn = Boolean(state.token);
  document.getElementById("gate").hidden = loggedIn;
  document.getElementById("shell").hidden = !loggedIn;
  document.getElementById("session-user").textContent = loggedIn ? state.user : "";
  document.getElementById("login-error").textContent = state.notes.login || "";
  document.getElementById("offline").hidden = state.online !== false;
  renderPermissions(loggedIn);
  const admin = isAdmin();
  if (!admin && state.view === "tokens") state.view = "chat";
  for (const name of ["chat", "flow", "approve", "tokens"]) {
    const tab = document.getElementById(`tab-${name}`);
    const active = state.view === name;
    tab.hidden = name === "tokens" && !admin;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", active ? "true" : "");
  }
  const fresh = state.selection.type === "draft" && !(state.activeThread && state.activeThread.taskId);
  document.getElementById("new-chat").classList.toggle("active", fresh);
}

function hasDialogue(taskId) {
  const thread = state.threads[taskId];
  return Boolean(thread && thread.messages && thread.messages.length);
}

function renderRail() {
  const rail = document.getElementById("rail");
    const sampleRows = [
      { key: "pr", title: documentNumber("PR", state.user), summary: "样例 · 采购申请" },
      { key: "wo", title: documentNumber("WO", state.user), summary: "样例 · 设备工单" },
    ];
  const assistants = state.assistantItems
    .slice()
    .sort((left, right) => railActivity(right) - railActivity(left))
    .map((item) => ({
      key: item.task_id,
      title: item.title || "对话",
      summary: item.summary || "",
    }));
  const waiting = state.waitingItems
    .slice()
    .sort((left, right) => railSeq(left) - railSeq(right))
    .map((item) => {
      const summary = waitingSummary(item);
      const reason = railReason(item);
      return {
        key: waitingKey(item),
        title: waitingTitle(item),
        summary: reason ? `${summary} · ${reason}` : summary,
        hint: item.reason ? String(item.reason) : "",
      };
    });
  const memories = state.memoryItems.map((item) => ({
    key: item.memory_id,
    title: memoryKind(item.kind),
    summary: `${memoryStatus(item.review_status)} · ${String(item.text || "").slice(0, 24)}`,
    hint: item.text || "",
  }));
  rail.replaceChildren(
    state.notes.rail ? h("div", { class: "rail-note" }, state.notes.rail) : "",
    railGroup("样例", sampleRows, false, (key) => selectSample(key)),
    railGroup("对话", assistants, true, (key) => selectAssistant(key)),
    railGroup("流程", waiting, true, (key) => selectWaiting(key)),
    railGroup("记忆", memories, true, (key) => selectMemory(key)),
  );
}

function memoryKind(kind) {
  return { preference: "偏好", fact: "事实", reference: "引用", note: "备注" }[kind] || "记忆";
}

function memoryStatus(status) {
  return { approved: "已确认", pending: "待确认", rejected: "已拒绝" }[status] || "已确认";
}

function railGroup(title, items, remote, onPick) {
  const rows = items.length
    ? items.map((item) => {
      const active = isRailActive(title, item.key);
      return h("button", {
        class: active ? "object active" : "object",
        type: "button",
        title: item.hint || null,
        onClick: () => onPick(item.key),
      }, h("strong", null, item.title), h("span", null, item.summary));
    })
    : [h("div", { class: "rail-empty" }, remote && !state.token ? "登录后显示" : "暂无")];
  return h("div", null, h("div", { class: "side-title" }, title), h("div", { class: "objects" }, ...rows));
}

function isRailActive(title, key) {
  if (title === "样例") return state.selection.type === "sample" && state.selection.id === key;
  if (title === "对话") return state.selection.type === "assistant" && state.selection.id === key;
  if (title === "记忆") return state.selection.type === "memory" && state.selection.id === key;
  return state.selection.type === "waiting" && state.selection.id === key;
}

function render() {
  renderSession();
  if (!state.token) {
    mainSig = "";
    return;
  }
  if (state.selection.type === "assistant" && !state.threads[state.selection.id]) {
    loadAssistantHistory(state.selection.id);
  }
  if (state.selection.type === "waiting" && state.view === "chat") {
    // 流程对象没有对话页：待处理的进审批，其余进流程。
    const item = currentWaiting();
    if (item) state.view = item.interrupt_type ? "approve" : "flow";
  }
  writeHash();
  renderRail();
  const next = signature();
  if (next === mainSig) return;
  const previous = document.querySelector(".messages");
  const keepScroll = previous ? previous.scrollTop : 0;
  mainSig = next;
  document.getElementById("main").replaceChildren(renderMain());
  const box = document.querySelector(".messages");
  if (state.stickToBottom) {
    if (box) box.scrollTop = box.scrollHeight;
    state.stickToBottom = false;
  } else if (box) {
    box.scrollTop = keepScroll;
  }
  if (state.focusComposer) {
    const input = document.getElementById("draft-input");
    if (input) input.focus();
    state.focusComposer = false;
  }
}

function renderMemoryPanel() {
  const selected = state.memoryItems.find((item) => item.memory_id === state.selection.id);
  const stats = state.memoryStats || {};
  const pending = state.memoryItems.filter((item) => item.review_status === "pending");
  const rows = state.memoryItems.map((item) => {
    const actions = [];
    if (item.review_status === "pending") {
      actions.push(h("button", {
        class: "text-btn",
        type: "button",
        onClick: () => reviewMemory(item.memory_id, true),
      }, "通过"));
      actions.push(h("button", {
        class: "text-btn",
        type: "button",
        onClick: () => reviewMemory(item.memory_id, false),
      }, "拒绝"));
    }
    if (item.review_status === "approved") {
      actions.push(h("button", {
        class: "text-btn",
        type: "button",
        onClick: () => deleteMemory(item.memory_id),
      }, "删除"));
    }
    return h("div", {
      class: item.memory_id === state.selection.id ? "memory-item active" : "memory-item",
    },
    h("div", { class: "memory-meta" },
      h("strong", null, memoryKind(item.kind)),
      h("span", null, memoryStatus(item.review_status)),
    ),
    h("p", { class: "memory-text" }, item.text || ""),
    h("div", { class: "memory-actions" }, ...actions));
  });
  return h("section", { class: "flow" },
    h("div", { class: "flow-head" },
      h("div", { class: "head-line" }, h("h1", null, "长期记忆")),
      h("p", null, "自动提炼的偏好需要人工确认后才会被召回。"),
      h("p", null, `待确认 ${stats.pending ?? pending.length} · 已确认 ${stats.approved ?? 0} · 近 24 小时审核 ${stats.reviewed_last_24h ?? 0}`),
      pending.length
        ? h("div", { class: "memory-actions" },
          h("button", { class: "text-btn", type: "button", onClick: () => reviewAll(true) }, "全部通过"),
          h("button", { class: "text-btn", type: "button", onClick: () => reviewAll(false) }, "全部拒绝"))
        : "",
    ),
    state.notes.action ? h("div", { class: "rail-note" }, state.notes.action) : "",
    h("div", { class: "flow-grid" },
      h("section", { class: "block current-block" },
        h("h2", null, selected ? "记忆详情" : "记忆列表"),
        h("p", null, selected ? selected.text : "从左侧选择一条记忆，或等待自动偏好进入待确认。"),
      ),
      h("section", { class: "block" },
        h("h2", null, "记忆列表"),
        rows.length ? h("div", { class: "memory-list" }, ...rows) : h("div", { class: "empty" }, "暂无记忆"),
      ),
    ),
  );
}

function renderMain() {
  if (state.selection.type === "memory") return renderMemoryPanel();
  if (state.view === "tokens") return renderTokens();
  if (state.selection.type === "draft" || state.selection.type === "assistant") {
    if (!state.activeThread) {
      return h("section", { class: "flow" }, h("div", { class: "empty" },
        h("h1", null, "正在读取对话"),
        h("p", null, state.notes.action || "从服务端取回这条对话的历史消息。"),
      ));
    }
    if (state.view === "flow") return renderAssistantFlow();
    if (state.view === "approve") return renderAssistantApprove();
    return renderAssistantChat();
  }
  if (state.selection.type === "waiting") {
    const item = currentWaiting();
    if (!item) return renderClosedWaiting();
    if (state.view === "approve") return renderLiveApprove(item);
    return renderLiveFlow(item);
  }
  const sample = samplesFor(state.user)[state.selection.id] || samplesFor(state.user).pr;
  if (state.view === "flow") return renderSampleFlow(sample);
  if (state.view === "approve") return renderSampleApprove(sample);
  return renderSampleChat(sample);
}

function selectSample(id) {
  state.selection = { type: "sample", id };
  state.activeThread = null;
  state.notes.action = "";
  render();
}

function openDraft() {
  state.activeThread = { taskId: null, sessionId: null, key: uid(), messages: [], view: null };
  state.selection = { type: "draft", id: "draft" };
  state.view = "chat";
  state.notes.action = "";
  state.focusComposer = true;
  render();
}

async function selectAssistant(taskId) {
  delete threadFailed[taskId];
  state.selection = { type: "assistant", id: taskId };
  state.activeThread = state.threads[taskId] || null;
  state.notes.action = "";
  render();
  await loadAssistantHistory(taskId);
}

function selectMemory(memoryId) {
  state.selection = { type: "memory", id: memoryId };
  state.activeThread = null;
  state.view = "chat";
  state.notes.action = "";
  render();
}

async function reviewMemory(memoryId, approve) {
  try {
    await apiSend(`/api/assistant/memories/${encodeURIComponent(memoryId)}/review`, { approve });
    await loadRail();
  } catch (error) {
    state.notes.action = offlineMessage(error);
    render();
  }
}

async function deleteMemory(memoryId) {
  try {
    await apiSend(`/api/assistant/memories/${encodeURIComponent(memoryId)}/delete`, {});
    await loadRail();
  } catch (error) {
    state.notes.action = offlineMessage(error);
    render();
  }
}

async function reviewAll(approve) {
  const memoryIds = state.memoryItems
    .filter((item) => item.review_status === "pending")
    .map((item) => item.memory_id);
  if (!memoryIds.length) return;
  try {
    await apiSend("/api/assistant/memories/review", { memory_ids: memoryIds, approve });
    await loadRail();
  } catch (error) {
    state.notes.action = offlineMessage(error);
    render();
  }
}

async function selectWaiting(key) {
  state.selection = { type: "waiting", id: key };
  state.activeThread = null;
  state.notes.action = "";
  render();
  await refreshTask(findWaiting(key));
}

function rememberThread(body) {
  state.activeThread.taskId = body.task_id;
  state.activeThread.sessionId = body.session_id || "";
  state.activeThread.view = body;
  state.threads[body.task_id] = state.activeThread;
  state.selection = { type: "assistant", id: body.task_id };
  persistThreads();
}

function pushUser(text) {
  state.activeThread.messages.push({
    who: state.user || "账号",
    mine: true,
    text,
    confirm: false,
    rows: null,
  });
}

function pushAssistant(body) {
  const rows = resultRows(body);
  const intentOnly = rows.length === 1 && rows[0][0] === "意图";
  const goal = planGoal(body);
  const text = body.reply || (goal && goal.reply) || "";
  state.activeThread.messages.push({
    who: "助手",
    text,
    rows: intentOnly ? null : rows,
    confirm: Boolean(goal && goal.status === "waiting_confirm"),
  });
  if (!goal || !["waiting_confirm", "ready"].includes(goal.status)) state.planEdit = null;
  rememberThread(body);
}

function stopAssistantPoll(taskId) {
  if (state.assistantPoll[taskId]) {
    window.clearTimeout(state.assistantPoll[taskId]);
    delete state.assistantPoll[taskId];
  }
}

function beginQueued(body) {
  const taskId = body.task_id;
  state.activeThread.taskId = taskId;
  state.activeThread.view = body;
  state.threads[taskId] = state.activeThread;
  state.selection = { type: "assistant", id: taskId };
  state.sending = true;
  state.stickToBottom = true;
  render();
  pollAssistant(taskId);
}

function pollAssistant(taskId) {
  stopAssistantPoll(taskId);
  const tick = async () => {
    if (!state.assistantPoll[taskId]) return;
    try {
      const body = await apiGet(`/api/assistant/tasks/${encodeURIComponent(taskId)}`);
      const thread = threadFromDetail(taskId, body);
      state.threads[taskId] = thread;
      if (state.selection.type === "assistant" && state.selection.id === taskId) {
        state.activeThread = thread;
        render();
      }
      const status = body.task && body.task.status;
      if (status === "queued" || status === "running") {
        state.assistantPoll[taskId] = window.setTimeout(tick, 1000);
        return;
      }
      stopAssistantPoll(taskId);
      state.sending = false;
      state.stickToBottom = true;
      render();
      await loadRail();
    } catch (error) {
      stopAssistantPoll(taskId);
      state.sending = false;
      if (state.selection.type === "assistant" && state.selection.id === taskId) {
        state.activeThread.messages.push({
          who: "助手",
          text: offlineMessage(error),
          confirm: false,
          rows: null,
        });
        render();
      }
    }
  };
  state.assistantPoll[taskId] = window.setTimeout(tick, 600);
}

function assistantCanResume(body) {
  if (!body) return false;
  return Boolean(body.waiting) || body.status === "queued" || body.status === "running";
}

async function sendDraft(text) {
  if (!state.activeThread || state.sending || !text) return;
  if (assistantClosed(state.activeThread.view)) return;
  pushUser(text);
  state.sending = true;
  state.stickToBottom = true;
  render();
  try {
    let body;
    if (!state.activeThread.taskId) {
      body = await apiSend("/api/assistant/tasks", { text }, { "Idempotency-Key": state.activeThread.key });
    } else if (!assistantCanResume(state.activeThread.view)) {
      body = await apiSend(
        `/api/assistant/tasks/${state.activeThread.taskId}/continue`,
        { text },
        { "Idempotency-Key": operationId() },
      );
    } else {
      const goal = planGoal(state.activeThread.view);
      body = await apiSend(
        `/api/assistant/tasks/${state.activeThread.taskId}/resume`,
        { text, goal_id: goal ? goal.goal_id : "" },
        { "Resume-Operation-Id": operationId() },
      );
    }
    if (body.status === "queued" || body.status === "running") {
      beginQueued(body);
      await loadRail();
      return;
    }
    pushAssistant(body);
    state.sending = false;
    state.stickToBottom = true;
    render();
    await loadRail();
  } catch (error) {
    state.activeThread.messages.push({ who: "助手", text: offlineMessage(error), confirm: false, rows: null });
    state.sending = false;
    state.stickToBottom = true;
    render();
  }
}

function planValues(goal) {
  const source = (goal && (goal.card
    || (goal.artifact && goal.artifact.body && goal.artifact.body.request)
    || goal.slots)) || {};
  return {
    material_id: source.material_id || "",
    supplier_id: source.supplier_id || "",
    quantity: source.quantity == null ? "" : String(source.quantity),
    unit_price: source.unit_price == null ? "" : String(source.unit_price),
  };
}

function openPlanEdit(goal) {
  state.planEdit = {
    goalId: goal.goal_id,
    values: planValues(goal),
  };
  render();
}

function closePlanEdit() {
  state.planEdit = null;
  render();
}

function planEditField(key, label) {
  return h("label", { class: "slot-edit" },
    h("span", null, label),
    h("input", {
      class: "slot-input",
      type: "text",
      inputmode: key === "quantity" ? "numeric" : (key === "unit_price" ? "decimal" : null),
      value: state.planEdit.values[key],
      onInput: (event) => { state.planEdit.values[key] = event.target.value; },
    }),
  );
}

function planEditForm() {
  return h("div", { class: "choice", id: "plan-edit" },
    planEditField("material_id", "物料"),
    planEditField("supplier_id", "供应商"),
    planEditField("quantity", "数量"),
    planEditField("unit_price", "单价"),
    h("button", {
      class: "btn-pass",
      type: "button",
      onClick: () => savePlanEdit(),
    }, "保存修改"),
    h("button", { class: "btn-draft", type: "button", onClick: () => closePlanEdit() }, "取消修改"),
  );
}

async function savePlanEdit() {
  if (!state.planEdit) return;
  const values = state.planEdit.values;
  const quantity = Number(values.quantity);
  const unitPrice = Number(values.unit_price);
  if (!values.material_id.trim() || !values.supplier_id.trim()
    || !Number.isInteger(quantity) || quantity < 1
    || !Number.isFinite(unitPrice) || unitPrice <= 0) {
    state.notes.action = "物料、供应商、数量和单价都要填，数量是正整数，单价大于 0。";
    render();
    return;
  }
  state.planEdit = null;
  await planResume("revise", {
    material_id: values.material_id.trim(),
    supplier_id: values.supplier_id.trim(),
    quantity,
    unit_price: unitPrice,
  });
}

async function planResume(act, extra = {}) {
  if (!state.activeThread || !state.activeThread.taskId || state.sending) return;
  const goal = planGoal(state.activeThread.view);
  const labels = { confirm: "确认采购单", submit: "提交采购单", revise: "修改采购单", cancel: "取消" };
  pushUser(labels[act] || act);
  state.sending = true;
  state.stickToBottom = true;
  render();
  try {
    const body = await apiSend(
      `/api/assistant/tasks/${state.activeThread.taskId}/resume`,
      { goal_id: goal ? goal.goal_id : "", act, ...extra },
      { "Resume-Operation-Id": operationId() },
    );
    if (body.status === "queued" || body.status === "running") {
      beginQueued(body);
      await loadRail();
      return;
    }
    pushAssistant(body);
    state.sending = false;
    state.stickToBottom = true;
    render();
    await loadRail();
  } catch (error) {
    state.activeThread.messages.push({ who: "助手", text: offlineMessage(error), confirm: false, rows: null });
    state.sending = false;
    state.stickToBottom = true;
    render();
  }
}

async function generatePurchase() {
  state.suppressSlotCommit = false;
  await planResume("confirm");
}

async function submitPurchase() {
  const goal = planGoal(state.activeThread && state.activeThread.view);
  if (!goal || goal.purchase_task_id) return;
  await planResume("submit");
}

async function revisePurchase() {
  await planResume("revise");
}

async function reopenPurchase() {
  await planResume("revise");
}

async function cancelDraft() {
  if (!state.activeThread || !state.activeThread.taskId || state.sending) return;
  state.sending = true;
  render();
  try {
    const body = await apiSend(`/api/assistant/tasks/${state.activeThread.taskId}/cancel`, {});
    pushUser("取消");
    state.activeThread.messages.push({ who: "助手", text: body.reply || "已取消。", confirm: false, rows: null });
    rememberThread(body);
    state.sending = false;
    state.stickToBottom = true;
    await loadRail();
  } catch (error) {
    state.notes.action = offlineMessage(error);
    state.sending = false;
    render();
  }
}

function composerHint(body) {
  if (!state.token) return "请先登录";
  if (!body) return "只发给助手。采购单确认不会提交采购。";
  if (body.status === "queued") return "已入队，等待助手 worker 处理。";
  if (body.status === "running") return "助手正在处理这一轮…";
  const goal = planGoal(body);
  if (goal) {
    if (body.status === "waiting" && body.waiting && body.waiting.type === "goal_confirm") {
      return "确认后生成采购单；提交后才进入采购流程。";
    }
    if (body.status === "waiting" && body.waiting && body.waiting.type === "goal_ready") {
      return "采购单已生成。可以说「提交」「修改」或「取消」。";
    }
    if (body.status === "waiting") return "请补充采购信息，或直接说明要查什么。";
    if (body.status === "ready") return "采购单已生成。可以说「提交」「修改」或「取消」。";
    if (body.status === "submitted") return "采购已提交，审批和写回在流程页继续。";
    if (body.status === "completed") return "这轮已完成，可以继续问。";
    if (body.status === "cancelled") return "这轮已取消。";
    if (body.status === "failed") return "这轮未能继续，可以再发一句重试。";
    if (body.status === "partial") return "部分完成，失败项可以再发一句重试。";
  }
  if (body.status === "succeeded" && body.artifact && body.purchase_task_id) return "采购已提交。后续在这条采购的流程页查看。";
  if (body.status === "succeeded" && body.artifact) return "采购单已生成。可以说「提交」「修改」或「取消」，也可以点下面的按钮。";
  if (body.status === "succeeded" && body.query) return "查询不会写入采购。可以继续问。";
  if (body.query && body.status === "waiting") return "查询不会写入采购。可以继续问。";
  if (body.subtype === "intent.clarify_needed") return "选一个候选，或直接补充说明。";
  if (body.subtype === "query.retry_needed") return "查询暂时失败，可以说「重试」再查一次。";
  if (body.status === "cancelled") return "这轮对话已取消。";
  if (body.status === "failed") return "这轮未能继续。可以直接再发一句重试。";
  return "只发给助手。采购单确认不会提交采购。";
}

function messageArticle(message, actions, withMaterialQuery, editable) {
  const mine = Boolean(message.mine || message.who === "你");
  const speaker = mine ? (state.user || "账号") : message.who;
  const paragraphs = String(message.text || "").split(/\n+/).filter(Boolean);
  const rows = message.rows && message.rows.length === 1 && message.rows[0][0] === "意图" ? null : message.rows;
  const text = h("div", { class: "text" }, ...(paragraphs.length ? paragraphs.map((line) => h("p", null, line)) : [h("p", null, "")]));
  return h(
    "article",
    { class: mine ? "bubble user" : (message.pending ? "bubble pending" : "bubble") },
    h("div", { class: "who" }, speaker),
    text,
    rows && rows.length ? labeledRows("status", rows, Boolean(withMaterialQuery), Boolean(editable)) : "",
    actions || "",
  );
}

function labeledRows(className, rows, withMaterialQuery, editable) {
  const table = h(
    "dl",
    { class: className },
    ...rows.map(([name, value]) => {
      const query = name === "物料" && withMaterialQuery;
      let field = h("dd", null, slotDisplay(name, value));
      if (query) field = materialValue(slotDisplay(name, value));
      if (editable && (name === "数量" || name === "单价")) field = slotField(name, value);
      return h("div", null, h("dt", null, name), field);
    }),
  );
  if (!withMaterialQuery) return table;
  return h("div", { class: "slot-block" }, table, materialBindingList());
}

function slotDisplay(name, value) {
  if (value === "尚未产生") return value;
  const items = state.materialLookup.items || [];
  const slots = state.activeThread && state.activeThread.view && state.activeThread.view.slots;
  if (!slots) return value;
  const match = items.find((item) => item.material_id === slots.material_id && item.supplier_id === slots.supplier_id);
  if (!match) return value;
  if (name === "物料") return `${match.name} ${match.material_id}`;
  if (name === "供应商") return `${match.supplier_name} ${match.supplier_id}`;
  return value;
}

function materialValue(value) {
  const lookup = state.materialLookup;
  return h(
    "dd",
    { class: "with-query" },
    h("span", null, value),
    h("button", {
      class: "material-query",
      type: "button",
      disabled: lookup.loading ? true : null,
      onClick: () => queryMaterialSuppliers(),
    }, "查询"),
  );
}

function materialLookupVisible() {
  const lookup = state.materialLookup;
  const taskId = state.activeThread && state.activeThread.taskId;
  return Boolean(lookup.open && taskId && lookup.taskId === taskId);
}

function materialBindingList() {
  const lookup = state.materialLookup;
  if (!materialLookupVisible()) return "";
  if (lookup.loading) return h("p", { class: "material-bindings" }, "正在查询物料和供应商…");
  if (lookup.error) return h("p", { class: "material-bindings" }, lookup.error);
  const items = lookup.items || [];
  if (!items.length) return h("p", { class: "material-bindings" }, "没有查到绑定的物料和供应商。");
  return h(
    "div",
    { class: "material-bindings" },
    h("div", { class: "binding head" }, h("span", null, "物料编码"), h("span", null, "名称"), h("span", null, "供应商")),
    ...items.map((item) => h(
      "button",
      {
        class: bindingSelected(item) ? "binding pick selected" : "binding pick",
        type: "button",
        onClick: () => chooseMaterial(item),
      },
      h("span", null, item.material_id || ""),
      h("span", null, item.name || ""),
      h("span", null, supplierText(item)),
    )),
  );
}

function supplierText(item) {
  const name = item.supplier_name || "";
  const code = item.supplier_id || "";
  if (name && code) return `${name} ${code}`;
  return name || code;
}

function bindingSelected(item) {
  const slots = state.activeThread && state.activeThread.view && state.activeThread.view.slots;
  if (!slots) return false;
  return slots.material_id === item.material_id && slots.supplier_id === item.supplier_id;
}

function chooseMaterial(item) {
  const thread = state.activeThread;
  const body = thread && thread.view;
  if (body && body.slots) {
    body.slots.material_id = item.material_id;
    body.slots.supplier_id = item.supplier_id;
    body.card = null;
    const messages = thread.messages || [];
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      if (!messages[index].mine && messages[index].rows) {
        messages[index].rows = resultRows(body);
        break;
      }
    }
    render();
  }
  fillSlots({ material_id: item.material_id, supplier_id: item.supplier_id });
}

function slotField(name, value) {
  const shown = value === "尚未产生" ? "" : String(value);
  return h("dd", null, h("input", {
    class: "slot-input",
    type: "text",
    inputmode: name === "数量" ? "numeric" : "decimal",
    value: shown,
    placeholder: "请输入",
    onInput: () => syncConfirmButton(),
    onBlur: (event) => {
      const next = event.relatedTarget;
      if (next && next.closest && next.closest("#confirm-choice") && (next.textContent || "").includes("采购单确认")) {
        return;
      }
      commitSlot(name, event.target.value);
    },
    onKeyDown: (event) => {
      if (event.key === "Enter") event.target.blur();
    },
  }));
}

function validPurchaseNumbers(quantityText, priceText) {
  if (!/^-?\d+$/.test(quantityText)) return null;
  const quantity = Number(quantityText);
  const price = Number(priceText);
  if (!Number.isInteger(quantity) || quantity < 1 || quantity > 100) return null;
  if (!Number.isFinite(price) || price <= 0) return null;
  if (quantity * price > 30000) return null;
  return { quantity, unit_price: price };
}

function readPurchaseNumbers() {
  const inputs = [...document.querySelectorAll(".thread .slot-input")];
  const recent = inputs.slice(-2);
  let quantityText = "";
  let priceText = "";
  if (recent.length >= 2) {
    quantityText = recent[0].value.trim();
    priceText = recent[1].value.trim();
  } else {
    const slots = (state.activeThread && state.activeThread.view && state.activeThread.view.slots) || {};
    quantityText = slots.quantity == null ? "" : String(slots.quantity);
    priceText = slots.unit_price == null ? "" : String(slots.unit_price);
  }
  return validPurchaseNumbers(quantityText, priceText);
}

function syncConfirmButton() {
  const choice = document.getElementById("confirm-choice");
  if (!choice) return;
  choice.hidden = !readPurchaseNumbers();
}

function commitSlot(name, raw) {
  // 点「采购单确认」会先让输入框失焦。这次填写由确认按钮自己提交，避免和确认抢同一笔任务。
  if (state.suppressSlotCommit) {
    state.suppressSlotCommit = false;
    return;
  }
  const body = state.activeThread && state.activeThread.view;
  const slots = (body && body.slots) || {};
  const key = name === "数量" ? "quantity" : "unit_price";
  const current = slots[key] == null ? "" : String(slots[key]);
  const next = String(raw || "").trim();
  if (!next || next === current) return;
  const numeric = Number(next);
  if (!Number.isFinite(numeric)) return;
  fillSlots({ [key]: numeric });
}

async function fillSlots(updates) {
  const thread = state.activeThread;
  if (!thread || !thread.taskId || state.filling) return;
  state.filling = true;
  try {
    const body = await apiSend(
      `/api/assistant/tasks/${thread.taskId}/resume`,
      Object.assign({ act: "fill" }, updates),
      { "Resume-Operation-Id": operationId() },
    );
    applyFilledView(body);
  } catch (error) {
    state.notes.action = offlineMessage(error);
    render();
  } finally {
    state.filling = false;
  }
}

function applyFilledView(body) {
  const thread = state.activeThread;
  if (!thread) return;
  const messages = thread.messages || [];
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (!messages[index].mine && messages[index].rows) {
      messages[index].text = body.reply || messages[index].text;
      messages[index].rows = resultRows(body);
      messages[index].confirm = body.subtype === "intent.confirm_needed";
      break;
    }
  }
  rememberThread(body);
  render();
}

function materialQueryVisible(message, index, messages, body) {
  if (index !== messages.length - 1 || !message.rows || !body || body.kind !== "purchase") return false;
  if (body.status !== "waiting") return false;
  return message.rows.some((row) => row[0] === "物料");
}

function slotEditable(message, index, messages, body) {
  return Boolean(body && body.status === "waiting" && materialQueryVisible(message, index, messages, body));
}

async function queryMaterialSuppliers() {
  if (state.materialLookup.loading) return;
  state.materialLookup.open = true;
  state.materialLookup.loading = true;
  state.materialLookup.error = "";
  state.materialLookup.taskId = state.activeThread && state.activeThread.taskId;
  // 等这次点击结束再重绘，避免新按钮立刻吃到同一次点击。
  setTimeout(() => render(), 0);
  try {
    const body = await apiGet("/api/assistant/material-suppliers");
    state.materialLookup.items = Array.isArray(body.items) ? body.items : [];
    state.materialLookup.loading = false;
    render();
  } catch (error) {
    state.materialLookup.loading = false;
    state.materialLookup.error = offlineMessage(error);
    render();
  }
}

function contractPanel(body) {
  const issues = body && Array.isArray(body.contract_issues) ? body.contract_issues : [];
  if (!issues.length) return "";
  return h("div", { class: "contract-issues" },
    h("div", { class: "contract-title" }, `清洗记录（${issues.length}）`),
    ...issues.map((item) => h("div", { class: "contract-item" },
      h("span", { class: "contract-stage" }, String(item.stage || "?")),
      h("span", null, `${item.code || ""} · ${item.detail || ""}`),
    )),
  );
}

const DECISION_FACT_LABEL = {
  available: "可用量",
  reorder_point: "最低库存",
  missing: "缺失",
  over_budget: "超预算",
  unit_price: "申请单价",
  budget_price: "预算价",
  level: "风险等级",
  score: "风险评分",
  hit_count: "文档命中",
  count: "数量",
  status: "状态",
  inventory_below_reorder: "库存低于再订货点",
  budget_over_limit: "预算超限",
  contract_expired: "合同过期",
  knowledge_expired: "知识过期",
  evidence_missing: "证据缺失",
};

function canViewDecisionFacts() {
  const role = (state.permissions && state.permissions.role) || state.role;
  return role === "admin" || role === "rd";
}

function collectDecisionFacts(body) {
  const found = [];
  const seen = new Set();
  const add = (source, facts) => {
    if (!facts || typeof facts !== "object" || Array.isArray(facts)) return;
    for (const [key, value] of Object.entries(facts)) {
      if (!(key in DECISION_FACT_LABEL)) continue;
      if (value === null && key !== "contract_expired") continue;
      if (value !== null && !["string", "number", "boolean"].includes(typeof value)) continue;
      const signature = `${source}|${key}|${String(value)}`;
      if (seen.has(signature)) continue;
      seen.add(signature);
      const display = value === null
        ? "未知"
        : typeof value === "boolean"
          ? (value ? "是" : "否")
          : String(value);
      found.push({ source, key, value, display });
    }
  };
  for (const call of body && Array.isArray(body.tool_calls) ? body.tool_calls : []) {
    add(String(call.tool_id || "tool"), call.decision_facts);
  }
  for (const goal of body && body.plan && Array.isArray(body.plan.goals) ? body.plan.goals : []) {
    const result = goal && goal.result;
    if (result && typeof result === "object") add(String(goal.goal_id || "goal"), result.decision_facts);
  }
  add("decision", body && body.decision_facts);
  add("gate", body && body.gate_facts);
  return found.slice(0, 8);
}

function collectGroundingWarnings(body) {
  const found = [];
  const seen = new Set();
  const sources = [
    body && body.grounding,
    body && body.llm && body.llm.grounding,
    body && body.evidence_summary && body.evidence_summary.grounding,
    body && body.diagnosis && body.diagnosis.grounding,
  ];
  for (const goal of body && body.plan && Array.isArray(body.plan.goals) ? body.plan.goals : []) {
    const react = goal && goal.react;
    if (react && Array.isArray(react.grounding)) sources.push(react.grounding);
    if (react && Array.isArray(react.reflection)) {
      sources.push(react.reflection.map((message) => ({
        code: "reflection",
        message: String(message),
      })));
    }
  }
  for (const source of sources) {
    if (!Array.isArray(source)) continue;
    for (const item of source) {
      if (!item || typeof item !== "object") continue;
      const code = String(item.code || "grounding");
      const message = String(item.message || "");
      const signature = `${code}|${message}`;
      if (seen.has(signature)) continue;
      seen.add(signature);
      found.push({ code, message });
    }
  }
  return found;
}

function decisionFactsPanel(body) {
  if (!canViewDecisionFacts()) return "";
  const facts = collectDecisionFacts(body);
  const warnings = collectGroundingWarnings(body);
  if (!facts.length && !warnings.length) return "";
  const shownWarnings = warnings.slice(0, 5);
  const raw = JSON.stringify({ facts, warnings }, null, 2);
  return h("div", { class: "decision-facts" },
    h("div", { class: "decision-facts-title" }, `判断依据（${facts.length}）`),
    ...facts.map((item) => h("div", { class: "decision-fact-row" },
      h("span", { class: "decision-fact-label" }, DECISION_FACT_LABEL[item.key] || item.key),
      h("span", { class: "decision-fact-value" }, item.display),
      h("span", { class: "decision-fact-source" }, item.source),
    )),
    warnings.length ? h("div", { class: "grounding-warnings" },
      h("div", { class: "grounding-title" }, `提示（${warnings.length}）`),
      ...shownWarnings.map((item) => h("div", { class: "grounding-warning" },
        h("span", { class: "grounding-code" }, item.code),
        h("span", null, item.message),
      )),
      warnings.length > shownWarnings.length
        ? h("div", { class: "grounding-more" }, `还有 ${warnings.length - shownWarnings.length} 条见调试详情`)
        : "",
    ) : "",
    h("details", { class: "decision-debug" },
      h("summary", null, "调试详情"),
      h("pre", null, raw),
    ),
  );
}

function renderAssistantChat() {
  const body = state.activeThread && state.activeThread.view;
  const listItem = state.assistantItems.find((item) => item.task_id === state.selection.id);
  if (!state.activeThread && state.selection.type === "assistant") {
    return h("section", { class: "flow" }, h("div", { class: "empty" },
      h("h1", null, listItem ? listItem.title : "对话"),
      h("p", null, listItem ? listItem.summary : "这条对话不在当前页面会话里。"),
      h("p", null, "消息留在打开它的这次会话中。可以新开一轮对话。"),
    ));
  }
  const messages = (state.activeThread && state.activeThread.messages) || [];
  const shown = messages.map((message, index) => messageArticle(
    message,
    decisionActions(message, index, messages, body),
    materialQueryVisible(message, index, messages, body),
    slotEditable(message, index, messages, body),
  ));
  if (state.sending) {
    shown.push(messageArticle({ who: "助手", text: "正在处理…", pending: true }, ""));
  }
  const facts = body ? resultRows(body) : [["说明", "先说是普通对话、采购，还是其他"]];
  const enabled = Boolean(state.token) && !state.sending && !assistantClosed(body);
  const title = state.selection.type === "assistant" ? ((listItem && listItem.title) || "对话") : "新对话";
  return h("section", { class: "chat" },
    h("div", { class: "thread" },
      h("div", { class: "thread-head" }, h("div", { class: "head-line" },
        h("h1", null, title),
        canCancelThread(body)
          ? h("button", { class: "text-btn cancel-thread", type: "button", onClick: () => cancelDraft() }, "取消对话")
          : "",
      )),
      h("div", { class: "messages" },
        h("div", { class: "day" }, "今天"),
        ...shown,
        messages.length ? "" : h("div", { class: "empty" },
          h("h1", null, "还没有消息。"),
          h("p", null, "可以直接聊天。要采购时再说明。"),
        ),
      ),
      planPanel(body),
      contractPanel(body),
      decisionFactsPanel(body),
      h("div", { class: "composer" },
        h("form", { id: "draft-form", onSubmit: submitDraft },
          h("input", {
            id: "draft-input",
            type: "text",
            placeholder: "先说是普通对话、采购，还是其他",
            disabled: enabled ? null : true,
          }),
          h("button", { class: "send", type: "submit", disabled: enabled ? null : true }, "发送"),
        ),
        enabled && !messages.length ? h("div", { class: "prompts" }, ...PROMPTS.map((prompt) => h("button", {
          type: "button",
          onClick: () => fillPrompt(prompt),
        }, prompt))) : "",
        h("div", { class: "hint" }, composerHint(body)),
        state.notes.action ? h("div", { class: "hint" }, state.notes.action) : "",
      ),
    ),
    contextPanel(body ? intentTitle(body) : "尚未判断", facts, stageLabel(body), true),
  );
}

function canCancelThread(body) {
  return Boolean(
    state.activeThread
    && state.activeThread.taskId
    && !state.sending
    && !assistantClosed(body)
  );
}

function decisionActions(message, index, messages, body) {
  const planGoalValue = planGoal(body);
  if (planGoalValue) {
    if (index !== messages.length - 1 || state.sending) return "";
    if (planGoalValue.status === "waiting_confirm") {
      if (state.planEdit && state.planEdit.goalId === planGoalValue.goal_id) return planEditForm();
      return h("div", { class: "choice", id: "confirm-choice" },
        h("button", { class: "btn-pass", type: "button", onClick: () => generatePurchase() }, "确认采购单"),
        h("button", { class: "btn-draft", type: "button", onClick: () => openPlanEdit(planGoalValue) }, "修改"),
        h("button", { class: "btn-reject", type: "button", onClick: () => planResume("cancel") }, "取消"),
      );
    }
    if (planGoalValue.status === "ready") {
      if (state.planEdit && state.planEdit.goalId === planGoalValue.goal_id) return planEditForm();
      return h("div", { class: "choice", id: "submit-choice" },
        h("button", { class: "btn-pass", type: "button", onClick: () => submitPurchase() }, "提交采购单"),
        h("button", { class: "btn-draft", type: "button", onClick: () => openPlanEdit(planGoalValue) }, "修改"),
        h("button", { class: "btn-reject", type: "button", onClick: () => planResume("cancel") }, "取消"),
      );
    }
    return "";
  }
  const slots = (body && body.slots) || {};
  const latest = index === messages.length - 1
    && message.rows
    && body
    && body.kind === "purchase"
    && !state.sending;
  if (!latest) return "";
  if (body.status === "succeeded" && body.artifact && !body.purchase_task_id) {
    return h("div", { class: "choice", id: "submit-choice" },
      h("button", { class: "btn-draft", type: "button", onClick: () => revisePurchase() }, "采购单修改"),
      h("button", { class: "btn-pass", type: "button", onClick: () => submitPurchase() }, "提交采购单"),
    );
  }
  const drafting = body.status === "waiting" && slots.material_id && slots.supplier_id;
  if (!drafting) return "";
  return h("div", { class: "choice", id: "confirm-choice", hidden: readPurchaseNumbers() ? null : true },
    h("button", {
      class: "btn-draft",
      type: "button",
      onMouseDown: () => { state.suppressSlotCommit = true; },
      onClick: () => generatePurchase(),
    }, "采购单确认"),
    h("button", { class: "btn-draft", type: "button", onClick: () => revisePurchase() }, "采购单修改"),
  );
}

function submitDraft(event) {
  event.preventDefault();
  const input = document.getElementById("draft-input");
  const text = input.value.trim();
  if (!text || !state.token) return;
  input.value = "";
  sendDraft(text);
}

function fillPrompt(prompt) {
  const input = document.getElementById("draft-input");
  if (!input) return;
  input.value = prompt;
  input.focus();
}

function renderAssistantFlow() {
  const body = state.activeThread && state.activeThread.view;
  const listItem = state.assistantItems.find((item) => item.task_id === state.selection.id);
  const title = state.selection.type === "assistant" ? ((listItem && listItem.title) || "对话") : "新对话";
  return h("section", { class: "flow" },
    h("div", { class: "flow-head" },
      h("div", { class: "head-line" }, h("h1", null, title)),
      h("p", null, stageLabel(body)),
    ),
    stageTrack(draftSteps(body)),
    h("div", { class: "flow-grid" }, h("section", { class: "block current-block" },
      h("h2", null, "这一步"),
      h("p", null, assistantFlowText(body)),
    )),
  );
}

function assistantFlowText(body) {
  if (!body) return "还没有开始。先判断是普通对话、采购，还是其他。";
  if (body.kind === "chat") return "这是普通对话，还没有进入采购。";
  if (body.kind === "other") return "这是其他事项，还没有进入采购。";
  if (!body.kind) return "先判断意图：普通对话、采购，或其他。";
  if (body.query) return "查询在这一轮里完成，结果不会写进采购申请。";
  if (body.purchase_task_id) return "采购已提交，采购队列已启动。后续到这条采购的流程页查看。";
  if (body.artifact) return "采购单已经确认。点「采购单修改」可以改物料、数量和单价；点「提交采购单」后才会进入采购队列。";
  if (body.subtype === "intent.confirm_needed") return "四项已经齐。点「采购单确认」写出采购 JSON，此时还不提交。点「采购单修改」可以改物料、数量和单价。";
  if (body.status === "cancelled") return "这轮对话已取消，没有生成采购 JSON。";
  if (body.status === "failed") return "这轮对话未能继续。";
  if (body.kind === "purchase") return "正在收集物料、供应商、数量和单价。";
  return "还没有进入采购。";
}

function renderAssistantApprove() {
  const listItem = state.selection.type === "assistant"
    ? state.assistantItems.find((item) => item.task_id === state.selection.id)
    : null;
  const body = state.activeThread && state.activeThread.view;
  const purchaseTaskId = (body && body.purchase_task_id) || (listItem && listItem.purchase_task_id);
  const item = purchaseTaskId
    ? state.waitingItems.find((entry) => entry.task_id === purchaseTaskId)
    : null;
  const title = state.selection.type === "draft" ? "这是一个新对话" : "这是一条对话";
  return h("section", { class: "flow" }, h("div", { class: "empty" },
    h("h1", null, title),
    h("p", null, purchaseTaskId
      ? `它已经提交了采购${item ? ` ${waitingTitle(item)}` : `（任务 ${purchaseTaskId}）`}；审批在采购自己的流程页处理，不在对话上做。`
      : "这条对话还没有提交采购单，审批要在提交之后才产生。"),
    item ? h("p", null, h("button", {
      class: "text-btn",
      type: "button",
      onClick: () => {
        state.selection = { type: "waiting", id: waitingKey(item) };
        state.view = "approve";
        render();
      },
    }, `查看 ${waitingTitle(item)} 的审批页`)) : "",
    h("p", null, h("button", {
      class: "text-btn",
      type: "button",
      onClick: () => {
        state.view = "chat";
        render();
      },
    }, "回到这条对话")),
  ));
}

function contextPanel(kind, facts, stage, assistant) {
  return h("aside", { class: "panel" },
    h("div", { class: "panel-head" }, h("h2", null, "当前对象"), h("p", { class: "kind" }, kind)),
    labeledRows("facts", facts, false),
    h("div", { class: "stage-now" }, h("b", null, "当前阶段"), stage),
    h("button", { class: "linkish", type: "button", onClick: () => { state.view = "flow"; render(); } }, "全流程见「流程」页"),
    assistant ? "" : h("button", { class: "linkish", type: "button", onClick: () => { state.view = "approve"; render(); } }, "去审批"),
  );
}

function renderSampleChat(sample) {
  return h("section", { class: "chat" },
    h("div", { class: "thread" },
      h("div", { class: "thread-head" }, h("div", { class: "head-line" },
        h("h1", null, sample.title),
        h("span", { class: "badge" }, "样例"),
      )),
      h("div", { class: "messages" },
        h("div", { class: "day" }, "今天"),
        messageArticle({ who: state.user || "账号", mine: true, text: sample.ask }, ""),
        messageArticle({ who: "助手", text: sample.answer, rows: sample.card }, h("div", null,
          sample.after ? h("p", { class: "follow" }, sample.after) : "",
          sample.next ? h("p", { class: "follow" }, sample.next) : "",
        )),
      ),
      lockedComposer("样例只供对照，发送不会产生新消息。"),
    ),
    contextPanel(sample.kind, sample.facts, sample.stageNow, false),
  );
}

function lockedComposer(hint) {
  return h("div", { class: "composer" },
    h("form", null,
      h("input", { type: "text", placeholder: "问问当前对象", disabled: true }),
      h("button", { type: "button", disabled: true }, "发送"),
    ),
    h("div", { class: "hint" }, hint),
  );
}

function renderSampleFlow(sample) {
  return h("section", { class: "flow" },
    h("div", { class: "flow-head" },
      h("div", { class: "head-line" },
        h("h1", null, `${sample.title} · ${sample.kind}`),
        h("span", { class: "badge" }, "样例"),
      ),
      h("p", null, sample.flowSummary),
    ),
    stageTrack(markStages(sample.currentIndex, sample.mode)),
    h("div", { class: "flow-grid" },
      h("section", { class: "block current-block" },
        h("h2", null, sample.decisionTitle),
        ...sample.decision.map((line) => h("p", null, line)),
      ),
      h("section", { class: "block" }, h("h2", null, "各阶段结果"), pairs("facts", sample.results)),
      h("section", { class: "block" }, h("h2", null, "分叉"), ...branchList(sample.branches)),
    ),
  );
}

function branchList(items) {
  return items.map(([title, detail]) => h("div", { class: "branch" }, h("b", null, title), h("span", null, detail)));
}

function renderSampleApprove(sample) {
  const approval = sample.approval;
  let action;
  if (!approval.open) {
    action = h("div", null,
      h("h2", null, "审批"),
      h("div", { class: "verdict wait" }, h("b", null, "没有待审批"), approval.waiting),
    );
  } else if (state.decisions.wo) {
    const decision = state.decisions.wo;
    const passed = decision.choice === "pass";
    action = h("div", null,
      h("h2", null, "确认"),
      h("div", { class: passed ? "verdict pass" : "verdict reject" },
        h("b", null, passed ? "已通过" : "已拒绝"),
        passed ? approval.pass : approval.reject,
      ),
      h("p", null, `意见：${decision.note || "未填写意见"}`),
      h("button", { class: "text-btn", type: "button", onClick: () => { state.decisions.wo = null; render(); } }, "重新选择"),
    );
  } else {
    action = h("div", null,
      h("h2", null, "确认"),
      h("p", null, "通过后才进入外写，拒绝则停在决定。这里只记下结论，不写 CRM。"),
      h("label", null, "意见", h("textarea", {
        class: "opinion",
        id: "approval-note",
        placeholder: "可选。样例不提交到外部系统",
      })),
      h("div", { class: "choice" },
        h("button", { class: "btn-pass", type: "button", onClick: () => chooseSample("pass") }, "通过"),
        h("button", { class: "btn-reject", type: "button", onClick: () => chooseSample("reject") }, "拒绝"),
      ),
    );
  }
  const headline = !approval.open
    ? approval.waiting
    : (state.decisions.wo ? (state.decisions.wo.choice === "pass" ? "已通过" : "已拒绝") : approval.waiting);
  return h("section", { class: "flow" },
    h("div", { class: "flow-head" },
      h("div", { class: "head-line" },
        h("h1", null, `${sample.title} · ${sample.kind}`),
        h("span", { class: "badge" }, "样例"),
      ),
      h("p", null, headline),
    ),
    h("div", { class: "flow-grid approve-grid" },
      h("section", { class: "block" }, h("h2", null, approval.open ? "待确认内容" : "现场"), pairs("facts", approval.rows)),
      h("section", { class: "block" }, action),
    ),
  );
}

function chooseSample(choice) {
  const note = document.getElementById("approval-note");
  state.decisions.wo = { choice, note: note ? note.value.trim() : "" };
  render();
}

function liveFacts(item) {
  const record = state.taskRecordsValue(item) || {};
  const order = item.kind === "work_order" && item.connector && typeof item.connector === "object" ? item.connector : {};
  const work = item.kind === "work_order";
  const rows = [
    ["编号", waitingTitle(item)],
    ["任务号", item.task_id || "尚未产生"],
    ["种类", work ? "设备工单" : "采购申请"],
    ["任务", statusText(record.status)],
  ];
  const reason = record.reason || item.reason;
  if (reason) rows.push(["原因", h("span", { class: "warn" }, String(reason))]);
  rows.push(["物料或设备", record.material_id || item.material_id || item.equipment_id || order.equipment_id || "尚未产生"]);
  if (work && item.work_order_id) rows.push(["工单号", String(item.work_order_id)]);
  if (work && item.diagnosis_summary) rows.push(["诊断摘要", String(item.diagnosis_summary)]);
  if (work && item.fault_summary) rows.push(["故障摘要", String(item.fault_summary)]);
  if (order.fault_description) rows.push(["现象", String(order.fault_description)]);
  if (!work) {
    rows.push(
      ["供应商", item.supplier_id || "尚未产生"],
      ["数量", item.quantity != null && item.quantity !== "" ? String(item.quantity) : "尚未产生"],
      ["单价", item.unit_price != null ? moneyText(item.unit_price) : "尚未产生"],
      ["金额", item.amount != null ? h("b", null, moneyText(item.amount)) : "尚未产生"],
    );
    const policy = item.policy && typeof item.policy === "object" ? item.policy : null;
    if (policy) {
      rows.push(["策略", policyText(policy.decision)]);
      if (policy.approver_role) rows.push(["审批角色", roleText(policy.approver_role)]);
      if (policy.decision_id) rows.push(["决策号", String(policy.decision_id)]);
    }
  }
  const missing = Array.isArray(item.missing_evidence_sources) ? item.missing_evidence_sources : [];
  const evidence = Array.isArray(item.evidence) ? item.evidence : [];
  if (missing.length) {
    rows.push(["证据", `缺：${missing.map((source) => SOURCE_LABEL[source] || source).join("、")}`]);
  } else if (evidence.length) {
    rows.push(["证据", `已齐 ${evidence.length} 份`]);
  }
  if (item.llm) rows.push(["模型费用", llmText(item.llm)]);
  const totalCost = costSummary(item);
  if (totalCost) rows.push(["流程成本", totalCost]);
  const approval = item.approval && typeof item.approval === "object" ? item.approval : null;
  const decided = approval && (approval.status === "approved" || approval.status === "rejected");
  if (approval && (decided || record.status === "waiting_approval")) {
    rows.push(["审批", approvalText(approval)]);
    if (decided && approval.reason) rows.push(["审批意见", String(approval.reason)]);
  }
  if (item.writeback && item.writeback.written_at) {
    rows.push(["写回时间", timeText(item.writeback.written_at)]);
  }
  if (item.writeback && Number(item.writeback.attempts) > 1) {
    rows.push(["写回次数", String(item.writeback.attempts)]);
  }
  if (work && Array.isArray(item.spare_parts) && item.spare_parts.length) {
    rows.push(["备件", item.spare_parts.join("、")]);
  }
  if (item.trace_id) rows.push(["追踪", h("code", null, String(item.trace_id))]);
  rows.push(["幂等键", item.idempotency_key || "尚未产生"], ["回写", record.record_id || "尚未产生"]);
  if (record.queued) rows.push(["队列", String(record.queued)]);
  return rows;
}

function evidenceEntryRow(entry) {
  const source = String((entry && entry.source) || "");
  const label = SOURCE_LABEL[source] || source || "证据";
  const text = String((entry && entry.summary) || "").trim();
  const body = text
    ? (text.length > 60
      ? h("details", null,
        h("summary", null, clipText(text, 60), h("span", { class: "evidence-more" }, " 展开")),
        h("p", { class: "evidence-full" }, text))
      : h("span", null, text))
    : h("span", null, "（摘要为空）");
  return h("div", null, h("dt", null, label), h("dd", null, body));
}

function evidenceDetail(item) {
  const evidence = Array.isArray(item.evidence) ? item.evidence : [];
  const missing = Array.isArray(item.missing_evidence_sources) ? item.missing_evidence_sources : [];
  if (!evidence.length && !missing.length) return "";
  const title = missing.length
    ? `证据 · 缺 ${missing.length} 项`
    : `证据 · ${evidence.length} 条`;
  return h("div", { class: "evidence" },
    h("h3", { class: "evidence-head" }, title),
    h("dl", { class: "facts" },
      ...missing.map((source) => h("div", null,
        h("dt", null, SOURCE_LABEL[source] || source),
        h("dd", null, "缺"),
      )),
      ...evidence.map((entry) => evidenceEntryRow(entry)),
    ),
  );
}

function costText(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "";
  if (number === 0) return "¥0";
  return number < 0.01 ? `¥${number.toFixed(4)}` : `¥${number.toFixed(2)}`;
}

function llmText(llm) {
  if (!llm || typeof llm !== "object") return "";
  const parts = [];
  if (llm.called) parts.push(`实际 ${costText(llm.actual_cost)}`);
  else if (llm.called === false) parts.push("未调用");
  if (llm.estimated_cost != null) parts.push(`预估 ${costText(llm.estimated_cost)}`);
  if (llm.alias) parts.push(String(llm.alias));
  if (llm.route_status) parts.push(String(llm.route_status));
  return parts.join(" · ") || "尚未产生";
}

function costSummary(item) {
  const cost = item.cost;
  if (!cost || typeof cost !== "object" || cost.total == null) return "";
  const head = `总 ${costText(cost.total)} · ${cost.count || 0} 笔`;
  const items = Array.isArray(cost.items) ? cost.items : [];
  if (items.length <= 1) return h("strong", null, head);
  return h("details", null,
    h("summary", null, h("strong", null, head)),
    h("p", { class: "evidence-full" },
      items.map((entry) => {
        const label = SCENARIO_LABEL[entry.scenario] || entry.scenario || "调用";
        return `${label} ${costText(entry.cost)}${entry.estimated ? "（估算）" : ""}`;
      }).join("\n")),
  );
}

function checkpointRows(item) {
  const steps = Array.isArray(item.checkpoints) ? item.checkpoints : [];
  return steps.map((entry) => {
    const step = String((entry && entry.step) || "");
    const label = STEP_LABEL[step] || step || "步骤";
    return [label, timeText(entry && entry.timestamp) || "—"];
  });
}

function checkpointDetail(item) {
  const rows = checkpointRows(item);
  if (!rows.length) return "";
  return h("div", { class: "evidence" },
    h("h3", { class: "evidence-head" }, `轨迹 · ${rows.length} 步`),
    pairs("facts", rows),
  );
}

function liveIndex(item) {
  const record = state.taskRecordsValue(item) || {};
  const status = record.status || "";
  if (status === "completed") return 6;
  if (status === "blocked") return 1;
  if (status === "failed") return 5;
  if (status === "denied" || status === "cancelled") return 4;
  if (item.interrupt_type === "evidence" || status === "waiting_evidence") return 2;
  if (item.interrupt_type === "approval" || status === "waiting_approval") return 4;
  return 0;
}

function checkpointStage(item) {
  const steps = Array.isArray(item.checkpoints) ? item.checkpoints : [];
  if (!steps.length) return -1;
  return steps.reduce((found, entry) => {
    const index = CHECKPOINT_STAGE[String((entry && entry.step) || "")];
    return Number.isInteger(index) ? Math.max(found, index) : found;
  }, -1);
}

function liveSteps(item) {
  const record = state.taskRecordsValue(item) || {};
  const status = record.status || "";
  const stage = checkpointStage(item);
  if (stage >= 0) {
    if (status === "completed") return markStages(6, "done");
    const stopped = status === "failed" || status === "blocked" || status === "denied" || status === "cancelled";
    return markStages(stage, stopped ? "stopped" : "running");
  }
  if (status === "completed") return markStages(6, "done");
  const stopped = status === "failed" || status === "blocked" || status === "denied" || status === "cancelled";
  return markStages(liveIndex(item), stopped ? "stopped" : "running");
}

function liveNarrative(item) {
  const record = state.taskRecordsValue(item) || {};
  const status = record.status || "";
  if (item.interrupt_type === "evidence") {
    return ["取证", "依据还没齐。提交摘要后，后台从原来的现场继续，不重新查询。"];
  }
  if (item.interrupt_type === "approval" && item.kind === "work_order") {
    return ["决定", "等待人工确认。通过后才写入 CRM；拒绝则结束，不外写。"];
  }
  if (item.interrupt_type === "approval") {
    return ["决定", "等待审批。通过后才外写；拒绝则结束，不外写。"];
  }
  if (status === "completed") return ["收尾", "流程已经走完，回写编号已记下。"];
  if (status === "blocked") {
    return ["检查", record.reason ? `${record.reason}。` : "不能继续，已经停下。"];
  }
  if (status === "denied") return ["决定", record.reason ? `${record.reason}，不再外写。` : "已拒绝，不再外写。"];
  if (status === "failed") return ["外写", "这一步没有完成。"];
  if (status === "cancelled") return ["决定", "任务已终止。"];
  if (status === "created") return ["受理", "已收下，等待后台开工。"];
  const steps = liveSteps(item);
  const current = steps.find((step) => step.state === "current" || step.state === "ended") || steps[0];
  return [current.name, "阶段按任务状态显示。处理动作在「审批」页。"];
}

function renderLiveFlow(item) {
  const [title, detail] = liveNarrative(item);
  const record = state.taskRecordsValue(item) || {};
  const branches = item.kind === "work_order" ? workOrderBranches() : purchaseBranches();
  return h("section", { class: "flow" },
    h("div", { class: "flow-head" },
      h("div", { class: "head-line" },
        h("h1", null, waitingTitle(item)),
        statusBadge(item),
      ),
      h("p", null, waitingSummary(item)),
    ),
    stageTrack(liveSteps(item)),
    h("div", { class: "flow-grid" },
      h("section", { class: "block current-block" }, h("h2", null, title), h("p", null, detail)),
      h("section", { class: "block" }, h("h2", null, "任务记录"), pairs("facts", liveFacts(item)), evidenceDetail(item), checkpointDetail(item)),
      h("section", { class: "block" }, h("h2", null, "分叉"), ...branchList(branches.map(([name, text]) => [name, `${text}（对照）`]))),
    ),
    decisionFactsPanel(record),
    state.notes.action ? h("p", { class: "action-note" }, state.notes.action) : "",
  );
}

const TERMINAL_STATUS = ["completed", "blocked", "denied", "failed", "cancelled"];

function renderLiveApprove(item) {
  const record = state.taskRecordsValue(item) || {};
  const status = record.status || item.status || "";
  if (!item.interrupt_type && TERMINAL_STATUS.includes(status)) {
    return h("section", { class: "flow" },
      h("div", { class: "flow-head" },
        h("div", { class: "head-line" },
          h("h1", null, waitingTitle(item)),
          statusBadge(item),
        ),
        h("p", null, waitingSummary(item)),
      ),
      h("div", { class: "flow-grid approve-grid" },
        h("section", { class: "block" }, h("h2", null, "现场"), pairs("facts", liveFacts(item)), evidenceDetail(item), checkpointDetail(item)),
        h("section", { class: "block" },
          h("h2", null, "结果"),
          h("p", null, record.reason || "这条任务已经结束，没有待处理动作。"),
          h("p", null, "结束的任务不再通过或拒绝。"),
        ),
      ),
      decisionFactsPanel(record),
      state.notes.action ? h("p", { class: "action-note" }, state.notes.action) : "",
    );
  }
  const fields = item.interrupt_type === "evidence" && item.kind !== "work_order"
    ? evidenceForm(item)
    : decisionForm(item);
  return h("section", { class: "flow" },
    h("div", { class: "flow-head" },
      h("div", { class: "head-line" },
        h("h1", null, waitingTitle(item)),
        statusBadge(item),
      ),
      h("p", null, waitingSummary(item)),
    ),
    h("div", { class: "flow-grid approve-grid" },
      h("section", { class: "block" }, h("h2", null, "现场"), pairs("facts", liveFacts(item)), evidenceDetail(item), checkpointDetail(item)),
      h("section", { class: "block" }, fields, state.notes.action ? h("p", { class: "action-note" }, state.notes.action) : ""),
    ),
    decisionFactsPanel(record),
  );
}

function evidenceForm(item) {
  const sources = item.missing_evidence_sources && item.missing_evidence_sources.length
    ? item.missing_evidence_sources
    : ["summary"];
  const draft = state.drafts[`evidence:${item.task_id}`] || {};
  return h("div", { class: "stack" },
    h("h2", null, "补证"),
    canEvidence(item)
      ? h("p", null, "按缺少的来源写下摘要。提交后由队列后台继续，不在本页重跑查询。")
      : h("p", null, "只有发起人或 admin 可以补证。"),
    ...(canEvidence(item) ? sources.map((source) => h("label", null, SOURCE_LABEL[source] || source, h("textarea", {
      class: "opinion evidence-note",
      dataset: { source },
      value: draft[source] || "",
      onInput: (event) => {
        const box = state.drafts[`evidence:${item.task_id}`] || {};
        box[source] = event.target.value;
        state.drafts[`evidence:${item.task_id}`] = box;
      },
    }))) : []),
    canEvidence(item) ? h("div", { class: "choice" },
      h("button", { class: "btn-pass", type: "button", disabled: state.sending || null, onClick: () => submitEvidence(item) }, "提交补证"),
      canCancel(item) ? h("button", { class: "text-btn", type: "button", disabled: state.sending || null, onClick: () => submitCancel(item) }, "终止") : "",
    ) : (canCancel(item) ? h("div", { class: "choice" },
      h("button", { class: "text-btn", type: "button", disabled: state.sending || null, onClick: () => submitCancel(item) }, "终止"),
    ) : ""),
  );
}

function decisionForm(item) {
  const work = item.kind === "work_order";
  if (!canDecide(item)) {
    return h("div", null,
      h("h2", null, work ? "确认" : "审批"),
      h("p", null, "admin 可以审批全部。rd 不能处理自己发起的。"),
      canCancel(item) ? h("div", { class: "choice" },
        h("button", { class: "text-btn", type: "button", disabled: state.sending || null, onClick: () => submitCancel(item) }, "终止"),
      ) : "",
    );
  }
  const draftKey = `note:${item.task_id || item.patch_id}`;
  return h("div", null,
    h("h2", null, work ? "确认" : "审批"),
    h("p", null, work ? "通过后才创建 CRM 工单。拒绝则停在决定，不外写。" : "通过后才外写。拒绝则结束，不外写。"),
    h("label", null, "意见", h("textarea", {
      class: "opinion",
      id: "real-note",
      placeholder: "可选",
      value: state.drafts[draftKey] || "",
      onInput: (event) => { state.drafts[draftKey] = event.target.value; },
    })),
    h("div", { class: "choice" },
      h("button", { class: "btn-pass", type: "button", disabled: state.sending || null, onClick: () => submitDecision(item, true) }, "通过"),
      h("button", { class: "btn-reject", type: "button", disabled: state.sending || null, onClick: () => submitDecision(item, false) }, "拒绝"),
      canCancel(item) ? h("button", { class: "text-btn", type: "button", disabled: state.sending || null, onClick: () => submitCancel(item) }, "终止") : "",
    ),
  );
}

function renderClosedWaiting() {
  return h("section", { class: "flow" }, h("div", { class: "empty" },
    h("h1", null, "这条等待已经结束"),
    h("p", null, state.notes.action || "列表里已经没有它。后台执行完成后，等待现场会被收掉。"),
    h("p", null, "可以刷新左栏，或打开流程里的其他对象。"),
  ));
}

async function submitEvidence(item) {
  const summaries = {};
  document.querySelectorAll(".evidence-note").forEach((node) => {
    summaries[node.dataset.source] = node.value.trim();
  });
  await submitLive(item, () => apiSend("/api/purchase/evidence", { task_id: item.task_id, summaries }), "补证已提交，等待后台执行。");
}

async function submitDecision(item, approved) {
  const noteNode = document.getElementById("real-note");
  const path = item.kind === "work_order" ? "/api/work-order/approval" : "/api/purchase/approval";
  const reason = noteNode && noteNode.value.trim() ? noteNode.value.trim() : (approved ? "界面通过" : "界面拒绝");
  await submitLive(item, () => apiSend(path, {
    patch_id: item.patch_id,
    decision: {
      approval_id: `ui-${Date.now()}`,
      approved,
      approver: state.user || "buyer_001",
      reason,
    },
  }), approved ? "通过已提交，等待后台执行。" : "拒绝已提交，等待后台执行。");
}

async function submitCancel(item) {
  if (!window.confirm("终止后这条任务不再继续。确定终止？")) return;
  const path = item.kind === "work_order" ? "/api/work-order/cancel" : "/api/purchase/cancel";
  await submitLive(item, () => apiSend(path, { task_id: item.task_id }), "终止已提交，等待后台执行。");
}

async function submitLive(item, send, success) {
  if (state.sending) return;
  state.sending = true;
  state.notes.action = "";
  render();
  try {
    await send();
    state.notes.action = success;
    state.sending = false;
    await loadRail();
    if (!findWaiting(waitingKey(item))) return;
    await refreshTask(findWaiting(waitingKey(item)));
  } catch (error) {
    state.notes.action = offlineMessage(error);
    state.sending = false;
    render();
  }
}

async function refreshTask(item) {
  if (!item || !item.task_id || !state.token) {
    render();
    return;
  }
  try {
    state.taskRecords[item.task_id] = await apiGet(`/api/task?task_id=${encodeURIComponent(item.task_id)}`);
    delete state.taskErrors[item.task_id];
  } catch (error) {
    state.taskErrors[item.task_id] = offlineMessage(error);
  }
  render();
}

async function loadRail() {
  if (!state.token) {
    state.assistantItems = [];
    state.waitingItems = [];
    state.memoryItems = [];
    state.memoryStats = null;
    state.notes.rail = "";
    render();
    return;
  }
  if (state.loadingRail) return;
  state.loadingRail = true;
  try {
    const [assistant, waiting, memory, memoryStats] = await Promise.all([
      apiGet("/api/assistant/tasks"),
      apiGet("/api/waiting"),
      apiGet("/api/assistant/memories?status=all").catch(() => ({ items: [] })),
      apiGet("/api/assistant/memories/stats").catch(() => null),
    ]);
    state.assistantItems = assistant.items || [];
    state.waitingItems = waiting.items || [];
    state.memoryItems = memory.items || [];
    state.memoryStats = memoryStats;
    state.notes.rail = "";
    const selected = currentWaiting();
    if (state.selection.type === "waiting" && selected && selected.task_id) {
      try {
        state.taskRecords[selected.task_id] = await apiGet(`/api/task?task_id=${encodeURIComponent(selected.task_id)}`);
        delete state.taskErrors[selected.task_id];
      } catch (error) {
        state.taskErrors[selected.task_id] = offlineMessage(error);
      }
    }
  } catch (error) {
    state.notes.rail = offlineMessage(error);
    if (!state.token) {
      state.assistantItems = [];
      state.waitingItems = [];
      state.memoryItems = [];
      state.memoryStats = null;
    }
  } finally {
    state.loadingRail = false;
  }
  render();
}

function startPoll() {
  stopPoll();
  if (!state.token) return;
  state.poll = window.setInterval(() => {
    if (!document.hidden) loadRail();
  }, 4000);
}

function stopPoll() {
  if (state.poll) window.clearInterval(state.poll);
  state.poll = 0;
}

async function logout() {
  try {
    await apiSend("/api/logout", {});
  } catch (_error) {
    // 本地仍然清理；服务端会话可能已失效。
  }
  clearSession();
  state.token = "";
  state.user = "";
  state.role = "";
  state.permissions = null;
  state.assistantItems = [];
  state.waitingItems = [];
  state.memoryItems = [];
  state.memoryStats = null;
  resetThreadView();
  state.notes.login = "";
  state.notes.rail = "";
  stopPoll();
  const password = document.getElementById("login-password");
  if (password) password.value = "";
  render();
  const user = document.getElementById("login-user");
  if (user) user.focus();
}

function bindChrome() {
  document.querySelectorAll(".tab").forEach((button) => {
    button.addEventListener("click", () => {
      state.view = button.dataset.view;
      if (state.view === "tokens" && isAdmin()) loadTokens();
      else render();
    });
  });
  document.getElementById("new-chat").addEventListener("click", () => openDraft());
  document.getElementById("login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    state.notes.login = "";
    showLoginError("");
    try {
      const body = await apiSend("/api/login", {
        username: document.getElementById("login-user").value,
        password: document.getElementById("login-password").value,
      });
      const nextUser = body.user_id;
      if (nextUser !== state.user) resetThreadView();
      state.token = body.token;
      state.user = nextUser;
      state.role = body.role || "user";
      state.permissions = {
        role: state.role,
        capabilities: Array.isArray(body.capabilities) ? body.capabilities : [],
        tools: Array.isArray(body.tools) ? body.tools : [],
      };
      state.threads = loadThreads(nextUser);
      setSession(body.token, body.user_id, state.role);
      state.notes.login = "";
      await loadRail();
      startPoll();
    } catch (error) {
      showLoginError(offlineMessage(error));
    }
  });
  document.getElementById("logout").addEventListener("click", logout);
  document.getElementById("refresh-rail").addEventListener("click", () => loadRail());
  setUnauthorizedHandler(() => {
    state.token = "";
    state.user = "";
    state.role = "";
    state.memoryItems = [];
    state.memoryStats = null;
    state.notes.login = "";
    stopPoll();
  });
}

async function boot() {
  bindChrome();
  readHash();
  if (state.selection.type === "draft" && !state.activeThread) {
    state.activeThread = { taskId: null, sessionId: null, key: uid(), messages: [], view: null };
  }
  render();
  state.online = await checkHealth();
  if (state.token) {
    try {
      const me = await apiGet("/api/me");
      state.user = me.user_id;
      state.role = me.role || "user";
      state.permissions = {
        role: state.role,
        capabilities: Array.isArray(me.capabilities) ? me.capabilities : [],
        tools: Array.isArray(me.tools) ? me.tools : [],
      };
      setSession(state.token, state.user, state.role);
    } catch (_error) {
      state.token = "";
      state.user = "";
      state.role = "";
      state.permissions = null;
    }
  }
  render();
  if (state.token) {
    await loadRail();
    startPoll();
  }
}

boot();
