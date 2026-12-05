package agentos.model_route

import rego.v1

# 采购摘要可以用哪一档模型。回写授权仍由 procurement.rego 决定。
# 估计费用由宿主算好后放进 input.profiles[].estimated_cost。

quality_rank := {
	"standard": 1,
	"high": 2,
	"frontier": 3,
}

data_rank := {
	"public": 1,
	"internal": 2,
	"confidential": 3,
}

task_min_quality := {
	"classification": "standard",
	"report_summary": "high",
	"contract_review": "high",
	"purchase_evidence_summary": "high",
	"patch_evidence": "frontier",
	"patch_evidence_summary": "frontier",
}

# 任务要求的最低质量。调用方可以在 input.request.required_quality 里显式给出，
# 用来把质量要求放进业务配置，而不必改这张表。
required_quality := object.get(
	input.request,
	"required_quality",
	object.get(task_min_quality, input.request.task_type, "standard"),
)

quality_floor := "high" if {
	input.request.risk_level == "high"
} else := "high" if {
	input.request.requires_patch_evidence == true
} else := "standard"

context_and_data_ok(profile) if {
	profile.max_context >= input.request.context_tokens
	data_rank[profile.allowed_data_level] >= data_rank[input.request.data_sensitivity]
}

risk_quality_ok(profile) if {
	input.request.risk_level != "high"
}

risk_quality_ok(profile) if {
	quality_rank[profile.quality_tier] >= quality_rank.high
}

patch_quality_ok(profile) if {
	input.request.requires_patch_evidence != true
}

patch_quality_ok(profile) if {
	quality_rank[profile.quality_tier] >= quality_rank.frontier
}

eligible(profile) if {
	context_and_data_ok(profile)
	quality_rank[profile.quality_tier] >= quality_rank[required_quality]
	risk_quality_ok(profile)
	patch_quality_ok(profile)
}

in_degraded_band(profile) if {
	context_and_data_ok(profile)
	quality_rank[profile.quality_tier] >= quality_rank[quality_floor]
	quality_rank[profile.quality_tier] < quality_rank[required_quality]
}

within_budget(profile) if {
	profile.estimated_cost <= input.request.budget_limit
}

eligible_profiles contains profile if {
	some profile in input.profiles
	eligible(profile)
}

affordable_profiles contains profile if {
	some profile in input.profiles
	eligible(profile)
	within_budget(profile)
}

degraded_profiles contains profile if {
	input.request.allow_quality_degradation == true
	some profile in input.profiles
	in_degraded_band(profile)
	within_budget(profile)
}

profile_names(profiles) := [profile.name |
	some profile in profiles
	profile.name
]

result := {
	"status": "blocked",
	"required_quality": required_quality,
	"pool_names": [],
} if {
	count(eligible_profiles) == 0
} else := {
	"status": "allowed",
	"required_quality": required_quality,
	"pool_names": profile_names(affordable_profiles),
} if {
	count(affordable_profiles) > 0
} else := {
	"status": "degraded",
	"required_quality": required_quality,
	"pool_names": profile_names(degraded_profiles),
} if {
	count(degraded_profiles) > 0
} else := {
	"status": "approval_required",
	"required_quality": required_quality,
	"pool_names": profile_names(eligible_profiles),
}
