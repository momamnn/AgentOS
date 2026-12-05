/** 界面接口。令牌只放在本次浏览器会话里。 */

const apiBase = location.port === "8780" ? "" : "http://127.0.0.1:8780";

let token = sessionStorage.getItem("purchase-os-token") || "";
let onUnauthorized = () => {};

export function setUnauthorizedHandler(handler) {
  onUnauthorized = handler;
}

export function setSession(nextToken, userId, role) {
  token = nextToken || "";
  if (!token) {
    sessionStorage.removeItem("purchase-os-token");
    sessionStorage.removeItem("purchase-os-user");
    sessionStorage.removeItem("purchase-os-role");
    return;
  }
  sessionStorage.setItem("purchase-os-token", token);
  sessionStorage.setItem("purchase-os-user", userId || "");
  sessionStorage.setItem("purchase-os-role", role || "user");
}

export function clearSession() {
  token = "";
  sessionStorage.removeItem("purchase-os-token");
  sessionStorage.removeItem("purchase-os-user");
  sessionStorage.removeItem("purchase-os-role");
}

function authHeaders() {
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function readApi(response) {
  let body = {};
  try {
    body = await response.json();
  } catch (_error) {
    body = {};
  }
  if (response.status === 401) {
    clearSession();
    onUnauthorized();
  }
  if (!response.ok) {
    throw new Error(body.error || "请求失败");
  }
  return body;
}

export async function apiGet(path) {
  return readApi(await fetch(apiBase + path, { headers: authHeaders() }));
}

export async function apiSend(path, payload, headers) {
  const response = await fetch(apiBase + path, {
    method: "POST",
    headers: Object.assign({ "Content-Type": "application/json" }, authHeaders(), headers || {}),
    body: JSON.stringify(payload || {}),
  });
  return readApi(response);
}

export async function checkHealth() {
  try {
    const response = await fetch(apiBase + "/api/health");
    return response.ok;
  } catch (_error) {
    return false;
  }
}

export function offlineMessage(error) {
  if (error && error.message === "Failed to fetch") {
    return "连不上界面接口 http://127.0.0.1:8780。请先运行 python backend/api/server.py";
  }
  const message = error && error.message ? String(error.message) : "请求失败";
  if (message.includes("无权调用") || message.includes("permission_denied")) {
    return `当前账号没有这个工具权限：${message}`;
  }
  if (message.includes("审批上下文") || message.includes("approval_missing")) {
    return `该操作缺少审批上下文：${message}`;
  }
  return message;
}

export function operationId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return String(Date.now());
}
