from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from finguard.adapters.azure import _sdk, models
from finguard.adapters.azure.models import (
    FoundryModelProvider,
    build_chat_client_factory,
    build_model,
)
from finguard.adapters.azure.testing_agents import FakeAsyncCredential
from finguard.config.profile import ClientProfile
from finguard.errors import ConfigurationError

ENDPOINT = "https://acct.services.ai.azure.com/api/projects/finguard"
DEPLOYMENT = "gpt-4o-narrative"


def foundry_profile(**azure: str | None) -> ClientProfile:
    settings = {"foundry_endpoint": ENDPOINT, "foundry_model_deployment": DEPLOYMENT, **azure}
    return ClientProfile(adapters={"model": "foundry"}, azure=settings)


def test_given_a_foundry_profile_when_the_model_is_built_then_it_names_the_deployment():
    # Act
    provider = build_model(foundry_profile(), {"credential": FakeAsyncCredential()})

    # Assert
    assert isinstance(provider, FoundryModelProvider)
    assert (provider.name, provider.model) == ("foundry", DEPLOYMENT)
    assert provider.chat_client is None
    assert callable(provider.chat_client_factory)


def test_given_an_injected_client_when_the_model_is_built_then_no_factory_is_created():
    # Arrange
    client = object()

    # Act
    provider = build_model(foundry_profile(), {"chat_client": client})

    # Assert
    assert provider.chat_client is client
    assert provider.chat_client_factory is None


def test_given_a_shared_credential_when_a_client_is_created_and_closed_then_it_is_left_open():
    # Arrange
    credential = FakeAsyncCredential()
    factory = build_chat_client_factory(foundry_profile(), {"credential": credential})

    async def use() -> Any:
        client = factory()
        await client.close()
        return client

    # Act
    client = asyncio.run(use())

    # Assert
    assert client.model == DEPLOYMENT
    assert credential.close_calls == 0


def test_given_no_credential_when_a_client_is_created_and_closed_then_the_owned_one_is_closed(
    monkeypatch,
):
    # Arrange
    created: list[FakeAsyncCredential] = []

    def default_credential() -> FakeAsyncCredential:
        created.append(FakeAsyncCredential())
        return created[-1]

    real_require = models.require
    monkeypatch.setattr(
        models,
        "require",
        lambda name: (
            SimpleNamespace(DefaultAzureCredential=default_credential)
            if name == "azure.identity.aio"
            else real_require(name)
        ),
    )
    factory = build_chat_client_factory(foundry_profile(), {})

    async def use() -> None:
        client = factory()
        assert created[0].close_calls == 0
        await client.close()
        await client.close()

    # Act
    asyncio.run(use())

    # Assert
    assert [c.close_calls for c in created] == [1]


def test_given_a_construction_failure_when_a_client_is_created_then_the_credential_is_closed(
    monkeypatch,
):
    # Arrange
    created: list[FakeAsyncCredential] = []

    class BrokenClient:
        def __init__(self, **kwargs: Any) -> None:
            raise ValueError("bad project endpoint")

    def default_credential() -> FakeAsyncCredential:
        created.append(FakeAsyncCredential())
        return created[-1]

    real_require = models.require
    monkeypatch.setattr(models, "_client_class", lambda: BrokenClient)
    monkeypatch.setattr(
        models,
        "require",
        lambda name: (
            SimpleNamespace(DefaultAzureCredential=default_credential)
            if name == "azure.identity.aio"
            else real_require(name)
        ),
    )
    factory = build_chat_client_factory(foundry_profile(), {})

    async def use() -> None:
        with pytest.raises(ValueError, match="bad project endpoint"):
            factory()
        await asyncio.sleep(0)

    # Act
    asyncio.run(use())

    # Assert
    assert [c.close_calls for c in created] == [1]


@pytest.mark.parametrize(
    ("azure", "message"),
    [
        ({"foundry_endpoint": None}, r"azure\.foundry_endpoint"),
        ({"foundry_endpoint": "http://acct.services.ai.azure.com/api/projects/p"}, "https URL"),
        ({"foundry_endpoint": "https://user:pw@acct.services.ai.azure.com/"}, "embedded"),
        ({"foundry_model_deployment": None}, r"azure\.foundry_model_deployment"),
        ({"foundry_model_deployment": "gpt 4o"}, "valid deployment name"),
        ({"foundry_model_deployment": "gpt-4o\n"}, "valid deployment name"),
    ],
)
def test_given_a_bad_setting_when_the_model_is_built_then_configuration_error(azure, message):
    # Act & Assert
    with pytest.raises(ConfigurationError, match=message):
        build_model(foundry_profile(**azure), {"credential": FakeAsyncCredential()})


def test_given_the_sdk_is_missing_when_the_model_is_built_then_the_install_hint_is_shown(
    monkeypatch,
):
    # Arrange
    def missing(name: str) -> Any:
        raise ImportError(f"No module named {name}")

    models._client_class.cache_clear()
    monkeypatch.setattr(_sdk, "importlib", SimpleNamespace(import_module=missing))

    # Act & Assert
    try:
        with pytest.raises(ConfigurationError, match="uv sync --extra azure"):
            build_model(foundry_profile(), {})
    finally:
        models._client_class.cache_clear()
