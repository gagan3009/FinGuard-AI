"""Telemetry adapters: OpenTelemetry-backed and a no-op implementation."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)


class InMemorySpanExporter(SpanExporter):
    """Keeps finished spans for inspection in tests and in the evaluation harness."""

    def __init__(self) -> None:
        self.spans: list[ReadableSpan] = []

    def export(self, spans: Any) -> SpanExportResult:
        self.spans.extend(spans)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None


def _attributes(attrs: dict[str, Any]) -> dict[str, str | int | float | bool]:
    return {k: v if isinstance(v, str | int | float | bool) else str(v) for k, v in attrs.items()}


class NullTelemetry:
    name = "null"

    @contextmanager
    def span(self, name: str, **attributes: Any) -> Iterator[None]:
        yield None

    def record_metric(self, name: str, value: float, **attributes: Any) -> None:
        return None


class OtelTelemetry:
    """OpenTelemetry tracing and metrics with a configurable span exporter."""

    name = "local-otel"

    def __init__(self, exporter: str = "memory") -> None:
        self.spans = InMemorySpanExporter()
        self._provider = TracerProvider()
        if exporter == "console":
            self._provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
        else:
            self._provider.add_span_processor(SimpleSpanProcessor(self.spans))
        self._tracer = self._provider.get_tracer("finguard")
        self._reader = InMemoryMetricReader()
        self._meter = MeterProvider(metric_readers=[self._reader]).get_meter("finguard")
        self._histograms: dict[str, Any] = {}

    def span(self, name: str, **attributes: Any) -> AbstractContextManager[Any]:
        return self._tracer.start_as_current_span(name, attributes=_attributes(attributes))

    def record_metric(self, name: str, value: float, **attributes: Any) -> None:
        histogram = self._histograms.get(name)
        if histogram is None:
            histogram = self._histograms[name] = self._meter.create_histogram(name)
        histogram.record(value, attributes=_attributes(attributes))

    def span_names(self) -> list[str]:
        return [s.name for s in self.spans.spans]

    def metric_names(self) -> list[str]:
        data = self._reader.get_metrics_data()
        if data is None:
            return []
        return sorted(
            {m.name for rm in data.resource_metrics for sm in rm.scope_metrics for m in sm.metrics}
        )
