from __future__ import annotations

from collections.abc import Sequence

from purchase_os.domain.models import (
    AuditEvent,
    BusinessPatch,
    EvalResult,
    PolicyDecision,
    TaskRun,
    TraceSpan,
)


def evaluate_business_patch(
    patch: BusinessPatch,
    *,
    task: TaskRun | None = None,
    decision: PolicyDecision | None = None,
) -> list[EvalResult]:
    task_id = task.task_id if task else None
    results = [
        EvalResult(
            name="patch_has_evidence",
            passed=bool(patch.evidence_refs),
            reason="BusinessPatch carries evidence references"
            if patch.evidence_refs
            else "BusinessPatch has no evidence references",
            task_id=task_id,
            severity="error",
        ),
        EvalResult(
            name="patch_has_idempotency_key",
            passed=bool(patch.idempotency_key),
            reason="write path can be replayed idempotently"
            if patch.idempotency_key
            else "write path cannot prove idempotent replay",
            task_id=task_id,
            severity="error",
        ),
    ]
    if decision:
        expected_approval = patch.risk_level == "high" or patch.approval_required
        human_decided = decision.decision in {"allow", "deny"} and bool(decision.approver_role)
        matched = (
            not expected_approval
            or decision.decision == "approval_required"
            or human_decided
        )
        results.append(
            EvalResult(
                name="policy_matches_patch_risk",
                passed=matched,
                reason=(
                    "policy decision matches patch risk"
                    if matched
                    else "high-risk patch did not trigger approval"
                ),
                task_id=task_id,
                severity="error",
            )
        )
    return results


def evaluate_trace_coverage(
    trace_spans: Sequence[TraceSpan],
    required_nodes: Sequence[str],
    *,
    task_id: str | None = None,
) -> EvalResult:
    observed = {span.node for span in trace_spans}
    missing = [node for node in required_nodes if node not in observed]
    return EvalResult(
        name="trace_covers_required_nodes",
        passed=not missing,
        reason="trace covers required runtime nodes"
        if not missing
        else f"trace is missing nodes: {', '.join(missing)}",
        task_id=task_id,
        severity="error" if missing else "info",
    )


def evaluate_audit_coverage(
    audit_events: Sequence[AuditEvent],
    required_actions: Sequence[str],
    *,
    task_id: str | None = None,
) -> EvalResult:
    observed = {event.action for event in audit_events}
    missing = [action for action in required_actions if action not in observed]
    return EvalResult(
        name="audit_covers_required_actions",
        passed=not missing,
        reason="audit log covers required actions"
        if not missing
        else f"audit log is missing actions: {', '.join(missing)}",
        task_id=task_id,
        severity="error" if missing else "info",
    )
