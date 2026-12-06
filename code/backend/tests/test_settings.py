"""运行时配置层的默认值、环境变量和替换入口。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.settings import (  # noqa: E402
    ApprovalSettings,
    AssistantSettings,
    LlmSettings,
    McpSettings,
    OpaSettings,
    RegistrySettings,
    ServerSettings,
    Settings,
    SettingsError,
    WorkerSettings,
    effective_config,
    load_environment_files,
    load_settings,
    reload_settings,
    set_settings,
    settings,
    validate_settings,
)
from purchase_os.mcp_link.endpoint import mcp_server_url  # noqa: E402
from purchase_os.llm.adapter import api_key_available  # noqa: E402
from purchase_os.runtime.queue_worker import worker_timing  # noqa: E402
from purchase_os.api.routes.static import frontend_asset  # noqa: E402
import purchase_os.settings as settings_module  # noqa: E402

KEYS = {
    "PURCHASE_OS_HOST": "",
    "PURCHASE_OS_PORT": "",
    "PURCHASE_OS_FRONTEND_DIR": "",
    "PURCHASE_OS_MAX_WRITE_BYTES": "",
    "PURCHASE_OS_ENV_FILE": "",
    "PURCHASE_OS_APPROVAL_SECRET": "",
    "PURCHASE_OS_SANDBOX_AUDIT": "",
    "AGENTOS_MCP_HOST": "",
    "AGENTOS_MCP_PORT": "",
    "AGENTOS_MCP_PATH": "",
    "AGENTOS_MCP_TOKEN": "",
    "AGENTOS_MCP_TOKENS": "",
    "AGENTOS_MCP_TLS_CERT": "",
    "AGENTOS_MCP_TLS_KEY": "",
    "AGENTOS_MCP_TLS_CA": "",
    "AGENTOS_MCP_MTLS_CA": "",
    "AGENTOS_MCP_MTLS_CERT": "",
    "AGENTOS_MCP_MTLS_KEY": "",
    "AGENTOS_MCP_USER_TOKENS": "",
    "AGENTOS_MCP_JWT_PUBLIC_KEY": "",
    "AGENTOS_MCP_JWT_JWKS_URI": "",
    "AGENTOS_MCP_JWT_ISSUER": "",
    "AGENTOS_MCP_JWT_AUDIENCE": "",
    "AGENTOS_MCP_JWT_ALGORITHM": "",
    "AGENTOS_MCP_TOOLS_TTL": "",
    "AGENTOS_MCP_READ_URL": "",
    "AGENTOS_MCP_WRITE_URL": "",
    "AGENTOS_MCP_READ_TOKEN": "",
    "AGENTOS_MCP_WRITE_TOKEN": "",
    "AGENTOS_MCP_ROUTES": "",
    "PURCHASE_OS_MCP_TOOL_SET": "",
    "AGENTOS_MCP_MAX_REQUEST_BYTES": "",
    "AGENTOS_MCP_MAX_RESPONSE_BYTES": "",
    "AGENTOS_MCP_MAX_CONCURRENCY": "",
    "AGENTOS_MCP_MAX_TENANT_CONCURRENCY": "",
    "AGENTOS_MCP_MAX_CONNECTIONS": "",
    "AGENTOS_MCP_RATE_PER_SECOND": "",
    "AGENTOS_MCP_RATE_BURST": "",
    "AGENTOS_MCP_CONCURRENCY_WAIT": "",
    "PURCHASE_OS_WORKER_POLL": "",
    "PURCHASE_OS_WORKER_RETRY": "",
    "PURCHASE_OS_WORKER_MAX_RETRY": "",
    "AGENTOS_LLM_LIVE": "",
    "AGENTOS_LLM_TIMEOUT": "",
    "AGENTOS_LLM_RETRIES": "",
    "OPA_URL": "",
    "OPA_TIMEOUT": "",
    "ASSISTANT_REACT_REFLECTION": "",
    "ASSISTANT_CONTEXT_MAX_TOKENS": "",
    "ASSISTANT_MEMORY_VECTOR": "",
    "ASSISTANT_MEMORY_TOP_K": "",
    "ASSISTANT_MEMORY_TTL_DAYS": "",
    "ASSISTANT_MEMORY_MIN_SCORE": "",
    "ASSISTANT_MEMORY_DECAY_DAYS": "",
    "ASSISTANT_EMBEDDING_URL": "",
    "ASSISTANT_EMBEDDING_MODEL": "",
    "ASSISTANT_EMBEDDING_API_KEY": "",
    "ASSISTANT_EMBEDDING_TIMEOUT_SECONDS": "",
    "ASSISTANT_EMBEDDING_RETRIES": "",
    "ASSISTANT_EMBEDDING_BATCH_SIZE": "",
    "ASSISTANT_MEMORY_SHARED_TENANTS": "",
    "ASSISTANT_CONFLICT_FAILURE_THRESHOLD": "",
    "ASSISTANT_CONFLICT_ALERT_MIN_OPERATIONS": "",
    "ASSISTANT_CONFLICT_HISTORY_DAYS": "",
    "PURCHASE_OS_MEMORY_DB": "",
    "PURCHASE_OS_METRICS_DB": "",
    "PURCHASE_OS_REGISTRY_HOST": "",
    "PURCHASE_OS_REGISTRY_PORT": "",
    "PURCHASE_OS_REGISTRY_TOKEN": "",
    "PURCHASE_OS_SESSION_TTL_SECONDS": "",
    "PURCHASE_OS_SESSION_DB": "",
}


def _settings_with_frontend(path: Path) -> Settings:
    base = load_settings()
    return Settings(
        server=ServerSettings(frontend_dir=path),
        mcp=McpSettings(),
        worker=WorkerSettings(),
        llm=LlmSettings(),
        opa=OpaSettings(),
        approval=ApprovalSettings(secret="test-approval-secret"),
        data=base.data,
    )


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        set_settings(None)

    def tearDown(self) -> None:
        set_settings(None)

    def test_defaults(self) -> None:
        with patch.dict(os.environ, KEYS):
            found = load_settings()
        self.assertEqual(found.server.host, "127.0.0.1")
        self.assertEqual(found.server.port, 8780)
        self.assertEqual(found.mcp.port, 8765)
        self.assertEqual(found.mcp.path, "/mcp")
        self.assertEqual(found.mcp.token, "")
        self.assertEqual(found.mcp.tools_ttl_seconds, 30.0)
        self.assertEqual(found.mcp.user_tokens, {})
        self.assertEqual(found.mcp.jwt_algorithm, "RS256")
        self.assertEqual(found.mcp.tool_set, "all")
        self.assertEqual(found.mcp.read_url, "")
        self.assertEqual(found.mcp.routes, ())
        self.assertEqual(found.data.max_write_bytes, 8 * 1024 * 1024)
        self.assertEqual(found.data.sandbox_audit.name, "sandbox_audit.jsonl")
        self.assertEqual(found.session.ttl_seconds, 8 * 60 * 60)
        self.assertEqual(found.mcp.max_request_bytes, 1_048_576)
        self.assertEqual(found.mcp.max_concurrency, 8)
        self.assertEqual(found.mcp.concurrency_wait_seconds, 5.0)
        self.assertEqual(found.approval.secret, "")
        self.assertEqual(found.approval.ttl_seconds, 900)
        self.assertEqual(found.worker.poll_seconds, 0.5)
        self.assertEqual(found.llm.retries, 1)
        self.assertEqual(found.opa.timeout_seconds, 5.0)
        self.assertFalse(found.assistant.react_reflection)
        self.assertEqual(found.assistant.context_max_tokens, 4000)
        self.assertFalse(found.assistant.memory_vector_enabled)
        self.assertEqual(found.assistant.memory_top_k, 5)
        self.assertEqual(found.assistant.memory_ttl_days, 30)
        self.assertEqual(found.assistant.memory_min_score, 1.0)
        self.assertEqual(found.assistant.memory_decay_days, 7)
        self.assertEqual(found.assistant.embedding_url, "")
        self.assertEqual(found.assistant.embedding_model, "text-embedding-3-small")
        self.assertEqual(found.assistant.embedding_timeout_seconds, 8)
        self.assertEqual(found.assistant.embedding_retries, 1)
        self.assertEqual(found.assistant.embedding_batch_size, 32)
        self.assertEqual(found.assistant.memory_shared_tenants, ())
        self.assertEqual(found.assistant.conflict_failure_threshold, 0.2)
        self.assertEqual(found.assistant.conflict_alert_min_operations, 20)
        self.assertEqual(found.registry.host, "127.0.0.1")
        self.assertEqual(found.registry.port, 8770)

    def test_env_overrides(self) -> None:
        env = {
            "PURCHASE_OS_HOST": "0.0.0.0",
            "PURCHASE_OS_PORT": "9000",
            "PURCHASE_OS_FRONTEND_DIR": "frontend",
            "PURCHASE_OS_MAX_WRITE_BYTES": "4096",
            "AGENTOS_MCP_HOST": "mcp.local",
            "AGENTOS_MCP_PORT": "9001",
            "AGENTOS_MCP_PATH": "/tools",
            "AGENTOS_MCP_TOKENS": '{"caller-a": "admin", "caller-b": "rd"}',
            "AGENTOS_MCP_USER_TOKENS": '{"user-token": {"principal": "admin", "user_id": "buyer_001", "tenant_id": "hy-equipment"}}',
            "AGENTOS_MCP_TOOLS_TTL": "12",
            "AGENTOS_MCP_READ_URL": "http://mcp-read:8765/mcp",
            "AGENTOS_MCP_WRITE_URL": "http://mcp-write:8766/mcp",
            "AGENTOS_MCP_READ_TOKEN": "read-token",
            "AGENTOS_MCP_WRITE_TOKEN": "write-token",
            "AGENTOS_MCP_ROUTES": '[{"name":"read-a","url":"http://read-a:8765/mcp","token":"a"}]',
            "PURCHASE_OS_MCP_TOOL_SET": "read",
            "AGENTOS_MCP_MAX_REQUEST_BYTES": "4096",
            "AGENTOS_MCP_MAX_RESPONSE_BYTES": "8192",
            "AGENTOS_MCP_MAX_CONCURRENCY": "4",
            "AGENTOS_MCP_MAX_TENANT_CONCURRENCY": "2",
            "AGENTOS_MCP_MAX_CONNECTIONS": "50",
            "AGENTOS_MCP_RATE_PER_SECOND": "5",
            "AGENTOS_MCP_RATE_BURST": "10",
            "AGENTOS_MCP_CONCURRENCY_WAIT": "2",
            "PURCHASE_OS_WORKER_POLL": "0.1",
            "PURCHASE_OS_WORKER_RETRY": "1.5",
            "PURCHASE_OS_WORKER_MAX_RETRY": "10",
            "AGENTOS_LLM_LIVE": "true",
            "AGENTOS_LLM_TIMEOUT": "12",
            "AGENTOS_LLM_RETRIES": "2",
            "OPA_URL": "http://opa:8181",
            "OPA_TIMEOUT": "3",
            "ASSISTANT_REACT_REFLECTION": "true",
            "ASSISTANT_CONTEXT_MAX_TOKENS": "2048",
            "ASSISTANT_MEMORY_VECTOR": "true",
            "ASSISTANT_MEMORY_TOP_K": "3",
            "ASSISTANT_MEMORY_TTL_DAYS": "7",
            "ASSISTANT_MEMORY_MIN_SCORE": "2.0",
            "ASSISTANT_MEMORY_DECAY_DAYS": "3",
            "ASSISTANT_EMBEDDING_URL": "http://embedding.local/v1/embeddings",
            "ASSISTANT_EMBEDDING_MODEL": "bge-m3",
            "ASSISTANT_EMBEDDING_API_KEY": "secret",
            "ASSISTANT_EMBEDDING_BATCH_SIZE": "8",
            "ASSISTANT_MEMORY_SHARED_TENANTS": "tenant-a, tenant-b",
            "ASSISTANT_CONFLICT_FAILURE_THRESHOLD": "0.5",
            "ASSISTANT_CONFLICT_ALERT_MIN_OPERATIONS": "5",
            "ASSISTANT_CONFLICT_HISTORY_DAYS": "7",
            "PURCHASE_OS_MEMORY_DB": "memory.sqlite3",
            "PURCHASE_OS_METRICS_DB": "metrics.sqlite3",
            "PURCHASE_OS_REGISTRY_HOST": "registry.local",
            "PURCHASE_OS_REGISTRY_PORT": "8771",
            "PURCHASE_OS_REGISTRY_TOKEN": "secret",
            "PURCHASE_OS_SESSION_TTL_SECONDS": "7200",
            "PURCHASE_OS_SESSION_DB": "sessions.sqlite3",
        }
        with patch.dict(os.environ, env):
            found = load_settings()
        self.assertEqual(found.server.port, 9000)
        self.assertEqual(found.mcp.path, "/tools")
        self.assertEqual(found.mcp.tokens["caller-a"], "admin")
        self.assertEqual(found.mcp.user_tokens["user-token"]["user_id"], "buyer_001")
        self.assertEqual(found.mcp.tools_ttl_seconds, 12.0)
        self.assertEqual(found.mcp.read_url, "http://mcp-read:8765/mcp")
        self.assertEqual(found.mcp.read_token, "read-token")
        self.assertEqual(found.mcp.tool_set, "read")
        self.assertEqual(found.mcp.routes[0]["name"], "read-a")
        self.assertEqual(found.data.max_write_bytes, 4096)
        self.assertEqual(found.mcp.max_request_bytes, 4096)
        self.assertEqual(found.mcp.max_concurrency, 4)
        self.assertEqual(found.mcp.rate_per_second, 5.0)
        self.assertEqual(found.mcp.concurrency_wait_seconds, 2.0)
        self.assertEqual(found.worker.poll_seconds, 0.1)
        self.assertTrue(found.llm.live)
        self.assertEqual(found.llm.retries, 2)
        self.assertEqual(found.opa.url, "http://opa:8181")
        self.assertTrue(found.assistant.react_reflection)
        self.assertEqual(found.assistant.context_max_tokens, 2048)
        self.assertTrue(found.assistant.memory_vector_enabled)
        self.assertEqual(found.assistant.memory_top_k, 3)
        self.assertEqual(found.assistant.memory_ttl_days, 7)
        self.assertEqual(found.assistant.memory_min_score, 2.0)
        self.assertEqual(found.assistant.memory_decay_days, 3)
        self.assertEqual(found.assistant.embedding_model, "bge-m3")
        self.assertEqual(found.assistant.embedding_api_key, "secret")
        self.assertEqual(found.assistant.embedding_batch_size, 8)
        self.assertEqual(found.assistant.memory_shared_tenants, ("tenant-a", "tenant-b"))
        self.assertEqual(found.assistant.conflict_failure_threshold, 0.5)
        self.assertEqual(found.assistant.conflict_alert_min_operations, 5)
        self.assertEqual(found.registry.host, "registry.local")
        self.assertEqual(found.registry.port, 8771)
        self.assertEqual(found.registry.token, "secret")
        self.assertEqual(found.session.ttl_seconds, 7200)
        self.assertEqual(found.data.login_db, Path("sessions.sqlite3"))
        self.assertEqual(found.data.memory_db, Path("memory.sqlite3"))
        self.assertEqual(found.data.metrics_db, Path("metrics.sqlite3"))

    def test_invalid_values_raise(self) -> None:
        cases = (
            ("PURCHASE_OS_PORT", "not-a-port"),
            ("AGENTOS_MCP_PORT", "70000"),
            ("PURCHASE_OS_WORKER_POLL", "-1"),
            ("AGENTOS_LLM_TIMEOUT", "0"),
            ("AGENTOS_LLM_RETRIES", "9"),
            ("PURCHASE_OS_MAX_WRITE_BYTES", "1"),
            ("ASSISTANT_REACT_REFLECTION", "tru"),
        )
        for name, value in cases:
            with self.subTest(name=name):
                with patch.dict(os.environ, {name: value}):
                    with self.assertRaises(SettingsError):
                        load_settings()

    def test_mcp_url_uses_settings(self) -> None:
        env = {
            "AGENTOS_MCP_HOST": "mcp.local",
            "AGENTOS_MCP_PORT": "9001",
            "AGENTOS_MCP_PATH": "/tools",
        }
        with patch.dict(os.environ, env):
            set_settings(load_settings())
        self.assertEqual(mcp_server_url(), "http://mcp.local:9001/tools")

    def test_worker_defaults_use_settings(self) -> None:
        env = {
            "PURCHASE_OS_WORKER_POLL": "0.1",
            "PURCHASE_OS_WORKER_RETRY": "1.5",
            "PURCHASE_OS_WORKER_MAX_RETRY": "10",
        }
        with patch.dict(os.environ, env):
            set_settings(load_settings())
        self.assertEqual(worker_timing(), (0.1, 1.5, 10.0))

    def test_frontend_asset_uses_settings(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "index.html").write_text("<html></html>", encoding="utf-8")
            set_settings(_settings_with_frontend(root))
            asset = frontend_asset("/index.html")
        self.assertIsNotNone(asset)
        self.assertEqual(asset[0], root / "index.html")

    def test_missing_explicit_frontend_fails_validation(self) -> None:
        missing = Path(tempfile.gettempdir()) / "purchase-os-missing-frontend"
        set_settings(_settings_with_frontend(missing))
        with self.assertRaises(SettingsError):
            validate_settings()

    def test_missing_approval_secret_fails_validation(self) -> None:
        base = load_settings()
        set_settings(
            Settings(
                server=ServerSettings(),
                mcp=McpSettings(),
                worker=WorkerSettings(),
                llm=LlmSettings(),
                opa=OpaSettings(),
                approval=ApprovalSettings(),
                data=base.data,
            )
        )
        with self.assertRaises(SettingsError):
            validate_settings()

    def test_settings_load_validates(self) -> None:
        with patch.dict(
            os.environ,
            {"PURCHASE_OS_APPROVAL_SECRET": "", "PURCHASE_OS_DATA_DIR": tempfile.gettempdir(), "PURCHASE_OS_SECRETS_DISABLE": "1"},
            clear=True,
        ):
            with self.assertRaises(SettingsError):
                settings()

    def test_settings_validation_does_not_recurse(self) -> None:
        env = {
            "PURCHASE_OS_APPROVAL_SECRET": "test-approval-secret",
            "PURCHASE_OS_DATA_DIR": tempfile.gettempdir(),
            "PURCHASE_OS_SECRETS_DISABLE": "1",
        }
        with patch.dict(os.environ, env, clear=True):
            set_settings(None)
            first = settings()
            self.assertIs(settings(), first)
            self.assertIs(validate_settings(), first)
            self.assertIs(validate_settings(first), first)
            self.assertTrue(effective_config().startswith("server="))

    def test_validation_cache_is_not_revalidated(self) -> None:
        env = {
            "PURCHASE_OS_APPROVAL_SECRET": "test-approval-secret",
            "PURCHASE_OS_DATA_DIR": tempfile.gettempdir(),
            "PURCHASE_OS_SECRETS_DISABLE": "1",
        }
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(
                settings_module,
                "_validate_settings",
                wraps=settings_module._validate_settings,
            ) as validator,
        ):
            set_settings(None)
            first = settings()
            self.assertIs(validate_settings(), first)
            self.assertEqual(validator.call_count, 1)

    def test_injected_settings_are_not_validated_by_settings(self) -> None:
        base = load_settings()
        bad = Settings(
            server=ServerSettings(),
            mcp=McpSettings(),
            worker=WorkerSettings(),
            llm=LlmSettings(),
            opa=OpaSettings(),
            approval=ApprovalSettings(),
            data=base.data,
        )
        set_settings(bad)
        self.assertIs(settings(), bad)
        with self.assertRaises(SettingsError):
            validate_settings()
        self.assertIs(settings(), bad)

    def test_conflict_threshold_upper_bound(self) -> None:
        with patch.dict(
            os.environ,
            {"ASSISTANT_CONFLICT_FAILURE_THRESHOLD": "1.5"},
            clear=False,
        ):
            with self.assertRaises(SettingsError):
                load_settings()

    def test_worker_retry_upper_bound(self) -> None:
        env = {
            "PURCHASE_OS_APPROVAL_SECRET": "test-approval-secret",
            "PURCHASE_OS_DATA_DIR": tempfile.gettempdir(),
            "PURCHASE_OS_SECRETS_DISABLE": "1",
            "PURCHASE_OS_WORKER_RETRY": "5",
            "PURCHASE_OS_WORKER_MAX_RETRY": "1",
        }
        with patch.dict(os.environ, env, clear=True):
            set_settings(None)
            with self.assertRaises(SettingsError):
                settings()

    def test_mcp_path_requires_leading_slash(self) -> None:
        env = {
            "PURCHASE_OS_APPROVAL_SECRET": "test-approval-secret",
            "PURCHASE_OS_DATA_DIR": tempfile.gettempdir(),
            "PURCHASE_OS_SECRETS_DISABLE": "1",
            "AGENTOS_MCP_PATH": "mcp",
        }
        with patch.dict(os.environ, env, clear=True):
            set_settings(None)
            with self.assertRaises(SettingsError):
                settings()

    def test_mcp_user_token_empty_claim_rejected(self) -> None:
        for raw in ('{"token": {"": "x"}}', '{"token": {}}'):
            with self.subTest(raw=raw):
                with patch.dict(
                    os.environ,
                    {"AGENTOS_MCP_USER_TOKENS": raw, "PURCHASE_OS_SECRETS_DISABLE": "1"},
                    clear=True,
                ):
                    with self.assertRaises(SettingsError):
                        load_settings()

    def test_settings_are_cached_until_reload(self) -> None:
        with patch.dict(os.environ, {"PURCHASE_OS_PORT": "9100"}):
            first = settings()
            self.assertIs(settings(), first)
            reloaded = reload_settings()
        self.assertEqual(reloaded.server.port, 9100)
        self.assertIsNot(reloaded, first)

    def test_environment_change_requires_reload(self) -> None:
        with patch.dict(os.environ, {"PURCHASE_OS_PORT": "9101"}):
            first = settings()
        with patch.dict(os.environ, {"PURCHASE_OS_PORT": "9102"}):
            self.assertIs(settings(), first)
            second = reload_settings()
        self.assertEqual(first.server.port, 9101)
        self.assertEqual(second.server.port, 9102)

    def test_dotenv_loads_without_overriding_env(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".env").write_text("PURCHASE_OS_PORT=9123\n", encoding="utf-8")
            with (
                patch.object(settings_module, "_dotenv_loaded", False),
                patch.object(settings_module, "_source_root", return_value=None),
                patch.object(settings_module.Path, "cwd", return_value=root),
                patch.dict(os.environ, {"PURCHASE_OS_PORT": "8781"}),
            ):
                found = load_settings()
        self.assertEqual(found.server.port, 8781)

    def test_dotenv_supplies_values(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".env").write_text("PURCHASE_OS_PORT=9123\n", encoding="utf-8")
            with (
                patch.object(settings_module, "_dotenv_loaded", False),
                patch.object(settings_module, "_source_root", return_value=None),
                patch.object(settings_module.Path, "cwd", return_value=root),
                patch.dict(
                    os.environ,
                    {"PURCHASE_OS_DATA_DIR": str(root / "data"), "PURCHASE_OS_SECRETS_DISABLE": "1"},
                    clear=True,
                ),
            ):
                found = load_settings()
        self.assertEqual(found.server.port, 9123)

    def test_explicit_env_file_has_priority(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env_file = root / "explicit.env"
            env_file.write_text("PURCHASE_OS_PORT=9133\n", encoding="utf-8")
            cwd_env = root / ".env"
            cwd_env.write_text("PURCHASE_OS_PORT=9144\n", encoding="utf-8")
            with (
                patch.object(settings_module, "_dotenv_loaded", False),
                patch.object(settings_module.Path, "cwd", return_value=root),
                patch.dict(os.environ, {"PURCHASE_OS_ENV_FILE": str(env_file), "PURCHASE_OS_SECRETS_DISABLE": "1"}, clear=True),
            ):
                found = load_settings()
        self.assertEqual(found.server.port, 9133)

    def test_missing_explicit_env_file_fails(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "missing.env"
            with (
                patch.object(settings_module, "_dotenv_loaded", False),
                patch.dict(os.environ, {"PURCHASE_OS_ENV_FILE": str(missing), "PURCHASE_OS_SECRETS_DISABLE": "1"}, clear=True),
            ):
                with self.assertRaises(SettingsError):
                    load_settings()

    def test_secrets_file_loads_before_config(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            secrets = root / ".env.secrets"
            secrets.write_text(
                "PURCHASE_OS_APPROVAL_SECRET=from-secrets\n"
                "OPENAI_API_KEY=file-key\n"
                "ASSISTANT_EMBEDDING_API_KEY=embed-key\n",
                encoding="utf-8",
            )
            config = root / "config.env"
            config.write_text("PURCHASE_OS_PORT=9123\n", encoding="utf-8")
            env = {
                "PURCHASE_OS_SECRETS_FILE": str(secrets),
                "PURCHASE_OS_ENV_FILE": str(config),
                "OPENAI_API_KEY": "real-key",
            }
            with (
                patch.object(settings_module, "_dotenv_loaded", False),
                patch.dict(os.environ, env, clear=True),
            ):
                found = load_settings()
                self.assertEqual(found.approval.secret, "from-secrets")
                self.assertEqual(found.server.port, 9123)
                self.assertEqual(os.environ["OPENAI_API_KEY"], "real-key")
                self.assertEqual(os.environ["ASSISTANT_EMBEDDING_API_KEY"], "embed-key")

    def test_secrets_file_searches_parents(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".env.secrets").write_text(
                "OPENAI_API_KEY=up-key\n",
                encoding="utf-8",
            )
            nested = root / "project" / "backend" / "src" / "purchase_os"
            nested.mkdir(parents=True)
            fake_settings = nested / "settings.py"
            fake_settings.write_text("", encoding="utf-8")
            config = root / "config.env"
            config.write_text("", encoding="utf-8")
            with (
                patch.object(settings_module, "__file__", str(fake_settings)),
                patch.object(settings_module, "_dotenv_loaded", False),
                patch.dict(os.environ, {"PURCHASE_OS_ENV_FILE": str(config)}, clear=True),
            ):
                load_environment_files()
                self.assertEqual(os.environ["OPENAI_API_KEY"], "up-key")

    def test_config_env_rejects_secret_keys(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "config.env"
            config.write_text("OPENAI_API_KEY=file-key\n", encoding="utf-8")
            env = {
                "PURCHASE_OS_ENV_FILE": str(config),
                "PURCHASE_OS_SECRETS_DISABLE": "1",
            }
            with (
                patch.object(settings_module, "_dotenv_loaded", False),
                patch.dict(os.environ, env, clear=True),
            ):
                with self.assertRaises(SettingsError):
                    load_environment_files()

    def test_missing_explicit_secrets_file_fails(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "missing.secrets"
            with (
                patch.object(settings_module, "_dotenv_loaded", False),
                patch.dict(
                    os.environ,
                    {"PURCHASE_OS_SECRETS_FILE": str(missing)},
                    clear=True,
                ),
            ):
                with self.assertRaises(SettingsError):
                    load_environment_files()

    def test_secrets_loading_can_be_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".env.secrets").write_text(
                "OPENAI_API_KEY=up-key\n",
                encoding="utf-8",
            )
            nested = root / "project" / "backend" / "src" / "purchase_os"
            nested.mkdir(parents=True)
            fake_settings = nested / "settings.py"
            fake_settings.write_text("", encoding="utf-8")
            config = root / "config.env"
            config.write_text("", encoding="utf-8")
            env = {
                "PURCHASE_OS_ENV_FILE": str(config),
                "PURCHASE_OS_SECRETS_DISABLE": "1",
            }
            with (
                patch.object(settings_module, "__file__", str(fake_settings)),
                patch.object(settings_module, "_dotenv_loaded", False),
                patch.dict(os.environ, env, clear=True),
            ):
                load_environment_files()
                self.assertNotIn("OPENAI_API_KEY", os.environ)

    def test_api_key_available_reads_secrets_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            secrets = root / ".env.secrets"
            secrets.write_text("OPENAI_API_KEY=file-key\n", encoding="utf-8")
            config = root / "config.env"
            config.write_text("", encoding="utf-8")
            env = {
                "PURCHASE_OS_SECRETS_FILE": str(secrets),
                "PURCHASE_OS_ENV_FILE": str(config),
            }
            with (
                patch.object(settings_module, "_dotenv_loaded", False),
                patch.dict(os.environ, env, clear=True),
            ):
                self.assertTrue(api_key_available())

    def test_mcp_collections_are_immutable(self) -> None:
        base = load_settings()
        self.assertIsInstance(base.mcp.tokens, Mapping)
        self.assertIsInstance(base.mcp.routes, tuple)
        with self.assertRaises(TypeError):
            base.mcp.tokens["new-token"] = "admin"  # type: ignore[index]
        with self.assertRaises(AttributeError):
            base.mcp.routes.append({})  # type: ignore[attr-defined]

    def test_settings_can_be_replaced(self) -> None:
        first = settings()
        self.assertIs(settings(), first)
        replacement = load_settings()
        set_settings(replacement)
        self.assertIs(settings(), replacement)

    def test_secret_fields_are_not_in_repr(self) -> None:
        approval = ApprovalSettings(secret="top-secret")
        mcp = McpSettings(token="mcp-secret", routes=({"name": "r", "token": "route-secret"},))
        assistant = AssistantSettings(embedding_api_key="embed-secret")
        registry = RegistrySettings(token="registry-secret")
        for value, secret in (
            (approval, "top-secret"),
            (mcp, "mcp-secret"),
            (mcp, "route-secret"),
            (assistant, "embed-secret"),
            (registry, "registry-secret"),
        ):
            self.assertNotIn(secret, repr(value))


if __name__ == "__main__":
    unittest.main()
