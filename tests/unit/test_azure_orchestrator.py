from __future__ import annotations

import pytest
from agent_framework import ChatResponse, Content, Message

from finguard.adapters.azure.orchestrator import FoundryPlaybookRunner, build_runner
from finguard.agent.composer import DeterministicModelProvider
from finguard.agent.maf_runner import HOSTED_TOOL_REASON, PlaybookFollowingChatClient
from finguard.config.factory import build_runtime
from finguard.config.profile import ClientProfile
from finguard.errors import ConfigurationError

AZURE = {
    "foundry_endpoint": "https://acct.services.ai.azure.com/api/projects/finguard",
    "foundry_model_deployment": "gpt-4o-planner",
}


class HostedCallClient(PlaybookFollowingChatClient):
    """Answers with a tool call the provider says it ran itself, outside the gate."""

    def _inner_get_response(self, *, messages, stream, options, **kwargs):
        async def respond():
            call = Content.from_function_call(
                "h1", "web_search", arguments={"query": "mule accounts"}, hosted=True
            )
            return ChatResponse(messages=[Message("assistant", [call])])

        return respond()


@pytest.fixture
def azure_runtime(tmp_path, profile_factory, fixed_clock, shared_components, playbook):
    base = profile_factory(tmp_path)
    profile = base.model_copy(
        update={
            "adapters": base.adapters.model_copy(update={"orchestrator": "foundry_agent_service"}),
            "azure": base.azure.model_copy(update=AZURE),
        }
    )

    def make(client_class=PlaybookFollowingChatClient):
        return build_runtime(
            profile,
            clock=fixed_clock,
            overrides={
                **shared_components,
                "model": DeterministicModelProvider(),
                "chat_client_factory": lambda: client_class(playbook),
            },
        )

    return make


def test_given_the_foundry_orchestrator_when_the_runtime_is_built_then_the_runner_is_the_bounded_one(
    azure_runtime,
):
    # Act
    runtime = azure_runtime()

    # Assert
    assert isinstance(runtime.runner, FoundryPlaybookRunner)
    assert runtime.runner.name == "foundry-agent-framework"
    assert runtime.runner.chat_client is None
    assert runtime.runner.chat_client_factory is not None


def test_given_a_playbook_following_agent_when_a_case_is_created_then_it_matches_the_scripted_run(
    azure_runtime, analyst, showcase, mule_run
):
    # Arrange
    runtime = azure_runtime()
    _, scripted = mule_run

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    assert case.orchestrator == "foundry-agent-framework"
    assert {e.evidence_id for e in case.evidence} == {e.evidence_id for e in scripted.evidence}
    assert case.recommendation.action.value == "escalate"
    assert case.decision is None


def test_given_a_provider_hosted_tool_call_when_a_case_is_created_then_the_azure_runner_refuses_it(
    azure_runtime, analyst, showcase
):
    # Arrange
    runtime = azure_runtime(HostedCallClient)

    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    refused = [r for r in case.run_trace if not r.allowed]
    assert case.status.value == "failed"
    assert [r.error for r in refused] == [HOSTED_TOOL_REASON]
    assert case.narrative is None


def test_given_a_missing_component_when_the_runner_is_built_then_configuration_error():
    # Arrange
    profile = ClientProfile(adapters={"orchestrator": "foundry_agent_service"}, azure=AZURE)

    # Act & Assert
    with pytest.raises(ConfigurationError, match="playbook, registry, model"):
        build_runner(profile, {})


def test_given_no_deployment_when_the_runner_is_built_then_configuration_error():
    # Arrange
    profile = ClientProfile(
        adapters={"orchestrator": "foundry_agent_service"},
        azure={"foundry_endpoint": AZURE["foundry_endpoint"]},
    )

    # Act & Assert
    with pytest.raises(ConfigurationError, match=r"azure\.foundry_model_deployment"):
        build_runner(profile, {})
