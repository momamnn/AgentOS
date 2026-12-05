"""模型别名、路由、成本记录、版本，以及证据齐了之后的采购摘要。"""

from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.cli.input import load_purchase  # noqa: E402
from purchase_os.llm.adapter import load_adapter  # noqa: E402
from purchase_os.llm.router import RouteRequest  # noqa: E402
from purchase_os.procurement.evidence_summary import (  # noqa: E402
    REQUIRED_SOURCES,
    EvidenceRoute,
    _model_input,
    summarize_evidence_materials,
)
from purchase_os.procurement.flow import (  # noqa: E402
    REQUIRED_EVIDENCE_SOURCES,
    open_purchase,
    run_purchase_once,
    summarize,
)
from purchase_os.procurement.scenario import connector_from_json  # noqa: E402
from purchase_os.procurement.service import _llm_view  # noqa: E402


def _evidence() -> list[dict]:
    return [
        {
            "source": "erp_inventory",
            "summary": "MOTOR-42 available=18, reorder_point=50",
            "permission_tags": ["procurement"],
        },
        {
            "source": "contract_repository",
            "summary": "Supplier SUP-ACME has a framework contract for MOTOR-42.",
            "permission_tags": ["procurement"],
        },
        {
            "source": "budget_service",
            "summary": "unit_price=128, budget_price=100, over_budget=True",
            "permission_tags": ["finance"],
        },
        {
            "source": "supplier_risk",
            "summary": "supplier risk level=medium, score=72",
            "permission_tags": ["procurement"],
        },
    ]


class AdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = load_adapter()

    def test_alias_version_and_settings_alignment(self) -> None:
        binding = self.adapter.resolve_alias("high")
        versions = self.adapter.versions()
        self.adapter.ensure_alias_alignment()
        self.assertEqual(binding.profile_name, "profile-high-v1")
        self.assertEqual(binding.version, "v1")
        self.assertEqual(binding.upstream_model, "deepseek-v4-flash")
        self.assertEqual(versions["adapter"], "1")
        self.assertEqual(versions["routing_strategy"], "host-quality-budget")
        self.assertEqual(versions["profiles"]["private-reviewer"]["version"], "v1")
        self.assertEqual(REQUIRED_SOURCES, REQUIRED_EVIDENCE_SOURCES)

    def test_unknown_alias_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "未知模型别名"):
            self.adapter.resolve_alias("missing-model")

    def test_internal_summary_selects_purchase_alias(self) -> None:
        decision = self.adapter.route(
            RouteRequest(
                task_type="purchase_evidence_summary",
                risk_level="medium",
                data_sensitivity="internal",
                context_tokens=1000,
                budget_limit=1.0,
                allow_quality_degradation=True,
            )
        )
        self.assertEqual(decision.status, "allowed")
        self.assertIsNotNone(decision.profile)
        assert decision.profile is not None
        self.assertEqual(decision.profile.alias, "high")
        self.assertEqual(decision.profile.version, "v1")
        self.assertEqual(decision.estimated_cost, 0.02)

    def test_confidential_uses_private_reviewer(self) -> None:
        decision = self.adapter.route(
            RouteRequest(
                task_type="purchase_evidence_summary",
                risk_level="high",
                data_sensitivity="confidential",
                context_tokens=1000,
                budget_limit=1.0,
            )
        )
        self.assertEqual(decision.status, "allowed")
        assert decision.profile is not None
        self.assertEqual(decision.profile.alias, "private-reviewer")
        self.assertEqual(decision.estimated_cost, 0.2)

    def test_tight_budget_can_degrade_and_still_record_cost(self) -> None:
        decision = self.adapter.route(
            RouteRequest(
                task_type="purchase_evidence_summary",
                risk_level="medium",
                data_sensitivity="internal",
                context_tokens=1000,
                budget_limit=0.01,
                allow_quality_degradation=True,
            )
        )
        self.assertEqual(decision.status, "degraded")
        assert decision.profile is not None
        self.assertEqual(decision.profile.alias, "small-cost-guard")
        self.assertEqual(decision.profile.version, "v1")
        self.assertEqual(decision.estimated_cost, 0.01)

    def test_context_overflow_blocks_without_cost(self) -> None:
        decision = self.adapter.route(
            RouteRequest(
                task_type="purchase_evidence_summary",
                risk_level="low",
                data_sensitivity="internal",
                context_tokens=200000,
                budget_limit=10.0,
            )
        )
        self.assertEqual(decision.status, "blocked")
        self.assertIsNone(decision.profile)
        self.assertEqual(decision.estimated_cost, 0.0)


class SummaryTests(unittest.TestCase):
    def test_dry_run_summarizes_four_sources_and_records_cost(self) -> None:
        adapter = load_adapter()
        record = asyncio.run(
            summarize_evidence_materials(
                _evidence(),
                tenant_id="hy-equipment",
                task_id="task_demo",
                live=False,
                adapter=adapter,
            )
        )
        self.assertFalse(record["called"])
        self.assertEqual(record["source"], "host")
        self.assertEqual(record["alias"], "high")
        self.assertEqual(record["version"], "v1")
        self.assertEqual(record["route_status"], "allowed")
        self.assertEqual(record["estimated_cost"], 0.02)
        self.assertIn("库存：", record["summary"])
        self.assertIn("合同：", record["summary"])
        self.assertIn("预算：", record["summary"])
        self.assertIn("供应商风险：", record["summary"])
        self.assertEqual(len(adapter.costs), 1)
        self.assertEqual(adapter.costs[0].model_alias, "high")
        self.assertEqual(adapter.costs[0].model_version, "v1")
        self.assertEqual(adapter.costs[0].estimated_cost, 0.02)
        self.assertFalse(adapter.costs[0].called)
        self.assertEqual(record["cost_tag"]["scenario"], "purchase_evidence_summary")

    def test_model_input_keeps_evidence_only(self) -> None:
        materials = {
            "erp_inventory": "库存原文",
            "contract_repository": "合同原文",
            "budget_service": "预算原文",
            "supplier_risk": "风险原文",
        }
        payload = _model_input(materials, 400)
        self.assertEqual(
            set(payload),
            {"inventory", "contract", "budget", "supplier_risk", "max_summary_chars"},
        )
        self.assertEqual(payload["inventory"], "库存原文")
        self.assertEqual(payload["max_summary_chars"], 400)

    def test_incomplete_evidence_does_not_route(self) -> None:
        with self.assertRaisesRegex(ValueError, "没有齐"):
            asyncio.run(
                summarize_evidence_materials(
                    _evidence()[:3],
                    tenant_id="hy-equipment",
                    task_id="task_demo",
                    live=False,
                )
            )

    def test_confidential_evidence_selects_private_profile_without_calling(self) -> None:
        evidence = _evidence()
        evidence[1]["permission_tags"] = ["confidential"]
        record = asyncio.run(
            summarize_evidence_materials(
                evidence,
                tenant_id="hy-equipment",
                task_id="task_secret",
                live=False,
            )
        )
        self.assertEqual(record["alias"], "private-reviewer")
        self.assertEqual(record["profile"], "profile-private-reviewer-v1")
        self.assertFalse(record["called"])
        self.assertTrue(record["must_not_call_provider"])


    def test_model_failure_falls_back_to_host_summary_and_records_cost(self) -> None:
        adapter = load_adapter()
        fake_call = AsyncMock(side_effect=RuntimeError("provider down"))

        with (
            patch("purchase_os.llm.call.api_key_available", return_value=True),
            patch("purchase_os.llm.gateway.request_data", fake_call),
        ):
            record = asyncio.run(
                summarize_evidence_materials(
                    _evidence(),
                    tenant_id="hy-equipment",
                    task_id="task_fallback",
                    live=True,
                    adapter=adapter,
                )
            )

        self.assertFalse(record["called"])
        self.assertEqual(record["source"], "host")
        self.assertIn("库存：", record["summary"])
        self.assertEqual(record["error_type"], "RuntimeError")
        self.assertEqual(len(adapter.costs), 1)
        self.assertFalse(adapter.costs[0].called)
        self.assertEqual(set(record["cost_tag"]), {
            "task_id",
            "tenant_id",
            "scenario",
            "model_profile",
            "model_alias",
            "model_version",
            "upstream_model",
            "model_cost",
            "estimated_cost",
            "actual_cost",
            "route_status",
            "called",
            "adapter_version",
            "cost_id",
        })

    def test_cache_hit_is_not_recorded_as_call(self) -> None:
        adapter = load_adapter()
        fake_call = AsyncMock(
            return_value=(
                {"summary": "缓存摘要"},
                {"cached": True, "attempts": 0, "actual_cost": 0.0},
            )
        )

        with (
            patch("purchase_os.llm.call.api_key_available", return_value=True),
            patch("purchase_os.llm.gateway.request_data", fake_call),
        ):
            record = asyncio.run(
                summarize_evidence_materials(
                    _evidence(),
                    tenant_id="hy-equipment",
                    task_id="task_cache",
                    live=True,
                    adapter=adapter,
                )
            )

        self.assertFalse(record["called"])
        self.assertTrue(record["cached"])
        self.assertEqual(record["source"], "cache")
        self.assertEqual(record["summary"], "缓存摘要")
        self.assertEqual(record["actual_cost"], 0.0)
        self.assertEqual(record["cost_tag"]["called"], False)
        self.assertEqual(adapter.costs[0].attempts, 0)

    def test_blocked_route_does_not_call_provider(self) -> None:
        adapter = load_adapter()
        fake_call = AsyncMock()
        route = EvidenceRoute(
            task_type="purchase_evidence_summary",
            context_tokens=200000,
            budget_limit=10.0,
            allow_quality_degradation=False,
            summary_max_chars=400,
        )

        with (
            patch(
                "purchase_os.procurement.evidence_summary.load_evidence_route",
                return_value=route,
            ),
            patch("purchase_os.llm.gateway.request_data", fake_call),
        ):
            record = asyncio.run(
                summarize_evidence_materials(
                    _evidence(),
                    tenant_id="hy-equipment",
                    task_id="task_blocked",
                    live=False,
                    adapter=adapter,
                )
            )

        fake_call.assert_not_awaited()
        self.assertEqual(record["route_status"], "blocked")
        self.assertFalse(record["called"])
        self.assertEqual(record["error_type"], "sensitivity_mismatch")
        self.assertEqual(record["cost_tag"]["called"], False)


class PurchaseSummaryFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self._live = os.environ.get("AGENTOS_LLM_LIVE")
        # 回归测试只检查摘要已经接入流程，不重复请求供应商。
        os.environ["AGENTOS_LLM_LIVE"] = "0"

    def tearDown(self) -> None:
        if self._live is None:
            os.environ.pop("AGENTOS_LLM_LIVE", None)
        else:
            os.environ["AGENTOS_LLM_LIVE"] = self._live

    def test_ready_evidence_is_summarized_before_draft(self) -> None:
        request, connector, policy, _patch = load_purchase(
            "normal",
            "buyer-erp",
            "default",
            "motor42_valid_patch",
        )
        snapshot = asyncio.run(
            run_purchase_once(
                request,
                connector=connector_from_json(connector),
                policy_context=policy,
            )
        )
        view = summarize(snapshot)
        shown = _llm_view(snapshot.get("evidence_summary"))
        self.assertEqual(view["task_status"], "completed")
        self.assertIn("summarize_purchase_evidence", view["trace_nodes"])
        self.assertIn("llm.purchase_evidence_summary", view["tool_calls"])
        self.assertEqual(view["llm_alias"], "high")
        self.assertEqual(view["llm_route_status"], "allowed")
        self.assertIn("库存：", view["evidence_summary"])
        self.assertIn("合同：", view["evidence_summary"])
        self.assertIn("预算：", view["evidence_summary"])
        self.assertIn("供应商风险：", view["evidence_summary"])
        self.assertIsNotNone(shown)
        assert shown is not None
        self.assertEqual(shown["alias"], "high")
        self.assertEqual(shown["version"], "v1")
        self.assertFalse(shown["called"])
        draft_at = view["trace_nodes"].index("draft_business_patch")
        summary_at = view["trace_nodes"].index("summarize_purchase_evidence")
        self.assertLess(summary_at, draft_at)
        costs = snapshot.get("cost_tags") or []
        summary_costs = [
            item for item in costs if item.get("scenario") == "purchase_evidence_summary"
        ]
        self.assertEqual(len(summary_costs), 1)
        self.assertEqual(summary_costs[0]["model_version"], "v1")
        self.assertEqual(summary_costs[0]["estimated_cost"], 0.02)

    def test_missing_evidence_does_not_call_summary(self) -> None:
        request, connector, policy, _patch = load_purchase(
            "normal",
            "buyer-erp",
            "missing-evidence",
            "motor42_valid_patch",
        )

        async def _open():
            session = await open_purchase(
                request,
                connector=connector_from_json(connector),
                policy_context=policy,
            )
            execution = session.execution
            return {
                "waiting": execution.is_waiting(),
                "task_status": (execution.result.get_state("task") or {}).get("status"),
                "trace": [
                    item["node"]
                    for item in execution.result.get_state("trace") or []
                ],
                "summary": execution.result.get_state("evidence_summary", None),
            }

        state = asyncio.run(_open())
        self.assertTrue(state["waiting"])
        self.assertEqual(state["task_status"], "waiting_evidence")
        self.assertNotIn("summarize_purchase_evidence", state["trace"])
        self.assertIsNone(state["summary"])
        self.assertIsNone(_llm_view(state["summary"]))


if __name__ == "__main__":
    unittest.main()
