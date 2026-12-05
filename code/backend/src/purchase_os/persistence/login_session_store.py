"""持久化登录 Session：哈希 token、TTL、轮换和撤销。"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from time import time
from typing import Any
from uuid import uuid4

from purchase_os.settings import settings


def _hash_token(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


class LoginSessionStore:
    """SQLite 登录会话。多个 API 进程共享同一个库。"""

    def __init__(self, path: Path | None = None, ttl_seconds: int | None = None) -> None:
        found = settings()
        self.path = Path(path or found.data.login_db or found.data.dir / "login_sessions.sqlite3")
        self.ttl_seconds = int(ttl_seconds or found.session.ttl_seconds)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS login_sessions (
                session_id TEXT PRIMARY KEY,
                token_hash TEXT NOT NULL UNIQUE,
                user_id TEXT NOT NULL,
                created_at REAL NOT NULL,
                last_seen_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                revoked_at REAL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_login_sessions_expires "
            "ON login_sessions(expires_at)"
        )
        return connection

    @contextmanager
    def _session(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _cleanup(self, connection: sqlite3.Connection, now: float) -> None:
        connection.execute(
            "DELETE FROM login_sessions WHERE expires_at < ? "
            "OR (revoked_at IS NOT NULL AND revoked_at < ?)",
            (now - 86400, now - 86400),
        )

    def create(self, user_id: str) -> tuple[str, dict[str, Any]]:
        token = secrets.token_urlsafe(32)
        session_id = f"login_{uuid4().hex[:12]}"
        now = time()
        with self._session() as connection:
            self._cleanup(connection, now)
            connection.execute(
                """
                INSERT INTO login_sessions (
                    session_id, token_hash, user_id, created_at,
                    last_seen_at, expires_at, revoked_at
                ) VALUES (?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    session_id,
                    _hash_token(token),
                    str(user_id),
                    now,
                    now,
                    now + self.ttl_seconds,
                ),
            )
        return token, {
            "session_id": session_id,
            "user_id": str(user_id),
            "created_at": now,
            "last_seen_at": now,
            "expires_at": now + self.ttl_seconds,
        }

    def validate(self, token: str, *, extend: bool = True) -> dict[str, Any] | None:
        if not token:
            return None
        now = time()
        with self._session() as connection:
            row = connection.execute(
                "SELECT * FROM login_sessions WHERE token_hash = ?",
                (_hash_token(token),),
            ).fetchone()
            if row is None:
                return None
            if row["revoked_at"] is not None or float(row["expires_at"]) < now:
                return None
            expires = max(float(row["expires_at"]), now + self.ttl_seconds) if extend else float(row["expires_at"])
            if extend:
                connection.execute(
                    "UPDATE login_sessions SET last_seen_at = ?, expires_at = ? "
                    "WHERE session_id = ? AND revoked_at IS NULL",
                    (now, expires, row["session_id"]),
                )
            return {
                "session_id": row["session_id"],
                "user_id": row["user_id"],
                "created_at": float(row["created_at"]),
                "last_seen_at": now if extend else float(row["last_seen_at"]),
                "expires_at": expires,
            }

    def rotate(self, token: str) -> tuple[str, dict[str, Any]] | None:
        current = self.validate(token)
        if current is None:
            return None
        new_token = secrets.token_urlsafe(32)
        now = time()
        with self._session() as connection:
            cursor = connection.execute(
                """
                UPDATE login_sessions
                SET token_hash = ?, last_seen_at = ?, expires_at = ?
                WHERE session_id = ? AND token_hash = ? AND revoked_at IS NULL
                """,
                (
                    _hash_token(new_token),
                    now,
                    now + self.ttl_seconds,
                    current["session_id"],
                    _hash_token(token),
                ),
            )
            if cursor.rowcount != 1:
                return None
        current["last_seen_at"] = now
        current["expires_at"] = now + self.ttl_seconds
        return new_token, current

    def revoke(self, token: str) -> bool:
        if not token:
            return False
        with self._session() as connection:
            cursor = connection.execute(
                "UPDATE login_sessions SET revoked_at = ? "
                "WHERE token_hash = ? AND revoked_at IS NULL",
                (time(), _hash_token(token)),
            )
            return cursor.rowcount == 1

    def revoke_session(self, session_id: str) -> bool:
        with self._session() as connection:
            cursor = connection.execute(
                "UPDATE login_sessions SET revoked_at = ? "
                "WHERE session_id = ? AND revoked_at IS NULL",
                (time(), str(session_id)),
            )
            return cursor.rowcount == 1

    def list_active(self, limit: int = 100) -> list[dict[str, Any]]:
        now = time()
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT session_id, user_id, created_at, last_seen_at, expires_at
                FROM login_sessions
                WHERE revoked_at IS NULL AND expires_at >= ?
                ORDER BY last_seen_at DESC
                LIMIT ?
                """,
                (now, max(1, min(int(limit), 500))),
            ).fetchall()
        return [dict(row) for row in rows]
