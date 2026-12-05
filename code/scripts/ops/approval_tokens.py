"""审批令牌运维：查看、撤销和回收 claimed 记录。

用法：
    python scripts/ops/approval_tokens.py list
    python scripts/ops/approval_tokens.py revoke <token_id>
    python scripts/ops/approval_tokens.py recover --older-than 300
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "backend" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from purchase_os.persistence.approval_store import ApprovalStore  # noqa: E402


def _store(path: str | None) -> ApprovalStore:
    return ApprovalStore(Path(path).expanduser() if path else None)


def main() -> int:
    parser = argparse.ArgumentParser(description="审批令牌运维")
    parser.add_argument("--db", default="", help="覆盖审批令牌 SQLite 路径")
    sub = parser.add_subparsers(dest="action", required=True)

    listed = sub.add_parser("list", help="查看令牌记录")
    listed.add_argument("--limit", type=int, default=100)

    revoked = sub.add_parser("revoke", help="主动作废一个未消费令牌")
    revoked.add_argument("token_id")

    recovered = sub.add_parser("recover", help="回收超时 claimed 令牌")
    recovered.add_argument("--older-than", type=float, default=None)

    args = parser.parse_args()
    store = _store(args.db)
    if args.action == "list":
        tokens = store.list_tokens(args.limit)
        store.record_admin_event(
            actor="cli",
            action="token.list",
            resource="approval_tokens",
            detail={"count": len(tokens)},
        )
        print(json.dumps(tokens, ensure_ascii=False, indent=2))
        return 0
    if args.action == "revoke":
        changed = store.revoke(args.token_id)
        store.record_admin_event(
            actor="cli",
            action="token.revoke",
            resource=args.token_id,
            decision="revoked" if changed else "not_changed",
            detail={"revoked": changed},
        )
        print(json.dumps({"token_id": args.token_id, "revoked": changed}, ensure_ascii=False))
        return 0 if changed else 1
    recovered_count = store.recover_stale(args.older_than)
    store.record_admin_event(
        actor="cli",
        action="token.recover",
        resource="approval_tokens",
        detail={"recovered": recovered_count, "older_than": args.older_than},
    )
    print(json.dumps({"recovered": recovered_count}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
