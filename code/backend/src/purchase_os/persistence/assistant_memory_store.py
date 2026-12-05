"""长期记忆：用户偏好、跨会话引用、脱敏、过期和可选向量。"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import sqlite3
from collections import OrderedDict
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from threading import RLock
from time import sleep, time
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from purchase_os.settings import settings

logger = logging.getLogger(__name__)
_DIMENSION = 64
_TOKEN = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")
_CACHE_LOCK = RLock()
_CACHE_MAX = 256
_CACHE_TTL = 3600
_TTL_CACHE: OrderedDict[str, tuple[float, list[float]]] = OrderedDict()

_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_PHONE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_ID = re.compile(r"(?<!\d)(\d{6})\d{8}(\d{3}[0-9Xx])(?!\d)")
_CARD = re.compile(r"(?<!\d)(\d{4})\d{8,11}(\d{4})(?!\d)")
_SECRET = re.compile(r"\b(sk-[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._-]{8,})")


def redact_text(text: str) -> str:
    """对常见敏感信息做展示级脱敏。"""
    value = str(text or "")
    value = _EMAIL.sub("[邮箱已脱敏]", value)
    value = _PHONE.sub(r"\1****\2", value)
    value = _ID.sub(r"\1********\2", value)
    value = _CARD.sub(r"\1********\2", value)
    value = _SECRET.sub("[密钥已脱敏]", value)
    return value


def _normalize(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def _embed(text: str) -> list[float]:
    vector = [0.0] * _DIMENSION
    for token in _TOKEN.findall(_normalize(text)):
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = digest[0] % _DIMENSION
        sign = 1.0 if digest[1] % 2 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


def _normalize_vector(values: list[Any]) -> list[float]:
    vector = [float(value) for value in values]
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


def _external_embeddings(texts: list[str]) -> list[list[float]]:
    found = settings().assistant
    if not found.embedding_url:
        raise ValueError("embedding URL 未配置")
    payload = json.dumps(
        {"input": texts, "model": found.embedding_model},
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if found.embedding_api_key:
        headers["Authorization"] = f"Bearer {found.embedding_api_key}"
    retries = max(0, int(found.embedding_retries))
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            request = Request(
                found.embedding_url,
                data=payload,
                headers=headers,
                method="POST",
            )
            with urlopen(request, timeout=found.embedding_timeout_seconds) as response:
                body = json.loads(response.read().decode("utf-8"))
            if isinstance(body.get("data"), list):
                values = [item["embedding"] for item in body["data"]]
            else:
                values = [body["embedding"]]
            if len(values) != len(texts):
                raise ValueError("embedding 返回条数不匹配")
            return [_normalize_vector(value) for value in values]
        except (OSError, URLError, ValueError, KeyError, IndexError, TypeError) as error:
            last_error = error
            if attempt < retries:
                sleep(0.1 * (attempt + 1))
    raise ValueError(f"embedding 调用失败：{last_error}")


def _external_embedding(text: str) -> list[float]:
    return _external_embeddings([text])[0]


def _cache_key(text: str) -> str:
    found = settings().assistant
    digest = hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()
    return f"{found.embedding_url}|{found.embedding_model}|{digest}"


class AssistantMemoryStore:
    def __init__(self, path: Path | None = None) -> None:
        found = settings()
        self.path = Path(path or found.data.memory_db or found.data.dir / "assistant_memory.sqlite3")

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS assistant_memories (
                memory_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                topic TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'manual',
                text TEXT NOT NULL,
                normalized TEXT NOT NULL,
                source_session_id TEXT NOT NULL,
                source_task_id TEXT NOT NULL,
                metadata TEXT NOT NULL,
                embedding TEXT NOT NULL,
                embedding_model TEXT NOT NULL DEFAULT 'local-hash-64',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                last_used_at REAL,
                last_confirmed_at REAL,
                expires_at REAL,
                deleted_at REAL,
                review_status TEXT NOT NULL DEFAULT 'approved',
                reviewed_by TEXT NOT NULL DEFAULT '',
                reviewed_at REAL,
                confidence REAL NOT NULL DEFAULT 1.0,
                supersedes TEXT NOT NULL DEFAULT '[]',
                superseded_by TEXT NOT NULL DEFAULT '',
                visibility TEXT NOT NULL DEFAULT 'private',
                shared_tenants TEXT NOT NULL DEFAULT '[]',
                active INTEGER NOT NULL DEFAULT 1,
                UNIQUE(user_id, tenant_id, kind, normalized)
            )
            """
        )
        self._migrate(connection)
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_assistant_memories_scope "
            "ON assistant_memories(user_id, tenant_id, active)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_assistant_memories_expires "
            "ON assistant_memories(expires_at)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS assistant_memory_audit (
                audit_id TEXT PRIMARY KEY,
                event TEXT NOT NULL,
                memory_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                actor TEXT NOT NULL,
                detail TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_memory_audit_user "
            "ON assistant_memory_audit(user_id, created_at)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS assistant_embedding_cache (
                cache_key TEXT PRIMARY KEY,
                embedding TEXT NOT NULL,
                model TEXT NOT NULL,
                updated_at REAL NOT NULL,
                expires_at REAL NOT NULL
            )
            """
        )
        return connection

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(assistant_memories)")
        }
        additions = {
            "expires_at": "REAL",
            "deleted_at": "REAL",
            "embedding_model": "TEXT NOT NULL DEFAULT 'local-hash-64'",
            "review_status": "TEXT NOT NULL DEFAULT 'approved'",
            "visibility": "TEXT NOT NULL DEFAULT 'private'",
            "shared_tenants": "TEXT NOT NULL DEFAULT '[]'",
            "topic": "TEXT NOT NULL DEFAULT ''",
            "source": "TEXT NOT NULL DEFAULT 'manual'",
            "last_used_at": "REAL",
            "last_confirmed_at": "REAL",
            "reviewed_by": "TEXT NOT NULL DEFAULT ''",
            "reviewed_at": "REAL",
            "confidence": "REAL NOT NULL DEFAULT 1.0",
            "supersedes": "TEXT NOT NULL DEFAULT '[]'",
            "superseded_by": "TEXT NOT NULL DEFAULT ''",
        }
        for name, kind in additions.items():
            if name not in columns:
                connection.execute(
                    f"ALTER TABLE assistant_memories ADD COLUMN {name} {kind}"
                )

    @contextmanager
    def _session(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _cache_read(self, keys: list[str]) -> dict[str, list[float]]:
        if not keys:
            return {}
        found: dict[str, list[float]] = {}
        now = time()
        with self._session() as connection:
            connection.execute(
                "DELETE FROM assistant_embedding_cache WHERE expires_at < ?",
                (now,),
            )
            for key in keys:
                row = connection.execute(
                    "SELECT embedding FROM assistant_embedding_cache WHERE cache_key = ?",
                    (key,),
                ).fetchone()
                if row:
                    found[key] = json.loads(row["embedding"])
        return found

    def _cache_write(self, entries: list[tuple[str, list[float]]]) -> None:
        if not entries:
            return
        now = time()
        with self._session() as connection:
            for key, vector in entries:
                connection.execute(
                    "INSERT OR REPLACE INTO assistant_embedding_cache "
                    "(cache_key, embedding, model, updated_at, expires_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        key,
                        json.dumps(vector),
                        settings().assistant.embedding_model
                        if settings().assistant.embedding_url
                        else "local-hash-64",
                        now,
                        now + 86400,
                    ),
                )

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """批量 embedding：跨进程 SQLite 缓存 + 外部批量 + 本地回退。"""
        found = settings().assistant
        values = [str(text or "") for text in texts]
        results: list[list[float] | None] = [None] * len(values)
        keys = [_cache_key(text) for text in values]
        missing: list[tuple[int, str, str]] = []
        now = time()
        with _CACHE_LOCK:
            for index, (text, key) in enumerate(zip(values, keys)):
                cached = _TTL_CACHE.get(key)
                if cached and now - cached[0] < _CACHE_TTL:
                    results[index] = cached[1]
                    _TTL_CACHE.move_to_end(key)
                else:
                    missing.append((index, text, key))
        if missing:
            persisted = self._cache_read([item[2] for item in missing])
            if persisted:
                still_missing: list[tuple[int, str, str]] = []
                with _CACHE_LOCK:
                    for entry in missing:
                        index, _text, key = entry
                        if key in persisted:
                            results[index] = persisted[key]
                            _TTL_CACHE[key] = (now, persisted[key])
                        else:
                            still_missing.append(entry)
                    while len(_TTL_CACHE) > _CACHE_MAX:
                        _TTL_CACHE.popitem(last=False)
                missing = still_missing
        if missing:
            vectors: list[list[float]] = []
            batch_size = max(1, int(found.embedding_batch_size))
            if found.embedding_url:
                for start in range(0, len(missing), batch_size):
                    chunk = missing[start : start + batch_size]
                    try:
                        vectors.extend(
                            _external_embeddings([item[1] for item in chunk])
                        )
                    except (OSError, URLError, ValueError, KeyError, IndexError, TypeError) as error:
                        logger.warning("外部 embedding 不可用，回退本地哈希：%s", error)
                        vectors.extend(_embed(item[1]) for item in chunk)
            else:
                vectors = [_embed(item[1]) for item in missing]
            cache_entries: list[tuple[str, list[float]]] = []
            with _CACHE_LOCK:
                for (index, _text, key), vector in zip(missing, vectors):
                    results[index] = vector
                    cache_entries.append((key, vector))
                    _TTL_CACHE[key] = (now, vector)
                    _TTL_CACHE.move_to_end(key)
                while len(_TTL_CACHE) > _CACHE_MAX:
                    _TTL_CACHE.popitem(last=False)
            self._cache_write(cache_entries)
        return [vector or [] for vector in results]

    def backfill_embeddings(self, limit: int = 100, *, force: bool = False) -> int:
        """后台补算缺失或旧模型的 embedding。"""
        found = settings().assistant
        target_model = found.embedding_model if found.embedding_url else "local-hash-64"
        with self._session() as connection:
            rows = connection.execute(
                "SELECT memory_id, text, embedding, embedding_model FROM assistant_memories "
                "WHERE active = 1 ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(int(limit), 500)),),
            ).fetchall()
            pending = [
                row for row in rows
                if force
                or row["embedding_model"] != target_model
                or not row["embedding"]
                or row["embedding"] == "[]"
            ]
            if not pending:
                return 0
            vectors = self.embed_texts([row["text"] for row in pending])
            for row, vector in zip(pending, vectors):
                connection.execute(
                    "UPDATE assistant_memories SET embedding = ?, embedding_model = ? "
                    "WHERE memory_id = ?",
                    (json.dumps(vector), target_model, row["memory_id"]),
                )
        return len(pending)

    def _embedding(self, text: str) -> tuple[list[float], str]:
        found = settings().assistant
        return self.embed_texts([text])[0], (
            found.embedding_model if found.embedding_url else "local-hash-64"
        )

    @staticmethod
    def _audit(
        connection: sqlite3.Connection,
        *,
        event: str,
        memory_id: str,
        user_id: str,
        tenant_id: str,
        actor: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO assistant_memory_audit (
                audit_id, event, memory_id, user_id, tenant_id,
                actor, detail, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"audit_{uuid4().hex[:12]}",
                event,
                memory_id,
                user_id,
                tenant_id,
                actor,
                json.dumps(detail or {}, ensure_ascii=False),
                time(),
            ),
        )

    def _expire(self, connection: sqlite3.Connection, now: float) -> None:
        rows = connection.execute(
            "SELECT memory_id, user_id, tenant_id FROM assistant_memories "
            "WHERE active = 1 AND expires_at IS NOT NULL AND expires_at < ?",
            (now,),
        ).fetchall()
        for row in rows:
            connection.execute(
                "UPDATE assistant_memories SET active = 0, deleted_at = ? "
                "WHERE memory_id = ?",
                (now, row["memory_id"]),
            )
            self._audit(
                connection,
                event="expired",
                memory_id=row["memory_id"],
                user_id=row["user_id"],
                tenant_id=row["tenant_id"],
                actor="system",
                detail={"reason": "ttl"},
            )

    def remember(
        self,
        *,
        user_id: str,
        tenant_id: str,
        text: str,
        kind: str = "note",
        topic: str = "",
        source: str = "manual",
        confidence: float = 1.0,
        source_session_id: str = "",
        source_task_id: str = "",
        metadata: dict[str, Any] | None = None,
        ttl_days: int | None = None,
        review_status: str = "approved",
        visibility: str = "private",
        shared_tenants: list[str] | None = None,
        embedding: list[float] | None = None,
        embedding_model: str | None = None,
    ) -> dict[str, Any]:
        raw = " ".join(str(text or "").split())
        if not raw:
            raise ValueError("记忆内容不能为空")
        value = redact_text(raw)
        if len(value) > 4000:
            raise ValueError("记忆内容过长")
        now = time()
        days = int(settings().assistant.memory_ttl_days if ttl_days is None else ttl_days)
        expires_at = now + days * 86400 if days > 0 else None
        memory_id = f"mem_{uuid4().hex[:12]}"
        normalized = _normalize(value)
        shared = [str(item) for item in (shared_tenants or []) if str(item).strip()]
        topic = str(topic or "").strip()[:80]
        if source not in {"manual", "auto"}:
            raise ValueError("source 只能是 manual 或 auto")
        confidence = max(0.0, min(float(confidence), 1.0))
        if visibility not in {"private", "shared"}:
            raise ValueError("visibility 只能是 private 或 shared")
        if visibility == "private":
            shared = []
        confirmed_at = now if review_status == "approved" else None
        reviewed_by = user_id if review_status == "approved" else ""
        reviewed_at = now if review_status == "approved" else None
        if embedding is None:
            embedding, embedding_model = self._embedding(value)
        else:
            embedding = _normalize_vector(embedding)
            embedding_model = embedding_model or (
                settings().assistant.embedding_model
                if settings().assistant.embedding_url
                else "local-hash-64"
            )
        with self._session() as connection:
            existing = connection.execute(
                "SELECT memory_id, review_status, last_confirmed_at, "
                "reviewed_by, reviewed_at FROM assistant_memories "
                "WHERE user_id = ? AND tenant_id = ? AND kind = ? AND normalized = ?",
                (user_id, tenant_id, kind, normalized),
            ).fetchone()
            if existing:
                memory_id = existing["memory_id"]
                if existing["review_status"] == "rejected" and review_status == "pending":
                    return {
                        "memory_id": memory_id,
                        "text": value,
                        "kind": kind,
                        "created_at": now,
                        "expires_at": expires_at,
                        "redacted": value != raw,
                        "review_status": "rejected",
                        "visibility": visibility,
                        "shared_tenants": shared,
                        "topic": topic,
                        "source": source,
                        "confidence": confidence,
                        "suppressed": True,
                    }
                if existing["review_status"] == "approved":
                    review_status = "approved"
                    confirmed_at = existing["last_confirmed_at"]
                    reviewed_by = existing["reviewed_by"]
                    reviewed_at = existing["reviewed_at"]
                connection.execute(
                    """
                    UPDATE assistant_memories SET text = ?, updated_at = ?,
                        expires_at = ?, active = 1, deleted_at = NULL,
                        embedding = ?, embedding_model = ?, review_status = ?,
                        visibility = ?, shared_tenants = ?, topic = ?, source = ?,
                        confidence = ?, last_confirmed_at = ?, reviewed_by = ?,
                        reviewed_at = ?, superseded_by = ''
                    WHERE memory_id = ?
                    """,
                    (
                        value,
                        now,
                        expires_at,
                        json.dumps(embedding),
                        embedding_model,
                        review_status,
                        visibility,
                        json.dumps(shared),
                        topic,
                        source,
                        confidence,
                        confirmed_at,
                        reviewed_by,
                        reviewed_at,
                        memory_id,
                    ),
                )
                event = "updated"
            else:
                connection.execute(
                    """
                    INSERT INTO assistant_memories (
                        memory_id, user_id, tenant_id, kind, topic, source,
                        text, normalized, source_session_id, source_task_id,
                        metadata, embedding, embedding_model, created_at,
                        updated_at, last_confirmed_at, expires_at, review_status,
                        reviewed_by, reviewed_at, confidence, visibility,
                        shared_tenants, active
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (
                        memory_id,
                        user_id,
                        tenant_id,
                        kind,
                        topic,
                        source,
                        value,
                        normalized,
                        source_session_id,
                        source_task_id,
                        json.dumps(metadata or {}, ensure_ascii=False),
                        json.dumps(embedding),
                        embedding_model,
                        now,
                        now,
                        confirmed_at,
                        expires_at,
                        review_status,
                        reviewed_by,
                        reviewed_at,
                        confidence,
                        visibility,
                        json.dumps(shared),
                    ),
                )
                event = "remembered"
            self._audit(
                connection,
                event=event,
                memory_id=memory_id,
                user_id=user_id,
                tenant_id=tenant_id,
                actor=user_id,
                detail={"kind": kind, "redacted": value != raw},
            )
            if review_status == "approved":
                self._supersede(
                    connection,
                    memory_id=memory_id,
                    user_id=user_id,
                    tenant_id=tenant_id,
                    kind=kind,
                    topic=topic,
                    now=now,
                    actor=user_id,
                )
        return {
            "memory_id": memory_id,
            "text": value,
            "kind": kind,
            "created_at": now,
            "expires_at": expires_at,
            "redacted": value != raw,
            "review_status": review_status,
            "visibility": visibility,
            "shared_tenants": shared,
            "topic": topic,
            "source": source,
            "confidence": confidence,
            "reviewed_by": reviewed_by,
            "reviewed_at": reviewed_at,
            "last_confirmed_at": confirmed_at,
        }

    def list_active(
        self,
        user_id: str,
        tenant_id: str,
        limit: int = 100,
        *,
        status: str = "approved",
    ) -> list[dict[str, Any]]:
        now = time()
        with self._session() as connection:
            self._expire(connection, now)
            rows = connection.execute(
                """
                SELECT memory_id, kind, topic, source, text,
                       source_session_id, source_task_id, metadata,
                       created_at, updated_at, expires_at, review_status,
                       reviewed_by, reviewed_at, confidence, last_confirmed_at,
                       last_used_at, supersedes, superseded_by,
                       visibility, shared_tenants
                FROM assistant_memories
                WHERE user_id = ? AND tenant_id = ? AND active = 1
                  AND (expires_at IS NULL OR expires_at >= ?)
                  AND (? = 'all' OR review_status = ?)
                ORDER BY updated_at DESC LIMIT ?
                """,
                (
                    user_id,
                    tenant_id,
                    now,
                    status,
                    status,
                    max(1, min(int(limit), 500)),
                ),
            ).fetchall()
        return [self._row(row) for row in rows]

    def delete(
        self,
        memory_id: str,
        user_id: str,
        tenant_id: str,
        *,
        actor: str = "",
    ) -> bool:
        now = time()
        with self._session() as connection:
            cursor = connection.execute(
                "UPDATE assistant_memories SET active = 0, deleted_at = ?, updated_at = ? "
                "WHERE memory_id = ? AND user_id = ? AND tenant_id = ? AND active = 1",
                (now, now, memory_id, user_id, tenant_id),
            )
            if cursor.rowcount == 1:
                self._audit(
                    connection,
                    event="deleted",
                    memory_id=memory_id,
                    user_id=user_id,
                    tenant_id=tenant_id,
                    actor=actor or user_id,
                    detail={},
                )
            return cursor.rowcount == 1

    @staticmethod
    def _supersede(
        connection: sqlite3.Connection,
        *,
        memory_id: str,
        user_id: str,
        tenant_id: str,
        kind: str,
        topic: str,
        now: float,
        actor: str,
    ) -> list[str]:
        if kind != "preference" or not topic:
            return []
        rows = connection.execute(
            "SELECT memory_id FROM assistant_memories "
            "WHERE user_id = ? AND tenant_id = ? AND kind = 'preference' "
            "AND topic = ? AND active = 1 AND review_status = 'approved' "
            "AND memory_id != ?",
            (user_id, tenant_id, topic, memory_id),
        ).fetchall()
        old_ids = [row["memory_id"] for row in rows]
        for old_id in old_ids:
            connection.execute(
                "UPDATE assistant_memories SET active = 0, superseded_by = ?, updated_at = ? "
                "WHERE memory_id = ?",
                (memory_id, now, old_id),
            )
            AssistantMemoryStore._audit(
                connection,
                event="superseded",
                memory_id=old_id,
                user_id=user_id,
                tenant_id=tenant_id,
                actor=actor,
                detail={"superseded_by": memory_id, "topic": topic},
            )
        if old_ids:
            connection.execute(
                "UPDATE assistant_memories SET supersedes = ? WHERE memory_id = ?",
                (json.dumps(old_ids), memory_id),
            )
        return old_ids

    def review(
        self,
        memory_id: str,
        user_id: str,
        tenant_id: str,
        *,
        approve: bool,
        actor: str = "",
    ) -> bool:
        now = time()
        status = "approved" if approve else "rejected"
        with self._session() as connection:
            row = connection.execute(
                "SELECT memory_id, kind, topic FROM assistant_memories "
                "WHERE memory_id = ? AND user_id = ? AND tenant_id = ? "
                "AND review_status = 'pending'",
                (memory_id, user_id, tenant_id),
            ).fetchone()
            if row is None:
                return False
            cursor = connection.execute(
                "UPDATE assistant_memories SET review_status = ?, "
                "active = ?, updated_at = ?, reviewed_by = ?, reviewed_at = ?, "
                "last_confirmed_at = ? "
                "WHERE memory_id = ? AND user_id = ? AND tenant_id = ? "
                "AND review_status = 'pending'",
                (
                    status,
                    1 if approve else 0,
                    now,
                    actor or user_id,
                    now,
                    now if approve else None,
                    memory_id,
                    user_id,
                    tenant_id,
                ),
            )
            if cursor.rowcount == 1:
                self._audit(
                    connection,
                    event="approved" if approve else "rejected",
                    memory_id=memory_id,
                    user_id=user_id,
                    tenant_id=tenant_id,
                    actor=actor or user_id,
                    detail={},
                )
                if approve:
                    self._supersede(
                        connection,
                        memory_id=memory_id,
                        user_id=user_id,
                        tenant_id=tenant_id,
                        kind=str(row["kind"]),
                        topic=str(row["topic"] or ""),
                        now=now,
                        actor=actor or user_id,
                    )
            return cursor.rowcount == 1

    def review_many(
        self,
        memory_ids: list[str],
        user_id: str,
        tenant_id: str,
        *,
        approve: bool,
        actor: str = "",
    ) -> int:
        ids = list(dict.fromkeys(str(item) for item in memory_ids if str(item).strip()))
        if not ids:
            return 0
        now = time()
        status = "approved" if approve else "rejected"
        reviewed = 0
        with self._session() as connection:
            for memory_id in ids:
                row = connection.execute(
                    "SELECT memory_id, kind, topic FROM assistant_memories "
                    "WHERE memory_id = ? AND user_id = ? AND tenant_id = ? "
                    "AND review_status = 'pending'",
                    (memory_id, user_id, tenant_id),
                ).fetchone()
                if row is None:
                    continue
                cursor = connection.execute(
                    "UPDATE assistant_memories SET review_status = ?, "
                    "active = ?, updated_at = ?, reviewed_by = ?, reviewed_at = ?, "
                    "last_confirmed_at = ? "
                    "WHERE memory_id = ? AND user_id = ? AND tenant_id = ? "
                    "AND review_status = 'pending'",
                    (
                        status,
                        1 if approve else 0,
                        now,
                        actor or user_id,
                        now,
                        now if approve else None,
                        memory_id,
                        user_id,
                        tenant_id,
                    ),
                )
                if cursor.rowcount != 1:
                    continue
                reviewed += 1
                self._audit(
                    connection,
                    event="approved" if approve else "rejected",
                    memory_id=memory_id,
                    user_id=user_id,
                    tenant_id=tenant_id,
                    actor=actor or user_id,
                    detail={"bulk": True},
                )
                if approve:
                    self._supersede(
                        connection,
                        memory_id=memory_id,
                        user_id=user_id,
                        tenant_id=tenant_id,
                        kind=str(row["kind"]),
                        topic=str(row["topic"] or ""),
                        now=now,
                        actor=actor or user_id,
                    )
        return reviewed

    def review_stats(self, user_id: str, tenant_id: str) -> dict[str, int]:
        today = date.today().isoformat()
        with self._session() as connection:
            rows = connection.execute(
                "SELECT review_status, COUNT(*) AS count FROM assistant_memories "
                "WHERE user_id = ? AND tenant_id = ? "
                "AND (active = 1 OR review_status = 'rejected') "
                "GROUP BY review_status",
                (user_id, tenant_id),
            ).fetchall()
            reviewed_today = connection.execute(
                "SELECT COUNT(*) AS count FROM assistant_memory_audit "
                "WHERE user_id = ? AND tenant_id = ? AND event IN ('approved', 'rejected') "
                "AND created_at >= ?",
                (user_id, tenant_id, time() - 86400),
            ).fetchone()
        counts = {row["review_status"]: int(row["count"]) for row in rows}
        return {
            "pending": counts.get("pending", 0),
            "approved": counts.get("approved", 0),
            "rejected": counts.get("rejected", 0),
            "total": sum(counts.values()),
            "reviewed_last_24h": int(reviewed_today["count"]),
            "day": today,
        }

    @staticmethod
    def _decay_factor(expires_at: float | None, now: float) -> float:
        if expires_at is None:
            return 1.0
        remaining_days = (float(expires_at) - now) / 86400
        if remaining_days <= 0:
            return 0.0
        decay_days = max(1, int(settings().assistant.memory_decay_days))
        if remaining_days >= decay_days:
            return 1.0
        return max(0.25, remaining_days / decay_days)

    def recall(
        self,
        query: str,
        *,
        user_id: str,
        tenant_id: str,
        limit: int = 5,
        vector: bool = False,
        min_score: float | None = None,
    ) -> list[dict[str, Any]]:
        query = str(query or "").strip()
        if not query:
            return []
        threshold = (
            float(settings().assistant.memory_min_score)
            if min_score is None
            else float(min_score)
        )
        now = time()
        with self._session() as connection:
            self._expire(connection, now)
            rows = connection.execute(
                "SELECT * FROM assistant_memories "
                "WHERE active = 1 AND review_status = 'approved' "
                "AND (expires_at IS NULL OR expires_at >= ?) "
                "AND ((user_id = ? AND tenant_id = ?) OR visibility = 'shared')",
                (now, user_id, tenant_id),
            ).fetchall()
        query_vector = self.embed_texts([query])[0] if vector else []
        query_tokens = set(_TOKEN.findall(_normalize(query)))
        scored: list[tuple[float, dict[str, Any]]] = []
        for row in rows:
            if row["user_id"] != user_id or row["tenant_id"] != tenant_id:
                shared = json.loads(row["shared_tenants"] or "[]")
                if row["visibility"] != "shared" or tenant_id not in shared:
                    continue
            tokens = set(_TOKEN.findall(row["normalized"]))
            overlap = len(query_tokens & tokens)
            score = float(overlap)
            if vector and query_vector:
                memory_vector = json.loads(row["embedding"])
                score += max(
                    0.0,
                    sum(a * b for a, b in zip(query_vector, memory_vector)),
                )
            score *= self._decay_factor(row["expires_at"], now)
            if score > 0 and score >= threshold:
                scored.append((score, self._row(row)))
        scored.sort(key=lambda item: item[0], reverse=True)
        selected = [item for _, item in scored[: max(1, min(int(limit), 20))]]
        if selected:
            with self._session() as connection:
                for item in selected:
                    connection.execute(
                        "UPDATE assistant_memories SET last_used_at = ? WHERE memory_id = ?",
                        (now, item["memory_id"]),
                    )
        return selected

    def audit_log(self, limit: int = 100, user_id: str | None = None) -> list[dict[str, Any]]:
        with self._session() as connection:
            if user_id:
                rows = connection.execute(
                    "SELECT * FROM assistant_memory_audit WHERE user_id = ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (user_id, max(1, min(int(limit), 500))),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM assistant_memory_audit ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(int(limit), 500)),),
                ).fetchall()
        return [
            {
                "audit_id": row["audit_id"],
                "event": row["event"],
                "memory_id": row["memory_id"],
                "user_id": row["user_id"],
                "tenant_id": row["tenant_id"],
                "actor": row["actor"],
                "detail": json.loads(row["detail"] or "{}"),
                "created_at": float(row["created_at"]),
            }
            for row in rows
        ]

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "memory_id": row["memory_id"],
            "kind": row["kind"],
            "text": row["text"],
            "source_session_id": row["source_session_id"],
            "source_task_id": row["source_task_id"],
            "metadata": json.loads(row["metadata"] or "{}"),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
            "expires_at": row["expires_at"],
            "review_status": row["review_status"],
            "visibility": row["visibility"],
            "shared_tenants": json.loads(row["shared_tenants"] or "[]"),
            "topic": row["topic"],
            "source": row["source"],
            "confidence": float(row["confidence"]),
            "last_confirmed_at": row["last_confirmed_at"],
            "reviewed_by": row["reviewed_by"],
            "reviewed_at": row["reviewed_at"],
            "last_used_at": row["last_used_at"],
            "supersedes": json.loads(row["supersedes"] or "[]"),
            "superseded_by": row["superseded_by"],
        }


def format_memories(memories: list[dict[str, Any]]) -> str:
    lines = []
    for memory in memories:
        source = memory.get("source_session_id") or memory.get("source_task_id") or ""
        suffix = f"（来源 {source}）" if source else ""
        lines.append(f"- [{memory.get('kind')}] {memory.get('text')}{suffix}")
    return "\n".join(lines)
