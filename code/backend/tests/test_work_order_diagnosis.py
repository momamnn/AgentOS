"""工单诊断摘要：配置、模型调用、宿主回退和费用。"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.llm import usage  # noqa: E402
from purchase_os.work_orders.diagnosis import DiagnosisRoute, diagnose, load_route  # noqa: E402


def _evidence() -> list[dict]:
    return [
        {"source": "equipment_registry", "summary": "EQ-1001 档案"},
        {"source": "document_platform", "summary": "手册 v2026.04"},
    ]


class RouteTests(unittest.TestCase):
    def test_config_values_drive_the_route(self) -> None:
        route = load_route()
        self.assertEqual(route.task_type, "work_order_diagnosis")
        self.assertEqual(route.required_quality, "standard")
        self.assertEqual(route.data_sensitivity, "internal")
        self.assertFalse(route.allow_quality_degradation)
        self.assertGreater(route.budget_limit, 0)


class DiagnoseTests(unittest.TestCase):
    def test_missing_key_falls_back_to_host_summary(self) -> None:
        with patch("purchase_os.llm.call.api_key_available", return_value=False):
            record = asyncio.run(
                diagnose(
                    "spindle shutdown",
                    _evidence(),
                    tenant_id="hy-equipment",
                    task_id="task-1",
                    fallback="宿主摘要",
                )
            )
        self.assertFalse(record["called"])
        self.assertEqual(record["summary"], "宿主摘要")
        self.assertEqual(record["source"], "host")
        self.assertEqual(record["error_type"], "missing_api_key")
        self.assertIsNotNone(record["cost_tag"])
        self.assertFalse(record["cost_tag"]["called"])
        self.assertEqual(record["cost_tag"]["scenario"], "work_order_diagnosis")

    def test_model_summary_and_cost_are_recorded(self) -> None:
        async def _fake(**_kwargs):
            return {"summary": "主轴冷却风扇异常，建议现场确认"}, {
                "prompt_tokens": 100,
                "completion_tokens": 20,
            }

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "usage.sqlite3"
            with (
                patch.dict("os.environ", {"PURCHASE_OS_USAGE_DB": str(path)}),
                patch("purchase_os.llm.call.api_key_available", return_value=True),
                patch("purchase_os.llm.call.ensure_settings", lambda: None),
                patch("purchase_os.llm.call._call_once", _fake),
            ):
                record = asyncio.run(
                    diagnose(
                        "spindle shutdown",
                        _evidence(),
                        tenant_id="hy-equipment",
                        task_id="task-2",
                        fallback="宿主摘要",
                    )
                )
            rows = usage.fetch(path)
        self.assertTrue(record["called"])
        self.assertEqual(record["summary"], "主轴冷却风扇异常，建议现场确认")
        self.assertEqual(record["source"], "model")
        self.assertEqual(record["profile"], "profile-small-cost-guard-v1")
        self.assertEqual(record["actual_cost"], 0.0012)
        self.assertEqual(record["cost_tag"]["model_cost"], 0.0012)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["scenario"], "work_order_diagnosis")

    def test_model_error_keeps_host_summary(self) -> None:
        async def _boom(**_kwargs):
            raise RuntimeError("模型超时")

        with (
            patch("purchase_os.llm.call.api_key_available", return_value=True),
            patch("purchase_os.llm.call.ensure_settings", lambda: None),
            patch("purchase_os.llm.call._call_once", _boom),
        ):
            record = asyncio.run(
                diagnose(
                    "spindle shutdown",
                    _evidence(),
                    tenant_id="hy-equipment",
                    task_id="task-3",
                    fallback="宿主摘要",
                )
            )
        self.assertFalse(record["called"])
        self.assertEqual(record["summary"], "宿主摘要")
        self.assertEqual(record["error_type"], "RuntimeError")
        self.assertIsNotNone(record["cost_tag"])
        self.assertFalse(record["cost_tag"]["called"])

    def test_cache_hit_is_not_recorded_as_call(self) -> None:
        fake_call = AsyncMock(
            return_value=(
                {"summary": "缓存诊断"},
                {"cached": True, "attempts": 0, "actual_cost": 0.0},
            )
        )

        with (
            patch("purchase_os.llm.call.api_key_available", return_value=True),
            patch("purchase_os.llm.gateway.request_data", fake_call),
        ):
            record = asyncio.run(
                diagnose(
                    "spindle shutdown",
                    _evidence(),
                    tenant_id="hy-equipment",
                    task_id="task-cache",
                    fallback="宿主摘要",
                    live=True,
                )
            )

        self.assertFalse(record["called"])
        self.assertTrue(record["cached"])
        self.assertEqual(record["source"], "cache")
        self.assertEqual(record["summary"], "缓存诊断")
        self.assertEqual(record["actual_cost"], 0.0)
        self.assertEqual(record["cost_tag"]["called"], False)

    def test_blocked_route_does_not_call_provider(self) -> None:
        fake_call = AsyncMock()
        route = DiagnosisRoute(
            task_type="work_order_diagnosis",
            required_quality="standard",
            risk_level="low",
            data_sensitivity="internal",
            context_tokens=200000,
            budget_limit=10.0,
            allow_quality_degradation=False,
        )

        with (
            patch(
                "purchase_os.work_orders.diagnosis.load_route",
                return_value=route,
            ),
            patch("purchase_os.llm.gateway.request_data", fake_call),
        ):
            record = asyncio.run(
                diagnose(
                    "spindle shutdown",
                    _evidence(),
                    tenant_id="hy-equipment",
                    task_id="task-blocked",
                    fallback="宿主摘要",
                    live=False,
                )
            )

        fake_call.assert_not_awaited()
        self.assertEqual(record["route_status"], "blocked")
        self.assertFalse(record["called"])
        self.assertEqual(record["error_type"], "sensitivity_mismatch")
        self.assertEqual(record["cost_tag"]["called"], False)


if __name__ == "__main__":
    unittest.main()
