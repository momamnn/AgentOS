"""采购观测场景：在策略检查和回写当时写入 OpenTelemetry。"""

from __future__ import annotations

from typing import Any

from purchase_os.domain import models as domain
from . import evaluations
from . import trace_export
from .otel_observability import PurchaseObservation


def _purchase_case() -> tuple[domain.TaskRun, domain.EvidenceRef, domain.BusinessPatch]:
    """准备尚未回写的采购任务。审批令牌要等策略检查之后才补上。"""
    task = domain.TaskRun(
        task_id=domain.new_id("task"),
        goal="govern ERP purchase write-back",
        requester="buyer_001",
        tenant_id="hy-equipment",
        status="running",
        current_step="created",
    )
    evidence = domain.EvidenceRef(
        evidence_id=domain.new_id("ev"),
        source="budget",
        summary="申请单价高于预算，需要审批。",
        permission_tags=["procurement", "hy-equipment"],
        uri="budget://MOTOR-42",
    )
    patch = domain.BusinessPatch(
        patch_id=domain.new_id("patch"),
        target_system="ERP",
        target_object="purchase_request:PR-2026-0504",
        operation="create",
        proposed_change={"action": "create_purchase_request"},
        evidence_refs=[evidence],
        risk_level="high",
        idempotency_key="purchase:PR-2026-0504",
        approval_required=True,
        status="draft",
        created_by_agent="purchase-agent",
    )
    return task, evidence, patch


def check_policy(
    task: domain.TaskRun,
    patch: domain.BusinessPatch,
    observation: PurchaseObservation,
) -> domain.PolicyDecision:
    """策略检查。Span 包住判断过程，结论和审计在判断完成时写入。"""
    with observation.action(task.task_id, "policy_check") as span:
        if patch.risk_level == "high" or patch.approval_required:
            decision = domain.PolicyDecision(
                decision_id=domain.new_id("policy"),
                decision="approval_required",
                reason="高风险采购写回，需要采购经理审批",
                approval_required=True,
                approver_role="procurement_manager",
            )
        else:
            decision = domain.PolicyDecision(
                decision_id=domain.new_id("policy"),
                decision="allow",
                reason="业务动作在已批准的范围内",
                approval_required=False,
            )
        task.checkpoint("policy_check")
        observation.audit(
            span,
            task_id=task.task_id,
            actor="purchase-agent",
            action="policy.check",
            resource=patch.target_object,
            decision=decision.decision,
        )
        observation.record_policy(span, decision, task.task_id)
        return decision


def write_back_erp(
    task: domain.TaskRun,
    patch: domain.BusinessPatch,
    decision: domain.PolicyDecision,
    observation: PurchaseObservation,
) -> domain.WriteBackResult:
    """把已审批的采购补丁写入 ERP。Span 的耗时取这次回写的实际用时。"""
    with observation.action(task.task_id, "write_back_erp") as span:
        if decision.approval_required and not patch.approval_token:
            raise RuntimeError("缺少审批令牌，不能回写 ERP")
        patch.status = "written"
        task.status = "completed"
        task.checkpoint("written")
        result = domain.WriteBackResult(
            write_id=domain.new_id("write"),
            target_system=patch.target_system,
            target_object=patch.target_object,
            idempotency_key=patch.idempotency_key,
            created=True,
            message="采购申请已写入 ERP",
        )
        observation.audit(
            span,
            task_id=task.task_id,
            actor="purchase-agent",
            action="write_back_erp",
            resource=patch.target_object,
            decision=decision.decision,
        )
        return result


def _record_passed_decision(
    task: domain.TaskRun,
    patch: domain.BusinessPatch,
    decision: domain.PolicyDecision,
    observation: PurchaseObservation,
) -> None:
    """把已经做出的授权结论写入轨迹，不再重新判断。"""
    task.checkpoint("policy_check")
    with observation.action(task.task_id, "policy_check") as span:
        observation.audit(
            span,
            task_id=task.task_id,
            actor="purchase-agent",
            action="policy.check",
            resource=patch.target_object,
            decision=decision.decision,
        )
        observation.record_policy(span, decision, task.task_id)


def _record_actual_write(
    task: domain.TaskRun,
    patch: domain.BusinessPatch,
    decision: domain.PolicyDecision,
    writeback: domain.WriteBackResult,
    observation: PurchaseObservation,
) -> None:
    """记录流程里已经发生的回写，不再生成一笔新的 ERP 结果。"""
    with observation.action(task.task_id, "write_back_erp") as span:
        observation.audit(
            span,
            task_id=task.task_id,
            actor="purchase-agent",
            action="write_back_erp",
            resource=f"{patch.target_object}:{writeback.write_id}",
            decision=decision.decision,
        )


def run_observation(
    task: domain.TaskRun | None = None,
    patch: domain.BusinessPatch | None = None,
    decision: domain.PolicyDecision | None = None,
    writeback: domain.WriteBackResult | None = None,
    *,
    executed: bool = False,
    traceparent: str = "",
) -> dict[str, Any]:
    """记录同一次采购的策略检查和回写。

    未传入对象时使用观测场景自己的样例，并模拟回写。
    executed 为真时只记录调用方已经完成的授权和回写。
    """
    if not executed and (task is None or patch is None):
        task, _evidence, patch = _purchase_case()
    if task is None or patch is None:
        raise ValueError("已执行的采购观测需要任务和补丁")
    observation = PurchaseObservation()
    if traceparent:
        observation.adopt_parent(traceparent)
    with observation.scenario("purchase_observability", task, patch) as root:
        written: domain.WriteBackResult | None = None
        if not executed:
            if decision is None:
                decision = check_policy(task, patch, observation)
            else:
                _record_passed_decision(task, patch, decision, observation)
            if decision.approval_required:
                # 演示里采购经理已经批准，回写前把令牌放到补丁上。
                patch.approval_token = domain.new_id("approval_token")
            written = write_back_erp(task, patch, decision, observation)
        else:
            if decision is not None:
                _record_passed_decision(task, patch, decision, observation)
            if writeback is not None:
                if decision is None:
                    raise RuntimeError("回写观测缺少策略结论")
                _record_actual_write(task, patch, decision, writeback, observation)
                written = writeback
        result = domain.ScenarioResult(
            scenario="purchase_observability",
            task=task,
            business_patches=[patch],
            policy_decisions=[decision] if decision is not None else [],
            writeback_results=[written] if written is not None else [],
            trace_spans=list(observation.trace_spans),
            audit_events=list(observation.audit_events),
        )
        eval_results = evaluations.evaluate_business_patch(
            patch,
            task=task,
            decision=decision,
        )
        if not executed:
            required_nodes = ["policy_check", "write_back_erp"]
            required_actions = ["policy.check", "write_back_erp"]
        else:
            required_nodes = ["policy_check"]
            required_actions = ["policy.check"]
            if written is not None:
                required_nodes.append("write_back_erp")
                required_actions.append("write_back_erp")
        if decision is not None:
            eval_results.append(
                evaluations.evaluate_trace_coverage(
                    result.trace_spans,
                    required_nodes,
                    task_id=task.task_id,
                )
            )
            eval_results.append(
                evaluations.evaluate_audit_coverage(
                    result.audit_events,
                    required_actions,
                    task_id=task.task_id,
                )
            )
        result.eval_results = eval_results
        for item in eval_results:
            observation.record_evaluation(root, item)
        observation.record_eval_log(eval_results)
    exported = trace_export.export_trace(result)
    compacted = trace_export.compact_trace(exported)
    return domain.to_plain(
        {
            "scenario": result.scenario,
            "eval_results": eval_results,
            "trace": compacted,
            "otel": observation.summary(),
        }
    )

