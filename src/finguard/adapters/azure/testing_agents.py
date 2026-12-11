"""Test doubles for the Azure model, orchestrator and telemetry adapters.

Written for tests only. They keep the Azure SDKs out of the unit tests: a credential that
records being closed, a stand-in for configure_azure_monitor, and tracer and meter objects that
fail the way a broken exporter would.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any


class FakeAsyncCredential:
    """An async token credential that records get_token calls and being closed."""

    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.scopes: list[tuple[str, ...]] = []
        self.close_calls = 0

    async def get_token(self, *scopes: str, **kwargs: Any) -> SimpleNamespace:
        self.scopes.append(scopes)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(token="fake-async-token-0001", expires_on=4_102_444_800)  # noqa: S106

    async def close(self) -> None:
        self.close_calls += 1


class FakeConfigureAzureMonitor:
    """Stands in for azure.monitor.opentelemetry.configure_azure_monitor."""

    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error


class ExplodingTracer:
    """A tracer whose spans cannot be started."""

    def start_as_current_span(self, name: str, **kwargs: Any) -> Any:
        raise RuntimeError("exporter is down")


class ExplodingSpan:
    """A span context manager that fails when it is ended."""

    def __enter__(self) -> ExplodingSpan:
        return self

    def __exit__(self, *exc: Any) -> None:
        raise RuntimeError("exporter is down")


class EndFailingTracer:
    """A tracer whose spans start but cannot be ended."""

    def start_as_current_span(self, name: str, **kwargs: Any) -> ExplodingSpan:
        return ExplodingSpan()


class ExplodingMeter:
    """A meter whose instruments cannot be created."""

    def create_histogram(self, name: str, **kwargs: Any) -> Any:
        raise RuntimeError("exporter is down")
