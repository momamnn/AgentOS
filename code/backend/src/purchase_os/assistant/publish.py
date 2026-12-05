"""发布采购 JSON。同一份内容得到稳定摘要，供以后下载。"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def publish_intent(body: dict[str, Any]) -> dict[str, Any]:
    """记下种类、字节和摘要。不写采购队列。"""
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return {
        "kind": "purchase_intent",
        "body": body,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "byte_size": len(raw),
    }
