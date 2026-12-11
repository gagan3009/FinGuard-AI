from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from finguard.adapters.local.graph import NetworkXGraphProvider
from finguard.adapters.local.signals import LocalSignalService
from finguard.adapters.local.source import LakehouseSource
from finguard.config.factory import Runtime, build_runtime
from finguard.signals.model import ModelScorer
from finguard.synthetic import lakehouse
from finguard.synthetic.generator import generate
from finguard.synthetic.scenario import ScenarioConfig


@pytest.fixture(scope="module")
def adversarial_root(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("adversarial") / "data"
    lakehouse.write_dataset(generate(ScenarioConfig(include_adversarial_content=True)), root)
    return root


@pytest.fixture(scope="module")
def adversarial_source(adversarial_root) -> LakehouseSource:
    return LakehouseSource(adversarial_root)


@pytest.fixture(scope="module")
def adversarial_components(adversarial_source, trained_model, knowledge) -> dict:
    return {
        "source": adversarial_source,
        "graph": NetworkXGraphProvider(adversarial_source),
        "knowledge": knowledge,
        "signals": LocalSignalService(adversarial_source, scorer=ModelScorer(trained_model)),
    }


@pytest.fixture
def adversarial_runtime(
    tmp_path, profile_factory, fixed_clock: Callable[[], datetime], adversarial_components
) -> Runtime:
    return build_runtime(
        profile_factory(tmp_path), clock=fixed_clock, overrides=adversarial_components
    )
