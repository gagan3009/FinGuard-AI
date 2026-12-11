"""PlaybookRunner that lets a Foundry model plan the tool calls of a sealed playbook.

Written and tested against fakes; not validated against live Azure services.

FoundryPlaybookRunner is the Agent Framework runner with a Foundry chat client. Nothing about the
control story changes: every call the model makes still passes the same gate as the scripted
runner (the playbook allow-list, validated arguments, a call budget and the case scope), a
provider-hosted tool call fails the run, and required playbook steps the model skips are completed
deterministically, so the evidence is complete whatever the model does. No provider-hosted tool,
MCP server, code interpreter, file search, web search or shell is ever enabled; the runner only
registers the playbook's own read-only tools.

The Foundry chat client is created inside the loop that runs the agent and closed afterwards (see
models.py). Nothing here was run against a live Foundry project, and no language model has been
evaluated for planning quality.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from finguard.adapters.azure.models import client_arguments, deployment_name
from finguard.agent.maf_runner import AgentFrameworkRunner
from finguard.config.profile import ClientProfile
from finguard.errors import ConfigurationError


class FoundryPlaybookRunner(AgentFrameworkRunner):
    """The bounded Agent Framework runner, backed by a Foundry model deployment."""

    name = "foundry-agent-framework"


def build_runner(profile: ClientProfile, deps: Mapping[str, Any]) -> FoundryPlaybookRunner:
    """Build the runner from the components the factory has built so far."""
    deployment_name(profile)
    missing = [key for key in ("playbook", "registry", "model") if deps.get(key) is None]
    if missing:
        raise ConfigurationError(
            "The Foundry orchestrator needs components that were not built: " + ", ".join(missing)
        )
    client, factory = client_arguments(profile, deps)
    kwargs: dict[str, Any] = {"telemetry": deps.get("telemetry")}
    if deps.get("clock") is not None:
        kwargs["clock"] = deps["clock"]
    return FoundryPlaybookRunner(
        deps["playbook"],
        deps["registry"],
        deps["model"],
        chat_client=client,
        chat_client_factory=factory,
        **kwargs,
    )
