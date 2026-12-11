import importlib
from pathlib import Path

import pytest

from finguard.config.factory import build_runtime
from finguard.config.profile import (
    AZURE_REQUIRED,
    AzureConfig,
    ClientProfile,
    load_profile,
    validate_profile,
)
from finguard.errors import ConfigurationError

REPO = Path(__file__).resolve().parents[2]


def profile(**overrides) -> ClientProfile:
    base = {"environment": "dev"}
    base.update(overrides)
    return ClientProfile.model_validate(base)


def test_given_default_profile_when_validated_then_no_problems_are_reported():
    # Act & Assert
    assert validate_profile(profile()) == []


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"controls": {"audit_enabled": False}}, "audit"),
        ({"controls": {"human_gate_required": False}}, "human decision gate"),
        ({"controls": {"data_guard": False}}, "synthetic-first guard"),
        ({"environment": "prod"}, "mock is development-only"),
        (
            {
                "environment": "sandbox",
                "adapters": {"identity": "entra"},
                "playbook": {"require_approved": False},
            },
            "require_approved",
        ),
        (
            {
                "environment": "sandbox",
                "adapters": {"identity": "entra"},
                "playbook": {"verify_integrity": False},
            },
            "verify_integrity",
        ),
        ({"data": {"mode": "de_identified"}}, "deidentification_approval_ref"),
        ({"adapters": {"orchestrator": "agent_framework"}}, "language model"),
        ({"adapters": {"model": "openai_compatible"}}, "base_url"),
        ({"model": {"cassette_mode": "replay"}}, "cassette"),
    ],
)
def test_given_profile_violating_a_mandatory_control_when_validated_then_it_is_reported(
    overrides, fragment
):
    # Act
    problems = validate_profile(profile(**overrides))

    # Assert
    assert any(fragment in p for p in problems)


def test_given_unapproved_playbook_in_dev_when_validated_then_it_is_allowed():
    # Act & Assert
    assert validate_profile(profile(playbook={"require_approved": False})) == []


def test_given_de_identified_data_with_approval_reference_when_validated_then_it_is_allowed():
    # Act
    problems = validate_profile(
        profile(data={"mode": "de_identified", "deidentification_approval_ref": "DPIA-123"})
    )

    # Assert
    assert problems == []


def test_given_dev_profile_file_when_loaded_then_it_validates():
    # Act
    loaded = load_profile(REPO / "configs" / "dev-local.yaml")

    # Assert
    assert loaded.environment == "dev"


def test_given_profile_file_that_disables_audit_when_loaded_then_it_is_refused(tmp_path):
    # Arrange
    path = tmp_path / "bad.yaml"
    path.write_text("controls:\n  audit_enabled: false\n", encoding="utf-8")

    # Act & Assert
    with pytest.raises(ConfigurationError, match="audit"):
        load_profile(path)


def test_given_profile_with_unknown_key_when_loaded_then_it_is_refused(tmp_path):
    # Arrange
    path = tmp_path / "typo.yaml"
    path.write_text("controlz:\n  audit_enabled: true\n", encoding="utf-8")

    # Act & Assert
    with pytest.raises(ConfigurationError):
        load_profile(path)


def test_given_violating_profile_when_runtime_built_then_system_refuses_to_start(
    profile_factory, tmp_path
):
    # Arrange
    bad = profile_factory(tmp_path).model_copy(update={"environment": "prod"})

    # Act & Assert
    with pytest.raises(ConfigurationError, match="refused"):
        build_runtime(bad)


AZURE_SETTINGS = {
    "foundry_endpoint": "https://example-account.services.ai.azure.com/api/projects/finguard",
    "foundry_model_deployment": "chat-model",
    "search_endpoint": "https://example-search.search.windows.net",
    "search_index": "policy-passages",
    "ml_scoring_uri": "https://example-ml.region.inference.ml.azure.com/score",
    "fabric_workspace_id": "00000000-0000-0000-0000-000000000001",
    "fabric_lakehouse_id": "00000000-0000-0000-0000-000000000002",
    "fabric_graph_id": "00000000-0000-0000-0000-000000000003",
    "cosmos_endpoint": "https://example-cosmos.documents.azure.com:443/",
    "cosmos_database": "finguard",
    "cosmos_container": "cases",
    "log_analytics_workspace_id": "00000000-0000-0000-0000-000000000004",
    "audit_dcr_endpoint": "https://example-dce.region.ingest.monitor.azure.com",
    "audit_dcr_immutable_id": "dcr-0123456789abcdef0123456789abcdef",
    "audit_dcr_stream": "Custom-FinGuardAudit_CL",
    "app_insights_connection_string_env": "APPLICATIONINSIGHTS_CONNECTION_STRING",
    "entra_tenant_id": "00000000-0000-0000-0000-000000000005",
    "entra_audience": "api://finguard",
}
AZURE_ADAPTERS = {
    "source": "fabric_lakehouse",
    "signals": "azure_ml",
    "graph": "fabric_graph",
    "knowledge": "azure_ai_search",
    "model": "foundry",
    "orchestrator": "foundry_agent_service",
    "case_store": "cosmos",
    "identity": "entra",
    "audit": "log_analytics",
    "telemetry": "azure_monitor",
}


def azure_profile(**adapter_overrides) -> ClientProfile:
    return profile(
        environment="sandbox",
        adapters={**AZURE_ADAPTERS, **adapter_overrides},
        azure=AZURE_SETTINGS,
    )


@pytest.mark.parametrize(("port", "kind"), sorted(AZURE_REQUIRED))
def test_given_an_azure_adapter_without_its_settings_when_validated_then_the_missing_keys_are_named(
    port, kind
):
    # Arrange
    selected = profile(
        environment="sandbox",
        adapters={"identity": "entra", port: kind},
        azure={},
    )

    # Act
    problems = [p for p in validate_profile(selected) if f"adapters.{port}={kind}" in p]

    # Assert
    assert len(problems) == 1
    assert all(f"azure.{key}" in problems[0] for key in AZURE_REQUIRED[(port, kind)])


def test_given_every_azure_adapter_with_complete_settings_when_validated_then_it_is_allowed():
    # Act & Assert
    assert validate_profile(azure_profile()) == []


def test_given_azure_settings_that_are_unused_when_validated_then_they_are_ignored():
    # Act & Assert
    assert validate_profile(profile(azure=AZURE_SETTINGS)) == []


def test_given_azure_environment_variables_when_profile_loaded_then_they_override_the_file(
    tmp_path,
):
    # Arrange
    path = tmp_path / "azure.yaml"
    path.write_text(
        "azure:\n  cosmos_database: from-file\n  cosmos_container: cases\n", encoding="utf-8"
    )
    environ = {
        "FINGUARD_AZURE_COSMOS_DATABASE": "from-env",
        "FINGUARD_AZURE_SEARCH_INDEX": "policy-passages",
        "FINGUARD_AZURE_COSMOS_CONTAINER": "",
        "UNRELATED_SETTING": "ignored",
    }

    # Act
    loaded = load_profile(path, environ)

    # Assert
    assert loaded.azure.cosmos_database == "from-env"
    assert loaded.azure.search_index == "policy-passages"
    assert loaded.azure.cosmos_container == "cases"


def test_given_a_profile_missing_azure_settings_when_the_environment_supplies_them_then_it_loads(
    tmp_path,
):
    # Arrange
    path = tmp_path / "azure.yaml"
    path.write_text("adapters:\n  case_store: cosmos\n", encoding="utf-8")
    environ = {
        "FINGUARD_AZURE_COSMOS_ENDPOINT": AZURE_SETTINGS["cosmos_endpoint"],
        "FINGUARD_AZURE_COSMOS_DATABASE": AZURE_SETTINGS["cosmos_database"],
        "FINGUARD_AZURE_COSMOS_CONTAINER": AZURE_SETTINGS["cosmos_container"],
    }

    # Act
    loaded = load_profile(path, environ)

    # Assert
    assert loaded.adapters.case_store == "cosmos"
    with pytest.raises(ConfigurationError, match=r"azure\.cosmos_endpoint"):
        load_profile(path, {})


def test_given_an_azure_adapter_module_that_cannot_be_imported_when_runtime_built_then_the_install_hint_is_given(
    profile_factory, shared_components, tmp_path, monkeypatch
):
    # Arrange
    base = profile_factory(tmp_path)
    selected = base.model_copy(
        update={
            "adapters": base.adapters.model_copy(update={"signals": "azure_ml"}),
            "azure": AzureConfig(ml_scoring_uri=AZURE_SETTINGS["ml_scoring_uri"]),
        }
    )
    reusable = {k: v for k, v in shared_components.items() if k != "signals"}
    real_import = importlib.import_module

    def import_module(name, *args, **kwargs):
        if name.startswith("finguard.adapters.azure"):
            raise ImportError("No module named 'azure.identity'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("finguard.config.factory.importlib.import_module", import_module)

    # Act & Assert
    with pytest.raises(ConfigurationError, match="uv sync --extra azure"):
        build_runtime(selected, overrides=reusable)
