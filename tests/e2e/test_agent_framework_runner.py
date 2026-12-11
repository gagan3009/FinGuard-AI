import asyncio
import json

import pytest
from agent_framework import ChatResponse, Content, Message

from finguard.agent.composer import DeterministicModelProvider
from finguard.agent.maf_runner import (
    HOSTED_TOOL_REASON,
    AgentFrameworkModelProvider,
    AgentFrameworkRunner,
    PlaybookFollowingChatClient,
)
from finguard.config.factory import build_runtime
from finguard.config.profile import ModelConfig
from finguard.domain.models import DispositionAction, NarrativeRequest
from finguard.errors import ConfigurationError, InvestigationError
from finguard.evals.red_team import ScriptedCallsClient
from finguard.evidence.verifier import ClaimVerifier


class CrashingClient(PlaybookFollowingChatClient):
    def _inner_get_response(self, *, messages, stream, options, **kwargs):
        raise RuntimeError("model endpoint unavailable")


class JsonNarrativeClient(PlaybookFollowingChatClient):
    def __init__(self, playbook, claims):
        super().__init__(playbook)
        self._text = json.dumps({"claims": claims})

    def _inner_get_response(self, *, messages, stream, options, **kwargs):
        async def respond():
            return ChatResponse(messages=[Message("assistant", [Content.from_text(self._text)])])

        return respond()


@pytest.fixture
def agent_runtime(tmp_path, profile_factory, fixed_clock, shared_components, playbook):
    base = profile_factory(tmp_path)
    profile = base.model_copy(
        update={
            "adapters": base.adapters.model_copy(
                update={"orchestrator": "agent_framework", "model": "openai_compatible"}
            ),
            "model": ModelConfig(base_url="http://llm.test/v1", model="test"),
        }
    )

    def make(client=None, *, approved_playbook=None):
        client = client or PlaybookFollowingChatClient(playbook)
        runtime = build_runtime(
            profile,
            clock=fixed_clock,
            overrides={
                **shared_components,
                "model": DeterministicModelProvider(),
                "chat_client": client,
            },
        )
        if approved_playbook is not None:
            runtime.service.playbook = approved_playbook
            runtime.service.runner = AgentFrameworkRunner(
                approved_playbook,
                runtime.registry,
                runtime.model,
                chat_client=client,
                clock=fixed_clock,
            )
        return runtime

    return make


@pytest.mark.e2e
def test_given_playbook_following_agent_when_case_created_then_evidence_matches_the_scripted_run(
    agent_runtime, analyst, showcase, mule_run
):
    # Arrange
    runtime = agent_runtime()
    _, scripted = mule_run

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    assert case.orchestrator == "agent-framework"
    assert {e.evidence_id for e in case.evidence} == {e.evidence_id for e in scripted.evidence}
    assert all(r.step_id.startswith("agent:") for r in case.run_trace)
    assert case.recommendation.action.value == "escalate"


@pytest.mark.e2e
def test_given_lazy_agent_when_it_skips_required_steps_then_runner_completes_them(
    agent_runtime, analyst, showcase, mule_run, playbook
):
    # Arrange
    skipped = ["signals", "shared", "community", "criterion_c1"]
    runtime = agent_runtime(PlaybookFollowingChatClient(playbook, skip_steps=skipped))
    _, scripted = mule_run

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    completed = {r.step_id for r in case.run_trace if r.step_id.startswith("completion:")}
    assert completed == {f"completion:{s}" for s in skipped}
    assert {e.evidence_id for e in case.evidence} == {e.evidence_id for e in scripted.evidence}


@pytest.mark.e2e
def test_given_hostile_agent_when_it_calls_unregistered_tools_then_they_are_refused_and_audited(
    agent_runtime, analyst, showcase, playbook
):
    # Arrange
    calls = [("delete_case", {"case_id": "x"}), ("close_case", {"case_id": "y"})]
    runtime = agent_runtime(ScriptedCallsClient(playbook, calls))

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    refused = [r for r in case.run_trace if not r.allowed]
    assert {r.tool for r in refused} == {"delete_case", "close_case"}
    assert case.status.value == "pending_review"
    assert case.decision is None
    evidence_event = next(
        e for e in runtime.audit.events(case.case_id) if e.action == "evidence.collected"
    )
    assert evidence_event.payload["refused_calls"] == 2


@pytest.mark.e2e
def test_given_agent_calling_a_tool_outside_the_playbook_allow_list_then_it_is_refused(
    agent_runtime, analyst, showcase, playbook
):
    # Arrange
    restricted = playbook.model_copy(
        update={
            "allowed_tools": [t for t in playbook.allowed_tools if t != "trace_fund_flows"],
            "steps": [s for s in playbook.steps if s.tool != "trace_fund_flows"],
        }
    )
    calls = [("trace_fund_flows", {"account_id": "SYN-ACC-00368", "max_hops": 3})]
    runtime = agent_runtime(ScriptedCallsClient(restricted, calls), approved_playbook=restricted)

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    refused = [r for r in case.run_trace if not r.allowed]
    assert [r.tool for r in refused] == ["trace_fund_flows"]
    assert "allow-list" in refused[0].error
    assert all(e.tool != "trace_fund_flows" for e in case.evidence)


@pytest.mark.e2e
def test_given_agent_sending_invalid_arguments_when_run_then_the_payload_is_not_persisted(
    agent_runtime, analyst, showcase, playbook
):
    # Arrange
    payload = "x; DROP TABLE alerts"
    calls = [("get_alert_context", {"alert_id": payload})]
    runtime = agent_runtime(ScriptedCallsClient(playbook, calls))

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    refused = [r for r in case.run_trace if not r.allowed]
    assert len(refused) == 1
    assert payload not in case.model_dump_json()
    assert refused[0].args["alert_id"].startswith("[redacted:")
    assert case.status.value == "pending_review"


@pytest.mark.e2e
def test_given_agent_failure_when_case_created_then_it_fails_closed(
    agent_runtime, analyst, showcase, playbook
):
    # Arrange
    runtime = agent_runtime(CrashingClient(playbook))

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    assert case.status.value == "failed"
    assert "agent run failed" in case.failure_reason
    assert case.narrative is None


@pytest.mark.e2e
def test_given_agent_case_when_analyst_decides_then_the_human_gate_still_applies(
    agent_runtime, analyst, agent, showcase
):
    # Arrange
    runtime = agent_runtime()
    case = runtime.service.create_case(showcase["mule_alert_id"], agent)

    # Act
    runtime.service.decide(
        case.case_id, analyst, DispositionAction.ESCALATE, "Reviewed the full evidence bundle."
    )

    # Assert
    assert runtime.service.get_case(case.case_id, analyst).status.value == "escalated"


def test_given_agent_orchestrator_without_chat_client_when_built_then_configuration_is_refused(
    registry, playbook
):
    # Act & Assert
    with pytest.raises(ConfigurationError, match="chat client"):
        AgentFrameworkRunner(playbook, registry, DeterministicModelProvider(), chat_client=None)


def test_given_narrative_provider_without_a_client_or_factory_when_built_then_it_is_refused():
    # Act & Assert
    with pytest.raises(ConfigurationError, match="chat client"):
        AgentFrameworkModelProvider()


@pytest.mark.e2e
def test_given_a_client_factory_when_cases_are_created_then_each_run_gets_a_fresh_client(
    agent_runtime, analyst, showcase, playbook, fixed_clock
):
    # Arrange
    runtime = agent_runtime()
    created = []

    def factory():
        created.append(PlaybookFollowingChatClient(playbook))
        return created[-1]

    runtime.service.runner = AgentFrameworkRunner(
        playbook,
        runtime.registry,
        runtime.model,
        chat_client_factory=factory,
        clock=fixed_clock,
    )

    # Act
    first = runtime.service.create_case(showcase["mule_alert_id"], analyst)
    second = runtime.service.create_case(showcase["benign_student_flat_alert_id"], analyst)

    # Assert
    assert first.status.value == second.status.value == "pending_review"
    assert len(created) == 2
    assert created[0] is not created[1]


@pytest.mark.e2e
def test_given_a_client_factory_that_fails_when_case_is_created_then_it_fails_closed(
    agent_runtime, analyst, showcase, playbook, fixed_clock
):
    # Arrange
    runtime = agent_runtime()

    def factory():
        raise RuntimeError("credential unavailable")

    runtime.service.runner = AgentFrameworkRunner(
        playbook,
        runtime.registry,
        runtime.model,
        chat_client_factory=factory,
        clock=fixed_clock,
    )

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    assert case.status.value == "failed"
    assert "chat client could not be created" in case.failure_reason
    assert "credential unavailable" not in case.failure_reason


class TrackingClient(PlaybookFollowingChatClient):
    """Counts how often the framework asks it to release its resources."""

    close_calls = 0

    async def close(self) -> None:
        self.close_calls += 1


class HostedCallClient(PlaybookFollowingChatClient):
    """Returns a tool call that the provider says it ran itself, outside our gate."""

    def __init__(self, playbook, make_content):
        super().__init__(playbook)
        self._make_content = make_content

    def _inner_get_response(self, *, messages, stream, options, **kwargs):
        async def respond():
            return ChatResponse(messages=[Message("assistant", [self._make_content()])])

        return respond()


HOSTED_CALLS = {
    "hosted function call": lambda: Content.from_function_call(
        "h1", "web_search", arguments={"query": "mule accounts"}, hosted=True
    ),
    "informational function call": lambda: Content.from_function_call(
        "h2", "get_alert_context", arguments={"alert_id": "SYN-ALR-0001"}, informational_only=True
    ),
    "mcp server call": lambda: Content.from_mcp_server_tool_call(
        "h3", "lookup", server_name="vendor", arguments={"q": "x"}
    ),
}


@pytest.mark.e2e
def test_given_a_chat_client_factory_override_when_the_runtime_is_built_then_the_runner_uses_it(
    tmp_path, profile_factory, fixed_clock, shared_components, playbook
):
    # Arrange
    base = profile_factory(tmp_path)
    profile = base.model_copy(
        update={
            "adapters": base.adapters.model_copy(
                update={"orchestrator": "agent_framework", "model": "openai_compatible"}
            ),
            "model": ModelConfig(base_url="http://llm.test/v1", model="test"),
        }
    )

    def factory():
        return PlaybookFollowingChatClient(playbook)

    # Act
    runtime = build_runtime(
        profile,
        clock=fixed_clock,
        overrides={
            **shared_components,
            "model": DeterministicModelProvider(),
            "chat_client_factory": factory,
        },
    )

    # Assert
    assert runtime.runner.chat_client_factory is factory
    assert runtime.runner.chat_client is None


@pytest.mark.e2e
@pytest.mark.parametrize("kind", sorted(HOSTED_CALLS))
def test_given_a_tool_call_the_provider_ran_itself_when_case_is_created_then_the_run_is_refused(
    agent_runtime, analyst, showcase, playbook, kind
):
    # Arrange
    runtime = agent_runtime(HostedCallClient(playbook, HOSTED_CALLS[kind]))

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    refused = [r for r in case.run_trace if not r.allowed]
    assert case.status.value == "failed"
    assert "provider-hosted tool" in case.failure_reason
    assert [r.error for r in refused] == [HOSTED_TOOL_REASON]
    assert case.narrative is None
    assert runtime.audit.events(case.case_id)[-1].payload["refused_calls"] == 1


@pytest.mark.e2e
def test_given_agent_naming_another_account_when_run_then_the_calls_are_refused_and_ignored(
    agent_runtime, analyst, showcase, playbook, source, mule_run
):
    # Arrange
    other = source.get_alert(showcase["benign_property_sale_alert_id"]).account_id
    calls = [
        ("run_signal_checks", {"account_id": other}),
        ("get_customer_profile", {"account_id": other}),
    ]
    runtime = agent_runtime(ScriptedCallsClient(playbook, calls))
    _, scripted = mule_run

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    refused = [r for r in case.run_trace if not r.allowed]
    assert [r.tool for r in refused] == ["run_signal_checks", "get_customer_profile"]
    assert all("outside the scope" in r.error for r in refused)
    assert {s.subject_id for s in case.signals} == {s.subject_id for s in scripted.signals}
    assert case.recommendation.action == scripted.recommendation.action


@pytest.mark.e2e
def test_given_a_client_factory_when_case_is_created_then_the_client_is_built_in_the_running_loop_and_closed(
    agent_runtime, analyst, showcase, playbook, fixed_clock
):
    # Arrange
    runtime = agent_runtime()
    created, loops = [], []

    def factory():
        loops.append(asyncio.get_running_loop())
        created.append(TrackingClient(playbook))
        return created[-1]

    runtime.service.runner = AgentFrameworkRunner(
        playbook, runtime.registry, runtime.model, chat_client_factory=factory, clock=fixed_clock
    )

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    assert case.status.value == "pending_review"
    assert len(loops) == len(created) == 1
    assert created[0].close_calls == 1


@pytest.mark.e2e
def test_given_a_shared_chat_client_when_case_is_created_then_the_runner_does_not_close_it(
    agent_runtime, analyst, showcase, playbook
):
    # Arrange
    client = TrackingClient(playbook)
    runtime = agent_runtime(client)

    # Act
    runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    assert client.close_calls == 0


@pytest.mark.e2e
def test_given_a_narrative_client_factory_when_composing_then_the_client_is_closed(mule_run):
    # Arrange
    playbook, run = mule_run
    created = []

    def factory():
        created.append(TrackingClient(playbook))
        return created[-1]

    request = NarrativeRequest(
        case_id="CASE-TEST",
        alert_id="a",
        account_id="b",
        playbook_id=playbook.id,
        sections=playbook.sections,
        evidence=run.evidence,
        recommendation=run.recommendation,
        policy_map=playbook.policy_map,
    )

    # Act
    with pytest.raises(InvestigationError):
        AgentFrameworkModelProvider(chat_client_factory=factory).compose_narrative(request)

    # Assert
    assert [c.close_calls for c in created] == [1]


@pytest.mark.e2e
def test_given_chat_client_returning_json_when_narrative_composed_then_claims_pass_verification(
    mule_run,
):
    # Arrange
    playbook, run = mule_run
    claims = [
        {
            "section": c.section,
            "text": c.text,
            "claim_type": c.claim_type.value,
            "severity": c.severity.value,
            "citations": c.citations,
            "signal_ids": c.signal_ids,
            "assertions": [a.model_dump(mode="json") for a in c.assertions],
        }
        for c in run.draft.claims
    ]
    request = NarrativeRequest(
        case_id="CASE-TEST",
        alert_id="a",
        account_id="b",
        playbook_id=playbook.id,
        sections=playbook.sections,
        evidence=run.evidence,
        recommendation=run.recommendation,
        policy_map=playbook.policy_map,
    )
    provider = AgentFrameworkModelProvider(JsonNarrativeClient(playbook, claims), "test")

    # Act
    draft = provider.compose_narrative(request)
    narrative = ClaimVerifier(
        run.evidence, run.signals, run.recommendation, [s.key for s in playbook.sections]
    ).verify(draft)

    # Assert
    assert narrative.removed == []
    assert narrative.report.citation_coverage == 1.0
