"""Mock identity provider. Development only: the profile validator refuses it elsewhere."""

from __future__ import annotations

from collections.abc import Sequence

from finguard.domain.models import Principal, PrincipalKind, Role
from finguard.errors import AuthenticationError

TOKEN_PREFIX = "dev:"  # noqa: S105  (development token scheme, not a credential)

DEFAULT_PRINCIPALS: tuple[Principal, ...] = (
    Principal(
        principal_id="analyst-1",
        display_name="Alex Analyst (synthetic)",
        kind=PrincipalKind.HUMAN,
        roles=[Role.ANALYST],
    ),
    Principal(
        principal_id="analyst-2",
        display_name="Sam Reviewer (synthetic)",
        kind=PrincipalKind.HUMAN,
        roles=[Role.ANALYST],
    ),
    Principal(
        principal_id="auditor-1",
        display_name="Avery Auditor (synthetic)",
        kind=PrincipalKind.HUMAN,
        roles=[Role.AUDITOR],
    ),
    Principal(
        principal_id="agent-1",
        display_name="FinGuard investigation agent",
        kind=PrincipalKind.SERVICE,
        roles=[Role.AGENT],
    ),
)


class MockIdentityProvider:
    name = "mock-identity"
    dev_only = True

    def __init__(self, principals: Sequence[Principal] = DEFAULT_PRINCIPALS) -> None:
        self._principals = {p.principal_id: p for p in principals}

    def users(self) -> list[Principal]:
        return list(self._principals.values())

    def token_for(self, principal_id: str) -> str:
        if principal_id not in self._principals:
            raise AuthenticationError(f"Unknown principal: {principal_id}")
        return f"{TOKEN_PREFIX}{principal_id}"

    def authenticate(self, token: str) -> Principal:
        if not token.startswith(TOKEN_PREFIX):
            raise AuthenticationError("Malformed token")
        principal = self._principals.get(token[len(TOKEN_PREFIX) :])
        if principal is None:
            raise AuthenticationError("Unknown principal")
        return principal
