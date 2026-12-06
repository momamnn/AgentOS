"""运行时配置层。

只收进程级参数：监听地址、MCP、队列 worker、模型超时和 OPA。
模型路由、提示词、策略规则仍留在各自的 YAML/Rego 文件里。
"""

from __future__ import annotations

import json
import logging
import math
import os
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType


class SettingsError(ValueError):
    """运行时配置不可用。"""


_dotenv_loaded = False
logger = logging.getLogger(__name__)

_SECRET_KEYS = frozenset(
    {
        "OPENAI_API_KEY",
        "ASSISTANT_EMBEDDING_API_KEY",
        "PURCHASE_OS_APPROVAL_SECRET",
        "AGENTOS_MCP_TOKEN",
        "AGENTOS_MCP_TOKENS",
        "AGENTOS_MCP_USER_TOKENS",
        "AGENTOS_MCP_ROUTES",
        "AGENTOS_MCP_READ_TOKEN",
        "AGENTOS_MCP_WRITE_TOKEN",
        "PURCHASE_OS_REGISTRY_TOKEN",
    }
)


def _secrets_disabled() -> bool:
    return _env("PURCHASE_OS_SECRETS_DISABLE").lower() in {"1", "true", "yes", "on"}


def _find_secrets_file() -> Path | None:
    explicit = _env("PURCHASE_OS_SECRETS_FILE")
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise SettingsError(f"PURCHASE_OS_SECRETS_FILE 文件不存在：{path}")
        return path
    start = Path(__file__).resolve().parent
    for directory in (start, *start.parents):
        candidate = directory / ".env.secrets"
        if candidate.is_file():
            return candidate
    return None


def _find_config_env_file() -> Path | None:
    explicit = _env("PURCHASE_OS_ENV_FILE")
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise SettingsError(f"PURCHASE_OS_ENV_FILE 文件不存在：{path}")
        return path
    source = _source_root()
    candidates = []
    if source is not None:
        candidates.append(source / ".env")
    candidates.append(Path.cwd() / ".env")
    for path in candidates:
        if path.is_file():
            return path
    return None


def _reject_secret_keys(path: Path) -> None:
    from dotenv import dotenv_values

    found = sorted(set(dotenv_values(path)) & _SECRET_KEYS)
    if found:
        names = "、".join(found)
        raise SettingsError(f"{path} 包含密钥变量 {names}；请移到 .env.secrets")


def _load_env_file(path: Path, kind: str) -> None:
    from dotenv import load_dotenv

    load_dotenv(path, override=False)
    logger.info("已加载%s文件：%s", kind, path)


def load_environment_files() -> None:
    """加载 .env.secrets 和 .env；真实环境变量优先，进程内只加载一次。"""
    global _dotenv_loaded
    if _dotenv_loaded:
        return

    if not _secrets_disabled():
        secrets = _find_secrets_file()
        if secrets is not None:
            _load_env_file(secrets, "密钥")

    config = _find_config_env_file()
    if config is not None:
        _reject_secret_keys(config)
        _load_env_file(config, "环境")

    _dotenv_loaded = True


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _mcp_tokens() -> Mapping[str, str]:
    """AGENTOS_MCP_TOKENS 是 token → principal 的 JSON 对象。"""
    raw = _env("AGENTOS_MCP_TOKENS")
    if not raw:
        return MappingProxyType({})
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise SettingsError(f"AGENTOS_MCP_TOKENS 不是合法 JSON：{exc}") from exc
    if not isinstance(payload, dict):
        raise SettingsError("AGENTOS_MCP_TOKENS 必须是对象")
    tokens: dict[str, str] = {}
    for token, principal in payload.items():
        token_text = str(token or "").strip()
        principal_text = str(principal or "").strip()
        if not token_text or not principal_text:
            raise SettingsError("AGENTOS_MCP_TOKENS 的 token/principal 不能为空")
        tokens[token_text] = principal_text
    return MappingProxyType(tokens)


def _mcp_user_tokens() -> Mapping[str, Mapping[str, str]]:
    """AGENTOS_MCP_USER_TOKENS 是 token → claims 的 JSON 对象。"""
    raw = _env("AGENTOS_MCP_USER_TOKENS")
    if not raw:
        return MappingProxyType({})
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise SettingsError(f"AGENTOS_MCP_USER_TOKENS 不是合法 JSON：{exc}") from exc
    if not isinstance(payload, dict):
        raise SettingsError("AGENTOS_MCP_USER_TOKENS 必须是对象")
    result: dict[str, Mapping[str, str]] = {}
    for token, claims in payload.items():
        token_text = str(token or "").strip()
        if not token_text or not isinstance(claims, dict):
            raise SettingsError("AGENTOS_MCP_USER_TOKENS 的 token/claims 不合法")
        if not claims:
            raise SettingsError("AGENTOS_MCP_USER_TOKENS 的 claims 不能为空")
        normalized: dict[str, str] = {}
        for key, value in claims.items():
            key_text = str(key).strip()
            value_text = str(value).strip()
            if not key_text or not value_text:
                raise SettingsError("AGENTOS_MCP_USER_TOKENS 的 claim 不能为空")
            normalized[key_text] = value_text
        result[token_text] = MappingProxyType(normalized)
    return MappingProxyType(result)


def _mcp_routes() -> tuple[Mapping[str, str], ...]:
    """AGENTOS_MCP_ROUTES 是 [{name,url,token}] 的 JSON 数组。"""
    raw = _env("AGENTOS_MCP_ROUTES")
    if not raw:
        return ()
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise SettingsError(f"AGENTOS_MCP_ROUTES 不是合法 JSON：{exc}") from exc
    if not isinstance(payload, list):
        raise SettingsError("AGENTOS_MCP_ROUTES 必须是数组")
    routes: list[Mapping[str, str]] = []
    for item in payload:
        if not isinstance(item, dict):
            raise SettingsError("AGENTOS_MCP_ROUTES 的每一项必须是对象")
        name = str(item.get("name") or "").strip()
        url = str(item.get("url") or "").strip()
        if not name or not url:
            raise SettingsError("AGENTOS_MCP_ROUTES 每项必须有 name/url")
        routes.append(
            MappingProxyType(
                {
                    "name": name,
                    "url": url,
                    "token": str(item.get("token") or ""),
                }
            )
        )
    return tuple(routes)


def _int(name: str, default: int, *, minimum: int = 0, maximum: int | None = None) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise SettingsError(f"{name} 必须是整数：{raw!r}") from exc
    if value < minimum:
        raise SettingsError(f"{name} 不能小于 {minimum}：{value}")
    if maximum is not None and value > maximum:
        raise SettingsError(f"{name} 不能大于 {maximum}：{value}")
    return value


def _float(
    name: str,
    default: float,
    *,
    minimum: float = 0.0,
    maximum: float | None = None,
) -> float:
    raw = _env(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise SettingsError(f"{name} 必须是数字：{raw!r}") from exc
    if not math.isfinite(value):
        raise SettingsError(f"{name} 必须是有限数字：{raw!r}")
    if value < minimum:
        raise SettingsError(f"{name} 不能小于 {minimum}：{value}")
    if maximum is not None and value > maximum:
        raise SettingsError(f"{name} 不能大于 {maximum}：{value}")
    return value


def _optional_bool(name: str) -> bool | None:
    raw = _env(name).lower()
    if not raw:
        return None
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise SettingsError(f"{name} 必须是布尔值 true/false：{raw!r}")


def _optional_path(name: str) -> Path | None:
    raw = _env(name)
    return Path(raw).expanduser() if raw else None


def _source_root() -> Path | None:
    """源码树根；安装后的包不应把数据写进 site-packages。"""
    configured = _env("PURCHASE_OS_PROJECT_ROOT")
    if configured:
        candidate = Path(configured).expanduser()
        if (candidate / "backend" / "pyproject.toml").is_file() or (
            candidate / "pyproject.toml"
        ).is_file():
            return candidate
    for parent in Path(__file__).resolve().parents:
        if (parent / "backend" / "pyproject.toml").is_file():
            return parent
    return None


def _user_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(
            _env("LOCALAPPDATA")
            or _env("APPDATA")
            or str(Path.home() / "AppData" / "Local")
        )
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(_env("XDG_DATA_HOME") or str(Path.home() / ".local" / "share"))
    return base / "purchase-os"


def _data_settings() -> "DataSettings":
    configured = _env("PURCHASE_OS_DATA_DIR")
    if configured:
        root = Path(configured).expanduser()
    else:
        source = _source_root()
        root = source / "var" if source is not None else _user_data_dir()
    assistant = _optional_path("PURCHASE_OS_ASSISTANT_DIR") or root / "assistant"
    return DataSettings(
        dir=root,
        task_db=_optional_path("PURCHASE_OS_TASK_DB") or root / "tasks.sqlite3",
        number_db=_optional_path("PURCHASE_OS_NUMBER_DB") or root / "document_numbers.sqlite3",
        usage_db=_optional_path("PURCHASE_OS_USAGE_DB") or root / "llm_usage.sqlite3",
        assistant_dir=assistant,
        assistant_queue=_optional_path("PURCHASE_OS_ASSISTANT_QUEUE") or assistant / "queue.sqlite3",
        snapshot_dir=_optional_path("PURCHASE_OS_SNAPSHOT_DIR") or root / "memory_store",
        approval_db=_optional_path("PURCHASE_OS_APPROVAL_DB") or root / "approvals.sqlite3",
        users_file=root / "users.json",
        max_write_bytes=_int(
            "PURCHASE_OS_MAX_WRITE_BYTES",
            8 * 1024 * 1024,
            minimum=1024,
            maximum=64 * 1024 * 1024,
        ),
        sandbox_audit=_optional_path("PURCHASE_OS_SANDBOX_AUDIT") or root / "sandbox_audit.jsonl",
        login_db=_optional_path("PURCHASE_OS_SESSION_DB") or root / "login_sessions.sqlite3",
        memory_db=_optional_path("PURCHASE_OS_MEMORY_DB") or root / "assistant_memory.sqlite3",
        metrics_db=_optional_path("PURCHASE_OS_METRICS_DB") or root / "task_conflict_metrics.sqlite3",
    )


@dataclass(frozen=True, slots=True)
class ServerSettings:
    host: str = "127.0.0.1"
    port: int = 8780
    frontend_dir: Path | None = None


@dataclass(frozen=True, slots=True)
class McpSettings:
    host: str = "127.0.0.1"
    port: int = 8765
    path: str = "/mcp"
    token: str = field(default="", repr=False)
    tokens: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({}),
        repr=False,
    )
    tls_cert: Path | None = None
    tls_key: Path | None = None
    tls_ca: Path | None = None
    mtls_ca: Path | None = None
    mtls_cert: Path | None = None
    mtls_key: Path | None = None
    tools_ttl_seconds: float = 30.0
    user_tokens: Mapping[str, Mapping[str, str]] = field(
        default_factory=lambda: MappingProxyType({}),
        repr=False,
    )
    jwt_public_key: str = ""
    jwt_jwks_uri: str = ""
    jwt_issuer: str = ""
    jwt_audience: str = ""
    jwt_algorithm: str = "RS256"
    read_url: str = ""
    write_url: str = ""
    read_token: str = field(default="", repr=False)
    write_token: str = field(default="", repr=False)
    routes: tuple[Mapping[str, str], ...] = field(default=(), repr=False)
    tool_set: str = "all"
    max_request_bytes: int = 1_048_576
    max_response_bytes: int = 1_000_000
    max_concurrency: int = 8
    max_tenant_concurrency: int = 2
    max_connections: int = 100
    rate_per_second: float = 20.0
    rate_burst: int = 40
    concurrency_wait_seconds: float = 5.0


@dataclass(frozen=True, slots=True)
class WorkerSettings:
    poll_seconds: float = 0.5
    retry_seconds: float = 2.0
    max_retry_seconds: float = 30.0


@dataclass(frozen=True, slots=True)
class LlmSettings:
    live: bool | None = None
    timeout_seconds: float = 30.0
    retries: int = 1


@dataclass(frozen=True, slots=True)
class OpaSettings:
    url: str | None = None
    timeout_seconds: float = 5.0


@dataclass(frozen=True, slots=True)
class ApprovalSettings:
    secret: str = field(default="", repr=False)
    ttl_seconds: int = 900
    claim_ttl_seconds: int = 300


@dataclass(frozen=True, slots=True)
class AssistantSettings:
    react_reflection: bool = False
    context_max_tokens: int = 4000
    memory_vector_enabled: bool = False
    memory_top_k: int = 5
    memory_ttl_days: int = 30
    memory_min_score: float = 1.0
    memory_decay_days: int = 7
    embedding_url: str = ""
    embedding_model: str = "text-embedding-3-small"
    embedding_api_key: str = field(default="", repr=False)
    embedding_timeout_seconds: int = 8
    embedding_retries: int = 1
    embedding_batch_size: int = 32
    memory_shared_tenants: tuple[str, ...] = ()
    conflict_failure_threshold: float = 0.2
    conflict_alert_min_operations: int = 20
    conflict_history_days: int = 30


@dataclass(frozen=True, slots=True)
class RegistrySettings:
    host: str = "127.0.0.1"
    port: int = 8770
    token: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True)
class SessionSettings:
    ttl_seconds: int = 8 * 60 * 60


@dataclass(frozen=True, slots=True)
class DataSettings:
    dir: Path
    task_db: Path
    number_db: Path
    usage_db: Path
    assistant_dir: Path
    assistant_queue: Path
    snapshot_dir: Path
    approval_db: Path
    users_file: Path
    max_write_bytes: int = 8 * 1024 * 1024
    sandbox_audit: Path | None = None
    login_db: Path | None = None
    memory_db: Path | None = None
    metrics_db: Path | None = None


@dataclass(frozen=True, slots=True)
class Settings:
    server: ServerSettings
    mcp: McpSettings
    worker: WorkerSettings
    llm: LlmSettings
    opa: OpaSettings
    approval: ApprovalSettings
    data: DataSettings
    assistant: AssistantSettings = AssistantSettings()
    registry: RegistrySettings = RegistrySettings()
    session: SessionSettings = SessionSettings()


def _server_settings() -> ServerSettings:
    return ServerSettings(
        host=_env("PURCHASE_OS_HOST") or "127.0.0.1",
        port=_int("PURCHASE_OS_PORT", 8780, maximum=65535),
        frontend_dir=_optional_path("PURCHASE_OS_FRONTEND_DIR"),
    )


def _mcp_settings() -> McpSettings:
    return McpSettings(
        host=_env("AGENTOS_MCP_HOST") or "127.0.0.1",
        port=_int("AGENTOS_MCP_PORT", 8765, maximum=65535),
        path=_env("AGENTOS_MCP_PATH") or "/mcp",
        token=_env("AGENTOS_MCP_TOKEN"),
        tokens=_mcp_tokens(),
        tls_cert=_optional_path("AGENTOS_MCP_TLS_CERT"),
        tls_key=_optional_path("AGENTOS_MCP_TLS_KEY"),
        tls_ca=_optional_path("AGENTOS_MCP_TLS_CA"),
        mtls_ca=_optional_path("AGENTOS_MCP_MTLS_CA"),
        mtls_cert=_optional_path("AGENTOS_MCP_MTLS_CERT"),
        mtls_key=_optional_path("AGENTOS_MCP_MTLS_KEY"),
        tools_ttl_seconds=_float("AGENTOS_MCP_TOOLS_TTL", 30.0, minimum=0.1),
        user_tokens=_mcp_user_tokens(),
        jwt_public_key=_env("AGENTOS_MCP_JWT_PUBLIC_KEY"),
        jwt_jwks_uri=_env("AGENTOS_MCP_JWT_JWKS_URI"),
        jwt_issuer=_env("AGENTOS_MCP_JWT_ISSUER"),
        jwt_audience=_env("AGENTOS_MCP_JWT_AUDIENCE"),
        jwt_algorithm=_env("AGENTOS_MCP_JWT_ALGORITHM") or "RS256",
        read_url=_env("AGENTOS_MCP_READ_URL"),
        write_url=_env("AGENTOS_MCP_WRITE_URL"),
        read_token=_env("AGENTOS_MCP_READ_TOKEN"),
        write_token=_env("AGENTOS_MCP_WRITE_TOKEN"),
        routes=_mcp_routes(),
        tool_set=(_env("PURCHASE_OS_MCP_TOOL_SET") or "all").lower(),
        max_request_bytes=_int(
            "AGENTOS_MCP_MAX_REQUEST_BYTES",
            1_048_576,
            minimum=1024,
            maximum=64 * 1024 * 1024,
        ),
        max_response_bytes=_int(
            "AGENTOS_MCP_MAX_RESPONSE_BYTES",
            1_000_000,
            minimum=1024,
            maximum=64 * 1024 * 1024,
        ),
        max_concurrency=_int(
            "AGENTOS_MCP_MAX_CONCURRENCY",
            8,
            minimum=1,
            maximum=128,
        ),
        max_tenant_concurrency=_int(
            "AGENTOS_MCP_MAX_TENANT_CONCURRENCY",
            2,
            minimum=1,
            maximum=128,
        ),
        max_connections=_int(
            "AGENTOS_MCP_MAX_CONNECTIONS",
            100,
            minimum=1,
            maximum=10000,
        ),
        rate_per_second=_float("AGENTOS_MCP_RATE_PER_SECOND", 20.0, minimum=0.1),
        rate_burst=_int(
            "AGENTOS_MCP_RATE_BURST",
            40,
            minimum=1,
            maximum=10000,
        ),
        concurrency_wait_seconds=_float(
            "AGENTOS_MCP_CONCURRENCY_WAIT",
            5.0,
            minimum=0.1,
        ),
    )


def _worker_settings() -> WorkerSettings:
    return WorkerSettings(
        poll_seconds=_float("PURCHASE_OS_WORKER_POLL", 0.5, minimum=0.001),
        retry_seconds=_float("PURCHASE_OS_WORKER_RETRY", 2.0, minimum=0.001),
        max_retry_seconds=_float("PURCHASE_OS_WORKER_MAX_RETRY", 30.0, minimum=0.001),
    )


def _llm_settings() -> LlmSettings:
    return LlmSettings(
        live=_optional_bool("AGENTOS_LLM_LIVE"),
        timeout_seconds=_float("AGENTOS_LLM_TIMEOUT", 30.0, minimum=0.001),
        retries=_int("AGENTOS_LLM_RETRIES", 1, minimum=0, maximum=3),
    )


def _opa_settings() -> OpaSettings:
    return OpaSettings(
        url=_env("OPA_URL") or None,
        timeout_seconds=_float("OPA_TIMEOUT", 5.0, minimum=0.001),
    )


def _approval_settings() -> ApprovalSettings:
    return ApprovalSettings(
        secret=_env("PURCHASE_OS_APPROVAL_SECRET"),
        ttl_seconds=_int(
            "PURCHASE_OS_APPROVAL_TTL_SECONDS",
            900,
            minimum=1,
            maximum=86400,
        ),
        claim_ttl_seconds=_int(
            "PURCHASE_OS_APPROVAL_CLAIM_TTL_SECONDS",
            300,
            minimum=1,
            maximum=3600,
        ),
    )


def _assistant_settings() -> AssistantSettings:
    return AssistantSettings(
        react_reflection=bool(_optional_bool("ASSISTANT_REACT_REFLECTION")),
        context_max_tokens=_int(
            "ASSISTANT_CONTEXT_MAX_TOKENS",
            4000,
            minimum=256,
            maximum=32000,
        ),
        memory_vector_enabled=bool(_optional_bool("ASSISTANT_MEMORY_VECTOR")),
        memory_top_k=_int(
            "ASSISTANT_MEMORY_TOP_K",
            5,
            minimum=1,
            maximum=20,
        ),
        memory_ttl_days=_int(
            "ASSISTANT_MEMORY_TTL_DAYS",
            30,
            minimum=1,
            maximum=3650,
        ),
        memory_min_score=_float(
            "ASSISTANT_MEMORY_MIN_SCORE",
            1.0,
            minimum=0.0,
        ),
        memory_decay_days=_int(
            "ASSISTANT_MEMORY_DECAY_DAYS",
            7,
            minimum=1,
            maximum=365,
        ),
        embedding_url=_env("ASSISTANT_EMBEDDING_URL"),
        embedding_model=_env("ASSISTANT_EMBEDDING_MODEL")
        or "text-embedding-3-small",
        embedding_api_key=_env("ASSISTANT_EMBEDDING_API_KEY"),
        embedding_timeout_seconds=_int(
            "ASSISTANT_EMBEDDING_TIMEOUT_SECONDS",
            8,
            minimum=1,
            maximum=60,
        ),
        embedding_retries=_int(
            "ASSISTANT_EMBEDDING_RETRIES",
            1,
            minimum=0,
            maximum=3,
        ),
        embedding_batch_size=_int(
            "ASSISTANT_EMBEDDING_BATCH_SIZE",
            32,
            minimum=1,
            maximum=128,
        ),
        memory_shared_tenants=tuple(
            item.strip()
            for item in _env("ASSISTANT_MEMORY_SHARED_TENANTS").split(",")
            if item.strip()
        ),
        conflict_failure_threshold=_float(
            "ASSISTANT_CONFLICT_FAILURE_THRESHOLD",
            0.2,
            minimum=0.0,
            maximum=1.0,
        ),
        conflict_alert_min_operations=_int(
            "ASSISTANT_CONFLICT_ALERT_MIN_OPERATIONS",
            20,
            minimum=1,
            maximum=100000,
        ),
        conflict_history_days=_int(
            "ASSISTANT_CONFLICT_HISTORY_DAYS",
            30,
            minimum=1,
            maximum=3650,
        ),
    )


def _registry_settings() -> RegistrySettings:
    return RegistrySettings(
        host=_env("PURCHASE_OS_REGISTRY_HOST") or "127.0.0.1",
        port=_int("PURCHASE_OS_REGISTRY_PORT", 8770, maximum=65535),
        token=_env("PURCHASE_OS_REGISTRY_TOKEN"),
    )


def _session_settings() -> SessionSettings:
    return SessionSettings(
        ttl_seconds=_int(
            "PURCHASE_OS_SESSION_TTL_SECONDS",
            8 * 60 * 60,
            minimum=60,
            maximum=30 * 24 * 60 * 60,
        ),
    )


def load_settings() -> Settings:
    """解析环境变量并加载 .env；只做解析和单字段范围校验。

    不校验审批密钥、不创建数据目录，也不做跨字段校验；这些由
    settings() 的缓存初始化或 validate_settings() 负责。
    """
    load_environment_files()
    return Settings(
        data=_data_settings(),
        server=_server_settings(),
        mcp=_mcp_settings(),
        worker=_worker_settings(),
        llm=_llm_settings(),
        opa=_opa_settings(),
        approval=_approval_settings(),
        assistant=_assistant_settings(),
        registry=_registry_settings(),
        session=_session_settings(),
    )


_settings: Settings | None = None
_cached_settings: Settings | None = None


def settings() -> Settings:
    """返回显式注入或启动后缓存的配置。

    显式注入由 set_settings() 放入，不在 settings() 里校验；环境变量
    快照在首次写入缓存前由 _validate_settings() 校验。只有
    reload_settings() 或 set_settings() 会改变返回对象。
    """
    global _cached_settings
    if _settings is not None:
        return _settings
    if _cached_settings is None:
        _cached_settings = _validate_settings(load_settings())
    return _cached_settings


def reload_settings() -> Settings:
    """显式重新读取环境变量并刷新缓存。"""
    global _settings, _cached_settings, _dotenv_loaded
    _settings = None
    _cached_settings = None
    _dotenv_loaded = False
    return settings()


def set_settings(value: Settings | None) -> None:
    """测试注入配置：传入对象不校验；传 None 取消注入并清掉环境快照。"""
    global _settings, _cached_settings
    _settings = value
    _cached_settings = None


def validate_settings(value: Settings | None = None) -> Settings:
    """校验并返回。无参时校验当前生效配置；已缓存的环境快照不重复校验。"""
    if value is not None:
        return _validate_settings(value)
    current = settings()
    if _settings is not None:
        return _validate_settings(current)
    return current


def _validate_settings(found: Settings) -> Settings:
    """校验配置并确保数据目录可写；不读取 settings() 缓存。"""
    if found.server.frontend_dir is not None and not found.server.frontend_dir.is_dir():
        raise SettingsError(f"前端目录不存在：{found.server.frontend_dir}")
    if not found.approval.secret.strip():
        raise SettingsError("PURCHASE_OS_APPROVAL_SECRET 必须显式设置")
    if bool(found.mcp.tls_cert) != bool(found.mcp.tls_key):
        raise SettingsError("AGENTOS_MCP_TLS_CERT 和 AGENTOS_MCP_TLS_KEY 必须同时设置")
    if bool(found.mcp.mtls_cert) != bool(found.mcp.mtls_key):
        raise SettingsError("AGENTOS_MCP_MTLS_CERT 和 AGENTOS_MCP_MTLS_KEY 必须同时设置")
    for label, path in (
        ("AGENTOS_MCP_TLS_CERT", found.mcp.tls_cert),
        ("AGENTOS_MCP_TLS_KEY", found.mcp.tls_key),
        ("AGENTOS_MCP_TLS_CA", found.mcp.tls_ca),
        ("AGENTOS_MCP_MTLS_CA", found.mcp.mtls_ca),
        ("AGENTOS_MCP_MTLS_CERT", found.mcp.mtls_cert),
        ("AGENTOS_MCP_MTLS_KEY", found.mcp.mtls_key),
    ):
        if path is not None and not path.is_file():
            raise SettingsError(f"{label} 文件不存在：{path}")
    if found.mcp.jwt_public_key and found.mcp.jwt_jwks_uri:
        raise SettingsError("AGENTOS_MCP_JWT_PUBLIC_KEY 和 AGENTOS_MCP_JWT_JWKS_URI 只能设置一个")
    if found.mcp.tool_set not in {"all", "read", "write"}:
        raise SettingsError("PURCHASE_OS_MCP_TOOL_SET 只能是 all/read/write")
    if not str(found.mcp.path).startswith("/"):
        raise SettingsError("AGENTOS_MCP_PATH 必须以 / 开头")
    for token, claims in found.mcp.user_tokens.items():
        if not str(token).strip() or not isinstance(claims, Mapping) or not claims:
            raise SettingsError("AGENTOS_MCP_USER_TOKENS 的 token/claims 不能为空")
        for key, value in claims.items():
            if not str(key).strip() or not str(value).strip():
                raise SettingsError("AGENTOS_MCP_USER_TOKENS 的 claim 不能为空")
    if found.mcp.max_tenant_concurrency > found.mcp.max_concurrency:
        raise SettingsError(
            "AGENTOS_MCP_MAX_TENANT_CONCURRENCY 不能大于 AGENTOS_MCP_MAX_CONCURRENCY"
        )
    if found.session.ttl_seconds <= 0:
        raise SettingsError("PURCHASE_OS_SESSION_TTL_SECONDS 必须大于 0")
    if found.worker.max_retry_seconds < found.worker.retry_seconds:
        raise SettingsError("PURCHASE_OS_WORKER_MAX_RETRY 不能小于 PURCHASE_OS_WORKER_RETRY")
    if not 0.0 <= found.assistant.conflict_failure_threshold <= 1.0:
        raise SettingsError("ASSISTANT_CONFLICT_FAILURE_THRESHOLD 必须在 0-1 之间")

    root = found.data.dir
    try:
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=root, prefix=".write-check-", delete=True):
            pass
    except OSError as exc:
        raise SettingsError(f"数据目录不可写：{root}（{exc}）") from exc
    return found


def effective_config(value: Settings | None = None) -> str:
    """启动日志用的有效配置摘要；不包含任何密钥。"""
    found = settings() if value is None else value
    frontend = str(found.server.frontend_dir) if found.server.frontend_dir else "自动查找"
    live = "未设置" if found.llm.live is None else str(found.llm.live).lower()
    return " ".join(
        (
            f"server={found.server.host}:{found.server.port}",
            f"mcp={found.mcp.host}:{found.mcp.port}{found.mcp.path}",
            f"mcp_token={'set' if found.mcp.token else 'unset'}",
            f"mcp_tls={'on' if found.mcp.tls_cert else 'off'}",
            f"worker_poll={found.worker.poll_seconds}s",
            f"llm_timeout={found.llm.timeout_seconds}s",
            f"llm_retries={found.llm.retries}",
            f"llm_live={live}",
            f"react_reflection={str(found.assistant.react_reflection).lower()}",
            f"context_max_tokens={found.assistant.context_max_tokens}",
            f"memory_vector={'on' if found.assistant.memory_vector_enabled else 'off'}",
            f"memory_min_score={found.assistant.memory_min_score}",
            f"memory_decay_days={found.assistant.memory_decay_days}",
            f"embedding={'external' if found.assistant.embedding_url else 'local'}",
            f"conflict_alert={found.assistant.conflict_failure_threshold}",
            f"session_ttl={found.session.ttl_seconds}s",
            f"registry={found.registry.host}:{found.registry.port}",
            f"opa_timeout={found.opa.timeout_seconds}s",
            f"data={found.data.dir}",
            f"frontend={frontend}",
        )
    )
