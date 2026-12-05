from __future__ import annotations

from typing import Any

from pydantic import Field

from purchase_os.domain.models import AgentOSModel, ScenarioResult, to_plain


class TraceEvent(AgentOSModel):
    order: int
    kind: str
    name: str
    summary: str
    ref_id: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


def compact_trace(events: list[TraceEvent]) -> list[TraceEvent]:
    compacted: list[TraceEvent] = []
    index = 0
    while index < len(events):
        event = events[index]
        if event.kind == "EvidenceRef":
            evidence_events, index = _take_kind_run(events, index, "EvidenceRef")
            compacted.append(_summarize_evidence(evidence_events))
            continue
        if event.kind == "AuditEvent":
            audit_events, index = _take_kind_run(events, index, "AuditEvent")
            compacted.append(_summarize_audit(audit_events))
            continue
        if event.kind == "EvalResult":
            eval_events, index = _take_kind_run(events, index, "EvalResult")
            compacted.append(_summarize_evaluations(eval_events))
            continue
        compacted.append(event)
        index += 1
    return _renumber(compacted)


def export_trace(result: ScenarioResult) -> list[TraceEvent]:
    events: list[TraceEvent] = []
    if result.session:
        events.append(
            _event(
                events,
                "Session",
                result.session.session_id,
                f"tenant={result.session.tenant_id}, user={result.session.user_id}",
                result.session.session_id,
                result.session,
            )
        )
    if result.task:
        events.append(
            _event(
                events,
                "TaskRun",
                result.task.task_id,
                f"status={result.task.status}, step={result.task.current_step}",
                result.task.task_id,
                result.task,
            )
        )
    for checkpoint in result.checkpoints:
        events.append(
            _event(
                events,
                "Checkpoint",
                checkpoint.step,
                checkpoint.state_summary,
                checkpoint.checkpoint_id,
                checkpoint,
            )
        )
    for call in result.tool_calls:
        events.append(
            _event(
                events,
                "ToolCall",
                call.tool_id,
                f"{call.status}: {call.output_summary}",
                call.tool_call_id,
                call,
            )
        )
        for evidence in call.evidence_refs:
            events.append(
                _event(
                    events,
                    "EvidenceRef",
                    evidence.source,
                    evidence.summary,
                    evidence.evidence_id,
                    evidence,
                )
            )
    for patch in result.business_patches:
        events.append(
            _event(
                events,
                "BusinessPatch",
                patch.patch_id,
                f"{patch.target_system}/{patch.target_object} status={patch.status}",
                patch.patch_id,
                patch,
            )
        )
    for decision in result.policy_decisions:
        events.append(
            _event(
                events,
                "PolicyDecision",
                decision.decision,
                decision.reason,
                decision.decision_id,
                decision,
            )
        )
    for approval in result.approval_requests:
        events.append(
            _event(
                events,
                "ApprovalRequest",
                approval.status,
                f"patch={approval.patch_id}, approver={approval.approver_role}",
                approval.approval_request_id,
                approval,
            )
        )
    for writeback in result.writeback_results:
        events.append(
            _event(
                events,
                "WriteBackResult",
                writeback.target_system,
                f"created={writeback.created}: {writeback.message}",
                writeback.write_id,
                writeback,
            )
        )
    for audit in result.audit_events:
        events.append(
            _event(
                events,
                "AuditEvent",
                audit.action,
                f"resource={audit.resource}, decision={audit.decision}",
                audit.event_id,
                audit,
            )
        )
    for evaluation in result.eval_results:
        events.append(
            _event(
                events,
                "EvalResult",
                evaluation.name,
                f"passed={evaluation.passed}: {evaluation.reason}",
                evaluation.name,
                evaluation,
            )
        )
    return events


def _take_kind_run(
    events: list[TraceEvent],
    start: int,
    kind: str,
) -> tuple[list[TraceEvent], int]:
    index = start
    matched: list[TraceEvent] = []
    while index < len(events) and events[index].kind == kind:
        matched.append(events[index])
        index += 1
    return matched, index


def _summarize_evidence(events: list[TraceEvent]) -> TraceEvent:
    sources = _unique(event.name for event in events)
    return TraceEvent(
        order=0,
        kind="EvidenceRef",
        name=f"{len(events)} evidence refs",
        summary=", ".join(sources[:4]) + (" ..." if len(sources) > 4 else ""),
        data={
            "count": len(events),
            "sources": sources,
            "ref_ids": [event.ref_id for event in events],
        },
    )


def _summarize_audit(events: list[TraceEvent]) -> TraceEvent:
    actions = _unique(event.name for event in events)
    decisions = _unique(str(event.data.get("decision", "")) for event in events)
    return TraceEvent(
        order=0,
        kind="AuditEvent",
        name=f"{len(events)} audit events",
        summary=f"actions={', '.join(actions[:5])}; decisions={', '.join(decisions[:5])}",
        data={
            "count": len(events),
            "actions": actions,
            "decisions": decisions,
        },
    )


def _summarize_evaluations(events: list[TraceEvent]) -> TraceEvent:
    passed = sum(1 for event in events if event.data.get("passed") is True)
    failed_names = [event.name for event in events if event.data.get("passed") is False]
    return TraceEvent(
        order=0,
        kind="EvalResult",
        name=f"{passed}/{len(events)} evals passed",
        summary="all learning checks passed"
        if not failed_names
        else f"failed={', '.join(failed_names)}",
        data={
            "passed": passed,
            "total": len(events),
            "failed": failed_names,
        },
    )


def _renumber(events: list[TraceEvent]) -> list[TraceEvent]:
    return [
        event.model_copy(update={"order": order})
        for order, event in enumerate(events, start=1)
    ]


def _unique(values) -> list[str]:
    items: list[str] = []
    for value in values:
        if value and value not in items:
            items.append(value)
    return items


def _event(
    events: list[TraceEvent],
    kind: str,
    name: str,
    summary: str,
    ref_id: str | None,
    data: Any,
) -> TraceEvent:
    return TraceEvent(
        order=len(events) + 1,
        kind=kind,
        name=name,
        summary=summary,
        ref_id=ref_id,
        data=to_plain(data),
    )
