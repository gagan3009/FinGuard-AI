"""ModelProvider and chat-client factory over a Microsoft Foundry project.

Written and tested against fakes; not validated against live Azure services.

FoundryModelProvider composes the case narrative through the Agent Framework chat client for a
Foundry project. It reuses AgentFrameworkModelProvider, so the prompt, the claim parser and the
verifier are the same code as every other provider. The model only explains: scores and the
recommendation come from the signal service and the rule engine, and every claim it writes still
goes through the provenance-or-silence verifier.

The client is created by a factory inside the event loop that runs the request and is closed
afterwards, because an async service client must not outlive that loop. The Foundry chat client
uses the async project client (azure.ai.projects.aio), so the default credential is
azure.identity.aio.DefaultAzureCredential, which picks the user-assigned managed identity when
AZURE_CLIENT_ID is set. A credential the factory creates is closed with the client. A credential
injected through deps is used as is and left open: its owner closes it.

Not verified against a live project: that the deployment name and endpoint resolve, that the
identity's role allows inference, and how the service behaves on throttling and long prompts.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from finguard.adapters.azure._sdk import require, setting
from finguard.agent.maf_runner import AgentFrameworkModelProvider, ChatClientFactory
from finguard.config.profile import ClientProfile
from finguard.errors import ConfigurationError

# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
_DEPLOYMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")


class FoundryModelProvider(AgentFrameworkModelProvider):
    """Narrative provider backed by a Foundry model deployment."""

    name = "foundry"


@functools.cache
def _client_class() -> type:
    """The Foundry chat client that also closes the credential it was given to own."""
    foundry = require("agent_framework.foundry")

    class ManagedFoundryChatClient(foundry.FoundryChatClient):
        owned_credential: Any = None

        async def close(self) -> None:
            try:
                await super().close()
            finally:
                credential, self.owned_credential = self.owned_credential, None
                if credential is not None:
                    with contextlib.suppress(Exception):
                        await credential.close()

    return ManagedFoundryChatClient


def _https_endpoint(endpoint: str) -> str:
    parts = urlsplit(endpoint)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ConfigurationError(
            "azure.foundry_endpoint must be an https URL without embedded credentials"
        )
    return endpoint


def deployment_name(profile: ClientProfile) -> str:
    """The configured model deployment, checked before it is used anywhere."""
    name = setting(profile.azure.foundry_model_deployment, "foundry_model_deployment")
    if not _DEPLOYMENT.match(name):
        raise ConfigurationError("azure.foundry_model_deployment is not a valid deployment name")
    return name


def build_chat_client_factory(profile: ClientProfile, deps: Mapping[str, Any]) -> ChatClientFactory:
    """A factory that creates a Foundry chat client. Call it inside the running event loop."""
    injected = deps.get("chat_client_factory")
    if injected is not None:
        return injected
    endpoint = _https_endpoint(setting(profile.azure.foundry_endpoint, "foundry_endpoint"))
    deployment = deployment_name(profile)
    client_class = _client_class()
    shared_credential = deps.get("credential")

    def factory() -> Any:
        if shared_credential is not None:
            return client_class(
                project_endpoint=endpoint, model=deployment, credential=shared_credential
            )
        credential = require("azure.identity.aio").DefaultAzureCredential()
        try:
            client = client_class(
                project_endpoint=endpoint, model=deployment, credential=credential
            )
        except BaseException:
            # The factory is synchronous, so the async credential is closed in the background.
            with contextlib.suppress(Exception):
                asyncio.get_running_loop().create_task(credential.close())
            raise
        client.owned_credential = credential
        return client

    return factory


def client_arguments(
    profile: ClientProfile, deps: Mapping[str, Any]
) -> tuple[Any, ChatClientFactory | None]:
    """The (chat_client, chat_client_factory) pair for a runner or provider.

    A ready client or factory injected through deps wins. Otherwise a Foundry factory is built.
    """
    client = deps.get("chat_client")
    factory = deps.get("chat_client_factory")
    if client is None and factory is None:
        factory = build_chat_client_factory(profile, deps)
    return client, factory


def build_model(profile: ClientProfile, deps: Mapping[str, Any]) -> FoundryModelProvider:
    """Build the narrative provider for the profile's Foundry model deployment."""
    deployment = deployment_name(profile)
    client, factory = client_arguments(profile, deps)
    return FoundryModelProvider(client, deployment, chat_client_factory=factory)
