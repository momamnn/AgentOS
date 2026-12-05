"""界面路由。接口只收下任务或恢复结论，流程由常驻后台取队列执行。"""

from __future__ import annotations

import asyncio
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

SRC = Path(__file__).resolve().parents[2]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from purchase_os.application.approval_tokens import (
    approval_token_stats,
    list_approval_audit,
    list_approval_tokens,
    recover_approval_tokens,
    revoke_approval_token,
)
from purchase_os.application.approval_trace import build_approval_trace
from purchase_os.application.assistant import (
    list_assistant,
    list_material_suppliers,
    list_sessions,
    session_detail,
    task_detail,
)
from purchase_os.application.queries import list_waiting
from purchase_os.application.memory import (
    forget,
    list_memories,
    memory_audit,
    memory_stats,
    remember,
    review_memories,
    review_memory,
)
from purchase_os.application.metrics import conflict_alerts, conflict_snapshot
from purchase_os.application.sandbox import list_sandbox_audit
from purchase_os.application.tasks import task_view
from purchase_os.api.routes.assistant import handle_assistant, match_assistant
from purchase_os.api.routes.admin_tools import handle_admin_tools, match_admin_tools
from purchase_os.api.routes.common import cancel_task, query_value
from purchase_os.api.routes.purchase import (
    start_purchase,
    submit_evidence,
    submit_purchase_approval,
)
from purchase_os.api.routes.static import frontend_asset
from purchase_os.api.routes.work_order import start_work_order, submit_work_order_approval
from purchase_os.api.session import (
    list_login_sessions,
    login,
    logout_authorization,
    refresh_authorization,
    revoke_login_session,
    user_from_authorization,
)
from purchase_os import __version__
from purchase_os.application.auth import permission_view
from purchase_os.settings import effective_config, validate_settings


class InterfaceHandler(BaseHTTPRequestHandler):
    """界面使用的 JSON 接口。"""

    def do_OPTIONS(self) -> None:
        self._send(204, {})

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/me":
            user_id = self._require_user()
            if user_id is None:
                return
            self._send(
                200,
                {"user_id": user_id, **permission_view(user_id)},
            )
            return
        if parsed.path == "/api/health":
            self._send(200, {"status": "ok", "version": __version__})
            return
        if parsed.path == "/api/admin/metrics/task-conflicts":
            user_id = self._require_user()
            if user_id is None:
                return
            try:
                result = conflict_snapshot(user_id)
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            self._send(200, result)
            return
        if parsed.path == "/api/admin/metrics/task-conflicts/alerts":
            user_id = self._require_user()
            if user_id is None:
                return
            query = parse_qs(parsed.query)
            try:
                result = conflict_alerts(
                    user_id,
                    int(query_value(query, "limit") or "30"),
                )
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        if parsed.path == "/api/admin/memory/audit":
            user_id = self._require_user()
            if user_id is None:
                return
            query = parse_qs(parsed.query)
            try:
                result = memory_audit(
                    user_id,
                    int(query_value(query, "limit") or "100"),
                )
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        if parsed.path == "/api/admin/sessions":
            user_id = self._require_user()
            if user_id is None:
                return
            query = parse_qs(parsed.query)
            try:
                result = list_login_sessions(
                    user_id,
                    int(query_value(query, "limit") or "100"),
                )
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        if parsed.path == "/api/admin/sandbox/audit":
            user_id = self._require_user()
            if user_id is None:
                return
            query = parse_qs(parsed.query)
            try:
                limit = int(query_value(query, "limit") or "50")
                result = list_sandbox_audit(user_id, limit)
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        admin_tools = match_admin_tools(parsed.path)
        if admin_tools is not None:
            handle_admin_tools(self, admin_tools, method="GET")
            return
        if parsed.path.startswith("/api/admin/approvals/"):
            user_id = self._require_user()
            if user_id is None:
                return
            approval_id = unquote(parsed.path[len("/api/admin/approvals/") :]).strip("/")
            try:
                result = build_approval_trace(user_id, approval_id)
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            except KeyError as error:
                self._send(404, {"error": str(error)})
                return
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        if parsed.path == "/api/admin/approval-tokens/stats":
            user_id = self._require_user()
            if user_id is None:
                return
            query = parse_qs(parsed.query)
            try:
                days = int(query_value(query, "days") or "7")
                result = approval_token_stats(user_id, days)
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        if parsed.path == "/api/admin/approval-tokens/audit":
            user_id = self._require_user()
            if user_id is None:
                return
            query = parse_qs(parsed.query)
            try:
                limit = int(query_value(query, "limit") or "50")
                result = list_approval_audit(user_id, limit)
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        if parsed.path == "/api/admin/approval-tokens":
            user_id = self._require_user()
            if user_id is None:
                return
            query = parse_qs(parsed.query)
            try:
                limit = int(query_value(query, "limit") or "100")
                result = list_approval_tokens(user_id, limit)
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        if parsed.path == "/api/assistant/memories/stats":
            user_id = self._require_user()
            if user_id is None:
                return
            self._send(200, memory_stats(user_id))
            return
        if parsed.path == "/api/assistant/memories":
            user_id = self._require_user()
            if user_id is None:
                return
            query = parse_qs(parsed.query)
            try:
                result = list_memories(
                    user_id,
                    int(query_value(query, "limit") or "100"),
                    str(query_value(query, "status") or "all"),
                )
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        if parsed.path == "/api/assistant/sessions":
            user_id = self._require_user()
            if user_id is None:
                return
            self._send(200, list_sessions(user_id))
            return
        if parsed.path.startswith("/api/assistant/sessions/"):
            user_id = self._require_user()
            if user_id is None:
                return
            session_id = parsed.path[len("/api/assistant/sessions/") :].strip("/")
            try:
                self._send(200, session_detail(session_id, user_id))
            except ValueError as error:
                self._send(404, {"error": str(error)})
            return
        if parsed.path == "/api/assistant/tasks":
            user_id = self._require_user()
            if user_id is None:
                return
            self._send(200, list_assistant(user_id))
            return
        if parsed.path.startswith("/api/assistant/tasks/"):
            user_id = self._require_user()
            if user_id is None:
                return
            task_id = parsed.path[len("/api/assistant/tasks/") :]
            try:
                self._send(200, task_detail(task_id, user_id))
            except ValueError as error:
                self._send(404, {"error": str(error)})
            return
        if parsed.path == "/api/assistant/material-suppliers":
            user_id = self._require_user()
            if user_id is None:
                return
            try:
                result = asyncio.run(list_material_suppliers(user_id))
            except RuntimeError as error:
                self._send(503, {"error": str(error)})
                return
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        if parsed.path == "/api/task":
            user_id = self._require_user()
            if user_id is None:
                return
            task_id = query_value(parse_qs(parsed.query), "task_id")
            if not task_id:
                self._send(400, {"error": "需要 task_id"})
                return
            try:
                self._send(200, task_view(user_id, task_id))
            except (ValueError, KeyError) as error:
                self._send(404, {"error": str(error)})
            return
        if parsed.path == "/api/waiting":
            user_id = self._require_user()
            if user_id is None:
                return
            query = parse_qs(parsed.query)
            self._send(200, list_waiting(user_id, query_value(query, "tenant_id")))
            return
        asset = frontend_asset(parsed.path)
        if asset is None:
            self._send(404, {"error": "未知路径"})
            return
        path, media = asset
        self._send_bytes(200, media, path.read_bytes())

    def do_POST(self) -> None:
        routes = {
            "/api/purchase": start_purchase,
            "/api/purchase/evidence": submit_evidence,
            "/api/purchase/approval": submit_purchase_approval,
            "/api/purchase/cancel": cancel_task,
            "/api/work-order": start_work_order,
            "/api/work-order/approval": submit_work_order_approval,
            "/api/work-order/cancel": cancel_task,
        }
        path = urlparse(self.path).path
        if path == "/api/login":
            self._login()
            return
        if path == "/api/logout":
            try:
                logout_authorization(self.headers.get("Authorization"))
            except PermissionError as error:
                self._send(401, {"error": str(error)})
                return
            self._send(200, {"ok": True})
            return
        if path == "/api/session/refresh":
            try:
                token, user_id, role = refresh_authorization(
                    self.headers.get("Authorization")
                )
            except PermissionError as error:
                self._send(401, {"error": str(error)})
                return
            self._send(
                200,
                {
                    "token": token,
                    "user_id": user_id,
                    "role": role,
                    **permission_view(user_id),
                },
            )
            return
        if path.startswith("/api/admin/sessions/") and path.endswith("/revoke"):
            user_id = self._require_user()
            if user_id is None:
                return
            session_id = path[len("/api/admin/sessions/") : -len("/revoke")].strip("/")
            try:
                result = revoke_login_session(user_id, session_id)
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            except KeyError as error:
                self._send(404, {"error": str(error)})
                return
            self._send(200, result)
            return
        if path == "/api/assistant/memories/review":
            user_id = self._require_user()
            if user_id is None:
                return
            try:
                body = self._read_json()
                memory_ids = body.get("memory_ids") or []
                if not isinstance(memory_ids, list):
                    raise ValueError("memory_ids 必须是数组")
                result = review_memories(
                    user_id,
                    [str(item) for item in memory_ids],
                    bool(body.get("approve", True)),
                )
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        if path.startswith("/api/assistant/memories/") and path.endswith("/review"):
            user_id = self._require_user()
            if user_id is None:
                return
            memory_id = path[len("/api/assistant/memories/") : -len("/review")].strip("/")
            try:
                body = self._read_json()
                result = review_memory(
                    user_id,
                    memory_id,
                    bool(body.get("approve", True)),
                )
            except json.JSONDecodeError as error:
                self._send(400, {"error": str(error)})
                return
            except KeyError as error:
                self._send(404, {"error": str(error)})
                return
            self._send(200, result)
            return
        if path == "/api/assistant/memories":
            user_id = self._require_user()
            if user_id is None:
                return
            try:
                body = self._read_json()
                shared = body.get("shared_tenants") or []
                if not isinstance(shared, list):
                    raise ValueError("shared_tenants 必须是数组")
                result = remember(
                    user_id,
                    str(body.get("text") or ""),
                    kind=str(body.get("kind") or "note"),
                    topic=str(body.get("topic") or ""),
                    source_session_id=str(body.get("session_id") or ""),
                    source_task_id=str(body.get("task_id") or ""),
                    visibility=str(body.get("visibility") or "private"),
                    shared_tenants=[str(item) for item in shared],
                )
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                self._send(400, {"error": str(error)})
                return
            self._send(201, result)
            return
        if path.startswith("/api/assistant/memories/") and path.endswith("/delete"):
            user_id = self._require_user()
            if user_id is None:
                return
            memory_id = path[len("/api/assistant/memories/") : -len("/delete")].strip("/")
            try:
                result = forget(user_id, memory_id)
            except KeyError as error:
                self._send(404, {"error": str(error)})
                return
            self._send(200, result)
            return
        admin_tools = match_admin_tools(path)
        if admin_tools is not None:
            handle_admin_tools(self, admin_tools, method="POST")
            return
        assistant = match_assistant(path)
        if assistant is not None:
            self._assistant(assistant)
            return
        if path == "/api/admin/approval-tokens/recover":
            user_id = self._require_user()
            if user_id is None:
                return
            try:
                body = self._read_json()
                older_than = body.get("older_than")
                result = recover_approval_tokens(
                    user_id,
                    float(older_than) if older_than is not None else None,
                )
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        if path.startswith("/api/admin/approval-tokens/") and path.endswith("/revoke"):
            user_id = self._require_user()
            if user_id is None:
                return
            token_id = path[len("/api/admin/approval-tokens/") : -len("/revoke")].strip("/")
            try:
                result = revoke_approval_token(user_id, token_id)
            except PermissionError as error:
                self._send(403, {"error": str(error)})
                return
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            self._send(200, result)
            return
        handler = routes.get(path)
        if handler is None:
            self._send(404, {"error": "未知路径"})
            return
        user_id = self._require_user()
        if user_id is None:
            return
        try:
            result = asyncio.run(handler(self._read_json(), user_id))
        except KeyError as error:
            self._send(404, {"error": str(error)})
            return
        except PermissionError as error:
            self._send(403, {"error": str(error)})
            return
        except (RuntimeError, ValueError) as error:
            self._send(400, {"error": str(error)})
            return
        except json.JSONDecodeError:
            self._send(400, {"error": "请求体不是 JSON"})
            return
        self._send(_status_for(path), result)

    def log_message(self, format: str, *args: Any) -> None:
        """访问日志不写进标准错误，避免和业务输出混在一起。"""
        return

    def _require_user(self) -> str | None:
        try:
            return user_from_authorization(self.headers.get("Authorization"))
        except PermissionError as error:
            self._send(401, {"error": str(error)})
            return None

    def _login(self) -> None:
        try:
            body = self._read_json()
            token, user_id, _role = login(str(body.get("username") or ""), str(body.get("password") or ""))
        except json.JSONDecodeError:
            self._send(400, {"error": "请求体不是 JSON"})
            return
        except (ValueError, RuntimeError) as error:
            self._send(400, {"error": str(error)})
            return
        self._send(
            200,
            {"token": token, "user_id": user_id, **permission_view(user_id)},
        )

    def _assistant(self, matched: tuple[str, str]) -> None:
        if matched[0] in {"sessions", "session_detail"}:
            self._send(405, {"error": "会话列表和详情只支持 GET"})
            return
        handle_assistant(self, matched)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Authorization, Idempotency-Key, Resume-Operation-Id",
        )
        self.end_headers()
        if status != 204:
            self.wfile.write(raw)

    def _send_bytes(self, status: int, content_type: str, raw: bytes) -> None:
        """返回页面或静态文件。界面和接口仍是这一个进程。"""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)


def _status_for(path: str) -> int:
    """收下任务或恢复结论时先返回，不等待后台跑完。"""
    if path in {
        "/api/purchase",
        "/api/purchase/evidence",
        "/api/purchase/approval",
        "/api/purchase/cancel",
        "/api/work-order",
        "/api/work-order/approval",
        "/api/work-order/cancel",
    }:
        return 202
    return 200


def serve() -> None:
    """同时提供界面页和接口。MCP 与队列仍要单独启动。"""
    found = validate_settings()
    print(f"有效配置：{effective_config(found)}", flush=True)
    server = ThreadingHTTPServer((found.server.host, found.server.port), InterfaceHandler)
    print(f"界面监听 http://{found.server.host}:{found.server.port}/index.html", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    serve()
