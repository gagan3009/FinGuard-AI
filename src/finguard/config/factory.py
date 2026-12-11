"""Wires a runtime (adapters, runner, services) from a client profile."""

from __future__ import annotations

import importlib
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from finguard.adapters.local.audit import HashChainAuditSink
from finguard.adapters.local.casestore import SqliteCaseRepository
from finguard.adapters.local.graph import NetworkXGraphProvider
from finguard.adapters.local.identity import MockIdentityProvider
from finguard.adapters.local.knowledge import BM25KnowledgeIndex
from finguard.adapters.local.models import OpenAICompatibleModelProvider, ReplayModelProvider
from finguard.adapters.local.signals import LocalSignalService
from finguard.adapters.local.source import LakehouseSource
from finguard.adapters.local.telemetry import NullTelemetry, OtelTelemetry
from finguard.agent.composer import DeterministicModelProvider
from finguard.agent.playbook import Playbook, load_playbook
from finguard.agent.runner import ScriptedPlaybookRunner
from finguard.agent.tools import ToolContext, ToolRegistry
from finguard.clock import utc_now
from finguard.config.profile import ClientProfile, validate_profile
from finguard.errors import ConfigurationError
from finguard.ports import (
    AuditSink,
    CaseRepository,
    GraphProvider,
    IdentityProvider,
    KnowledgeIndex,
    ModelProvider,
    PlaybookRunner,
    SignalService,
    SourceConnector,
    Telemetry,
)
from finguard.services.cases import CaseService
from finguard.signals.model import ModelScorer, load_model

# Each Azure builder has the signature build(profile, deps) -> adapter, where deps holds the
# components built so far (clock, telemetry, source, registry, playbook, model, and so on) plus
# any client injected through overrides (for example cosmos_container or search_client), which
# is how tests supply fakes for the Azure services.
COMPONENT_OVERRIDES = frozenset({"source", "graph", "knowledge", "signals", "model", "telemetry"})
AZURE_BUILDERS: dict[tuple[str, str], str] = {
    ("source", "fabric_lakehouse"): "finguard.adapters.azure.source:build_source",
    ("signals", "azure_ml"): "finguard.adapters.azure.signals:build_signals",
    ("graph", "fabric_graph"): "finguard.adapters.azure.graph:build_graph",
    ("knowledge", "azure_ai_search"): "finguard.adapters.azure.knowledge:build_knowledge",
    ("model", "foundry"): "finguard.adapters.azure.models:build_model",
    ("orchestrator", "foundry_agent_service"): "finguard.adapters.azure.orchestrator:build_runner",
    ("case_store", "cosmos"): "finguard.adapters.azure.casestore:build_case_repository",
    ("identity", "entra"): "finguard.adapters.azure.identity:build_identity",
    ("audit", "log_analytics"): "finguard.adapters.azure.audit:build_audit",
    ("telemetry", "azure_monitor"): "finguard.adapters.azure.telemetry:build_telemetry",
}


@dataclass
class Runtime:
    profile: ClientProfile
    source: SourceConnector
    signals: SignalService
    graph: GraphProvider
    knowledge: KnowledgeIndex
    model: ModelProvider
    runner: PlaybookRunner
    repository: CaseRepository
    identity: IdentityProvider
    audit: AuditSink
    telemetry: Telemetry
    playbook: Playbook
    registry: ToolRegistry
    service: CaseService


def _azure(kind: str, value: str, profile: ClientProfile, deps: Mapping[str, Any]) -> Any:
    target = AZURE_BUILDERS[(kind, value)]
    module_name, _, func = target.partition(":")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise ConfigurationError(
            f"Azure adapter {kind}={value} is unavailable ({exc}). "
            "Install the azure extra: uv sync --extra azure"
        ) from exc
    return getattr(module, func)(profile, deps)


def _build_model(profile: ClientProfile, deps: Mapping[str, Any]) -> ModelProvider:
    kind = profile.adapters.model
    if kind == "deterministic":
        return DeterministicModelProvider()
    if kind == "foundry":
        return _azure("model", kind, profile, deps)
    cfg = profile.model
    api_key = os.environ.get(cfg.api_key_env) if cfg.api_key_env else None
    base: ModelProvider = OpenAICompatibleModelProvider(
        cfg.base_url or "", cfg.model or "", api_key=api_key
    )
    if cfg.cassette_mode != "off" and cfg.cassette is not None:
        return ReplayModelProvider(cfg.cassette, cfg.cassette_mode, inner=base)  # type: ignore[arg-type]
    return base


def build_runtime(
    profile: ClientProfile,
    *,
    clock: Callable[[], datetime] = utc_now,
    overrides: Mapping[str, Any] | None = None,
) -> Runtime:
    """Build every component for a profile. Refuses profiles that violate mandatory controls.

    overrides may supply ready-made components (source, knowledge, graph, signals, model,
    telemetry) in place of the ones the profile would build. Any other override is a client
    that Azure adapter builders read from deps, such as chat_client, cosmos_container or
    search_client.
    """
    problems = validate_profile(profile)
    if problems:
        raise ConfigurationError("Client profile refused: " + "; ".join(problems))
    a = profile.adapters
    ov = dict(overrides or {})
    deps: dict[str, Any] = {"clock": clock}
    deps.update({k: v for k, v in ov.items() if k not in COMPONENT_OVERRIDES})

    if "telemetry" in ov:
        telemetry: Telemetry = ov["telemetry"]
    elif a.telemetry == "none":
        telemetry = NullTelemetry()
    elif a.telemetry in ("otel_memory", "otel_console"):
        telemetry = OtelTelemetry("console" if a.telemetry == "otel_console" else "memory")
    else:
        telemetry = _azure("telemetry", a.telemetry, profile, deps)
    deps["telemetry"] = telemetry

    source: SourceConnector
    if "source" in ov:
        source = ov["source"]
    elif a.source == "local_lakehouse":
        source = LakehouseSource(profile.data.path, enforce_guard=profile.controls.data_guard)
    else:
        source = _azure("source", a.source, profile, deps)
    deps["source"] = source
    if (
        profile.data.mode == "synthetic"
        and profile.controls.data_guard
        and getattr(source, "synthetic", False) is not True
    ):
        raise ConfigurationError(
            "The synthetic-first guard refuses a source that does not declare itself synthetic"
        )
    knowledge: KnowledgeIndex
    if "knowledge" in ov:
        knowledge = ov["knowledge"]
    elif a.knowledge == "local_bm25":
        knowledge = BM25KnowledgeIndex.from_packs(profile.policy_packs)
    else:
        knowledge = _azure("knowledge", a.knowledge, profile, deps)
    deps["knowledge"] = knowledge
    graph: GraphProvider
    if "graph" in ov:
        graph = ov["graph"]
    elif a.graph == "networkx":
        if not isinstance(source, LakehouseSource):
            raise ConfigurationError(
                "The networkx graph adapter requires the local lakehouse source"
            )
        graph = NetworkXGraphProvider(source)
    else:
        graph = _azure("graph", a.graph, profile, deps)
    deps["graph"] = graph

    signals: SignalService
    if "signals" in ov:
        signals = ov["signals"]
    elif a.signals == "local_rules_ml":
        scorer = None
        model_dir = profile.paths.model_dir
        if model_dir is not None and (model_dir / "model_card.json").exists():
            scorer = ModelScorer(load_model(model_dir))
        signals = LocalSignalService(source, scorer=scorer)
    else:
        signals = _azure("signals", a.signals, profile, deps)
    deps["signals"] = signals

    registry = ToolRegistry(ToolContext(source, signals, graph, knowledge, source.as_of))
    deps["registry"] = registry
    playbook = load_playbook(
        profile.playbook.path,
        known_tools=registry.names(),
        require_approved=profile.playbook.require_approved,
        verify_integrity=profile.playbook.verify_integrity,
    )
    deps["playbook"] = playbook
    model: ModelProvider = ov["model"] if "model" in ov else _build_model(profile, deps)
    deps["model"] = model

    if a.orchestrator == "scripted":
        runner: PlaybookRunner = ScriptedPlaybookRunner(
            playbook, registry, model, telemetry=telemetry, clock=clock
        )
    elif a.orchestrator == "agent_framework":
        from finguard.agent.maf_runner import AgentFrameworkRunner

        runner = AgentFrameworkRunner(
            playbook,
            registry,
            model,
            telemetry=telemetry,
            clock=clock,
            chat_client=deps.get("chat_client"),
            chat_client_factory=deps.get("chat_client_factory"),
        )
    else:
        runner = _azure("orchestrator", a.orchestrator, profile, deps)

    repository: CaseRepository = (
        SqliteCaseRepository(profile.paths.case_db)
        if a.case_store == "sqlite"
        else _azure("case_store", a.case_store, profile, deps)
    )
    identity: IdentityProvider = (
        MockIdentityProvider()
        if a.identity == "mock"
        else _azure("identity", a.identity, profile, deps)
    )
    audit: AuditSink = (
        HashChainAuditSink(profile.paths.audit_log, clock=clock)
        if a.audit == "hashchain"
        else _azure("audit", a.audit, profile, deps)
    )
    service = CaseService(
        source=source,
        runner=runner,
        repository=repository,
        audit=audit,
        playbook=playbook,
        telemetry=telemetry,
        clock=clock,
    )
    return Runtime(
        profile=profile,
        source=source,
        signals=signals,
        graph=graph,
        knowledge=knowledge,
        model=model,
        runner=runner,
        repository=repository,
        identity=identity,
        audit=audit,
        telemetry=telemetry,
        playbook=playbook,
        registry=registry,
        service=service,
    )
