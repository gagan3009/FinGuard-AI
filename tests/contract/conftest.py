"""Contract-test registry.

Each port lists the adapter factories that must satisfy the shared contract tests. Local adapters
are registered here. Azure adapters register themselves in any azure_factories*.py file next to
this one (for example azure_factories_data.py) by exposing FACTORIES with the same shape, built
on in-memory fakes of the Azure services. Files are merged in name order.

Factory signatures
  source:           factory(dataset_root: Path) -> SourceConnector
  signals:          factory(source: SourceConnector) -> SignalService   (validated rules only)
  graph:            factory(dataset_root: Path) -> GraphProvider
  knowledge:        factory(pack_dirs: list[Path]) -> KnowledgeIndex
  audit:            factory(tmp_path: Path) -> AuditSink
  case_repository:  factory(tmp_path: Path) -> CaseRepository
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from finguard.adapters.local.audit import HashChainAuditSink
from finguard.adapters.local.casestore import SqliteCaseRepository
from finguard.adapters.local.graph import NetworkXGraphProvider
from finguard.adapters.local.knowledge import BM25KnowledgeIndex
from finguard.adapters.local.signals import LocalSignalService
from finguard.adapters.local.source import LakehouseSource

LOCAL: dict[str, dict[str, Callable[..., Any]]] = {
    "source": {"local-lakehouse": lambda root: LakehouseSource(root)},
    "signals": {"local-rules": lambda source: LocalSignalService(source)},
    "graph": {"local-networkx": lambda root: NetworkXGraphProvider(LakehouseSource(root))},
    "knowledge": {"local-bm25": lambda packs: BM25KnowledgeIndex.from_packs(packs)},
    "audit": {"local-hashchain": lambda tmp: HashChainAuditSink(tmp / "audit.jsonl")},
    "case_repository": {"local-sqlite": lambda tmp: SqliteCaseRepository(tmp / "cases.sqlite3")},
}


def _azure_factories() -> dict[str, dict[str, Callable[..., Any]]]:
    merged: dict[str, dict[str, Callable[..., Any]]] = {}
    for path in sorted(Path(__file__).parent.glob("azure_factories*.py")):
        spec = importlib.util.spec_from_file_location(path.stem, path)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for port, factories in module.FACTORIES.items():
            merged.setdefault(port, {}).update(factories)
    return merged


AZURE = _azure_factories()


def adapters(port: str) -> dict[str, Callable[..., Any]]:
    return {**LOCAL.get(port, {}), **AZURE.get(port, {})}


@pytest.fixture(scope="session", params=sorted(adapters("source")))
def source_adapter(request: pytest.FixtureRequest, dataset_root: Path):
    return adapters("source")[request.param](dataset_root)


@pytest.fixture(scope="session", params=sorted(adapters("signals")))
def signal_adapter(request: pytest.FixtureRequest, source):
    return adapters("signals")[request.param](source)


@pytest.fixture(scope="session", params=sorted(adapters("graph")))
def graph_adapter(request: pytest.FixtureRequest, dataset_root: Path):
    return adapters("graph")[request.param](dataset_root)


@pytest.fixture(scope="session", params=sorted(adapters("knowledge")))
def knowledge_adapter(request: pytest.FixtureRequest):
    root = Path(__file__).resolve().parents[2] / "packs" / "policy" / "neutral"
    return adapters("knowledge")[request.param]([root])


@pytest.fixture(params=sorted(adapters("audit")))
def audit_adapter(request: pytest.FixtureRequest, tmp_path: Path):
    return adapters("audit")[request.param](tmp_path)


@pytest.fixture(params=sorted(adapters("case_repository")))
def repository_adapter(request: pytest.FixtureRequest, tmp_path: Path):
    return adapters("case_repository")[request.param](tmp_path)
