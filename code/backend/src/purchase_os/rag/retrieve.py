"""按权限标签和查询词筛选文稿切片，返回可引用的证据。"""

from __future__ import annotations

from typing import Any
from uuid import uuid4


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


def retrieve_allowed_chunks(
    chunks: list[dict[str, Any]],
    query: str,
    user_tags: list[str],
) -> list[dict[str, Any]]:
    """权限标签必须落在调用者标签内，正文还要包含查询词。"""
    allowed = set(user_tags)
    citations: list[dict[str, Any]] = []
    for chunk in chunks:
        if not set(chunk["permission_tags"]).issubset(allowed):
            continue
        if query.lower() not in chunk["text"].lower():
            continue
        citation: dict[str, Any] = {
            "evidence_id": _new_id("cite"),
            "source": "document_platform",
            "summary": chunk["text"][:120],
            "permission_tags": list(chunk["permission_tags"]),
            "uri": chunk["source_uri"],
        }
        for key in ("version", "section", "doc_type", "page"):
            value = chunk.get(key)
            if value not in (None, ""):
                citation[key] = value
        citations.append(citation)
    return citations
