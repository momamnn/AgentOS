"""单独启动助手队列 worker。HTTP 只入队，worker 负责跑计划和恢复。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from purchase_os.runtime.assistant_worker import main  # noqa: E402


if __name__ == "__main__":
    main()
