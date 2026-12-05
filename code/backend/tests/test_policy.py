"""OPA 策略模块：高风险、低风险、租户和系统范围。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.policy_opa.policy_flow import (  # noqa: E402
    buyer_context,
    demo_patch,
    demo_task,
    evaluate_patch_policy,
)


class PolicyTests(unittest.TestCase):
    def test_high_risk_without_evidence_needs_approval(self) -> None:
        decision = evaluate_patch_policy(demo_task(), demo_patch(), buyer_context())
        self.assertEqual(decision.decision, "approval_required")
        self.assertEqual(decision.approver_role, "business_owner")
        self.assertIn("缺少证据", decision.reason)

    def test_high_risk_with_evidence_needs_manager_approval(self) -> None:
        decision = evaluate_patch_policy(
            demo_task(),
            demo_patch(risk_level="high", evidence=True),
            buyer_context(),
        )
        self.assertEqual(decision.decision, "approval_required")
        self.assertEqual(decision.approver_role, "procurement_manager")
        self.assertEqual(decision.reason, "高风险采购写回，需要采购经理审批")

    def test_explicit_approval_is_not_described_as_high_risk(self) -> None:
        decision = evaluate_patch_policy(
            demo_task(),
            demo_patch(risk_level="medium", evidence=True, approval_required=True),
            buyer_context(),
        )
        self.assertEqual(decision.decision, "approval_required")
        self.assertIn("标记为需要人工确认", decision.reason)
        self.assertNotIn("高风险", decision.reason)

    def test_low_risk_with_evidence_is_allowed(self) -> None:
        patch = demo_patch(risk_level="low", evidence=True, approval_required=False)
        decision = evaluate_patch_policy(demo_task(), patch, buyer_context())
        self.assertEqual(decision.decision, "allow")
        self.assertFalse(decision.approval_required)
        self.assertIn("边界均已满足", decision.reason)

    def test_tenant_mismatch_is_denied(self) -> None:
        patch = demo_patch(risk_level="low", evidence=True, approval_required=False)
        decision = evaluate_patch_policy(demo_task("other-tenant"), patch, buyer_context())
        self.assertEqual(decision.decision, "deny")
        self.assertEqual(decision.reason, "租户与任务不一致")

    def test_system_outside_scope_is_denied(self) -> None:
        patch = demo_patch(
            risk_level="low",
            evidence=True,
            approval_required=False,
            target_system="CRM",
        )
        decision = evaluate_patch_policy(demo_task(), patch, buyer_context())
        self.assertEqual(decision.decision, "deny")
        self.assertEqual(decision.reason, "目标系统 CRM 不在授权范围内")


if __name__ == "__main__":
    unittest.main()
