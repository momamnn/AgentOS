"""打印助手 ReAct 试点摘要。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from purchase_os.assistant.pilot import format_report, summarize_tasks  # noqa: E402
from purchase_os.persistence.assistant_store import AssistantStore  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="统计 ReAct grounding / reflection 试点数据")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()
    store = AssistantStore()
    stats = summarize_tasks(store.tasks.values())
    if args.json:
        print(json.dumps(stats, ensure_ascii=False, indent=2))
    else:
        print(format_report(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
