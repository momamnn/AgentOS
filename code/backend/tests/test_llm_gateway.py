"""ModelGateway 门面：路由、开关、调用、费用和缓存语义。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.llm.call import GatewayStatus  # noqa: E402
from purchase_os.llm.gateway import (  # noqa: E402
    ModelGateway,
    ModelRequest,
    ModelRoute,
)
from purchase_os.llm.ops import QuotaExceeded  # noqa: E402
from purchase_os.llm.router import ModelProfile, RouteDecision  # noqa: E402


_PROFILE = ModelProfile(
    name="profile-a",
    quality_tier="high",
    max_context=8000,
    cost_per_1k_tokens=0.02,
    deployment="private",
    allowed_data_level="internal",
    alias="alias-a",
    version="v1",
    upstream_model="model-a",
)


def _decision(
    status: str = "allowed",
    *,
    profile: ModelProfile | None = _PROFILE,
) -> RouteDecision:
    return RouteDecision(
        profile=profile,
        reason="ok",
        estimated_cost=0.02,
        status=status,  # type: ignore[arg-type]
        required_quality="high",
        selected_quality=profile.quality_tier if profile is not None else None,
        quality_degraded=status == "degraded",
    )


class _FakeAdapter:
    def __init__(self, decision: RouteDecision) -> None:
        self.decision = decision
        self.routing = SimpleNamespace(adapter_version="1")
        self.costs = []
        self.request = None
        self.aligned = False

    def route(self, request):
        self.request = request
        return self.decision

    def profile_for(self, decision):
        return decision.profile

    def ensure_alias_alignment(self) -> None:
        self.aligned = True

    def record_cost(self, record):
        self.costs.append(record)
        return record


def _request(route: ModelRoute | None = None) -> ModelRequest:
    return ModelRequest(
        route=route
        or ModelRoute(
            task_type="assistant_slot_extraction",
            required_quality="high",
            risk_level="medium",
            data_sensitivity="internal",
            context_tokens=2000,
            budget_limit=1.0,
        ),
        agent_name="slot-agent",
        model_input={"text": "采购主轴电机"},
        info={"tenant_id": "t1", "task_id": "task-1"},
        instruct="抽取槽位",
        output={"summary": (str, "摘要", True)},
        validate=lambda data: True,
        tenant_id="t1",
        task_id="task-1",
    )


class ModelGatewayTests(unittest.TestCase):
    def test_route_maps_model_route_to_route_request(self) -> None:
        adapter = _FakeAdapter(_decision())
        gateway = ModelGateway(adapter)

        decision = gateway.route(_request().route)

        self.assertIs(decision, adapter.decision)
        self.assertEqual(adapter.request.required_quality, "high")
        self.assertEqual(adapter.request.task_type, "assistant_slot_extraction")
        self.assertEqual(adapter.request.context_tokens, 2000)

    def test_allowed_call_records_cost(self) -> None:
        adapter = _FakeAdapter(_decision())
        gateway = ModelGateway(adapter)
        fake_call = AsyncMock(
            return_value=(
                {"summary": "模型摘要"},
                {
                    "attempts": 1,
                    "prompt_tokens": 120,
                    "completion_tokens": 30,
                    "actual_cost": 0.003,
                },
            )
        )

        with (
            patch(
                "purchase_os.llm.gateway.gateway_status",
                return_value=GatewayStatus(True, "ok"),
            ),
            patch("purchase_os.llm.gateway.request_data", fake_call),
        ):
            result = asyncio.run(gateway.invoke(_request()))

        self.assertTrue(result.called)
        self.assertFalse(result.cached)
        self.assertEqual(result.data, {"summary": "模型摘要"})
        self.assertIs(result.profile, _PROFILE)
        self.assertEqual(result.error, None)
        self.assertEqual(result.cost.called, True)
        self.assertEqual(result.cost.actual_cost, 0.003)
        self.assertEqual(result.cost.attempts, 1)
        self.assertEqual(adapter.costs, [result.cost])
        self.assertTrue(adapter.aligned)

    def test_blocked_decision_records_cost_without_calling(self) -> None:
        adapter = _FakeAdapter(_decision("blocked", profile=None))
        gateway = ModelGateway(adapter)
        fake_call = AsyncMock()

        with patch("purchase_os.llm.gateway.request_data", fake_call):
            result = asyncio.run(gateway.invoke(_request()))

        fake_call.assert_not_awaited()
        self.assertFalse(result.called)
        self.assertEqual(result.error, "blocked")
        self.assertEqual(result.cost.called, False)
        self.assertEqual(result.cost.actual_cost, None)
        self.assertEqual(result.cost.estimated_cost, 0.02)
        self.assertEqual(len(adapter.costs), 1)

    def test_gateway_disabled_records_cost_without_calling(self) -> None:
        adapter = _FakeAdapter(_decision())
        gateway = ModelGateway(adapter)
        fake_call = AsyncMock()

        with (
            patch(
                "purchase_os.llm.gateway.gateway_status",
                return_value=GatewayStatus(False, "missing_api_key"),
            ),
            patch("purchase_os.llm.gateway.request_data", fake_call),
        ):
            result = asyncio.run(gateway.invoke(_request()))

        fake_call.assert_not_awaited()
        self.assertFalse(result.called)
        self.assertEqual(result.error, "missing_api_key")
        self.assertEqual(result.cost.called, False)
        self.assertEqual(len(adapter.costs), 1)

    def test_cached_result_is_not_recorded_as_call(self) -> None:
        adapter = _FakeAdapter(_decision())
        gateway = ModelGateway(adapter)
        fake_call = AsyncMock(
            return_value=(
                {"summary": "缓存"},
                {"cached": True, "attempts": 0, "actual_cost": 0.0},
            )
        )

        with (
            patch(
                "purchase_os.llm.gateway.gateway_status",
                return_value=GatewayStatus(True, "ok"),
            ),
            patch("purchase_os.llm.gateway.request_data", fake_call),
        ):
            result = asyncio.run(gateway.invoke(_request()))

        self.assertFalse(result.called)
        self.assertTrue(result.cached)
        self.assertEqual(result.cost.called, False)
        self.assertEqual(result.cost.actual_cost, 0.0)
        self.assertIsNone(result.cost.prompt_tokens)
        self.assertIsNone(result.cost.completion_tokens)
        self.assertEqual(result.cost.attempts, 0)

    def test_unexpected_error_records_cost_and_returns_result(self) -> None:
        adapter = _FakeAdapter(_decision())
        gateway = ModelGateway(adapter)
        fake_call = AsyncMock(side_effect=RuntimeError("provider down"))

        with (
            patch(
                "purchase_os.llm.gateway.gateway_status",
                return_value=GatewayStatus(True, "ok"),
            ),
            patch("purchase_os.llm.gateway.request_data", fake_call),
        ):
            result = asyncio.run(gateway.invoke(_request()))

        self.assertFalse(result.called)
        self.assertEqual(result.error, "RuntimeError")
        self.assertEqual(result.detail, "provider down")
        self.assertEqual(len(adapter.costs), 1)
        self.assertEqual(adapter.costs[0].called, False)

    def test_quota_exceeded_records_cost_and_returns_result(self) -> None:
        adapter = _FakeAdapter(_decision())
        gateway = ModelGateway(adapter)
        fake_call = AsyncMock(side_effect=QuotaExceeded("daily_calls"))

        with (
            patch(
                "purchase_os.llm.gateway.gateway_status",
                return_value=GatewayStatus(True, "ok"),
            ),
            patch("purchase_os.llm.gateway.request_data", fake_call),
        ):
            result = asyncio.run(gateway.invoke(_request()))

        self.assertFalse(result.called)
        self.assertEqual(result.error, "quota_exceeded")
        self.assertEqual(result.cost.called, False)
        self.assertEqual(result.cost.actual_cost, None)
        self.assertEqual(len(adapter.costs), 1)


if __name__ == "__main__":
    unittest.main()
