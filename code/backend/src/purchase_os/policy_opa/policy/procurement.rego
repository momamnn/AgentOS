package agentos.procurement

import rego.v1

# 与 AgentOSLab/07 的 evaluate_patch_policy、authorize 同一顺序。
# 先拒绝越权，再要求补证或审批，最后才允许回写。

tool_roles := {
	"erp.purchase.write": ["buyer", "procurement_manager"],
	"oa.approval.request": ["buyer", "service_engineer", "manager"],
	"report.action": ["finance_analyst", "business_owner"],
	"crm.work_order.create": ["service_engineer", "service_manager"],
	"field_feedback.record": ["service_engineer"],
}

outside_scope if {
	input.patch
	not input.patch.target_system in input.context.allowed_systems
}

tenant_mismatch if {
	input.task.tenant_id != input.context.tenant_id
}

boundary_mismatch if {
	input.subject.tenant_id != input.tenant_id
}

boundary_mismatch if {
	input.resource.tenant_id != input.tenant_id
}

delegated if {
	input.tool.tool_id in input.agent.allowed_tools
}

delegated if {
	input.tool.name in input.agent.allowed_tools
}

tags_cover_tenant if {
	count(input.resource.permission_tags) == 0
}

tags_cover_tenant if {
	input.tenant_id in input.resource.permission_tags
}

has_required_role if {
	not input.tool.tool_id in object.keys(tool_roles)
}

has_required_role if {
	some role in input.subject.roles
	role in tool_roles[input.tool.tool_id]
}

system_matches if {
	not input.patch
}

system_matches if {
	input.patch.target_system == input.resource.system
}

missing_token if {
	input.patch
	input.tool.audit_policy == "write"
	input.patch.approval_required == true
	input.patch.status == "approved"
	input.patch.approval_token == null
}

needs_evidence if {
	input.patch
	input.patch.risk_level != "low"
	count(input.patch.evidence_refs) == 0
}

needs_patch if {
	input.tool.idempotency_required == true
	not input.patch
}

high_risk_patch if {
	input.patch
	input.patch.risk_level == "high"
}

high_risk_tool if {
	input.tool.risk_level == "high"
}

explicit_approval if {
	input.patch
	input.patch.approval_required == true
}

result := {
	"decision": "deny",
	"reason": sprintf("目标系统 %s 不在授权范围内", [input.patch.target_system]),
	"approval_required": false,
	"approver_role": null,
} if {
	outside_scope
} else := {
	"decision": "deny",
	"reason": "租户与任务不一致",
	"approval_required": false,
	"approver_role": null,
} if {
	tenant_mismatch
} else := {
	"decision": "deny",
	"reason": "租户边界不一致",
	"approval_required": false,
	"approver_role": null,
} if {
	boundary_mismatch
} else := {
	"decision": "deny",
	"reason": sprintf("代理 %s 未被授权使用 %s", [input.agent.agent_id, input.tool.tool_id]),
	"approval_required": false,
	"approver_role": null,
} if {
	not delegated
} else := {
	"decision": "deny",
	"reason": "资源权限标签不包含该租户",
	"approval_required": false,
	"approver_role": null,
} if {
	not tags_cover_tenant
} else := {
	"decision": "deny",
	"reason": sprintf("当前用户缺少 %s 所需的角色", [input.tool.tool_id]),
	"approval_required": false,
	"approver_role": null,
} if {
	not has_required_role
} else := {
	"decision": "deny",
	"reason": "补丁的目标系统与请求的资源不一致",
	"approval_required": false,
	"approver_role": null,
} if {
	not system_matches
} else := {
	"decision": "deny",
	"reason": "已批准的补丁缺少审批令牌",
	"approval_required": false,
	"approver_role": null,
} if {
	missing_token
} else := {
	"decision": "approval_required",
	"reason": "非低风险写回缺少证据，先补齐证据再执行",
	"approval_required": true,
	"approver_role": "business_owner",
} if {
	needs_evidence
} else := {
	"decision": "approval_required",
	"reason": "写回工具需要业务补丁和审批上下文",
	"approval_required": true,
	"approver_role": "business_owner",
} if {
	needs_patch
} else := {
	"decision": "approval_required",
	"reason": "高风险采购写回，需要采购经理审批",
	"approval_required": true,
	"approver_role": "procurement_manager",
} if {
	high_risk_patch
} else := {
	"decision": "approval_required",
	"reason": "高风险写回，需要采购经理审批",
	"approval_required": true,
	"approver_role": "procurement_manager",
} if {
	high_risk_tool
} else := {
	"decision": "approval_required",
	"reason": "该写回被标记为需要人工确认，需要采购经理审批",
	"approval_required": true,
	"approver_role": "procurement_manager",
} if {
	explicit_approval
} else := {
	"decision": "allow",
	"reason": "主体、代理、工具、租户和资源边界均已满足",
	"approval_required": false,
	"approver_role": null,
}
