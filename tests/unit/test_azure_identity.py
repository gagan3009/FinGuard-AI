from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest

from finguard.adapters.azure.identity import (
    JWKS_TTL_SECONDS,
    EntraIdentityProvider,
    build_identity,
    default_jwks_fetcher,
)
from finguard.adapters.azure.testing_platform import (
    APP_OID,
    AUDIENCE,
    OTHER_TENANT_ID,
    TENANT_ID,
    USER_OID,
    FakeEntra,
)
from finguard.config.profile import ClientProfile
from finguard.domain.models import Principal, PrincipalKind, Role
from finguard.errors import AuthenticationError, ConfigurationError


class Ticker:
    """A controllable monotonic clock for the key cache."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def entra() -> FakeEntra:
    return FakeEntra()


@pytest.fixture
def fetcher(entra: FakeEntra):
    return entra.fetcher()


@pytest.fixture
def ticker() -> Ticker:
    return Ticker()


@pytest.fixture
def provider(fetcher, ticker: Ticker) -> EntraIdentityProvider:
    return EntraIdentityProvider(TENANT_ID, AUDIENCE, jwks_fetcher=fetcher, monotonic=ticker)


# Accepted tokens


def test_given_delegated_user_token_when_authenticated_then_principal_is_the_oid_with_mapped_roles(
    provider, entra
):
    # Arrange
    token = entra.token("user", roles=["FinGuard.Analyst", "Other.Role", "FinGuard.Auditor"])

    # Act
    principal = provider.authenticate(token)

    # Assert
    assert principal == Principal(
        principal_id=USER_OID,
        display_name="Alex Analyst",
        kind=PrincipalKind.HUMAN,
        roles=[Role.ANALYST, Role.AUDITOR],
    )
    assert provider.name == "entra"


def test_given_v1_issuer_for_the_tenant_when_authenticated_then_it_is_accepted(provider, entra):
    # Act
    principal = provider.authenticate(entra.token(iss=f"https://sts.windows.net/{TENANT_ID}/"))

    # Assert
    assert principal.principal_id == USER_OID


@pytest.mark.parametrize(
    ("kind", "options", "expected"),
    [
        ("user", {}, PrincipalKind.HUMAN),
        ("user", {"idtyp": "user"}, PrincipalKind.HUMAN),
        ("app", {}, PrincipalKind.SERVICE),
        ("app", {"roles": ["FinGuard.Analyst"]}, PrincipalKind.SERVICE),
        ("user", {"roles": ["FinGuard.Agent"]}, PrincipalKind.SERVICE),
        ("user", {"remove": ("scp",)}, PrincipalKind.SERVICE),
        ("user", {"scp": "  "}, PrincipalKind.SERVICE),
        ("user", {"idtyp": "app"}, PrincipalKind.SERVICE),
        ("user", {"idtyp": None}, PrincipalKind.SERVICE),
        ("user", {"sub": USER_OID}, PrincipalKind.SERVICE),
        ("user", {"remove": ("sub",)}, PrincipalKind.SERVICE),
    ],
    ids=[
        "user",
        "user-idtyp-user",
        "app-only",
        "app-only-analyst-role",
        "agent-role-on-user-token",
        "no-scp",
        "blank-scp",
        "idtyp-app",
        "idtyp-null",
        "oid-equals-sub",
        "no-sub",
    ],
)
def test_given_claims_when_authenticated_then_only_a_clear_delegated_user_is_human(
    provider, entra, kind, options, expected
):
    # Act
    principal = provider.authenticate(entra.token(kind, **options))

    # Assert
    assert principal.kind == expected


@pytest.mark.parametrize(
    ("remove", "extra", "expected"),
    [
        (("name",), {}, "alex@example.test"),
        (("name", "preferred_username"), {}, USER_OID),
        ((), {"name": "Al\x00ex\n"}, "Alex"),
    ],
)
def test_given_missing_or_unclean_name_when_authenticated_then_display_name_is_safe(
    provider, entra, remove, extra, expected
):
    # Act
    principal = provider.authenticate(entra.token(remove=remove, **extra))

    # Assert
    assert principal.display_name == expected


# Rejected tokens


def _roles_as_text(entra: FakeEntra) -> str:
    return entra.sign({**entra.claims(), "roles": "FinGuard.Analyst"})


REJECTED = {
    "wrong-audience": lambda e: e.token(aud="api://other"),
    "audience-list": lambda e: e.token(aud=[AUDIENCE, "api://other"]),
    "wrong-issuer": lambda e: e.token(iss="https://evil.example/v2.0"),
    "other-tenant-issuer": lambda e: e.token(
        iss=f"https://login.microsoftonline.com/{OTHER_TENANT_ID}/v2.0", tid=OTHER_TENANT_ID
    ),
    "wrong-tid": lambda e: e.token(tid=OTHER_TENANT_ID),
    "no-tid": lambda e: e.token(remove=("tid",)),
    "expired": lambda e: e.token(expires_in=-3600),
    "not-yet-valid": lambda e: e.token(not_before_in=3600),
    "no-exp": lambda e: e.token(remove=("exp",)),
    "no-iat": lambda e: e.token(remove=("iat",)),
    "no-oid": lambda e: e.token(remove=("oid",)),
    "no-roles-claim": lambda e: e.token(remove=("roles",)),
    "no-recognised-role": lambda e: e.token(roles=["Other.Role", "analyst"]),
    "roles-not-a-list": _roles_as_text,
    "alg-none": lambda e: e.token(algorithm="none"),
    "hs256-signed-with-the-public-key": lambda e: e.token(algorithm="HS256"),
    "wrong-key-under-a-published-kid": lambda e: e.token(signing_key="other"),
    "no-kid": lambda e: e.token(kid=None),
    "empty": lambda e: "",
    "not-a-jwt": lambda e: "not-a-token",
    "three-empty-parts": lambda e: "..",
    "oversized": lambda e: "a" * 20_000,
}


@pytest.mark.parametrize("make_token", REJECTED.values(), ids=REJECTED.keys())
def test_given_invalid_token_when_authenticated_then_authentication_error(
    provider, entra, make_token
):
    # Act & Assert
    with pytest.raises(AuthenticationError):
        provider.authenticate(make_token(entra))


def test_given_rejected_tokens_when_errors_are_read_then_no_token_or_claim_text_is_in_them(
    provider, entra, caplog
):
    # Arrange
    caplog.set_level(logging.DEBUG)
    hostile = {
        "aud": "api://SECRET-AUDIENCE-777",
        "iss": "https://SECRET-ISSUER-777.example/",
        "tid": "SECRET-TENANT-777",
    }
    tokens = [entra.token(**{name: value}) for name, value in hostile.items()]
    tokens.append(entra.token(name="SECRET-NAME-777", roles=["SECRET-ROLE-777"]))
    tokens.append(entra.token(name="SECRET-NAME-777", expires_in=-3600))
    tokens.append(entra.token(algorithm="HS256"))

    # Act
    messages = []
    for token in tokens:
        with pytest.raises(AuthenticationError) as caught:
            provider.authenticate(token)
        messages.append(f"{caught.value} {caught.value!r} {caught.value.__cause__!r}")

    # Assert
    text = " ".join(messages)
    assert "SECRET" not in text
    assert not any(token in text for token in tokens)
    assert "SECRET" not in caplog.text
    assert not any(token in caplog.text for token in tokens)


# Signing keys


def test_given_unknown_kid_when_authenticated_then_keys_are_refetched_at_most_once_a_minute(
    provider, entra, fetcher, ticker
):
    # Arrange
    provider.authenticate(entra.token())
    entra.published["kid-2"] = "other"
    rotated = entra.token(kid="kid-2", signing_key="other")

    # Act & Assert
    with pytest.raises(AuthenticationError):
        provider.authenticate(rotated)
    assert fetcher.calls == 1

    ticker.now += 61
    assert provider.authenticate(rotated).principal_id == USER_OID
    assert fetcher.calls == 2

    unknown = entra.token(kid="kid-3", signing_key="other")
    for _ in range(3):
        with pytest.raises(AuthenticationError):
            provider.authenticate(unknown)
    assert fetcher.calls == 2


def test_given_keys_cannot_be_fetched_when_authenticated_then_it_fails_closed_without_hammering(
    provider, entra, fetcher, ticker
):
    # Arrange
    fetcher.error = ConnectionError("endpoint down")
    token = entra.token()

    # Act & Assert
    for _ in range(3):
        with pytest.raises(AuthenticationError, match="unavailable"):
            provider.authenticate(token)
    assert fetcher.calls == 1

    fetcher.error = None
    ticker.now += 61
    assert provider.authenticate(token).principal_id == USER_OID
    assert fetcher.calls == 2


def test_given_cached_keys_when_the_endpoint_fails_then_they_serve_until_the_ttl_expires(
    provider, entra, fetcher, ticker
):
    # Arrange
    token = entra.token()
    provider.authenticate(token)
    fetcher.error = ConnectionError("endpoint down")

    # Act
    ticker.now += JWKS_TTL_SECONDS - 100
    within_ttl = provider.authenticate(token)
    ticker.now += 200

    # Assert
    assert within_ttl.principal_id == USER_OID
    assert fetcher.calls == 1
    with pytest.raises(AuthenticationError, match="unavailable"):
        provider.authenticate(token)


@pytest.mark.parametrize(
    "document",
    [
        {},
        {"keys": []},
        {"keys": "kid-1"},
        {"keys": [{"kty": "oct", "kid": "kid-1", "k": "AAAA"}]},
        {"keys": [{"kty": "RSA", "kid": "kid-1", "use": "enc", "n": "AQAB", "e": "AQAB"}]},
        {"keys": [{"kty": "RSA", "kid": "kid-1", "n": "not-a-key", "e": "x"}]},
    ],
)
def test_given_unusable_key_document_when_authenticated_then_it_fails_closed(
    entra, ticker, document
):
    # Arrange
    provider = EntraIdentityProvider(
        TENANT_ID, AUDIENCE, jwks_fetcher=lambda: document, monotonic=ticker
    )

    # Act & Assert
    with pytest.raises(AuthenticationError):
        provider.authenticate(entra.token())


# Construction


def _profile(**azure: str | None) -> ClientProfile:
    return ClientProfile(azure={"entra_tenant_id": TENANT_ID, "entra_audience": AUDIENCE, **azure})


def test_given_profile_and_injected_fetcher_when_built_then_the_provider_validates_tokens(
    entra, fetcher
):
    # Act
    built = build_identity(_profile(), {"jwks_fetcher": fetcher})

    # Assert
    assert built.name == "entra"
    assert built.authenticate(entra.token()).principal_id == USER_OID


@pytest.mark.parametrize(
    ("azure", "message"),
    [
        ({"entra_tenant_id": None}, r"azure\.entra_tenant_id"),
        ({"entra_audience": None}, r"azure\.entra_audience"),
        ({"entra_tenant_id": "contoso.onmicrosoft.com"}, "tenant GUID"),
        ({"entra_tenant_id": f"{TENANT_ID}\n"}, "tenant GUID"),
    ],
)
def test_given_bad_settings_when_built_then_configuration_error(azure, message):
    # Act & Assert
    with pytest.raises(ConfigurationError, match=message):
        build_identity(_profile(**azure), {})


def test_given_default_fetcher_when_called_then_it_reads_the_tenant_keys_without_redirects(entra):
    # Arrange
    seen: list[tuple[str, dict[str, Any]]] = []

    def http_get(url: str, **kwargs: Any) -> httpx.Response:
        seen.append((url, kwargs))
        return httpx.Response(200, json=entra.jwks(), request=httpx.Request("GET", url))

    # Act
    document = default_jwks_fetcher(TENANT_ID, timeout=3.0, http_get=http_get)()

    # Assert
    assert seen == [
        (
            f"https://login.microsoftonline.com/{TENANT_ID}/discovery/v2.0/keys",
            {"timeout": 3.0, "follow_redirects": False},
        )
    ]
    assert document == entra.jwks()


@pytest.mark.parametrize(
    ("make_response", "error"),
    [
        (lambda: httpx.Response(500, text="down"), httpx.HTTPStatusError),
        (lambda: httpx.Response(200, text="not json"), ValueError),
        (lambda: httpx.Response(200, json=["not", "an", "object"]), ValueError),
        (lambda: httpx.Response(200, content=b"{" + b" " * 300_000 + b"}"), ValueError),
    ],
    ids=["http-500", "not-json", "not-an-object", "oversized"],
)
def test_given_bad_endpoint_answer_when_default_fetcher_is_called_then_it_raises(
    make_response, error
):
    # Arrange
    def http_get(url: str, **kwargs: Any) -> httpx.Response:
        response = make_response()
        response.request = httpx.Request("GET", url)
        return response

    # Act & Assert
    with pytest.raises(error):
        default_jwks_fetcher(TENANT_ID, http_get=http_get)()


def test_given_app_only_token_when_authenticated_then_principal_is_the_service_oid(provider, entra):
    # Act
    principal = provider.authenticate(entra.token("app"))

    # Assert
    assert (principal.principal_id, principal.roles) == (APP_OID, [Role.AGENT])
