from __future__ import annotations

import importlib.util
import json
import logging
import math
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from finguard.adapters.azure import _sdk
from finguard.adapters.azure.signals import (
    DEPLOYMENT_HEADER,
    ML_SCOPE,
    AzureMlSignalService,
    HttpScoringClient,
    ScoringClient,
    build_signals,
    parse_score,
    request_features,
)
from finguard.adapters.azure.testing_data import (
    FakeCredential,
    FakeScoringClient,
    FixedScoringClient,
)
from finguard.config.factory import build_runtime
from finguard.config.profile import ClientProfile, PathsConfig
from finguard.domain.models import SignalKind
from finguard.errors import ConfigurationError, InvestigationError
from finguard.signals.features import compute_features
from finguard.signals.model import FEATURE_NAMES, MODEL_CODE, ModelIntegrityError, ModelScorer
from finguard.signals.rules import RULES

REPO = Path(__file__).resolve().parents[2]
SCORING_URI = "https://example-ml.region.inference.ml.azure.com/score"
GOOD_REASON = {
    "code": "FEAT_PASS_THROUGH_24H",
    "label": "Share of inflow leaving within 24 hours",
    "observed": "93%",
    "contribution": 0.41,
}


def good_payload(**changes: Any) -> dict[str, Any]:
    return {
        "probability": 0.8,
        "reason_codes": [GOOD_REASON],
        "model_version": "mule_risk-test",
        **changes,
    }


@pytest.fixture
def scorer(trained_model) -> ModelScorer:
    return ModelScorer(trained_model)


@pytest.fixture
def account_of(source, showcase):
    return lambda key: source.get_alert(showcase[key]).account_id


class StubScoring:
    """ScoringClient that returns a canned payload or raises."""

    def __init__(self, result: Any) -> None:
        self.result = result
        self.calls = 0

    def score(self, features: Any) -> Any:
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def service(source, client: Any) -> AzureMlSignalService:
    return AzureMlSignalService(source, client)


# Parity with the local signal service


@pytest.mark.parametrize(
    "key", ["mule_alert_id", "benign_property_sale_alert_id", "benign_student_flat_alert_id"]
)
def test_given_showcase_account_when_scored_then_results_equal_the_local_service(
    source, signals, scorer, account_of, key
):
    # Arrange
    azure = service(source, FakeScoringClient(scorer))
    account = account_of(key)

    # Act
    results = azure.score_account(account, source.as_of)

    # Assert
    assert results == signals.score_account(account, source.as_of)


def test_given_mule_account_when_scored_then_rules_come_first_and_model_score_is_last(
    source, scorer, account_of
):
    # Arrange
    azure = service(source, FakeScoringClient(scorer))

    # Act
    results = azure.score_account(account_of("mule_alert_id"), source.as_of)

    # Assert
    assert [r.code for r in results[:-1]] == [r.code for r in RULES]
    model = results[-1]
    assert model.code == MODEL_CODE
    assert model.kind == SignalKind.MODEL
    assert model.triggered
    assert model.reason_codes
    assert model.model_version == scorer.model.version


def test_given_mule_account_when_scored_then_model_score_equals_the_local_scorer(
    source, scorer, account_of
):
    # Arrange
    account = account_of("mule_alert_id")
    features = compute_features(source, account, source.as_of)

    # Act
    model = service(source, FakeScoringClient(scorer)).score_account(account, source.as_of)[-1]

    # Assert
    assert model == scorer.result_for(features)


def test_given_account_when_scored_then_only_numeric_model_features_leave_the_process(
    source, scorer, account_of
):
    # Arrange
    client = FakeScoringClient(scorer)
    account = account_of("mule_alert_id")

    # Act
    service(source, client).score_account(account, source.as_of)

    # Assert
    sent = client.requests[0]
    assert set(sent) == set(FEATURE_NAMES)
    assert all(isinstance(v, float) for v in sent.values())
    assert account not in json.dumps(sent)


def test_given_features_when_request_built_then_values_are_unclipped_floats(source, account_of):
    # Arrange
    features = compute_features(source, account_of("mule_alert_id"), source.as_of)

    # Act
    request = request_features(features)

    # Assert
    assert request["first_inflow_delay_days"] == float(features.first_inflow_delay_days)
    assert list(request) == list(FEATURE_NAMES)


@pytest.mark.parametrize(("probability", "triggered"), [(0.5, True), (0.4999, False), (0.0, False)])
def test_given_probability_when_scored_then_decision_threshold_decides_triggered(
    source, account_of, probability, triggered
):
    # Arrange
    client = FixedScoringClient(probability=probability)

    # Act
    model = service(source, client).score_account(account_of("mule_alert_id"), source.as_of)[-1]

    # Assert
    assert model.triggered is triggered
    assert model.score == probability
    assert model.observations["decision_threshold"] == 0.5


def test_given_same_input_when_scored_twice_then_signal_ids_are_stable(source, account_of):
    # Arrange
    azure = service(source, FixedScoringClient())
    account = account_of("mule_alert_id")

    # Act
    first = [r.signal_id for r in azure.score_account(account, source.as_of)]
    second = [r.signal_id for r in azure.score_account(account, source.as_of)]

    # Assert
    assert first == second


def test_given_different_model_versions_when_scored_then_signal_ids_differ(source, account_of):
    # Arrange
    account = account_of("mule_alert_id")

    # Act
    one = service(source, FixedScoringClient(model_version="v1")).score_account(
        account, source.as_of
    )[-1]
    two = service(source, FixedScoringClient(model_version="v2")).score_account(
        account, source.as_of
    )[-1]

    # Assert
    assert one.signal_id != two.signal_id


def test_given_scoring_client_when_checked_then_fakes_satisfy_the_protocol(scorer):
    # Assert
    assert isinstance(FakeScoringClient(scorer), ScoringClient)
    assert isinstance(FixedScoringClient(), ScoringClient)


# Fail-closed behaviour of the adapter


def test_given_client_exception_when_scored_then_investigation_error_hides_the_message(
    source, account_of
):
    # Arrange
    azure = service(source, StubScoring(RuntimeError("Bearer SECRET-TOKEN body=<html>")))

    # Act & Assert
    with pytest.raises(InvestigationError) as caught:
        azure.score_account(account_of("mule_alert_id"), source.as_of)
    assert "SECRET-TOKEN" not in str(caught.value)
    assert "RuntimeError" in str(caught.value)


def test_given_client_investigation_error_when_scored_then_it_is_not_swallowed(source, account_of):
    # Arrange
    azure = service(source, StubScoring(InvestigationError("endpoint down")))

    # Act & Assert
    with pytest.raises(InvestigationError, match="endpoint down"):
        azure.score_account(account_of("mule_alert_id"), source.as_of)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        "0.9",
        [0.9],
        {},
        {"probability": 0.9},
        good_payload(probability=None),
        good_payload(probability=True),
        good_payload(probability="0.9"),
        good_payload(probability=1.5),
        good_payload(probability=-0.1),
        good_payload(probability=float("nan")),
        good_payload(probability=float("inf")),
        good_payload(model_version=""),
        good_payload(model_version="   "),
        good_payload(model_version=7),
        good_payload(model_version="v" * 201),
        {k: v for k, v in good_payload().items() if k != "model_version"},
        {k: v for k, v in good_payload().items() if k != "reason_codes"},
        good_payload(reason_codes=None),
        good_payload(reason_codes="FEAT_X"),
        good_payload(reason_codes=[GOOD_REASON] * 11),
        good_payload(reason_codes=["FEAT_X"]),
        good_payload(reason_codes=[{**GOOD_REASON, "extra": 1}]),
        good_payload(reason_codes=[{**GOOD_REASON, "contribution": "0.4"}]),
        good_payload(reason_codes=[{**GOOD_REASON, "contribution": float("nan")}]),
        good_payload(reason_codes=[{**GOOD_REASON, "label": ""}]),
        good_payload(reason_codes=[{**GOOD_REASON, "observed": "x" * 201}]),
        good_payload(reason_codes=[{"code": "FEAT_X"}]),
    ],
)
def test_given_malformed_response_when_scored_then_investigation_error_and_no_result(
    source, account_of, payload
):
    # Arrange
    azure = service(source, StubScoring(payload))

    # Act & Assert
    with pytest.raises(InvestigationError, match="malformed"):
        azure.score_account(account_of("mule_alert_id"), source.as_of)


def test_given_valid_payload_with_extra_top_level_key_when_parsed_then_it_is_accepted():
    # Act
    probability, reasons, version = parse_score(good_payload(trace_id="abc"))

    # Assert
    assert probability == 0.8
    assert [r.code for r in reasons] == ["FEAT_PASS_THROUGH_24H"]
    assert version == "mule_risk-test"


def test_given_reason_without_contribution_when_parsed_then_contribution_is_none():
    # Arrange
    reason = {k: v for k, v in GOOD_REASON.items() if k != "contribution"}

    # Act
    _, reasons, _ = parse_score(good_payload(reason_codes=[reason]))

    # Assert
    assert reasons[0].contribution is None


def test_given_integer_probability_when_parsed_then_it_is_a_float():
    # Act
    probability, _, _ = parse_score(good_payload(probability=1))

    # Assert
    assert probability == 1.0
    assert isinstance(probability, float)


# The default HTTP client


def scoring_client(handler, **kwargs: Any) -> tuple[HttpScoringClient, FakeCredential, list[float]]:
    credential = FakeCredential("SECRET-TOKEN-4b1d")
    naps: list[float] = []
    client = HttpScoringClient(
        SCORING_URI,
        credential,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=naps.append,
        **kwargs,
    )
    return client, credential, naps


FEATURES = dict.fromkeys(FEATURE_NAMES, 1.0)


def test_given_endpoint_when_scored_then_request_carries_features_token_and_deployment():
    # Arrange
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=good_payload())

    client, credential, _ = scoring_client(handler, deployment="blue")

    # Act
    response = client.score(FEATURES)

    # Assert
    request = seen[0]
    assert response == good_payload()
    assert request.method == "POST"
    assert str(request.url) == SCORING_URI
    assert json.loads(request.content) == {"features": FEATURES}
    assert request.headers["Authorization"] == "Bearer SECRET-TOKEN-4b1d"
    assert request.headers[DEPLOYMENT_HEADER] == "blue"
    assert credential.scopes == [(ML_SCOPE,)]


def test_given_no_deployment_when_scored_then_the_header_is_omitted():
    # Arrange
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=good_payload())

    client, _, _ = scoring_client(handler)

    # Act
    client.score(FEATURES)

    # Assert
    assert DEPLOYMENT_HEADER not in seen[0].headers


def test_given_server_error_then_success_when_scored_then_it_is_retried_with_backoff():
    # Arrange
    statuses = iter([503, 200])
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        status = next(statuses)
        calls.append(status)
        return httpx.Response(status, json=good_payload() if status == 200 else {})

    client, _, naps = scoring_client(handler)

    # Act
    response = client.score(FEATURES)

    # Assert
    assert response == good_payload()
    assert calls == [503, 200]
    assert naps == [0.5]


def test_given_persistent_server_error_when_scored_then_it_gives_up_after_two_retries():
    # Arrange
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(500, text="Traceback: SECRET-BODY-DETAIL")

    client, _, naps = scoring_client(handler)

    # Act & Assert
    with pytest.raises(InvestigationError, match="HTTP 500 after 3 attempt") as caught:
        client.score(FEATURES)
    assert len(calls) == 3
    assert naps == [0.5, 1.0]
    assert "SECRET-BODY-DETAIL" not in str(caught.value)


def test_given_excessive_retry_setting_when_scored_then_retries_are_capped_at_two():
    # Arrange
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(502)

    client, _, _ = scoring_client(handler, retries=10)

    # Act & Assert
    with pytest.raises(InvestigationError):
        client.score(FEATURES)
    assert len(calls) == 3


def test_given_timeouts_then_success_when_scored_then_it_is_retried():
    # Arrange
    outcomes: list[Any] = [httpx.ReadTimeout("slow"), httpx.ConnectTimeout("slow"), None]

    def handler(request: httpx.Request) -> httpx.Response:
        outcome = outcomes.pop(0)
        if outcome is not None:
            raise outcome
        return httpx.Response(200, json=good_payload())

    client, _, naps = scoring_client(handler)

    # Act
    response = client.score(FEATURES)

    # Assert
    assert response == good_payload()
    assert naps == [0.5, 1.0]


def test_given_persistent_timeouts_when_scored_then_investigation_error_after_all_attempts():
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    client, _, naps = scoring_client(handler)

    # Act & Assert
    with pytest.raises(InvestigationError, match="timed out after 3 attempt"):
        client.score(FEATURES)
    assert len(naps) == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429])
def test_given_client_error_status_when_scored_then_it_is_final_and_not_retried(status):
    # Arrange
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(status, text="denied: SECRET-BODY-DETAIL")

    client, _, naps = scoring_client(handler)

    # Act & Assert
    with pytest.raises(InvestigationError, match=f"HTTP {status}") as caught:
        client.score(FEATURES)
    assert calls == [1]
    assert naps == []
    assert "SECRET-BODY-DETAIL" not in str(caught.value)


def test_given_redirect_when_scored_then_it_is_not_followed_and_the_call_fails():
    # Arrange
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

    client, _, _ = scoring_client(handler)

    # Act & Assert
    with pytest.raises(InvestigationError, match="HTTP 302"):
        client.score(FEATURES)
    assert calls == [SCORING_URI]


def test_given_connection_failure_when_scored_then_it_is_final_and_names_only_the_error_type():
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns failure for internal-host", request=request)

    client, _, naps = scoring_client(handler)

    # Act & Assert
    with pytest.raises(InvestigationError, match="ConnectError") as caught:
        client.score(FEATURES)
    assert "internal-host" not in str(caught.value)
    assert naps == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>SECRET-BODY-DETAIL</html>"),
        httpx.Response(200, content=b""),
        httpx.Response(200, content=b"x" * (64 * 1024 + 1)),
    ],
)
def test_given_unusable_body_when_scored_then_investigation_error_without_the_body(response):
    # Arrange
    client, _, _ = scoring_client(lambda request: response)

    # Act & Assert
    with pytest.raises(InvestigationError) as caught:
        client.score(FEATURES)
    assert "SECRET-BODY-DETAIL" not in str(caught.value)


def test_given_http_client_and_adapter_when_endpoint_returns_garbage_then_scoring_fails_closed(
    source, account_of
):
    # Arrange
    client, _, _ = scoring_client(lambda request: httpx.Response(200, json={"probability": 0.9}))
    azure = service(source, client)

    # Act & Assert
    with pytest.raises(InvestigationError, match="malformed"):
        azure.score_account(account_of("mule_alert_id"), source.as_of)


def test_given_token_failure_when_scored_then_error_hides_the_cause_message():
    # Arrange
    credential = FakeCredential(error=RuntimeError("client_secret=abc123"))
    client = HttpScoringClient(
        SCORING_URI,
        credential,
        http_client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
    )

    # Act & Assert
    with pytest.raises(InvestigationError) as caught:
        client.score(FEATURES)
    assert "abc123" not in str(caught.value)


@pytest.mark.parametrize(
    "uri",
    [
        "http://example-ml.region.inference.ml.azure.com/score",
        "ftp://example.com/score",
        "https://user:pass@example-ml.region.inference.ml.azure.com/score",
        "https:///score",
        "not a url",
        "",
    ],
)
def test_given_unsafe_scoring_uri_when_client_built_then_configuration_error(uri):
    # Act & Assert
    with pytest.raises(ConfigurationError, match="ml_scoring_uri"):
        HttpScoringClient(uri, FakeCredential())


@pytest.mark.parametrize("name", ["blue\r\nX-Evil: 1", "a b", "", "-lead", "x" * 65])
def test_given_unsafe_deployment_name_when_client_built_then_configuration_error(name):
    # Act & Assert
    with pytest.raises(ConfigurationError, match="ml_deployment"):
        HttpScoringClient(SCORING_URI, FakeCredential(), deployment=name)


def test_given_requests_and_failures_when_logging_captured_then_token_is_never_logged(caplog):
    # Arrange
    caplog.set_level(logging.DEBUG)
    client, _, _ = scoring_client(lambda request: httpx.Response(500, text="boom"))

    # Act
    with pytest.raises(InvestigationError) as caught:
        client.score(FEATURES)

    # Assert
    assert "SECRET-TOKEN-4b1d" not in caplog.text
    assert "SECRET-TOKEN-4b1d" not in str(caught.value)
    assert "SECRET-TOKEN-4b1d" not in repr(client)


# Construction from a profile


def azure_profile(tmp_path: Path, dataset_root: Path, **azure: str) -> ClientProfile:
    settings = {"ml_scoring_uri": SCORING_URI, **azure}
    return ClientProfile(
        data={"path": dataset_root},
        adapters={"signals": "azure_ml"},
        policy_packs=[REPO / "packs" / "policy" / "neutral"],
        playbook={"path": REPO / "playbooks" / "money-mule.yaml"},
        paths=PathsConfig(
            audit_log=tmp_path / "audit.jsonl", case_db=tmp_path / "cases.sqlite3", model_dir=None
        ),
        azure=settings,
    )


def test_given_injected_scoring_client_when_runtime_built_then_signals_use_it(
    tmp_path, dataset_root, scorer
):
    # Arrange
    client = FakeScoringClient(scorer)

    # Act
    runtime = build_runtime(
        azure_profile(tmp_path, dataset_root), overrides={"ml_scoring_client": client}
    )

    # Assert
    assert isinstance(runtime.signals, AzureMlSignalService)
    assert runtime.signals.client is client
    assert runtime.signals.source is runtime.source
    assert runtime.signals.name == "azure-ml-rules"


def test_given_azure_signals_runtime_when_case_created_then_signals_and_recommendation_match_local(
    tmp_path, dataset_root, scorer, runtime, analyst, showcase
):
    # Arrange
    (tmp_path / "azure").mkdir()
    azure = build_runtime(
        azure_profile(tmp_path / "azure", dataset_root),
        overrides={
            "ml_scoring_client": FakeScoringClient(scorer),
            "source": runtime.source,
            "graph": runtime.graph,
            "knowledge": runtime.knowledge,
        },
    )

    # Act
    azure_case = azure.service.create_case(showcase["mule_alert_id"], analyst)
    local_case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    assert azure_case.signals == local_case.signals
    assert azure_case.recommendation is not None
    assert local_case.recommendation is not None
    assert azure_case.recommendation.action == local_case.recommendation.action
    assert [c.met for c in azure_case.recommendation.criteria] == [
        c.met for c in local_case.recommendation.criteria
    ]
    assert azure_case.narrative is not None
    assert azure_case.narrative.report.removed_claims == 0
    assert (
        azure_case.narrative.report.accepted_claims == local_case.narrative.report.accepted_claims
    )


def test_given_deployment_setting_when_signals_built_without_client_then_default_client_is_used(
    tmp_path, dataset_root, source
):
    # Arrange
    profile = azure_profile(tmp_path, dataset_root, ml_deployment="blue")

    # Act
    built = build_signals(profile, {"source": source, "credential": FakeCredential()})

    # Assert
    assert isinstance(built.client, HttpScoringClient)
    assert built.client._deployment == "blue"


def test_given_no_credential_and_missing_sdk_when_signals_built_then_install_hint_is_shown(
    tmp_path, dataset_root, source, monkeypatch
):
    # Arrange
    def missing(name: str) -> Any:
        raise ImportError(f"No module named {name}")

    monkeypatch.setattr(_sdk, "importlib", SimpleNamespace(import_module=missing))

    # Act & Assert
    with pytest.raises(ConfigurationError, match="uv sync --extra azure"):
        build_signals(azure_profile(tmp_path, dataset_root), {"source": source})


def test_given_missing_setting_when_signals_built_then_configuration_error_names_it(source):
    # Act & Assert
    with pytest.raises(ConfigurationError, match=r"azure\.ml_scoring_uri"):
        build_signals(ClientProfile(adapters={"signals": "azure_ml"}), {"source": source})


def test_given_no_source_when_signals_built_then_configuration_error(tmp_path, dataset_root):
    # Act & Assert
    with pytest.raises(ConfigurationError, match="source connector"):
        build_signals(azure_profile(tmp_path, dataset_root), {})


# The Azure ML scoring script


@pytest.fixture
def score_module(model_dir, monkeypatch):
    monkeypatch.setenv("AZUREML_MODEL_DIR", str(model_dir))
    path = REPO / "scripts" / "azureml_score.py"
    spec = importlib.util.spec_from_file_location("azureml_score_under_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScriptClient:
    """ScoringClient that calls the scoring script with a JSON body, as the endpoint does."""

    def __init__(self, module: Any) -> None:
        self.module = module

    def score(self, features: Any) -> Any:
        return self.module.run(json.dumps({"features": dict(features)}))


def test_given_model_dir_when_script_runs_then_response_equals_the_fake_endpoint(
    score_module, scorer, source, account_of
):
    # Arrange
    score_module.init()
    features = request_features(compute_features(source, account_of("mule_alert_id"), source.as_of))

    # Act
    response = score_module.run(json.dumps({"features": features}))

    # Assert
    assert response == FakeScoringClient(scorer).score(features)
    assert set(response) == {"probability", "reason_codes", "model_version"}
    assert json.loads(json.dumps(response)) == response


def test_given_script_behind_the_adapter_when_account_scored_then_results_equal_the_local_service(
    score_module, source, signals, account_of
):
    # Arrange
    score_module.init()
    azure = service(source, ScriptClient(score_module))
    account = account_of("mule_alert_id")

    # Act
    results = azure.score_account(account, source.as_of)

    # Assert
    assert results == signals.score_account(account, source.as_of)


def test_given_request_in_any_supported_form_when_script_runs_then_result_is_the_same(
    score_module,
):
    # Arrange
    score_module.init()
    features = dict(FEATURES)

    # Act
    from_text = score_module.run(json.dumps({"features": features}))
    from_bytes = score_module.run(json.dumps({"features": features}).encode())
    from_dict = score_module.run({"features": features})

    # Assert
    assert from_text == from_bytes == from_dict


def test_given_nested_model_directory_when_script_inits_then_the_card_is_found(
    score_module, model_dir, tmp_path, monkeypatch
):
    # Arrange
    nested = tmp_path / "azureml-models" / "mule_risk" / "1"
    shutil.copytree(model_dir, nested)
    monkeypatch.setenv("AZUREML_MODEL_DIR", str(tmp_path / "azureml-models"))

    # Act
    score_module.init()

    # Assert
    assert score_module.run({"features": FEATURES})["model_version"]


def test_given_tampered_artifact_when_script_inits_then_integrity_error(
    score_module, model_dir, tmp_path, monkeypatch
):
    # Arrange
    copy = tmp_path / "tampered"
    shutil.copytree(model_dir, copy)
    artifact = copy / "model.joblib"
    artifact.write_bytes(artifact.read_bytes() + b"tamper")
    monkeypatch.setenv("AZUREML_MODEL_DIR", str(copy))

    # Act & Assert
    with pytest.raises(ModelIntegrityError):
        score_module.init()


def test_given_no_model_dir_variable_when_script_inits_then_it_fails(score_module, monkeypatch):
    # Arrange
    monkeypatch.delenv("AZUREML_MODEL_DIR")

    # Act & Assert
    with pytest.raises(RuntimeError, match="AZUREML_MODEL_DIR"):
        score_module.init()


def test_given_directory_without_model_card_when_script_inits_then_it_fails(
    score_module, tmp_path, monkeypatch
):
    # Arrange
    monkeypatch.setenv("AZUREML_MODEL_DIR", str(tmp_path))

    # Act & Assert
    with pytest.raises(FileNotFoundError, match=r"model_card\.json"):
        score_module.init()


def test_given_script_not_initialised_when_run_then_it_fails(score_module):
    # Act & Assert
    with pytest.raises(RuntimeError, match="init"):
        score_module.run({"features": FEATURES})


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        "[]",
        "{}",
        '{"features": []}',
        json.dumps({"features": dict.fromkeys(FEATURE_NAMES[:-1], 1.0)}),
        json.dumps({"features": {**FEATURES, "account_id": "SYN-ACC-1"}}),
        json.dumps({"features": {**FEATURES, FEATURE_NAMES[0]: "SECRET-VALUE"}}),
        json.dumps({"features": {**FEATURES, FEATURE_NAMES[0]: True}}),
        json.dumps({"features": {**FEATURES, FEATURE_NAMES[0]: None}}),
        '{"features": {"account_age_days": NaN}}',
        None,
        42,
    ],
)
def test_given_invalid_request_when_script_runs_then_value_error_without_request_values(
    score_module, body
):
    # Arrange
    score_module.init()

    # Act & Assert
    with pytest.raises(ValueError) as caught:
        score_module.run(body)
    assert "SECRET-VALUE" not in str(caught.value)


def test_given_non_finite_feature_when_script_runs_then_it_is_refused(score_module):
    # Arrange
    score_module.init()
    features = {**FEATURES, FEATURE_NAMES[0]: math.inf}

    # Act & Assert
    with pytest.raises(ValueError, match="finite"):
        score_module.run({"features": features})
