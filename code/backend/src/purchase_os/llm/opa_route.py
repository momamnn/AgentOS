"""把模型路由的合格判断交给本机 OPA。费用仍由宿主事先算好。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from purchase_os.policy_opa.opa_eval import evaluate_policy


POLICY = (
    Path(__file__).resolve().parents[1]
    / "policy_opa"
    / "policy"
    / "model_route.rego"
)
_STATUSES = {"allowed", "degraded", "approval_required", "blocked"}


def evaluate_model_route(document: dict[str, Any]) -> dict[str, Any]:
    """求值 model_route.rego，取回状态、任务要求质量和候选档名称。"""
    value = evaluate_policy(
        POLICY,
        "data.agentos.model_route.result",
        document,
        "模型路由 OPA 评估失败",
    )
    if not isinstance(value, dict):
        raise RuntimeError("OPA 没有返回模型路由结论")
    status = value.get("status")
    names = value.get("pool_names")
    required_quality = value.get("required_quality")
    if status not in _STATUSES or not isinstance(names, list) or not isinstance(required_quality, str):
        raise RuntimeError("OPA 返回的模型路由结论不完整")
    return {
        "status": status,
        "required_quality": required_quality,
        "pool_names": [str(name) for name in names],
    }
