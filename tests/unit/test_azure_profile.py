"""The Azure profiles, the container app settings and the template files stay consistent.

These tests read files, and one builds a runtime from the phase 1 profile with fakes in place of
the Azure services. They deploy nothing and call no Azure service.
"""

import re
from pathlib import Path

import pytest

from finguard.adapters.azure.casestore import CosmosCaseRepository
from finguard.adapters.azure.identity import EntraIdentityProvider
from finguard.adapters.azure.telemetry import AzureMonitorTelemetry, reset_configuration
from finguard.adapters.azure.testing_agents import FakeConfigureAzureMonitor
from finguard.adapters.azure.testing_platform import (
    AUDIENCE,
    RULE_ID,
    STREAM,
    TENANT_ID,
    WORKSPACE_ID,
    FakeCosmosContainer,
    FakeEntra,
    FakeLogsIngestionClient,
    FakeLogsQueryClient,
)
from finguard.config.factory import build_runtime
from finguard.config.profile import (
    AZURE_ENVIRONMENT_PREFIX,
    AZURE_REQUIRED,
    AdapterConfig,
    AzureConfig,
    ClientProfile,
    PathsConfig,
    load_profile,
)
from finguard.domain.models import DispositionAction, PrincipalKind
from finguard.errors import ConfigurationError

ENVIRONMENT_VARIABLE = re.compile(r"""name:\s*'(FINGUARD_AZURE_[A-Z0-9_]+)'""")
SECRET_PATTERNS = [
    re.compile(r"AccountKey=", re.IGNORECASE),
    re.compile(r"InstrumentationKey=", re.IGNORECASE),
    re.compile(r"SharedAccessSignature", re.IGNORECASE),
    re.compile(r"""password\s*[:=]\s*['"][^'"]+['"]""", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]


PROFILE_FILES = ["azure.yaml", "azure-core.yaml"]
# Services the phase 1 profile must not need, so it can be deployed without them.
LATER_PHASE_PREFIXES = ("fabric_", "ml_", "foundry_", "search_")


@pytest.fixture
def repo() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(params=PROFILE_FILES)
def azure_profile_path(request, repo: Path) -> Path:
    return repo / "configs" / request.param


@pytest.fixture
def azure_environment() -> dict[str, str]:
    return {
        f"{AZURE_ENVIRONMENT_PREFIX}{setting.upper()}": f"synthetic-{setting}"
        for setting in AzureConfig.model_fields
    }


@pytest.fixture
def azure_profile(azure_profile_path: Path, azure_environment: dict[str, str]) -> ClientProfile:
    return load_profile(azure_profile_path, azure_environment)


def required_settings(profile: ClientProfile) -> set[str]:
    """The azure.* settings that the profile's adapters need, from AZURE_REQUIRED."""
    return {
        key
        for (port, kind), keys in AZURE_REQUIRED.items()
        if getattr(profile.adapters, port) == kind
        for key in keys
    }


def environment_name(setting: str) -> str:
    return f"{AZURE_ENVIRONMENT_PREFIX}{setting.upper()}"


def test_given_every_azure_setting_in_the_environment_when_the_full_profile_loads_then_it_selects_only_azure_adapters(
    repo, azure_environment
):
    # Act
    profile = load_profile(repo / "configs" / "azure.yaml", azure_environment)
    selected = {port: getattr(profile.adapters, port) for port in AdapterConfig.model_fields}

    # Assert
    assert all((port, kind) in AZURE_REQUIRED for port, kind in selected.items())


def test_given_the_phase_1_profile_when_it_loads_then_only_the_platform_services_are_azure(
    repo, azure_environment
):
    # Act
    profile = load_profile(repo / "configs" / "azure-core.yaml", azure_environment)
    azure_ports = {
        port
        for port in AdapterConfig.model_fields
        if (port, getattr(profile.adapters, port)) in AZURE_REQUIRED
    }

    # Assert
    assert azure_ports == {"case_store", "identity", "audit", "telemetry"}
    assert profile.adapters.orchestrator == "scripted"
    assert profile.adapters.model == "deterministic"
    assert not [s for s in required_settings(profile) if s.startswith(LATER_PHASE_PREFIXES)]


def test_given_the_phase_1_profile_when_loaded_without_later_phase_settings_then_it_is_accepted(
    repo, azure_environment
):
    # Arrange
    environment = {
        name: value
        for name, value in azure_environment.items()
        if not name.removeprefix(AZURE_ENVIRONMENT_PREFIX).lower().startswith(LATER_PHASE_PREFIXES)
    }

    # Act
    profile = load_profile(repo / "configs" / "azure-core.yaml", environment)

    # Assert
    assert profile.azure.fabric_workspace_id is None
    assert profile.azure.search_endpoint is None


def test_given_the_phase_1_profile_when_the_runtime_is_built_with_fakes_then_a_case_is_decided_and_audited(
    repo, tmp_path, azure_environment, dataset_root, model_dir, showcase, fixed_clock
):
    # Arrange
    reset_configuration()
    container = FakeCosmosContainer()
    entra = FakeEntra()
    ingestion = FakeLogsIngestionClient()
    query = FakeLogsQueryClient(ingestion)
    configure = FakeConfigureAzureMonitor()
    environment = {
        **azure_environment,
        "FINGUARD_AZURE_COSMOS_ENDPOINT": "https://finguard-test.documents.azure.com:443/",
        "FINGUARD_AZURE_ENTRA_TENANT_ID": TENANT_ID,
        "FINGUARD_AZURE_ENTRA_AUDIENCE": AUDIENCE,
        "FINGUARD_AZURE_LOG_ANALYTICS_WORKSPACE_ID": WORKSPACE_ID,
        "FINGUARD_AZURE_AUDIT_DCR_ENDPOINT": "https://finguard-dce.eastus-1.ingest.monitor.azure.com",
        "FINGUARD_AZURE_AUDIT_DCR_IMMUTABLE_ID": RULE_ID,
        "FINGUARD_AZURE_AUDIT_DCR_STREAM": STREAM,
        "FINGUARD_AZURE_APP_INSIGHTS_CONNECTION_STRING_ENV": "APPLICATIONINSIGHTS_CONNECTION_STRING",
    }
    loaded = load_profile(repo / "configs" / "azure-core.yaml", environment)
    # The image holds the dataset and the model under data/; the tests point at the fixtures.
    profile = loaded.model_copy(
        update={
            "data": loaded.data.model_copy(update={"path": dataset_root}),
            "playbook": loaded.playbook.model_copy(
                update={"path": repo / "playbooks" / "money-mule.yaml"}
            ),
            "policy_packs": [repo / "packs" / "policy" / "neutral"],
            "thresholds": repo / "configs" / "thresholds.yaml",
            "paths": PathsConfig(
                audit_log=tmp_path / "audit.jsonl",
                case_db=tmp_path / "cases.sqlite3",
                model_dir=model_dir,
            ),
        }
    )

    # Act
    try:
        runtime = build_runtime(
            profile,
            clock=fixed_clock,
            overrides={
                "cosmos_container": container,
                "jwks_fetcher": entra.fetcher(),
                "logs_ingestion_client": ingestion,
                "logs_query_client": query,
                "configure_azure_monitor": configure,
                "environ": {"APPLICATIONINSIGHTS_CONNECTION_STRING": "InstrumentationKey=fake"},
            },
        )
        analyst = runtime.identity.authenticate(entra.token("user"))
        case = runtime.service.create_case(showcase["mule_alert_id"], analyst)
        runtime.service.decide(
            case.case_id,
            analyst,
            DispositionAction.ESCALATE,
            "Shared devices, collector payees and rapid pass-through support escalation.",
        )
        verified = runtime.service.verify_audit(analyst)
    finally:
        reset_configuration()

    # Assert
    assert isinstance(runtime.repository, CosmosCaseRepository)
    assert isinstance(runtime.identity, EntraIdentityProvider)
    assert isinstance(runtime.telemetry, AzureMonitorTelemetry)
    assert analyst.kind == PrincipalKind.HUMAN
    assert case.recommendation.action.value == "escalate"
    assert runtime.service.get_case(case.case_id, analyst).decision is not None
    assert verified.valid is True
    assert len(configure.calls) == 1


def test_given_the_azure_profile_when_it_loads_then_the_synthetic_guard_is_on_and_dev_auth_is_off(
    azure_profile,
):
    # Act & Assert
    assert azure_profile.data.mode == "synthetic"
    assert azure_profile.controls.data_guard is True
    assert azure_profile.environment != "dev"
    assert azure_profile.adapters.identity == "entra"


def test_given_no_azure_environment_when_the_azure_profile_loads_then_every_missing_setting_is_named(
    azure_profile, azure_profile_path
):
    # Arrange
    needed = required_settings(azure_profile)

    # Act
    with pytest.raises(ConfigurationError) as refused:
        load_profile(azure_profile_path, {})

    # Assert
    message = str(refused.value)
    assert "refused" in message
    assert {key for key in needed if f"azure.{key}" not in message} == set()


def test_given_the_azure_profile_when_compared_with_the_template_then_the_container_app_sets_every_setting_it_needs(
    repo, azure_profile
):
    # Arrange
    template = "\n".join(
        (repo / "infra" / name).read_text(encoding="utf-8")
        for name in ("modules/container-app.bicep", "main.bicep")
    )
    provided = set(ENVIRONMENT_VARIABLE.findall(template))
    needed = {environment_name(key) for key in required_settings(azure_profile)}
    known = {environment_name(setting) for setting in AzureConfig.model_fields}

    # Assert
    assert needed - provided == set()
    assert provided - known == set(), "the template sets a variable the profile never reads"


def test_given_the_infra_files_when_scanned_then_none_holds_a_secret_literal(repo):
    # Arrange
    files = [path for path in sorted((repo / "infra").rglob("*")) if path.is_file()]

    # Act
    found = [
        f"{path.name}: {pattern.pattern}"
        for path in files
        for pattern in SECRET_PATTERNS
        if pattern.search(path.read_text(encoding="utf-8"))
    ]

    # Assert
    assert any(path.name == "main.bicep" for path in files)
    assert found == []


def test_given_the_dockerfile_when_read_then_it_ships_both_profiles_and_defaults_to_phase_1(repo):
    # Act
    dockerfile = (repo / "docker" / "Dockerfile").read_text(encoding="utf-8")

    # Assert
    assert re.search(
        r"^COPY configs/azure\.yaml configs/azure-core\.yaml\b", dockerfile, re.MULTILINE
    )
    assert "FINGUARD_PROFILE=configs/azure-core.yaml" in dockerfile
    assert "--profile" not in re.search(r"^ENTRYPOINT .*$", dockerfile, re.MULTILINE).group(0)
    assert "finguard.cli generate" in dockerfile
    assert "finguard.cli train-model" in dockerfile


def test_given_the_container_app_module_when_read_then_it_does_not_read_its_own_image(repo):
    # Arrange
    module = (repo / "infra" / "modules" / "container-app.bicep").read_text(encoding="utf-8")
    lookup = (repo / "infra" / "modules" / "current-image.bicep").read_text(encoding="utf-8")

    # Assert
    # A container app that reads itself through an existing reference depends on itself, and
    # Azure Resource Manager rejects the deployment only when the nested template runs.
    assert "Microsoft.App/containerApps@" in module
    assert not re.search(r"resource \w+ 'Microsoft\.App/containerApps@[\d-]+' existing", module)
    assert re.search(r"resource \w+ 'Microsoft\.App/containerApps@[\d-]+' existing", lookup)


def test_given_the_template_when_read_then_later_phase_services_are_optional(repo):
    # Arrange
    template = (repo / "infra" / "main.bicep").read_text(encoding="utf-8")

    # Assert
    for parameter in (
        "foundryEndpoint",
        "foundryModelDeployment",
        "fabricWorkspaceId",
        "fabricLakehouseId",
        "fabricGraphId",
        "mlScoringUri",
    ):
        assert f"param {parameter} string = ''" in template
    assert "param deploySearch bool = false" in template
    assert "param profileFile string = 'configs/azure-core.yaml'" in template


def test_given_the_profile_environment_variable_when_a_command_runs_then_it_selects_the_profile(
    tmp_path, monkeypatch
):
    # Arrange
    from click.testing import CliRunner

    from finguard.adapters.azure import knowledge as knowledge_module
    from finguard.cli import cli

    seen: dict[str, str | None] = {}

    def fake_publish(profile: ClientProfile, deps=None, *, prune: bool = True) -> int:
        seen["index"] = profile.azure.search_index
        return 1

    monkeypatch.setattr(knowledge_module, "publish_policy_index", fake_publish)
    chosen = tmp_path / "chosen.yaml"
    chosen.write_text(
        "adapters: {knowledge: azure_ai_search}\n"
        "azure: {search_endpoint: 'https://s.search.windows.net', search_index: from-env}\n",
        encoding="utf-8",
    )

    # Act
    result = CliRunner().invoke(
        cli, ["azure", "index-policy"], env={"FINGUARD_PROFILE": str(chosen)}
    )

    # Assert
    assert result.exit_code == 0, result.output
    assert seen == {"index": "from-env"}
