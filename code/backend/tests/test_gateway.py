"""网关这一层：配置一致性、调用开关、超时与重试、调用信号、用量落库。"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.llm import usage  # noqa: E402
from purchase_os.llm.adapter import CostRecord, load_adapter  # noqa: E402
from purchase_os.llm.call import (  # noqa: E402
    call_retry_times,
    call_timeout_seconds,
    gateway_status,
    request_data,
)
from purchase_os.observe.otel_observability import _setup, model_call_span  # noqa: E402
from purchase_os.settings import SettingsError, set_settings  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402


_PROFILE = {
    "name": "profile-a",
    "quality_tier": "high",
    "max_context": 8000,
    "cost_per_1k_tokens": 0.02,
    "deployment": "private",
    "allowed_data_level": "internal",
    "alias": "alias-a",
    "version": "v1",
    "upstream_model": "model-a",
}
_ROUTING = {
    "adapter_version": "1",
    "settings_version": "1",
    "routing_strategy": "host-quality-budget",
    "profiles": [
        _PROFILE,
        {
            **_PROFILE,
            "name": "profile-b",
            "alias": "alias-b",
            "quality_tier": "standard",
            "upstream_model": "model-b",
        },
    ],
}
_SETTINGS = {
    "model_pool": {"alias-a": "profile-a", "alias-b": "profile-b"},
    "model_profiles": {
        "profile-a": {"provider": "OpenAICompatible", "model": "model-a"},
        "profile-b": {"provider": "OpenAICompatible", "model": "model-b"},
    },
}


def _write_configs(folder: Path, *, routing: dict, settings: dict) -> tuple[Path, Path]:
    routing_path = folder / "routing.yaml"
    settings_path = folder / "settings.yaml"
    routing_path.write_text(json.dumps(routing, ensure_ascii=False), encoding="utf-8")
    settings_path.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
    return routing_path, settings_path


class AlignmentTests(unittest.TestCase):
    """routing.yaml、settings.yaml 的 model_pool 和 model_profiles 必须是同一套。"""

    def test_consistent_configs_pass(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            routing_path, settings_path = _write_configs(
                Path(folder), routing=_ROUTING, settings=_SETTINGS
            )
            adapter = load_adapter(routing_path, settings_path)
            adapter.ensure_alias_alignment()

    def test_pool_mismatch_is_reported(self) -> None:
        settings = {**_SETTINGS, "model_pool": {"alias-a": "profile-a"}}
        with tempfile.TemporaryDirectory() as folder:
            routing_path, settings_path = _write_configs(
                Path(folder), routing=_ROUTING, settings=settings
            )
            adapter = load_adapter(routing_path, settings_path)
            with self.assertRaisesRegex(ValueError, "model_pool 与路由配置档不一致"):
                adapter.ensure_alias_alignment()

    def test_missing_profile_is_reported(self) -> None:
        settings = {
            **_SETTINGS,
            "model_profiles": {"profile-a": {"provider": "OpenAICompatible", "model": "model-a"}},
        }
        with tempfile.TemporaryDirectory() as folder:
            routing_path, settings_path = _write_configs(
                Path(folder), routing=_ROUTING, settings=settings
            )
            adapter = load_adapter(routing_path, settings_path)
            with self.assertRaisesRegex(ValueError, "model_profiles 与配置档不一致"):
                adapter.ensure_alias_alignment()

    def test_provider_model_drift_is_reported(self) -> None:
        settings = {
            **_SETTINGS,
            "model_profiles": {
                "profile-a": {"provider": "OpenAICompatible", "model": "model-a"},
                "profile-b": {"provider": "OpenAICompatible", "model": "model-b-renamed"},
            },
        }
        with tempfile.TemporaryDirectory() as folder:
            routing_path, settings_path = _write_configs(
                Path(folder), routing=_ROUTING, settings=settings
            )
            adapter = load_adapter(routing_path, settings_path)
            with self.assertRaisesRegex(ValueError, "upstream_model 不一致"):
                adapter.ensure_alias_alignment()


class GatewayStatusTests(unittest.TestCase):
    def test_explicit_live_flag_wins(self) -> None:
        with patch("purchase_os.llm.call.api_key_available", return_value=True):
            self.assertTrue(gateway_status(True).enabled)
        with patch("purchase_os.llm.call.api_key_available", return_value=True):
            self.assertEqual(gateway_status(False).reason, "live_disabled")

    def test_env_switch_disables_calls(self) -> None:
        with (
            patch.dict("os.environ", {"AGENTOS_LLM_LIVE": "0"}),
            patch("purchase_os.llm.call.api_key_available", return_value=True),
        ):
            status = gateway_status()
        self.assertFalse(status.enabled)
        self.assertEqual(status.reason, "live_disabled")

    def test_missing_key_is_reported(self) -> None:
        with (
            patch.dict("os.environ", {"AGENTOS_LLM_LIVE": "1"}),
            patch("purchase_os.llm.call.api_key_available", return_value=False),
        ):
            status = gateway_status()
        self.assertFalse(status.enabled)
        self.assertEqual(status.reason, "missing_api_key")

    def test_env_unset_falls_back_to_key(self) -> None:
        environ = {key: value for key, value in os.environ.items() if key != "AGENTOS_LLM_LIVE"}
        with (
            patch.dict("os.environ", environ, clear=True),
            patch("purchase_os.llm.call.api_key_available", return_value=True),
        ):
            self.assertTrue(gateway_status().enabled)
        with (
            patch.dict("os.environ", environ, clear=True),
            patch("purchase_os.llm.call.api_key_available", return_value=False),
        ):
            self.assertEqual(gateway_status().reason, "missing_api_key")


class ResilienceTests(unittest.TestCase):
    """超时和重试只发生在网关入口，业务代码不用感知。"""

    def setUp(self) -> None:
        self.calls: list[int] = []
        from purchase_os.llm import ops

        ops.clear_cache()
        patcher = patch("purchase_os.llm.call.ensure_settings", lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _patch_call(self, side_effect) -> None:
        async def _fake(**_kwargs):
            self.calls.append(1)
            result = side_effect(len(self.calls))
            if isinstance(result, BaseException):
                raise result
            return result

        patcher = patch("purchase_os.llm.call._call_once", _fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _request(self, **kwargs):
        return asyncio.run(
            request_data(
                alias="alias-a",
                agent_name="gateway-test",
                model_input={"text": "hi"},
                info={},
                instruct="instruct",
                output={"summary": (str, "摘要", True)},
                validate=lambda *_args, **_kwargs: True,
                **kwargs,
            )
        )

    def test_timeout_stops_after_retries(self) -> None:
        async def _slow(**_kwargs):
            self.calls.append(1)
            await asyncio.sleep(1.0)

        with (
            patch("purchase_os.llm.call._call_once", _slow),
            patch.dict("os.environ", {"AGENTOS_LLM_TIMEOUT": "0.05", "AGENTOS_LLM_RETRIES": "0"}),
        ):
            with self.assertRaises((asyncio.TimeoutError, TimeoutError)):
                self._request()
        self.assertEqual(len(self.calls), 1)

    def test_transient_error_retries_then_succeeds(self) -> None:
        self._patch_call(
            lambda attempt: ConnectionError("reset")
            if attempt == 1
            else ({"summary": "ok"}, {"prompt_tokens": 10, "completion_tokens": 5})
        )
        with patch.dict("os.environ", {"AGENTOS_LLM_RETRIES": "1"}):
            data, usage_info = self._request(cost_per_1k_tokens=0.02)
        self.assertEqual(data["summary"], "ok")
        self.assertEqual(usage_info["attempts"], 2)
        self.assertEqual(usage_info["prompt_tokens"], 10)
        self.assertEqual(usage_info["completion_tokens"], 5)
        self.assertEqual(usage_info["actual_cost"], 0.0003)
        self.assertEqual(len(self.calls), 2)

    def test_permanent_error_is_not_retried(self) -> None:
        self._patch_call(lambda _attempt: ValueError("bad output"))
        with patch.dict("os.environ", {"AGENTOS_LLM_RETRIES": "3"}):
            with self.assertRaises(ValueError):
                self._request()
        self.assertEqual(len(self.calls), 1)

    def test_retry_accumulates_usage_from_both_attempts(self) -> None:
        def _first(attempt: int):
            if attempt == 1:
                error = ConnectionError("reset")
                error.usage = {"prompt_tokens": 60, "completion_tokens": 10}
                return error
            return ({"summary": "ok"}, {"prompt_tokens": 40, "completion_tokens": 5})

        self._patch_call(_first)
        with patch.dict("os.environ", {"AGENTOS_LLM_RETRIES": "1"}):
            _data, usage_info = self._request(cost_per_1k_tokens=0.02)
        self.assertEqual(usage_info["attempts"], 2)
        self.assertEqual(usage_info["prompt_tokens"], 100)
        self.assertEqual(usage_info["completion_tokens"], 15)
        self.assertEqual(usage_info["actual_cost"], round(0.02 * 115 / 1000, 4))

    def test_env_readers_are_strict(self) -> None:
        with patch.dict("os.environ", {"PURCHASE_OS_APPROVAL_SECRET": "test-secret"}, clear=True):
            self.assertEqual(call_timeout_seconds(), 30.0)
            self.assertEqual(call_retry_times(), 1)
        set_settings(None)
        with patch.dict("os.environ", {"AGENTOS_LLM_TIMEOUT": "abc", "AGENTOS_LLM_RETRIES": "99"}):
            with self.assertRaises(SettingsError):
                call_timeout_seconds()
        set_settings(None)
        with patch.dict("os.environ", {"AGENTOS_LLM_TIMEOUT": "-1", "AGENTOS_LLM_RETRIES": "-2"}):
            with self.assertRaises(SettingsError):
                call_timeout_seconds()
        set_settings(None)
        with patch.dict("os.environ", {"AGENTOS_LLM_TIMEOUT": "1.5", "AGENTOS_LLM_RETRIES": "3"}):
            self.assertEqual(call_timeout_seconds(), 1.5)
            self.assertEqual(call_retry_times(), 3)


class ModelSignalTests(unittest.TestCase):
    """一次调用一个 Span，属性里带上别名、配置档、路由状态、用量和费用。"""

    def test_span_carries_call_attributes(self) -> None:
        providers = _setup()
        exporter = InMemorySpanExporter()
        providers["tracer_provider"].add_span_processor(SimpleSpanProcessor(exporter))
        with model_call_span(
            "",
            alias="high",
            profile="profile-high-v1",
            route_status="allowed",
            provider_model="deepseek-v4-flash",
            degraded=True,
        ) as observed:
            observed["attempts"] = 2
            observed["prompt_tokens"] = 10
            observed["completion_tokens"] = 5
            observed["actual_cost"] = 0.0003
        spans = [item for item in exporter.get_finished_spans() if item.name == "agentos.llm.call"]
        self.assertTrue(spans)
        attributes = spans[-1].attributes or {}
        self.assertEqual(attributes["agentos.llm.alias"], "high")
        self.assertEqual(attributes["agentos.llm.profile"], "profile-high-v1")
        self.assertEqual(attributes["agentos.llm.route_status"], "allowed")
        self.assertEqual(attributes["agentos.llm.provider_model"], "deepseek-v4-flash")
        self.assertIs(attributes["agentos.llm.degraded"], True)
        self.assertEqual(attributes["agentos.llm.attempts"], 2)
        self.assertEqual(attributes["agentos.llm.prompt_tokens"], 10)
        self.assertEqual(attributes["agentos.llm.completion_tokens"], 5)
        self.assertEqual(attributes["agentos.llm.cost_usd"], 0.0003)
        self.assertEqual(attributes["agentos.status"], "ok")
        self.assertGreaterEqual(attributes["agentos.llm.latency_ms"], 0)

    def test_error_is_marked_on_the_span(self) -> None:
        providers = _setup()
        exporter = InMemorySpanExporter()
        providers["tracer_provider"].add_span_processor(SimpleSpanProcessor(exporter))
        with self.assertRaises(RuntimeError):
            with model_call_span("", alias="alias-a") as observed:
                observed["attempts"] = 1
                raise RuntimeError("模型超时")
        spans = [item for item in exporter.get_finished_spans() if item.name == "agentos.llm.call"]
        self.assertTrue(spans)
        attributes = spans[-1].attributes or {}
        self.assertEqual(attributes["agentos.status"], "error")
        self.assertEqual(spans[-1].status.status_code.name, "ERROR")


class UsageStoreTests(unittest.TestCase):
    def _record(self, record_id: str = "cost_1") -> CostRecord:
        return CostRecord(
            record_id=record_id,
            tenant_id="hy-equipment",
            scenario="purchase_evidence_summary",
            task_id="task-1",
            model_alias="high",
            model_profile="profile-high-v1",
            model_version="v1",
            upstream_model="deepseek-v4-flash",
            adapter_version="1",
            route_status="allowed",
            estimated_cost=0.02,
            actual_cost=0.0003,
            prompt_tokens=10,
            completion_tokens=5,
            called=True,
            attempts=2,
        )

    def test_record_is_written_and_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "usage.sqlite3"
            usage.record(self._record(), path)
            usage.record(self._record(), path)
            self.assertEqual(usage.count(path), 1)
            rows = usage.fetch(path)
            self.assertEqual(rows[0]["record_id"], "cost_1")
            self.assertEqual(rows[0]["model_alias"], "high")
            self.assertEqual(rows[0]["attempts"], 2)
            self.assertEqual(rows[0]["actual_cost"], 0.0003)
            self.assertEqual(rows[0]["called"], 1)

    def test_env_path_is_used_when_no_explicit_path(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "env-usage.sqlite3"
            with patch.dict("os.environ", {"PURCHASE_OS_USAGE_DB": str(path)}):
                self.assertEqual(usage.usage_path(), path)
                usage.record(self._record("cost_2"))
                self.assertEqual(usage.count(), 1)

    def test_adapter_cost_is_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "adapter-usage.sqlite3"
            with patch.dict("os.environ", {"PURCHASE_OS_USAGE_DB": str(path)}):
                adapter = load_adapter()
                record = self._record("cost_3")
                adapter.record_cost(record)
                rows = usage.fetch(path)
            self.assertEqual(len(adapter.costs), 1)
            self.assertEqual(rows[0]["record_id"], "cost_3")
            self.assertEqual(rows[0]["route_status"], "allowed")


if __name__ == "__main__":
    unittest.main()
