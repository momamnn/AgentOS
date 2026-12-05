"""助手路由的 409 冲突映射测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.api.routes.assistant import handle_assistant  # noqa: E402
from purchase_os.application.errors import TaskConflict  # noqa: E402


class _Handler:
    headers: dict[str, str] = {}

    def __init__(self) -> None:
        self.status = 0
        self.payload: dict = {}

    def _require_user(self) -> str:
        return "admin"

    def _read_json(self) -> dict:
        return {"text": "采购"}

    def _send(self, status: int, payload: dict) -> None:
        self.status = status
        self.payload = payload


class AssistantConflictTests(unittest.TestCase):
    def test_task_conflict_maps_to_409(self) -> None:
        handler = _Handler()
        with patch(
            "purchase_os.api.routes.assistant.start_assistant",
            new=AsyncMock(side_effect=TaskConflict("stale")),
        ):
            handle_assistant(handler, ("start", ""))
        self.assertEqual(handler.status, 409)
        self.assertIn("stale", handler.payload["error"])


if __name__ == "__main__":
    unittest.main()
