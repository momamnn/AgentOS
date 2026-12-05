"""助手抽取走网关：配置驱动的选档、按次计费、不可用时的追问。"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.llm import usage  # noqa: E402
from purchase_os.llm.adapter import load_adapter  # noqa: E402
from purchase_os.llm.router import RouteRequest  # noqa: E402
from purchase_os.assistant.model import LiveSlotModel  # noqa: E402
from purchase_os.assistant.provider import (  # noqa: E402
    AssistantModelGateway,
    ModelUnavailable,
    load_assistant_route,
)


def _gateway(**kwargs) -> AssistantModelGateway:
    return AssistantModelGateway(adapter=load_adapter(), live=True, **kwargs)


def _route(gateway: AssistantModelGateway, text: str = "你好") -> dict:
    gateway.bind(tenant_id="hy-equipment", task_id="task-gw")

    async def _run() -> dict:
        return await LiveSlotModel(gateway=gateway).route(text)

    return asyncio.run(_run())


class AssistantRouteConfigTests(unittest.TestCase):
    def test_config_values_drive_the_route(self) -> None:
        route = load_assistant_route()
        self.assertEqual(route.task_type, "assistant_slot_extraction")
        self.assertEqual(route.required_quality, "high")
        self.assertEqual(route.data_sensitivity, "confidential")
        self.assertFalse(route.allow_quality_degradation)
        self.assertGreater(route.budget_limit, 0)
        self.assertGreater(route.context_tokens, 0)

    def test_invalid_quality_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "assistant_route.yaml"
            path.write_text(
                "task_type: assistant_slot_extraction\n"
                "required_quality: ultra\n"
                "risk_level: medium\n"
                "data_sensitivity: internal\n"
                "context_tokens: 100\n"
                "budget_limit: 1.0\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "required_quality"):
                load_assistant_route(path)

    def test_unknown_quality_in_request_is_rejected(self) -> None:
        adapter = load_adapter()
        with self.assertRaisesRegex(ValueError, "未知质量档"):
            adapter.route(
                RouteRequest(
                    task_type="assistant_slot_extraction",
                    risk_level="medium",
                    data_sensitivity="confidential",
                    context_tokens=1000,
                    budget_limit=1.0,
                    required_quality="ultra",
                )
            )


class AssistantRoutingTests(unittest.TestCase):
    """机密数据只有 private 档能承接；预算不够时停下来问，不降级。"""

    def test_confidential_data_selects_private_reviewer(self) -> None:
        with patch("purchase_os.llm.call.api_key_available", return_value=True):
            profile, decision = _gateway().decide()
        self.assertEqual(profile.name, "profile-private-reviewer-v1")
        self.assertEqual(decision.status, "allowed")
        self.assertEqual(decision.required_quality, "high")
        self.assertEqual(decision.estimated_cost, 0.4)

    def test_missing_key_blocks_before_routing(self) -> None:
        with patch("purchase_os.llm.call.api_key_available", return_value=False):
            with self.assertRaises(ModelUnavailable) as caught:
                _gateway().decide()
        self.assertEqual(caught.exception.reason, "missing_api_key")

    def test_low_budget_does_not_degrade(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "assistant_route.yaml"
            path.write_text(
                "task_type: assistant_slot_extraction\n"
                "required_quality: high\n"
                "risk_level: medium\n"
                "data_sensitivity: confidential\n"
                "context_tokens: 2000\n"
                "budget_limit: 0.1\n"
                "allow_quality_degradation: false\n",
                encoding="utf-8",
            )
            with patch("purchase_os.llm.call.api_key_available", return_value=True):
                with self.assertRaises(ModelUnavailable) as caught:
                    _gateway(route_path=path).decide()
        self.assertEqual(caught.exception.reason, "approval_required")


class AssistantCallTests(unittest.TestCase):
    def setUp(self) -> None:
        from purchase_os.llm import ops

        ops.clear_cache()

    def test_successful_turn_is_recorded_in_usage(self) -> None:
        async def _fake(**_kwargs):
            return {"kind": "chat", "reply": "你好，我在。", "slot_updates": {}}, {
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
                result = _route(_gateway())
            rows = usage.fetch(path)
        self.assertEqual(result["kind"], "chat")
        self.assertEqual(result["reply"], "你好，我在。")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["model_alias"], "private-reviewer")
        self.assertEqual(rows[0]["model_profile"], "profile-private-reviewer-v1")
        self.assertEqual(rows[0]["scenario"], "assistant_slot_extraction")
        self.assertEqual(rows[0]["tenant_id"], "hy-equipment")
        self.assertEqual(rows[0]["task_id"], "task-gw")
        self.assertEqual(rows[0]["route_status"], "allowed")
        self.assertEqual(rows[0]["prompt_tokens"], 100)
        self.assertEqual(rows[0]["completion_tokens"], 20)
        self.assertEqual(rows[0]["attempts"], 1)
        self.assertEqual(rows[0]["actual_cost"], round(0.2 * 120 / 1000, 4))

    def test_blocked_turn_does_not_call(self) -> None:
        async def _boom(**_kwargs):
            raise AssertionError("没有可用档时不应该请求供应商")

        with patch("purchase_os.llm.call.api_key_available", return_value=False), patch(
            "purchase_os.llm.call._call_once", _boom
        ):
            with self.assertRaises(ModelUnavailable) as caught:
                _route(_gateway())
        self.assertEqual(caught.exception.reason, "missing_api_key")

    def test_retry_attempts_are_reported_in_usage(self) -> None:
        calls = {"count": 0}

        async def _flaky(**_kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise ConnectionError("reset")
            return {"kind": "chat", "reply": "好", "slot_updates": {}}, {
                "prompt_tokens": 10,
                "completion_tokens": 5,
            }

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "usage.sqlite3"
            with (
                patch.dict(
                    "os.environ",
                    {"PURCHASE_OS_USAGE_DB": str(path), "AGENTOS_LLM_RETRIES": "1"},
                ),
                patch("purchase_os.llm.call.api_key_available", return_value=True),
                patch("purchase_os.llm.call.ensure_settings", lambda: None),
                patch("purchase_os.llm.call._call_once", _flaky),
            ):
                result = _route(_gateway())
            rows = usage.fetch(path)
        self.assertEqual(result["kind"], "chat")
        self.assertEqual(calls["count"], 2)
        self.assertEqual(rows[0]["attempts"], 2)


if __name__ == "__main__":
    unittest.main()
