"""Client profile: one YAML file selects adapters, packs, thresholds and controls.

Validation fails closed. A profile that disables a mandatory control, or uses a development-only
component outside the dev environment, is refused and the system does not start.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from finguard.errors import ConfigurationError


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DataConfig(_Strict):
    mode: Literal["synthetic", "de_identified"] = "synthetic"
    path: Path = Path("data/synthetic/standard")
    deidentification_approval_ref: str | None = None


class AdapterConfig(_Strict):
    source: Literal["local_lakehouse", "fabric_lakehouse"] = "local_lakehouse"
    signals: Literal["local_rules_ml", "azure_ml"] = "local_rules_ml"
    graph: Literal["networkx", "fabric_graph"] = "networkx"
    knowledge: Literal["local_bm25", "azure_ai_search"] = "local_bm25"
    model: Literal["deterministic", "openai_compatible", "foundry"] = "deterministic"
    orchestrator: Literal["scripted", "agent_framework", "foundry_agent_service"] = "scripted"
    case_store: Literal["sqlite", "cosmos"] = "sqlite"
    identity: Literal["mock", "entra"] = "mock"
    audit: Literal["hashchain", "log_analytics"] = "hashchain"
    telemetry: Literal["otel_memory", "otel_console", "azure_monitor", "none"] = "otel_memory"


class ModelConfig(_Strict):
    base_url: str | None = None
    model: str | None = None
    api_key_env: str | None = None
    cassette: Path | None = None
    cassette_mode: Literal["off", "replay", "record", "auto"] = "off"


class PlaybookConfig(_Strict):
    path: Path = Path("playbooks/money-mule.yaml")
    require_approved: bool = True
    verify_integrity: bool = True


class ControlsConfig(_Strict):
    audit_enabled: bool = True
    human_gate_required: bool = True
    data_guard: bool = True


class PathsConfig(_Strict):
    audit_log: Path = Path("data/runtime/audit.jsonl")
    case_db: Path = Path("data/runtime/cases.sqlite3")
    model_dir: Path | None = Path("data/models/mule_risk")


class AzureConfig(_Strict):
    """Non-secret Azure settings. Credentials come from managed identity or the environment.

    foundry_endpoint is the Foundry project endpoint URL. app_insights_connection_string_env
    names the environment variable that holds the connection string, never the value itself.
    """

    foundry_endpoint: str | None = None
    foundry_project: str | None = None
    foundry_model_deployment: str | None = None
    search_endpoint: str | None = None
    search_index: str | None = None
    ml_scoring_uri: str | None = None
    ml_deployment: str | None = None
    fabric_workspace_id: str | None = None
    fabric_lakehouse_id: str | None = None
    fabric_graph_id: str | None = None
    fabric_sql_endpoint: str | None = None
    cosmos_endpoint: str | None = None
    cosmos_database: str | None = None
    cosmos_container: str | None = None
    log_analytics_workspace_id: str | None = None
    audit_dcr_endpoint: str | None = None
    audit_dcr_immutable_id: str | None = None
    audit_dcr_stream: str | None = None
    app_insights_connection_string_env: str | None = None
    entra_tenant_id: str | None = None
    entra_audience: str | None = None


class ClientProfile(_Strict):
    client: str = "reference"
    environment: Literal["dev", "sandbox", "prod"] = "dev"
    data: DataConfig = Field(default_factory=DataConfig)
    adapters: AdapterConfig = Field(default_factory=AdapterConfig)
    model: ModelConfig = Field(default_factory=ModelConfig)
    playbook: PlaybookConfig = Field(default_factory=PlaybookConfig)
    policy_packs: list[Path] = Field(default_factory=lambda: [Path("packs/policy/neutral")])
    thresholds: Path | None = Path("configs/thresholds.yaml")
    controls: ControlsConfig = Field(default_factory=ControlsConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    azure: AzureConfig = Field(default_factory=AzureConfig)


# Settings each Azure adapter needs. A profile that selects the adapter without them is refused.
AZURE_REQUIRED: dict[tuple[str, str], tuple[str, ...]] = {
    ("source", "fabric_lakehouse"): ("fabric_workspace_id", "fabric_lakehouse_id"),
    ("signals", "azure_ml"): ("ml_scoring_uri",),
    ("graph", "fabric_graph"): ("fabric_workspace_id", "fabric_graph_id"),
    ("knowledge", "azure_ai_search"): ("search_endpoint", "search_index"),
    ("model", "foundry"): ("foundry_endpoint", "foundry_model_deployment"),
    ("orchestrator", "foundry_agent_service"): ("foundry_endpoint", "foundry_model_deployment"),
    ("case_store", "cosmos"): ("cosmos_endpoint", "cosmos_database", "cosmos_container"),
    ("identity", "entra"): ("entra_tenant_id", "entra_audience"),
    ("audit", "log_analytics"): (
        "log_analytics_workspace_id",
        "audit_dcr_endpoint",
        "audit_dcr_immutable_id",
        "audit_dcr_stream",
    ),
    ("telemetry", "azure_monitor"): ("app_insights_connection_string_env",),
}


def _missing_azure_settings(profile: ClientProfile) -> list[str]:
    problems = []
    for (port, kind), keys in AZURE_REQUIRED.items():
        if getattr(profile.adapters, port) != kind:
            continue
        missing = [key for key in keys if not getattr(profile.azure, key)]
        if missing:
            needed = ", ".join(f"azure.{key}" for key in missing)
            problems.append(f"adapters.{port}={kind} requires {needed}")
    return problems


AZURE_ENVIRONMENT_PREFIX = "FINGUARD_AZURE_"


def _with_azure_environment(raw: dict[str, Any], environ: Mapping[str, str]) -> dict[str, Any]:
    overrides = {
        key: environ[variable]
        for key in AzureConfig.model_fields
        if environ.get(variable := f"{AZURE_ENVIRONMENT_PREFIX}{key.upper()}")
    }
    if not overrides:
        return raw
    return {**raw, "azure": {**(raw.get("azure") or {}), **overrides}}


def validate_profile(profile: ClientProfile) -> list[str]:
    """Return every violated mandatory control. An empty list means the profile may start."""
    problems: list[str] = []
    if not profile.controls.audit_enabled:
        problems.append("controls.audit_enabled must be true: audit logging cannot be disabled")
    if not profile.controls.human_gate_required:
        problems.append(
            "controls.human_gate_required must be true: the human decision gate is mandatory"
        )
    if not profile.controls.data_guard:
        problems.append("controls.data_guard must be true: the synthetic-first guard is mandatory")
    if profile.adapters.identity == "mock" and profile.environment != "dev":
        problems.append(
            "adapters.identity=mock is development-only and is refused outside the dev environment"
        )
    if profile.environment != "dev":
        if not profile.playbook.require_approved:
            problems.append("playbook.require_approved must be true outside the dev environment")
        if not profile.playbook.verify_integrity:
            problems.append("playbook.verify_integrity must be true outside the dev environment")
    if profile.data.mode == "de_identified" and not profile.data.deidentification_approval_ref:
        problems.append("data.mode=de_identified requires data.deidentification_approval_ref")
    if (
        profile.adapters.orchestrator == "agent_framework"
        and profile.adapters.model == "deterministic"
    ):
        problems.append("adapters.orchestrator=agent_framework requires a language model provider")
    if profile.adapters.model == "openai_compatible" and not (
        profile.model.base_url and profile.model.model
    ):
        problems.append("adapters.model=openai_compatible requires model.base_url and model.model")
    if profile.model.cassette_mode != "off" and profile.model.cassette is None:
        problems.append("model.cassette_mode requires model.cassette")
    problems.extend(_missing_azure_settings(profile))
    return problems


def load_profile(path: Path, environ: Mapping[str, str] | None = None) -> ClientProfile:
    """Load and validate a profile file. Raises ConfigurationError listing every violation.

    Non-secret Azure settings can be supplied as FINGUARD_AZURE_<SETTING> environment variables
    (for example FINGUARD_AZURE_COSMOS_ENDPOINT). They take precedence over the file, which
    lets a deployment inject endpoints without editing the profile.
    """
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        raw = _with_azure_environment(raw, os.environ if environ is None else environ)
        profile = ClientProfile.model_validate(raw)
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigurationError(f"Invalid client profile {path}: {exc}") from exc
    problems = validate_profile(profile)
    if problems:
        raise ConfigurationError("Client profile refused: " + "; ".join(problems))
    return profile
