"""审批令牌的一次性消费记录和管理审计。

宿主和 MCP 服务端共用同一个 SQLite 文件；claim 是原子插入，避免并发重放。
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from time import time
from typing import Any
from uuid import uuid4

from purchase_os.identity.approval import ApprovalClaims
from purchase_os.settings import settings


class ApprovalStore:
    """记录已领取、已消费的审批令牌。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or settings().data.approval_db

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS approval_tokens (
                token_id TEXT PRIMARY KEY,
                approval_id TEXT NOT NULL,
                patch_id TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                status TEXT NOT NULL,
                claimed_at REAL NOT NULL,
                consumed_at REAL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS approval_admin_audit (
                event_id TEXT PRIMARY KEY,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                resource TEXT NOT NULL,
                decision TEXT NOT NULL,
                detail TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        return connection

    @contextmanager
    def _session(self) -> Any:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def claim(self, claims: ApprovalClaims) -> bool:
        """原子领取；已领取、已消费或已撤销的令牌返回 False。"""
        with self._session() as connection:
            cutoff = time() - settings().approval.claim_ttl_seconds
            connection.execute(
                "DELETE FROM approval_tokens WHERE status = 'claimed' AND claimed_at < ?",
                (cutoff,),
            )
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO approval_tokens (
                    token_id, approval_id, patch_id, tenant_id,
                    expires_at, status, claimed_at
                ) VALUES (?, ?, ?, ?, ?, 'claimed', ?)
                """,
                (
                    claims.token_id,
                    claims.approval_id,
                    claims.patch_id,
                    claims.tenant_id,
                    claims.expires_at,
                    time(),
                ),
            )
            return cursor.rowcount == 1

    def release(self, token_id: str) -> None:
        """可重试失败后释放，允许同一令牌重试。"""
        with self._session() as connection:
            connection.execute(
                "DELETE FROM approval_tokens WHERE token_id = ? AND status = 'claimed'",
                (token_id,),
            )

    def consume(self, token_id: str) -> None:
        """写成功后消费，后续重放返回 False。"""
        with self._session() as connection:
            connection.execute(
                """
                UPDATE approval_tokens
                SET status = 'consumed', consumed_at = ?
                WHERE token_id = ? AND status = 'claimed'
                """,
                (time(), token_id),
            )

    def revoke(
        self,
        token_id: str,
        *,
        approval_id: str = "",
        patch_id: str = "",
        tenant_id: str = "",
        expires_at: int = 0,
    ) -> bool:
        """主动作废令牌；已消费的令牌不可撤销。"""
        with self._session() as connection:
            cursor = connection.execute(
                """
                INSERT INTO approval_tokens (
                    token_id, approval_id, patch_id, tenant_id,
                    expires_at, status, claimed_at
                ) VALUES (?, ?, ?, ?, ?, 'revoked', ?)
                ON CONFLICT(token_id) DO UPDATE SET status = 'revoked'
                WHERE approval_tokens.status != 'consumed'
                """,
                (
                    str(token_id),
                    str(approval_id),
                    str(patch_id),
                    str(tenant_id),
                    int(expires_at),
                    time(),
                ),
            )
            return cursor.rowcount == 1

    def recover_stale(self, older_than_seconds: float | None = None) -> int:
        """回收停留在 claimed 超过 TTL 的令牌，处理服务端崩溃。"""
        ttl = float(
            older_than_seconds
            if older_than_seconds is not None
            else settings().approval.claim_ttl_seconds
        )
        cutoff = time() - max(ttl, 1.0)
        with self._session() as connection:
            cursor = connection.execute(
                "DELETE FROM approval_tokens WHERE status = 'claimed' AND claimed_at < ?",
                (cutoff,),
            )
            return cursor.rowcount

    def list_tokens(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT token_id, approval_id, patch_id, tenant_id,
                       expires_at, status, claimed_at, consumed_at
                FROM approval_tokens
                ORDER BY claimed_at DESC
                LIMIT ?
                """,
                (max(int(limit), 1),),
            ).fetchall()
            return [dict(row) for row in rows]

    def tokens_for_approval(self, approval_id: str) -> list[dict[str, Any]]:
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT token_id, approval_id, patch_id, tenant_id,
                       expires_at, status, claimed_at, consumed_at
                FROM approval_tokens
                WHERE approval_id = ?
                ORDER BY claimed_at DESC
                """,
                (str(approval_id),),
            ).fetchall()
            return [dict(row) for row in rows]

    def stats(self, days: int = 7) -> dict[str, Any]:
        """按自然日汇总令牌状态和管理操作。"""
        window = max(int(days), 1)
        cutoff = time() - window * 86400
        tokens = self.list_tokens(100000)
        events = self.list_admin_events(100000)
        by_status = Counter(str(item.get("status") or "") for item in tokens)
        daily: dict[str, dict[str, Any]] = {}
        for offset in range(window - 1, -1, -1):
            day = date.fromtimestamp(time() - offset * 86400).isoformat()
            daily[day] = {
                "date": day,
                "claimed": 0,
                "consumed": 0,
                "revoked": 0,
                "admin": {},
            }

        def bucket(timestamp: Any) -> dict[str, Any] | None:
            try:
                stamp = float(timestamp or 0)
            except (TypeError, ValueError):
                return None
            if stamp < cutoff:
                return None
            key = datetime.fromtimestamp(stamp).date().isoformat()
            return daily.get(key)

        for item in tokens:
            claimed_row = bucket(item.get("claimed_at"))
            if claimed_row:
                claimed_row["claimed"] += 1
            if item.get("status") == "consumed":
                consumed_row = bucket(item.get("consumed_at"))
                if consumed_row:
                    consumed_row["consumed"] += 1
            if item.get("status") == "revoked":
                revoked_row = bucket(item.get("claimed_at"))
                if revoked_row:
                    revoked_row["revoked"] += 1
        for event in events:
            row = bucket(event.get("created_at"))
            if row:
                action = str(event.get("action") or "")
                row["admin"][action] = row["admin"].get(action, 0) + 1
        return {
            "window_days": window,
            "since": cutoff,
            "tokens": {
                "total": len(tokens),
                "by_status": dict(by_status),
            },
            "daily": list(daily.values()),
        }

    def record_admin_event(
        self,
        *,
        actor: str,
        action: str,
        resource: str,
        decision: str = "ok",
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """记录管理员对审批令牌的查看、撤销和回收。"""
        event = {
            "event_id": f"approval_admin_{uuid4().hex[:12]}",
            "actor": str(actor or ""),
            "action": str(action or ""),
            "resource": str(resource or ""),
            "decision": str(decision or "ok"),
            "detail": dict(detail or {}),
            "created_at": time(),
        }
        with self._session() as connection:
            connection.execute(
                """
                INSERT INTO approval_admin_audit (
                    event_id, actor, action, resource, decision, detail, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["event_id"],
                    event["actor"],
                    event["action"],
                    event["resource"],
                    event["decision"],
                    json.dumps(event["detail"], ensure_ascii=False),
                    event["created_at"],
                ),
            )
        return event

    def list_admin_events(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT event_id, actor, action, resource, decision, detail, created_at
                FROM approval_admin_audit
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (max(int(limit), 1),),
            ).fetchall()
            events: list[dict[str, Any]] = []
            for row in rows:
                event = dict(row)
                try:
                    event["detail"] = json.loads(event.get("detail") or "{}")
                except ValueError:
                    event["detail"] = {}
                events.append(event)
            return events
