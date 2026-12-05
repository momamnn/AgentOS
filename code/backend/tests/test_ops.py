"""网关运营项：按租户的当日配额，以及进程内的短 TTL 缓存。"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from purchase_os.llm import ops, usage  # noqa: E402
from purchase_os.llm.adapter import CostRecord  # noqa: E402
from purchase_os.llm.call import request_data  # noqa: E402


def _settings(*, calls: int = 0, tokens: int = 0, cache: bool = False, ttl: float = 60, entries: int = 8):
    return ops.RuntimeSettings(
        quota=ops.QuotaLimits(enabled=True, daily_calls=calls, daily_tokens=tokens),
        cache=ops.CacheSettings(enabled=cache, ttl_seconds=ttl, max_entries=entries),
    )


def _record(path: Path, *, tenant: str, tokens: int, called: bool, record_id: str) -> None:
    usage.record(
        CostRecord(
            record_id=record_id,
            tenant_id=tenant,
            scenario="test",
            task_id="task-1",
            model_alias="high",
            model_profile="profile-high-v1",
            model_version="v1",
            upstream_model="deepseek-v4-flash",
            adapter_version="1",
            route_status="allowed",
            estimated_cost=0.02,
            actual_cost=0.0 if not called else 0.01,
            prompt_tokens=tokens,
            completion_tokens=0,
            called=called,
            attempts=1,
        ),
        path,
    )


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        ops.reset_runtime()

    def tearDown(self) -> None:
        ops.reset_runtime()

    def test_default_config_is_readable(self) -> None:
        runtime = ops.load_runtime()
        self.assertTrue(runtime.quota.enabled)
        self.assertGreater(runtime.quota.daily_calls, 0)
        self.assertTrue(runtime.cache.enabled)
        self.assertGreater(runtime.cache.ttl_seconds, 0)

    def test_negative_limits_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "gateway.yaml"
            path.write_text(
                "quota:\n  enabled: true\n  daily_calls: -1\ncache:\n  enabled: false\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "配额不能是负数"):
                ops.load_runtime(path)


class QuotaTests(unittest.TestCase):
    def setUp(self) -> None:
        ops.reset_runtime()

    def test_daily_call_limit(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "usage.sqlite3"
            _record(path, tenant="t1", tokens=10, called=True, record_id="c1")
            with self.assertRaises(ops.QuotaExceeded) as caught:
                ops.check_quota(
                    "t1",
                    settings=_settings(calls=1),
                    usage_path=path,
                    now=datetime(2026, 11, 25, 12, tzinfo=timezone.utc),
                )
        self.assertEqual(caught.exception.reason, "daily_calls")

    def test_daily_token_limit(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "usage.sqlite3"
            _record(path, tenant="t1", tokens=120, called=True, record_id="c1")
            with self.assertRaises(ops.QuotaExceeded) as caught:
                ops.check_quota(
                    "t1",
                    settings=_settings(tokens=100),
                    usage_path=path,
                    now=datetime(2026, 11, 25, 12, tzinfo=timezone.utc),
                )
        self.assertEqual(caught.exception.reason, "daily_tokens")

    def test_other_tenants_and_cache_rows_do_not_count(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "usage.sqlite3"
            _record(path, tenant="other", tokens=500, called=True, record_id="c1")
            _record(path, tenant="t1", tokens=500, called=False, record_id="c2")
            ops.check_quota(
                "t1",
                settings=_settings(calls=1, tokens=100),
                usage_path=path,
                now=datetime(2026, 11, 25, 12, tzinfo=timezone.utc),
            )

    def test_disabled_quota_never_raises(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "usage.sqlite3"
            _record(path, tenant="t1", tokens=1000, called=True, record_id="c1")
            settings = ops.RuntimeSettings(
                quota=ops.QuotaLimits(enabled=False, daily_calls=1, daily_tokens=1),
                cache=ops.CacheSettings(enabled=False, ttl_seconds=0, max_entries=0),
            )
            ops.check_quota("t1", settings=settings, usage_path=path)


class CacheTests(unittest.TestCase):
    def setUp(self) -> None:
        ops.clear_cache()
        ops.reset_runtime()

    def tearDown(self) -> None:
        ops.clear_cache()
        ops.reset_runtime()

    def test_hit_returns_the_same_value(self) -> None:
        settings = ops.CacheSettings(enabled=True, ttl_seconds=60, max_entries=8)
        key = ops.cache_key(
            tenant_id="t1", alias="a", agent_name="x", instruct="i", model_input={"q": 1}
        )
        ops.cache_put(key, {"summary": "cached"}, settings=settings)
        self.assertEqual(ops.cache_get(key, settings=settings), {"summary": "cached"})

    def test_key_separates_tenants_and_inputs(self) -> None:
        base = dict(alias="a", agent_name="x", instruct="i", model_input={"q": 1})
        first = ops.cache_key(tenant_id="t1", **base)
        self.assertNotEqual(first, ops.cache_key(tenant_id="t2", **base))
        self.assertNotEqual(
            first,
            ops.cache_key(tenant_id="t1", **{**base, "model_input": {"q": 2}}),
        )

    def test_key_separates_output_contracts(self) -> None:
        base = dict(alias="a", agent_name="x", instruct="i", model_input={"q": 1})
        summary = {"summary": (str, "摘要")}
        json_output = {"goals": [{"goal_id": (str, "编号")}]}
        self.assertNotEqual(
            ops.cache_key(tenant_id="t1", **base, output=summary),
            ops.cache_key(tenant_id="t1", **base, output=json_output),
        )
        self.assertEqual(
            ops.cache_key(tenant_id="t1", **base, output=summary),
            ops.cache_key(tenant_id="t1", **base, output=summary),
        )

    def test_expired_entry_is_dropped(self) -> None:
        settings = ops.CacheSettings(enabled=True, ttl_seconds=0.01, max_entries=8)
        key = ops.cache_key(
            tenant_id="t1", alias="a", agent_name="x", instruct="i", model_input={}
        )
        ops.cache_put(key, "value", settings=settings)
        import time

        time.sleep(0.02)
        self.assertIsNone(ops.cache_get(key, settings=settings))

    def test_max_entries_drops_the_oldest(self) -> None:
        settings = ops.CacheSettings(enabled=True, ttl_seconds=60, max_entries=1)
        first = ops.cache_key(
            tenant_id="t1", alias="a", agent_name="x", instruct="i", model_input={"n": 1}
        )
        second = ops.cache_key(
            tenant_id="t1", alias="a", agent_name="x", instruct="i", model_input={"n": 2}
        )
        ops.cache_put(first, "one", settings=settings)
        ops.cache_put(second, "two", settings=settings)
        self.assertIsNone(ops.cache_get(first, settings=settings))
        self.assertEqual(ops.cache_get(second, settings=settings), "two")


class GatewayOpsTests(unittest.TestCase):
    """运营项接在网关入口上：先看缓存，再查配额，最后才请求。"""

    def setUp(self) -> None:
        ops.clear_cache()
        ops.reset_runtime()
        patcher = patch("purchase_os.llm.call.ensure_settings", lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        ops.clear_cache()
        ops.reset_runtime()

    def _request(self, *, tenant: str, text: str = "hi", validate=None, **kwargs):
        return asyncio.run(
            request_data(
                alias="high",
                agent_name="ops-test",
                model_input={"text": text},
                info={},
                instruct="instruct",
                output={"summary": (str, "摘要", True)},
                validate=validate or (lambda *_args, **_kwargs: True),
                tenant_id=tenant,
                **kwargs,
            )
        )

    def test_second_identical_call_is_served_from_cache(self) -> None:
        calls: list[int] = []

        async def _fake(**_kwargs):
            calls.append(1)
            return {"summary": "ok"}, {"prompt_tokens": 10, "completion_tokens": 5}

        settings = _settings(cache=True)
        with (
            patch("purchase_os.llm.ops.load_runtime", return_value=settings),
            patch("purchase_os.llm.call._call_once", _fake),
        ):
            first, first_usage = self._request(tenant="t1", cost_per_1k_tokens=0.02)
            second, second_usage = self._request(tenant="t1", cost_per_1k_tokens=0.02)
            third, _third_usage = self._request(tenant="t2", cost_per_1k_tokens=0.02)
        self.assertEqual(first, second)
        self.assertFalse(first_usage["cached"])
        self.assertTrue(second_usage["cached"])
        self.assertEqual(second_usage["actual_cost"], 0.0)
        self.assertEqual(second_usage["attempts"], 0)
        self.assertEqual(len(calls), 2, "第二个租户不能复用第一个租户的缓存")
        self.assertEqual(third["summary"], "ok")

    def test_invalid_cached_value_is_discarded(self) -> None:
        calls: list[int] = []

        async def _fake(**_kwargs):
            calls.append(1)
            return {"summary": "fresh"}, {"prompt_tokens": 10, "completion_tokens": 5}

        settings = _settings(cache=True)
        key = ops.cache_key(
            tenant_id="t1",
            alias="high",
            agent_name="ops-test",
            instruct="instruct",
            model_input={"text": "stale"},
            output={"summary": (str, "摘要", True)},
        )
        ops.cache_put(key, {"summary": "stale"}, settings=settings.cache)
        with (
            patch("purchase_os.llm.ops.load_runtime", return_value=settings),
            patch("purchase_os.llm.call._call_once", _fake),
        ):
            result, usage = self._request(
                tenant="t1",
                text="stale",
                validate=lambda data: data.get("summary") == "fresh",
            )
        self.assertEqual(result, {"summary": "fresh"})
        self.assertFalse(usage["cached"])
        self.assertEqual(len(calls), 1)

    def test_quota_exceeded_stops_before_the_call(self) -> None:
        async def _boom(**_kwargs):
            raise AssertionError("额度用完时不应该请求供应商")

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "usage.sqlite3"
            _record(path, tenant="t1", tokens=10, called=True, record_id="c1")
            settings = _settings(calls=1)
            with (
                patch.dict("os.environ", {"PURCHASE_OS_USAGE_DB": str(path)}),
                patch("purchase_os.llm.ops.load_runtime", return_value=settings),
                patch("purchase_os.llm.call._call_once", _boom),
            ):
                with self.assertRaises(ops.QuotaExceeded):
                    self._request(tenant="t1")


if __name__ == "__main__":
    unittest.main()
