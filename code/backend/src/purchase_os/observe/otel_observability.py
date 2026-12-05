"""在采购业务动作执行时写入 OpenTelemetry Trace、Metric 和 Log。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter
from typing import Any

from opentelemetry import metrics, trace
from opentelemetry._logs import get_logger, set_logger_provider
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import ConsoleLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import ConsoleMetricExporter, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
from opentelemetry.propagate import extract, inject
from opentelemetry.trace import Span, Status, StatusCode, set_span_in_context

from purchase_os.domain.models import (
    AuditEvent,
    BusinessPatch,
    EvalResult,
    PolicyDecision,
    TaskRun,
    TraceSpan,
    new_id,
)

OTEL_SEMCONV_VERSION = "1.41.0"
OTEL_GENAI_STATUS = "Development"
OTEL_MCP_STATUS = "Development"

_telemetry: dict[str, Any] | None = None
_current_traceparent: ContextVar[str] = ContextVar("agentos_traceparent", default="")


def current_traceparent() -> str:
    """当前任务的 traceparent。MCP 客户端在同一次执行里读取它。"""
    return _current_traceparent.get()


def activate_traceparent(value: str) -> None:
    """恢复暂停任务时，把保存的 traceparent 放回当前上下文。"""
    _current_traceparent.set(value or "")


def _setup() -> dict[str, Any]:
    """进程内只初始化一次导出器和指标。控制台导出便于直接看到信号。"""
    global _telemetry
    if _telemetry is not None:
        return _telemetry
    resource = Resource.create(
        {
            "service.name": "purchase-os-observability",
            "agentos.otel.semconv_version": OTEL_SEMCONV_VERSION,
        }
    )
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    trace.set_tracer_provider(tracer_provider)

    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[
            PeriodicExportingMetricReader(ConsoleMetricExporter()),
        ],
    )
    metrics.set_meter_provider(meter_provider)
    meter = metrics.get_meter("agentos_lab")

    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(
        SimpleLogRecordProcessor(ConsoleLogRecordExporter())
    )
    set_logger_provider(logger_provider)
    _telemetry = {
        "tracer_provider": tracer_provider,
        "meter_provider": meter_provider,
        "logger_provider": logger_provider,
        "eval_counter": meter.create_counter(
            "agentos.evals",
            description="评估条数，按是否通过分开计数。",
        ),
        "audit_counter": meter.create_counter(
            "agentos.audits",
            description="审计事件条数。",
        ),
        "latency": meter.create_histogram(
            "agentos.span.latency",
            unit="ms",
            description="业务动作实际耗时。",
        ),
    }
    return _telemetry


class PurchaseObservation:
    """包住一次采购：根 Span 覆盖整次运行，子 Span 覆盖具体业务动作。"""

    def __init__(self) -> None:
        self.trace_spans: list[TraceSpan] = []
        self.audit_events: list[AuditEvent] = []
        self.recorded_spans: list[str] = []
        self.recorded_events: list[str] = []
        self.attributes: dict[str, str] = {}
        self.trace_id = ""
        self.log_count = 0
        self._providers: dict[str, Any] | None = None
        self._parent_context: Any = None

    @contextmanager
    def scenario(
        self,
        scenario: str,
        task: TaskRun,
        patch: BusinessPatch,
    ) -> Iterator[Span]:
        """打开本次采购的根 Span。业务动作和评估都在这个 Span 内发生。"""
        providers = _setup()
        self._providers = providers
        self.attributes = {
            "agentos.task_id": task.task_id,
            "agentos.tenant_id": task.tenant_id,
            "agentos.scenario": scenario,
            "agentos.patch_id": patch.patch_id,
            "agentos.status": task.status,
            "agentos.otel.semconv_version": OTEL_SEMCONV_VERSION,
            "agentos.otel.genai_status": OTEL_GENAI_STATUS,
            "agentos.otel.mcp_status": OTEL_MCP_STATUS,
        }
        tracer = trace.get_tracer("agentos_lab")
        span_name = f"agentos.{scenario}"
        if self._parent_context is None:
            opened = tracer.start_as_current_span(span_name)
        else:
            opened = tracer.start_as_current_span(span_name, context=self._parent_context)
        with opened as root:
            self.recorded_spans.append(root.name)
            for key, value in self.attributes.items():
                root.set_attribute(key, value)
            try:
                yield root
                root.set_status(Status(StatusCode.OK))
            except Exception as exc:
                root.set_status(Status(StatusCode.ERROR, str(exc)))
                root.record_exception(exc)
                raise
            finally:
                self.attributes["agentos.status"] = task.status
                root.set_attribute("agentos.status", task.status)
                self.trace_id = format(root.get_span_context().trace_id, "032x")
        self._flush()

    @contextmanager
    def action(self, task_id: str, node: str) -> Iterator[Span]:
        """包住一个业务动作，结束时用实际耗时写入轨迹和直方图。"""
        providers = self._providers or _setup()
        started = perf_counter()
        status = "ok"
        error_type: str | None = None
        tracer = trace.get_tracer("agentos_lab")
        with tracer.start_as_current_span(f"agentos.{node}") as span:
            self.recorded_spans.append(span.name)
            span_id = format(span.get_span_context().span_id, "016x")
            span.set_attribute("agentos.node", node)
            span.set_attribute("agentos.task_id", task_id)
            span.set_attribute("agentos.span_id", span_id)
            try:
                yield span
                span.set_status(Status(StatusCode.OK))
            except Exception as exc:
                status = "error"
                error_type = type(exc).__name__
                span.set_status(Status(StatusCode.ERROR, str(exc)))
                span.record_exception(exc)
                raise
            finally:
                elapsed_ms = (perf_counter() - started) * 1000
                span.set_attribute("agentos.status", status)
                span.set_attribute("agentos.latency_ms", round(elapsed_ms, 3))
                providers["latency"].record(elapsed_ms, {"agentos.node": node})
                self.trace_spans.append(
                    TraceSpan(
                        span_id=span_id,
                        task_id=task_id,
                        node=node,
                        status=status,
                        latency_ms=int(elapsed_ms),
                        error_type=error_type,
                    )
                )

    def audit(
        self,
        span: Span,
        *,
        task_id: str,
        actor: str,
        action: str,
        resource: str,
        decision: str,
    ) -> AuditEvent:
        """业务动作当时写审计，并记到当前 Span 和计数器。"""
        event = AuditEvent(
            event_id=new_id("audit"),
            task_id=task_id,
            actor=actor,
            action=action,
            resource=resource,
            decision=decision,
        )
        span.add_event(
            "audit",
            {
                "agentos.audit.event_id": event.event_id,
                "agentos.audit.action": event.action,
                "agentos.audit.resource": event.resource,
                "agentos.audit.decision": event.decision,
                "agentos.audit.actor": event.actor,
            },
        )
        self.audit_events.append(event)
        self.recorded_events.append(action)
        assert self._providers is not None
        self._providers["audit_counter"].add(1, {"agentos.audit.action": action})
        return event

    def record_policy(self, span: Span, decision: PolicyDecision, task_id: str) -> None:
        """策略判断完成时写入 Span Event 和日志。"""
        span.add_event(
            "policy_decision",
            {
                "agentos.policy.decision": decision.decision,
                "agentos.policy.reason": decision.reason,
                "agentos.policy.approver_role": decision.approver_role or "",
            },
        )
        get_logger("agentos_lab").emit(
            body=f"采购策略结论 {decision.decision}：{decision.reason}",
            severity_text="INFO",
            attributes={
                "agentos.policy.decision": decision.decision,
                "agentos.task_id": task_id,
            },
        )
        self.log_count += 1

    def record_evaluation(self, span: Span, evaluation: EvalResult) -> None:
        """一条评估完成后写入根 Span 和计数器。"""
        span.add_event(
            "evaluation",
            {
                "agentos.eval.name": evaluation.name,
                "agentos.eval.passed": evaluation.passed,
                "agentos.eval.reason": evaluation.reason,
                "agentos.eval.severity": evaluation.severity,
            },
        )
        self.recorded_events.append(evaluation.name)
        assert self._providers is not None
        self._providers["eval_counter"].add(
            1,
            {"agentos.eval.passed": evaluation.passed},
        )

    def record_eval_log(self, eval_results: list[EvalResult]) -> None:
        """评估全部完成后写一条汇总日志。"""
        passed = sum(1 for item in eval_results if item.passed)
        get_logger("agentos_lab").emit(
            body=f"评估 {passed}/{len(eval_results)} 通过",
            severity_text="INFO",
            attributes={
                "agentos.eval.passed_count": passed,
                "agentos.eval.total": len(eval_results),
            },
        )
        self.log_count += 1

    def summary(self) -> dict[str, Any]:
        """返回这次插桩写出的信号摘要。"""
        return {
            "framework": "OpenTelemetry",
            "version_lock": {
                "semantic_conventions": OTEL_SEMCONV_VERSION,
                "genai_status": OTEL_GENAI_STATUS,
                "mcp_status": OTEL_MCP_STATUS,
            },
            "trace_id": self.trace_id,
            "spans": self.recorded_spans,
            "events": self.recorded_events,
            "metrics": [
                "agentos.evals",
                "agentos.audits",
                "agentos.span.latency",
            ],
            "logs": self.log_count,
            "attributes": self.attributes,
        }

    def adopt_parent(self, traceparent: str) -> None:
        """把这次观测挂到已经存在的任务轨迹上。"""
        if not traceparent:
            return
        self._parent_context = extract({"traceparent": traceparent})
        parts = traceparent.split("-")
        if len(parts) >= 2:
            self.trace_id = parts[1]

    def _flush(self) -> None:
        if self._providers is None:
            return
        self._providers["tracer_provider"].force_flush()
        self._providers["meter_provider"].force_flush()
        self._providers["logger_provider"].force_flush()


def begin_task_trace(task_id: str, tenant_id: str, scenario: str) -> dict[str, str]:
    """打开任务根 Span，并返回可保存的 traceparent。根 Span 先结束，子步骤仍挂在它下面。"""
    providers = _setup()
    tracer = trace.get_tracer("agentos_lab")
    span = tracer.start_span(
        f"agentos.{scenario}",
        attributes={
            "agentos.task_id": task_id,
            "agentos.tenant_id": tenant_id,
            "agentos.scenario": scenario,
        },
    )
    carrier: dict[str, str] = {}
    inject(carrier, context=set_span_in_context(span))
    trace_id = format(span.get_span_context().trace_id, "032x")
    span.end()
    providers["tracer_provider"].force_flush()
    parent = carrier.get("traceparent", "")
    activate_traceparent(parent)
    return {"trace_id": trace_id, "traceparent": parent}


def record_task_node(
    traceparent: str,
    task_id: str,
    node: str,
    status: str,
    error_type: str | None = None,
) -> str:
    """记一个业务步骤。有 traceparent 时，这个 Span 与任务根 Span 属于同一条轨迹。"""
    providers = _setup()
    parent = extract({"traceparent": traceparent}) if traceparent else None
    tracer = trace.get_tracer("agentos_lab")
    with tracer.start_as_current_span(f"agentos.{node}", context=parent) as span:
        span_id = format(span.get_span_context().span_id, "016x")
        span.set_attribute("agentos.node", node)
        span.set_attribute("agentos.task_id", task_id)
        span.set_attribute("agentos.status", status)
        if error_type:
            span.set_attribute("agentos.error_type", error_type)
            span.set_status(Status(StatusCode.ERROR, error_type))
        else:
            span.set_status(Status(StatusCode.OK))
    providers["tracer_provider"].force_flush()
    return span_id


def _llm_instruments() -> dict[str, Any]:
    """模型调用的计数器和耗时/费用直方图。进程内只建一次。"""
    providers = _setup()
    if "llm_calls" not in providers:
        meter = metrics.get_meter("agentos_lab")
        providers["llm_calls"] = meter.create_counter(
            "agentos.llm.calls",
            description="模型调用次数，按别名、路由状态和结果分开计数。",
        )
        providers["llm_tokens"] = meter.create_counter(
            "agentos.llm.tokens",
            description="模型用量 token 数，按输入和输出分开计数。",
        )
        providers["llm_latency"] = meter.create_histogram(
            "agentos.llm.latency",
            unit="ms",
            description="一次模型调用的耗时。",
        )
        providers["llm_cost"] = meter.create_histogram(
            "agentos.llm.cost",
            unit="usd",
            description="一次模型调用的实际费用。",
        )
        providers["llm_cache_hits"] = meter.create_counter(
            "agentos.llm.cache_hits",
            description="命中进程内缓存的模型调用次数。",
        )
    return providers


def record_llm_cache_hit(alias: str) -> None:
    """缓存命中不建 Span，只加一个计数。"""
    providers = _llm_instruments()
    providers["llm_cache_hits"].add(1, {"agentos.llm.alias": alias})


@contextmanager
def model_call_span(
    traceparent: str,
    *,
    alias: str,
    profile: str | None = None,
    route_status: str | None = None,
    provider_model: str | None = None,
    degraded: bool = False,
) -> Iterator[dict[str, Any]]:
    """一次模型调用。有 traceparent 时挂在任务轨迹上，没有时也建一个独立 Span。

    yield 一个字典，调用方填 attempts、prompt_tokens、completion_tokens、actual_cost；
    退出时统一写 Span 属性、指标和状态。异常继续抛出。
    """
    providers = _llm_instruments()
    observed: dict[str, Any] = {
        "attempts": 0,
        "prompt_tokens": None,
        "completion_tokens": None,
        "actual_cost": None,
        "status": "ok",
        "error_type": None,
    }
    started = perf_counter()
    parent = extract({"traceparent": traceparent}) if traceparent else None
    tracer = trace.get_tracer("agentos_lab")
    with tracer.start_as_current_span("agentos.llm.call", context=parent) as span:
        span.set_attribute("agentos.llm.alias", alias)
        if profile:
            span.set_attribute("agentos.llm.profile", profile)
        if route_status:
            span.set_attribute("agentos.llm.route_status", route_status)
        if provider_model:
            span.set_attribute("agentos.llm.provider_model", provider_model)
        span.set_attribute("agentos.llm.degraded", bool(degraded))
        try:
            yield observed
        except Exception as exc:
            observed["status"] = "error"
            observed["error_type"] = type(exc).__name__
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            raise
        finally:
            elapsed_ms = round((perf_counter() - started) * 1000, 3)
            observed["latency_ms"] = elapsed_ms
            span.set_attribute("agentos.llm.attempts", int(observed.get("attempts") or 0))
            span.set_attribute("agentos.llm.latency_ms", elapsed_ms)
            span.set_attribute("agentos.status", observed["status"])
            for key, name in (
                ("prompt_tokens", "agentos.llm.prompt_tokens"),
                ("completion_tokens", "agentos.llm.completion_tokens"),
            ):
                value = observed.get(key)
                if isinstance(value, int):
                    span.set_attribute(name, value)
            cost = observed.get("actual_cost")
            if isinstance(cost, (int, float)):
                span.set_attribute("agentos.llm.cost_usd", float(cost))
            labels = {
                "agentos.llm.alias": alias,
                "agentos.llm.profile": profile or "",
                "agentos.llm.route_status": route_status or "",
                "agentos.llm.degraded": bool(degraded),
                "agentos.llm.status": observed["status"],
            }
            providers["llm_calls"].add(1, labels)
            providers["llm_latency"].record(elapsed_ms, labels)
            for key, direction in (
                ("prompt_tokens", "prompt"),
                ("completion_tokens", "completion"),
            ):
                value = observed.get(key)
                if isinstance(value, int):
                    providers["llm_tokens"].add(
                        value,
                        {"agentos.llm.alias": alias, "gen_ai.token.type": direction},
                    )
            if isinstance(cost, (int, float)):
                providers["llm_cost"].record(
                    float(cost),
                    {
                        "agentos.llm.alias": alias,
                        "agentos.llm.profile": profile or "",
                        "agentos.llm.route_status": route_status or "",
                    },
                )
            providers["tracer_provider"].force_flush()


@contextmanager
def tool_span(traceparent: str, name: str) -> Iterator[Span | None]:
    """MCP 工具挂到调用方传来的任务轨迹上。没有 traceparent 时不插桩。"""
    if not traceparent:
        yield None
        return
    providers = _setup()
    parent = extract({"traceparent": traceparent})
    tracer = trace.get_tracer("agentos_lab")
    with tracer.start_as_current_span(f"agentos.mcp.{name}", context=parent) as span:
        span.set_attribute("agentos.tool", name)
        try:
            yield span
            span.set_status(Status(StatusCode.OK))
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            raise
        finally:
            providers["tracer_provider"].force_flush()
