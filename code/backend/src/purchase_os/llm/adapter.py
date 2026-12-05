"""模型调用适配器。别名、路由、成本记录和版本都在调用供应商之前定下来。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml

from purchase_os.llm.router import ModelProfile, ModelRouter, RouteDecision, RouteRequest


PACKAGE = Path(__file__).resolve().parent
ROUTING_FILE = PACKAGE / "routing.yaml"
SETTINGS_FILE = PACKAGE / "settings.yaml"

_DATA_LEVELS = {"public", "internal", "confidential"}


@dataclass(slots=True)
class RoutingConfig:
    """模型档目录。任务类型、预算和是否降级由调用方传入。"""

    adapter_version: str
    settings_version: str
    routing_strategy: str
    profiles: list[ModelProfile]


@dataclass(slots=True)
class AliasBinding:
    """一个稳定别名对应的配置档、版本和供应商模型。"""

    alias: str
    profile_name: str
    version: str
    upstream_model: str
    quality_tier: str


@dataclass(slots=True)
class CostRecord:
    """一次模型调用的费用记录。估计费用来自路由，实际费用来自用量。"""

    record_id: str
    tenant_id: str
    scenario: str
    task_id: str
    model_alias: str
    model_profile: str
    model_version: str
    upstream_model: str
    adapter_version: str
    route_status: str
    estimated_cost: float
    actual_cost: float | None
    prompt_tokens: int | None
    completion_tokens: int | None
    called: bool
    attempts: int = 1


@dataclass
class ModelCallAdapter:
    """按配置完成别名解析、路由、成本记录和版本查询。"""

    routing: RoutingConfig
    settings_file: Path
    costs: list[CostRecord] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.router = ModelRouter(self.routing.profiles)
        self._by_alias = {profile.alias: profile for profile in self.routing.profiles}
        self._by_name = {profile.name: profile for profile in self.routing.profiles}

    def resolve_alias(self, alias: str) -> AliasBinding:
        """未知别名在这里失败，不会进入供应商请求。"""
        profile = self._by_alias.get(alias)
        if profile is None:
            known = ", ".join(sorted(self._by_alias))
            raise ValueError(f"未知模型别名 {alias}。可用别名：{known}")
        return AliasBinding(
            alias=profile.alias,
            profile_name=profile.name,
            version=profile.version,
            upstream_model=profile.upstream_model,
            quality_tier=profile.quality_tier,
        )

    def route(self, request: RouteRequest) -> RouteDecision:
        return self.router.route(request)

    def record_cost(self, record: CostRecord) -> CostRecord:
        """记一条调用成本：进程内留一份，同时落库。"""
        self.costs.append(record)
        from purchase_os.llm.usage import record as record_usage

        record_usage(record)
        return record

    def versions(self) -> dict[str, Any]:
        """适配器版本，以及每个别名当前绑定的配置档版本和供应商模型。"""
        profiles = {
            profile.alias: {
                "profile": profile.name,
                "version": profile.version,
                "upstream_model": profile.upstream_model,
                "quality_tier": profile.quality_tier,
            }
            for profile in self.routing.profiles
        }
        return {
            "adapter": self.routing.adapter_version,
            "settings": self.routing.settings_version,
            "routing_strategy": self.routing.routing_strategy,
            "profiles": profiles,
        }

    def ensure_alias_alignment(self) -> None:
        """三份配置必须指向同一套别名、配置档和供应商模型。

        - routing.yaml 的 alias → profile.name 是唯一来源。
        - settings.yaml 的 model_pool 必须与之一致。
        - settings.yaml 的 model_profiles 必须覆盖同名配置档，且 model 等于 upstream_model。
        """
        profiles = {profile.name: profile for profile in self.routing.profiles}
        pool = load_model_pool(self.settings_file)
        models = load_model_profiles(self.settings_file)
        expected_pool = {profile.alias: profile.name for profile in self.routing.profiles}
        problems: list[str] = []
        if pool != expected_pool:
            missing = sorted(set(expected_pool) - set(pool))
            extra = sorted(set(pool) - set(expected_pool))
            changed = sorted(
                alias
                for alias in set(pool) & set(expected_pool)
                if pool[alias] != expected_pool[alias]
            )
            problems.append(
                "model_pool 与路由配置档不一致"
                f"（缺 {missing or '无'}，多 {extra or '无'}，指向不同 {changed or '无'}）"
            )
        missing_profiles = sorted(set(profiles) - set(models))
        extra_profiles = sorted(set(models) - set(profiles))
        if missing_profiles or extra_profiles:
            problems.append(
                "model_profiles 与配置档不一致"
                f"（缺 {missing_profiles or '无'}，多 {extra_profiles or '无'}）"
            )
        drifted = sorted(
            name
            for name in set(profiles) & set(models)
            if str(models[name]) != profiles[name].upstream_model
        )
        if drifted:
            detail = "，".join(
                f"{name}: settings={models[name]} routing={profiles[name].upstream_model}"
                for name in drifted
            )
            problems.append(f"model_profiles 的 model 与 upstream_model 不一致（{detail}）")
        if problems:
            raise ValueError("网关配置不一致：" + "；".join(problems))

    def profile_for(self, decision: RouteDecision) -> ModelProfile | None:
        if decision.profile is None:
            return None
        return self._by_name.get(decision.profile.name)


def load_adapter(
    routing_file: Path | None = None,
    settings_file: Path | None = None,
) -> ModelCallAdapter:
    routing_path = routing_file or ROUTING_FILE
    settings_path = settings_file or SETTINGS_FILE
    return ModelCallAdapter(load_routing(routing_path), settings_path)


def load_routing(path: Path) -> RoutingConfig:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("路由配置必须是映射")
    profiles = [_profile(item) for item in raw.get("profiles") or []]
    if not profiles:
        raise ValueError("路由配置至少要有一份模型档")
    aliases = [profile.alias for profile in profiles]
    if len(aliases) != len(set(aliases)):
        raise ValueError("路由配置里的模型别名不能重复")
    return RoutingConfig(
        adapter_version=str(raw["adapter_version"]),
        settings_version=str(raw["settings_version"]),
        routing_strategy=str(raw["routing_strategy"]),
        profiles=profiles,
    )


def load_model_pool(path: Path) -> dict[str, str]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    pool = raw.get("model_pool") if isinstance(raw, dict) else None
    if not isinstance(pool, dict) or not pool:
        raise ValueError("模型别名配置缺少 model_pool")
    resolved: dict[str, str] = {}
    for alias, profile_name in pool.items():
        if not isinstance(alias, str) or not isinstance(profile_name, str):
            raise ValueError("model_pool 的别名和配置档都必须是字符串")
        resolved[alias] = profile_name
    return resolved


def load_model_profiles(path: Path) -> dict[str, str]:
    """settings.yaml 的 model_profiles：配置档名 → 供应商模型名。"""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    profiles = raw.get("model_profiles") if isinstance(raw, dict) else None
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("模型配置缺少 model_profiles")
    resolved: dict[str, str] = {}
    for name, item in profiles.items():
        model = item.get("model") if isinstance(item, dict) else None
        if not isinstance(name, str) or not isinstance(model, str) or not model.strip():
            raise ValueError("model_profiles 的配置档名和 model 都必须是非空字符串")
        resolved[name] = model.strip()
    return resolved


def new_cost_id() -> str:
    return f"cost_{uuid4().hex[:12]}"


def api_key_available() -> bool:
    """没有密钥时不请求供应商。密钥只从环境变量读取，不写进记录。"""
    if os.getenv("OPENAI_API_KEY"):
        return True
    env_file = _find_env_file()
    if env_file is None:
        return False
    from dotenv import load_dotenv

    load_dotenv(env_file)
    return bool(os.getenv("OPENAI_API_KEY"))


def _profile(item: Any) -> ModelProfile:
    if not isinstance(item, dict):
        raise ValueError("模型档必须是映射")
    level = str(item["allowed_data_level"])
    if level not in _DATA_LEVELS:
        raise ValueError(f"无法识别的数据等级 {level}")
    return ModelProfile(
        name=str(item["name"]),
        quality_tier=str(item["quality_tier"]),
        max_context=int(item["max_context"]),
        cost_per_1k_tokens=float(item["cost_per_1k_tokens"]),
        deployment=str(item["deployment"]),
        allowed_data_level=level,  # type: ignore[arg-type]
        alias=str(item["alias"]),
        version=str(item["version"]),
        upstream_model=str(item["upstream_model"]),
    )


def _find_env_file() -> Path | None:
    for directory in (PACKAGE, *PACKAGE.parents):
        env_file = directory / ".env"
        if env_file.is_file():
            return env_file
    return None
