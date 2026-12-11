"""Contract-test registration for the Azure data-plane adapters.

Each factory builds the real adapter over an in-memory fake of the Azure service it talks to
(see finguard.adapters.azure.testing_data), so the shared contract tests check the Azure
adapters against the same behaviour as the local reference adapters. These adapters are
written and tested against fakes; they have not been validated against live Azure services.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from finguard.adapters.azure.graph import FabricGraphProvider
from finguard.adapters.azure.knowledge import AzureAiSearchKnowledgeIndex
from finguard.adapters.azure.signals import AzureMlSignalService
from finguard.adapters.azure.source import FabricLakehouseSource
from finguard.adapters.azure.testing_data import (
    FakeGqlClient,
    FakeOneLakeClient,
    FakeSearchClient,
    FixedScoringClient,
)
from finguard.adapters.local.graph import NetworkXGraphProvider
from finguard.adapters.local.source import LakehouseSource


def _source(root: Path) -> FabricLakehouseSource:
    return FabricLakehouseSource(FakeOneLakeClient(root))


def _signals(source: Any) -> AzureMlSignalService:
    """The model endpoint answers a fixed low score, so the contract exercises the rules and the
    mapping of the endpoint response, which is what the Azure adapter adds."""
    return AzureMlSignalService(source, FixedScoringClient())


def _graph(root: Path) -> FabricGraphProvider:
    source = LakehouseSource(root)
    return FabricGraphProvider(FakeGqlClient(NetworkXGraphProvider(source)), as_of=source.as_of)


def _knowledge(pack_dirs: list[Path]) -> AzureAiSearchKnowledgeIndex:
    return AzureAiSearchKnowledgeIndex(FakeSearchClient.from_packs(pack_dirs))


FACTORIES: dict[str, dict[str, Callable[..., Any]]] = {
    "source": {"azure-fabric-lakehouse": _source},
    "signals": {"azure-ml-rules": _signals},
    "graph": {"azure-fabric-graph": _graph},
    "knowledge": {"azure-ai-search": _knowledge},
}
