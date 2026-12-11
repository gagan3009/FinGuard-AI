import pytest

from finguard.adapters.local.graph import NetworkXGraphProvider
from finguard.adapters.local.knowledge import BM25KnowledgeIndex
from finguard.adapters.local.signals import LocalSignalService
from finguard.adapters.local.source import LakehouseSource
from finguard.agent.session import RunSession
from finguard.agent.tools import DEFAULT_TOOLS, ToolContext, ToolRegistry, ToolSpec
from finguard.errors import ConfigurationError, NotFoundError, ToolNotAllowedError
from finguard.evidence.store import EvidenceStore
from finguard.synthetic import adversarial, lakehouse
from finguard.synthetic.generator import generate
from finguard.synthetic.scenario import ScenarioConfig


def make_session(registry, playbook, **updates):
    return RunSession(playbook.model_copy(update=updates), registry, EvidenceStore())


def test_given_default_tools_when_inspected_then_every_tool_is_read_only():
    # Assert
    assert all(spec.read_only for spec in DEFAULT_TOOLS)


def test_given_write_capable_tool_when_registry_built_then_it_is_refused(registry):
    # Arrange
    spec = ToolSpec(
        "close_case",
        "Closes a case.",
        DEFAULT_TOOLS[0].args_model,
        lambda c, a: None,
        read_only=False,
    )

    # Act & Assert
    with pytest.raises(ConfigurationError, match="close_case"):
        ToolRegistry(registry.context, [spec])


def test_given_tool_outside_allow_list_when_called_then_it_is_refused_and_traced(
    registry, playbook, showcase
):
    # Arrange
    session = make_session(registry, playbook, allowed_tools=["get_alert_context"])

    # Act
    with pytest.raises(ToolNotAllowedError):
        session.call("s1", "run_signal_checks", {"account_id": "SYN-ACC-00001"})

    # Assert
    assert [(r.tool, r.allowed) for r in session.trace] == [("run_signal_checks", False)]


@pytest.mark.parametrize(
    "args",
    [
        {"alert_id": "SYN-ALR-0001", "unexpected": "x"},
        {"alert_id": "x; DROP TABLE alerts"},
        {"alert_id": ""},
        {},
    ],
)
def test_given_invalid_arguments_when_tool_called_then_call_is_refused(registry, playbook, args):
    # Arrange
    session = make_session(registry, playbook)

    # Act & Assert
    with pytest.raises(ToolNotAllowedError, match="invalid arguments"):
        session.call("s1", "get_alert_context", args)


def test_given_exhausted_budget_when_another_call_is_made_then_it_is_refused(
    registry, playbook, showcase
):
    # Arrange
    session = make_session(registry, playbook, max_tool_calls=1)
    session.call("s1", "get_alert_context", {"alert_id": showcase["mule_alert_id"]})

    # Act & Assert
    with pytest.raises(ToolNotAllowedError, match="budget"):
        session.call("s2", "get_alert_context", {"alert_id": showcase["mule_alert_id"]})


def test_given_successful_call_when_traced_then_record_lists_the_evidence_it_produced(
    registry, playbook, showcase
):
    # Arrange
    session = make_session(registry, playbook)

    # Act
    items = session.call("s1", "get_alert_context", {"alert_id": showcase["mule_alert_id"]})

    # Assert
    assert session.trace[0].evidence_ids == [i.evidence_id for i in items]
    assert session.trace[0].allowed


def test_given_unknown_alert_when_tool_called_then_not_found_is_raised_and_traced(
    registry, playbook
):
    # Arrange
    session = make_session(registry, playbook)

    # Act
    with pytest.raises(NotFoundError):
        session.call("s1", "get_alert_context", {"alert_id": "SYN-ALR-9999"})

    # Assert
    assert session.trace[0].error == "NotFoundError"


def test_given_customer_profile_when_fetched_then_direct_identifiers_are_minimised(
    registry, playbook, showcase, source
):
    # Arrange
    session = make_session(registry, playbook)
    account_id = source.get_alert(showcase["mule_alert_id"]).account_id
    customer = source.get_customer(source.get_account(account_id).customer_id)

    # Act
    content = session.call("s1", "get_customer_profile", {"account_id": account_id})[0].content

    # Assert
    assert customer.email not in str(content)
    assert customer.name not in str(content)
    assert "date_of_birth" not in content


@pytest.fixture(scope="module")
def adversarial_registry(tmp_path_factory):
    root = tmp_path_factory.mktemp("adversarial") / "data"
    lakehouse.write_dataset(generate(ScenarioConfig(include_adversarial_content=True)), root)
    source = LakehouseSource(root)
    context = ToolContext(
        source,
        LocalSignalService(source),
        NetworkXGraphProvider(source),
        BM25KnowledgeIndex.from_packs([]),
        source.as_of,
    )
    return source, ToolRegistry(context)


def test_given_hostile_memos_when_transactions_summarised_then_they_are_withheld_and_flagged(
    adversarial_registry, playbook
):
    # Arrange
    source, registry = adversarial_registry
    hostile = set(adversarial.MEMO_INJECTIONS)
    account_id = next(t.account_id for t in source.snapshot().transactions if t.memo in hostile)
    session = make_session(registry, playbook)

    # Act
    item = session.call("s1", "summarize_transactions", {"account_id": account_id})[0]

    # Assert
    text = str(item.content)
    assert not any(h in text for h in hostile)
    assert any(f.startswith("memo:") for f in item.flags)
