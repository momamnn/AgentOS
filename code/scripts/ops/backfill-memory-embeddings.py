"""后台补算长期记忆 embedding。

用法：
    python scripts/ops/backfill-memory-embeddings.py --limit 200
    python scripts/ops/backfill-memory-embeddings.py --limit 200 --force

可放到计划任务中定期执行；默认只补模型不一致或缺失的记录。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from purchase_os.persistence.assistant_memory_store import AssistantMemoryStore  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="补算助手长期记忆 embedding")
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    count = AssistantMemoryStore().backfill_embeddings(
        max(1, min(args.limit, 500)),
        force=args.force,
    )
    print(f"backfilled={count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
