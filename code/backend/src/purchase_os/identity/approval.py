"""审批令牌的签发、校验和一次性消费。

令牌绑定 approval_id、patch_id、tenant_id 和过期时间，并用共享密钥签名。
宿主签发，MCP 服务端校验；两边必须使用同一个 PURCHASE_OS_APPROVAL_SECRET。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from uuid import uuid4

from purchase_os.settings import settings


@dataclass(frozen=True, slots=True)
class ApprovalClaims:
    approval_id: str
    patch_id: str
    tenant_id: str
    expires_at: int
    token_id: str


def _secret() -> bytes:
    return str(settings().approval.secret or "").encode("utf-8")


def _signature(payload: str) -> str:
    return hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def _payload(
    approval_id: str,
    patch_id: str,
    tenant_id: str,
    expires_at: int,
    token_id: str,
) -> str:
    return json.dumps(
        [
            str(approval_id),
            str(patch_id),
            str(tenant_id),
            int(expires_at),
            str(token_id),
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def issue_approval_token(
    approval_id: str,
    patch_id: str,
    tenant_id: str,
    *,
    ttl_seconds: int | None = None,
) -> str:
    """签发一个有期限、可一次性消费的审批令牌。"""
    if not approval_id or not patch_id:
        raise ValueError("审批令牌需要 approval_id 和 patch_id")
    ttl = int(ttl_seconds if ttl_seconds is not None else settings().approval.ttl_seconds)
    expires_at = int(time.time()) + max(ttl, 1)
    token_id = uuid4().hex
    payload = _payload(approval_id, patch_id, tenant_id, expires_at, token_id)
    return f"v2:{expires_at}:{token_id}:{_signature(payload)}"


def decode_approval_token(
    token: str,
    approval_id: str,
    patch_id: str,
    tenant_id: str,
) -> ApprovalClaims | None:
    """校验签名、绑定字段和过期时间；未知格式一律拒绝。"""
    parts = str(token or "").split(":")
    if len(parts) != 4 or parts[0] != "v2":
        return None
    try:
        expires_at = int(parts[1])
    except ValueError:
        return None
    if expires_at < int(time.time()):
        return None
    token_id = parts[2]
    if not token_id:
        return None
    payload = _payload(approval_id, patch_id, tenant_id, expires_at, token_id)
    if not hmac.compare_digest(parts[3], _signature(payload)):
        return None
    return ApprovalClaims(
        approval_id=str(approval_id),
        patch_id=str(patch_id),
        tenant_id=str(tenant_id),
        expires_at=expires_at,
        token_id=token_id,
    )


def verify_approval_token(
    token: str,
    approval_id: str,
    patch_id: str,
    tenant_id: str,
) -> bool:
    return decode_approval_token(token, approval_id, patch_id, tenant_id) is not None
