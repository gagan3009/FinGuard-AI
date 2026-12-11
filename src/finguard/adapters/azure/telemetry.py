"""Telemetry over Azure Monitor (Application Insights) and OpenTelemetry.

Written and tested against fakes; not validated against live Azure services.

The Application Insights connection string is never part of the profile. azure.
app_insights_connection_string_env names an environment variable that holds it; the adapter reads
that variable, fails at startup when it is unset, and never prints or stores the value outside the
exporter configuration. Azure Monitor is configured once per process.

Privacy boundary: spans and metrics carry operational facts only. An attribute is sent only when
its key is a short lowercase identifier that does not look like content, and its value is a
string, integer, float or boolean. Anything else is dropped, and strings are truncated. Evidence,
claim text, prompts, rationales, tokens and customer data must not reach Application Insights, so
a key that looks like one is dropped even when its value is a plain string.

Telemetry must never break an investigation. A failure to start a span, end it, or record a
metric is swallowed and counted (see failures); the exception raised by the body of a span is
re-raised untouched.

Not verified against a live Application Insights resource: that configure_azure_monitor accepts
the connection string as passed, or that spans and metrics arrive.
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from typing import Any

from finguard.adapters.azure._sdk import require, setting
from finguard.config.profile import ClientProfile
from finguard.errors import ConfigurationError

MAX_ATTRIBUTES = 16
MAX_VALUE_LENGTH = 128
# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
_KEY = re.compile(r"^[a-z][a-z0-9_.]{0,63}\Z")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
_METRIC_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_.]{0,127}\Z")
_CONTENT_WORDS = (
    "payload",
    "text",
    "content",
    "rationale",
    "prompt",
    "token",
    "secret",
    "password",
    "credential",
    "claim",
    "narrative",
    "evidence",
    "memo",
    "message",
    "response",
)

_configure_lock = threading.Lock()
_configured = False


def safe_attributes(attributes: Mapping[str, Any]) -> dict[str, str | int | float | bool]:
    """The attributes that may leave the process. Everything else is dropped."""
    safe: dict[str, str | int | float | bool] = {}
    for key, value in attributes.items():
        if len(safe) >= MAX_ATTRIBUTES:
            break
        if not isinstance(key, str) or not _KEY.match(key):
            continue
        if any(word in key for word in _CONTENT_WORDS):
            continue
        if isinstance(value, bool | int | float):
            safe[key] = value
        elif isinstance(value, str):
            safe[key] = value[:MAX_VALUE_LENGTH]
    return safe


def _configure_once(configure: Any, connection_string: str) -> None:
    global _configured
    with _configure_lock:
        if _configured:
            return
        try:
            configure(connection_string=connection_string)
        except Exception as exc:
            raise ConfigurationError(
                f"Azure Monitor could not be configured ({type(exc).__name__})"
            ) from None
        _configured = True


def reset_configuration() -> None:
    """Forget that Azure Monitor was configured. For tests only."""
    global _configured
    with _configure_lock:
        _configured = False


class AzureMonitorTelemetry:
    """Spans and metrics through OpenTelemetry, exported by Azure Monitor."""

    name = "azure_monitor"

    def __init__(self, tracer: Any, meter: Any) -> None:
        self._tracer = tracer
        self._meter = meter
        self._histograms: dict[str, Any] = {}
        self._lock = threading.Lock()
        self.failures = 0

    def _failed(self) -> None:
        with self._lock:
            self.failures += 1

    @contextmanager
    def span(self, name: str, **attributes: Any) -> Iterator[Any]:
        try:
            manager = self._tracer.start_as_current_span(
                name[:MAX_VALUE_LENGTH], attributes=safe_attributes(attributes)
            )
            current = manager.__enter__()
        except Exception:
            self._failed()
            yield None
            return
        try:
            yield current
        except BaseException as exc:
            self._finish(manager, exc)
            raise
        self._finish(manager, None)

    def _finish(self, manager: AbstractContextManager[Any], exc: BaseException | None) -> None:
        try:
            manager.__exit__(type(exc) if exc else None, exc, exc.__traceback__ if exc else None)
        except Exception:
            self._failed()

    def record_metric(self, name: str, value: float, **attributes: Any) -> None:
        try:
            if not _METRIC_NAME.match(name) or isinstance(value, bool):
                self._failed()
                return
            with self._lock:
                histogram = self._histograms.get(name)
                if histogram is None:
                    histogram = self._histograms[name] = self._meter.create_histogram(name)
            histogram.record(float(value), attributes=safe_attributes(attributes))
        except Exception:
            self._failed()


def build_telemetry(profile: ClientProfile, deps: Mapping[str, Any]) -> AzureMonitorTelemetry:
    """Configure Azure Monitor from the connection string held in the named variable."""
    variable = setting(
        profile.azure.app_insights_connection_string_env, "app_insights_connection_string_env"
    )
    if not _ENV_NAME.match(variable):
        raise ConfigurationError(
            "azure.app_insights_connection_string_env must be an environment variable name, "
            "not a connection string"
        )
    environ: Mapping[str, str] = deps.get("environ", os.environ)
    connection_string = environ.get(variable)
    if not connection_string:
        raise ConfigurationError(
            f"The environment variable {variable} is not set; it must hold the Application "
            "Insights connection string"
        )
    configure = deps.get("configure_azure_monitor")
    if configure is None:
        configure = require("azure.monitor.opentelemetry").configure_azure_monitor
    _configure_once(configure, connection_string)
    tracer = deps.get("otel_tracer")
    meter = deps.get("otel_meter")
    if tracer is None:
        tracer = require("opentelemetry.trace").get_tracer("finguard")
    if meter is None:
        meter = require("opentelemetry.metrics").get_meter("finguard")
    return AzureMonitorTelemetry(tracer, meter)
