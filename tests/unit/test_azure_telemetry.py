from __future__ import annotations

import pytest
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

from finguard.adapters.azure import telemetry as telemetry_module
from finguard.adapters.azure.telemetry import (
    AzureMonitorTelemetry,
    build_telemetry,
    reset_configuration,
    safe_attributes,
)
from finguard.adapters.azure.testing_agents import (
    EndFailingTracer,
    ExplodingMeter,
    ExplodingTracer,
    FakeConfigureAzureMonitor,
)
from finguard.adapters.local.telemetry import InMemorySpanExporter
from finguard.config.factory import build_runtime
from finguard.config.profile import ClientProfile
from finguard.errors import ConfigurationError

VARIABLE = "APPLICATIONINSIGHTS_CONNECTION_STRING"
SECRET = "InstrumentationKey=00000000-0000-0000-0000-000000000000;IngestionEndpoint=https://x/"


@pytest.fixture(autouse=True)
def fresh_configuration():
    reset_configuration()
    yield
    reset_configuration()


@pytest.fixture
def otel():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[reader])
    return exporter, reader, provider.get_tracer("test"), meter_provider.get_meter("test")


def monitor_profile(variable: str | None = VARIABLE) -> ClientProfile:
    return ClientProfile(
        adapters={"telemetry": "azure_monitor"},
        azure={"app_insights_connection_string_env": variable},
    )


def deps(configure, otel, environ=None) -> dict:
    _, _, tracer, meter = otel
    return {
        "configure_azure_monitor": configure,
        "environ": {VARIABLE: SECRET} if environ is None else environ,
        "otel_tracer": tracer,
        "otel_meter": meter,
    }


def test_given_the_named_variable_when_built_then_azure_monitor_is_configured_once(otel):
    # Arrange
    configure = FakeConfigureAzureMonitor()

    # Act
    first = build_telemetry(monitor_profile(), deps(configure, otel))
    build_telemetry(monitor_profile(), deps(configure, otel))

    # Assert
    assert first.name == "azure_monitor"
    assert configure.calls == [{"connection_string": SECRET}]


@pytest.mark.parametrize("environ", [{}, {VARIABLE: ""}])
def test_given_the_variable_is_unset_when_built_then_it_fails_and_names_only_the_variable(
    otel, environ
):
    # Act & Assert
    with pytest.raises(ConfigurationError, match=VARIABLE):
        build_telemetry(monitor_profile(), deps(FakeConfigureAzureMonitor(), otel, environ))


def test_given_a_connection_string_in_place_of_a_name_when_built_then_it_is_refused(otel):
    # Act & Assert
    with pytest.raises(ConfigurationError, match="environment variable name") as caught:
        build_telemetry(monitor_profile(SECRET), deps(FakeConfigureAzureMonitor(), otel))
    assert "00000000" not in str(caught.value)


def test_given_configuration_fails_when_built_then_the_error_never_carries_the_secret(otel):
    # Arrange
    configure = FakeConfigureAzureMonitor(error=ValueError(f"bad connection string {SECRET}"))

    # Act & Assert
    with pytest.raises(ConfigurationError, match="ValueError") as caught:
        build_telemetry(monitor_profile(), deps(configure, otel))
    assert SECRET not in str(caught.value)
    assert SECRET not in repr(caught.value)


def test_given_no_setting_when_built_then_configuration_error_names_it(otel):
    # Act & Assert
    with pytest.raises(ConfigurationError, match=r"azure\.app_insights_connection_string_env"):
        build_telemetry(monitor_profile(None), deps(FakeConfigureAzureMonitor(), otel))


def test_given_a_span_when_attributes_are_unsafe_then_only_safe_ones_are_exported(otel):
    # Arrange
    exporter, _, tracer, meter = otel
    telemetry = AzureMonitorTelemetry(tracer, meter)

    # Act
    with telemetry.span(
        "agent.run",
        case_id="CASE-1",
        step=3,
        claim_text="Account X moved funds for the mule ring",
        rationale="because",
        Bad_Key="x",
        nested={"a": 1},
        long="x" * 500,
    ):
        pass

    # Assert
    [span] = exporter.spans
    assert dict(span.attributes) == {"case_id": "CASE-1", "step": 3, "long": "x" * 128}


def test_given_unsafe_values_when_attributes_are_filtered_then_nothing_but_scalars_remain():
    # Act
    safe = safe_attributes(
        {"ok": True, "n": 1.5, "s": "v", "none": None, "list": [1], "obj": object(), "prompt": "p"}
    )

    # Assert
    assert safe == {"ok": True, "n": 1.5, "s": "v"}


def test_given_a_metric_when_recorded_then_it_is_exported_with_safe_attributes(otel):
    # Arrange
    _, reader, tracer, meter = otel
    telemetry = AzureMonitorTelemetry(tracer, meter)

    # Act
    telemetry.record_metric("finguard.stage.duration_ms", 12.5, stage="evidence", payload="x")

    # Assert
    metric = reader.get_metrics_data().resource_metrics[0].scope_metrics[0].metrics[0]
    point = metric.data.data_points[0]
    assert metric.name == "finguard.stage.duration_ms"
    assert dict(point.attributes) == {"stage": "evidence"}


@pytest.mark.parametrize(
    ("tracer", "meter"),
    [(ExplodingTracer(), ExplodingMeter()), (EndFailingTracer(), ExplodingMeter())],
)
def test_given_a_broken_exporter_when_telemetry_is_used_then_nothing_is_raised(tracer, meter):
    # Arrange
    telemetry = AzureMonitorTelemetry(tracer, meter)

    # Act
    with telemetry.span("agent.run", case_id="CASE-1"):
        result = "investigation continues"
    telemetry.record_metric("finguard.stage.duration_ms", 1.0)

    # Assert
    assert result == "investigation continues"
    assert telemetry.failures >= 2


def test_given_a_failing_body_when_a_span_is_used_then_the_error_is_not_hidden(otel):
    # Arrange
    exporter, _, tracer, meter = otel
    telemetry = AzureMonitorTelemetry(tracer, meter)

    # Act & Assert
    with pytest.raises(RuntimeError, match="investigation failed"), telemetry.span("agent.run"):
        raise RuntimeError("investigation failed")
    assert [s.name for s in exporter.spans] == ["agent.run"]
    assert telemetry.failures == 0


def test_given_the_azure_monitor_profile_when_the_runtime_is_built_then_it_uses_the_adapter(
    tmp_path, profile_factory, otel, shared_components
):
    # Arrange
    base = profile_factory(tmp_path)
    profile = base.model_copy(
        update={
            "adapters": base.adapters.model_copy(update={"telemetry": "azure_monitor"}),
            "azure": base.azure.model_copy(update={"app_insights_connection_string_env": VARIABLE}),
        }
    )
    configure = FakeConfigureAzureMonitor()

    # Act
    runtime = build_runtime(profile, overrides={**shared_components, **deps(configure, otel)})

    # Assert
    assert isinstance(runtime.telemetry, AzureMonitorTelemetry)
    assert telemetry_module._configured is True
