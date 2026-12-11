"""Shared fixtures. The synthetic dataset and trained model are built once per session."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from finguard.adapters.local.graph import NetworkXGraphProvider
from finguard.adapters.local.identity import DEFAULT_PRINCIPALS
from finguard.adapters.local.knowledge import BM25KnowledgeIndex
from finguard.adapters.local.signals import LocalSignalService
from finguard.adapters.local.source import LakehouseSource
from finguard.agent.composer import DeterministicModelProvider
from finguard.agent.playbook import Playbook, load_playbook
from finguard.agent.runner import ScriptedPlaybookRunner
from finguard.agent.tools import ToolContext, ToolRegistry
from finguard.config.factory import Runtime, build_runtime
from finguard.config.profile import ClientProfile, PathsConfig
from finguard.domain.models import InvestigationResult, Principal, PrincipalKind, Role
from finguard.ports import ModelProvider
from finguard.signals import model as ml
from finguard.synthetic.generator import SyntheticDataset, generate
from finguard.synthetic.lakehouse import read_ground_truth, write_dataset

REPO_ROOT = Path(__file__).resolve().parents[1]
NEUTRAL_PACK = REPO_ROOT / "packs" / "policy" / "neutral"
OVERLAY_PACK = REPO_ROOT / "packs" / "policy" / "overlay-example"
PLAYBOOK_PATH = REPO_ROOT / "playbooks" / "money-mule.yaml"
FIXED_NOW = datetime(2026, 3, 31, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="session")
def dataset() -> SyntheticDataset:
    return generate()


@pytest.fixture(scope="session")
def dataset_root(tmp_path_factory: pytest.TempPathFactory, dataset: SyntheticDataset) -> Path:
    root = tmp_path_factory.mktemp("lakehouse") / "standard"
    write_dataset(dataset, root)
    return root


@pytest.fixture(scope="session")
def source(dataset_root: Path) -> LakehouseSource:
    return LakehouseSource(dataset_root)


@pytest.fixture(scope="session")
def trained_model(dataset: SyntheticDataset, dataset_root: Path, source: LakehouseSource):
    return ml.train_model(
        source, read_ground_truth(dataset_root), data_hash=dataset.manifest()["content_hash"]
    )


@pytest.fixture(scope="session")
def model_dir(tmp_path_factory: pytest.TempPathFactory, trained_model) -> Path:
    return ml.save_model(trained_model, tmp_path_factory.mktemp("models") / "mule_risk")


@pytest.fixture(scope="session")
def knowledge() -> BM25KnowledgeIndex:
    return BM25KnowledgeIndex.from_packs([NEUTRAL_PACK])


@pytest.fixture(scope="session")
def graph(source: LakehouseSource) -> NetworkXGraphProvider:
    return NetworkXGraphProvider(source)


@pytest.fixture(scope="session")
def signals(source: LakehouseSource, trained_model) -> LocalSignalService:
    return LocalSignalService(source, scorer=ml.ModelScorer(trained_model))


@pytest.fixture
def registry(source, signals, graph, knowledge) -> ToolRegistry:
    return ToolRegistry(ToolContext(source, signals, graph, knowledge, source.as_of))


@pytest.fixture
def playbook(registry: ToolRegistry) -> Playbook:
    return load_playbook(PLAYBOOK_PATH, known_tools=registry.names())


@pytest.fixture
def fixed_clock() -> Callable[[], datetime]:
    return lambda: FIXED_NOW


@pytest.fixture(scope="session")
def fixed_now() -> datetime:
    return FIXED_NOW


@pytest.fixture(scope="session")
def playbook_path() -> Path:
    return PLAYBOOK_PATH


@pytest.fixture
def principals() -> dict[str, Principal]:
    return {p.principal_id: p for p in DEFAULT_PRINCIPALS}


@pytest.fixture
def analyst(principals: dict[str, Principal]) -> Principal:
    return principals["analyst-1"]


@pytest.fixture
def auditor(principals: dict[str, Principal]) -> Principal:
    return principals["auditor-1"]


@pytest.fixture
def agent(principals: dict[str, Principal]) -> Principal:
    return principals["agent-1"]


@pytest.fixture
def showcase(dataset: SyntheticDataset) -> dict[str, str]:
    return dataset.showcase


def make_profile(dataset_root: Path, model_dir: Path | None, tmp_path: Path) -> ClientProfile:
    return ClientProfile(
        data={"path": dataset_root},
        policy_packs=[NEUTRAL_PACK],
        playbook={"path": PLAYBOOK_PATH},
        paths=PathsConfig(
            audit_log=tmp_path / "audit.jsonl",
            case_db=tmp_path / "cases.sqlite3",
            model_dir=model_dir,
        ),
    )


@pytest.fixture(scope="session")
def profile_factory(dataset_root: Path, model_dir: Path) -> Callable[..., ClientProfile]:
    def make(tmp: Path, *, with_model: bool = True) -> ClientProfile:
        return make_profile(dataset_root, model_dir if with_model else None, tmp)

    return make


@pytest.fixture
def shared_components(source, graph, knowledge, signals) -> dict:
    return {"source": source, "graph": graph, "knowledge": knowledge, "signals": signals}


@pytest.fixture
def runtime(
    tmp_path: Path,
    dataset_root: Path,
    model_dir: Path,
    fixed_clock: Callable[[], datetime],
    source,
    graph,
    knowledge,
    signals,
) -> Runtime:
    return build_runtime(
        make_profile(dataset_root, model_dir, tmp_path),
        clock=fixed_clock,
        overrides={"source": source, "graph": graph, "knowledge": knowledge, "signals": signals},
    )


SERVICE_PRINCIPAL = Principal(
    principal_id="agent-1",
    display_name="Agent",
    kind=PrincipalKind.SERVICE,
    roles=[Role.AGENT],
)

RunFactory = Callable[..., tuple[Playbook, InvestigationResult]]


@pytest.fixture(scope="session")
def run_factory(source, signals, graph, knowledge, fixed_now, playbook_path) -> RunFactory:
    def make(
        alert_id: str, *, model: ModelProvider | None = None
    ) -> tuple[Playbook, InvestigationResult]:
        tools = ToolRegistry(ToolContext(source, signals, graph, knowledge, source.as_of))
        book = load_playbook(playbook_path, known_tools=tools.names())
        runner = ScriptedPlaybookRunner(
            book, tools, model or DeterministicModelProvider(), clock=lambda: fixed_now
        )
        return book, runner.run(source.get_alert(alert_id), SERVICE_PRINCIPAL, "CASE-TEST")

    return make


@pytest.fixture(scope="session")
def mule_run(run_factory, dataset) -> tuple[Playbook, InvestigationResult]:
    return run_factory(dataset.showcase["mule_alert_id"])


@pytest.fixture(scope="session")
def benign_run(run_factory, dataset) -> tuple[Playbook, InvestigationResult]:
    return run_factory(dataset.showcase["benign_property_sale_alert_id"])
