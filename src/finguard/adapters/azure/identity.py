"""IdentityProvider that validates Microsoft Entra ID access tokens.

Written and tested against fakes; not validated against live Azure services.

authenticate() accepts a bearer token only if every check below passes, and otherwise raises
AuthenticationError (HTTP 401 in the API). The error text names the failed category and never
contains token content or claim values.

* Algorithm: RS256 only. A token that declares any other algorithm (none, HS256 and the rest) is
  refused before any key is looked up, so an attacker cannot choose how the token is verified.
* Signature: checked with the key whose kid matches the token header, taken from the tenant's
  JWKS. The JWKS comes from an injected jwks_fetcher (by default the public Entra endpoint with a
  short timeout). It is cached with a time to live. A kid that is not in the cache triggers one
  refetch, and no more than one fetch per minute is made, so a flood of tokens with unknown kids
  cannot hammer the endpoint. If the keys cannot be fetched and no cached key is still valid, the
  token is refused (fail closed).
* Claims: exp and iat are required, nbf is checked when present, with a 60 second clock leeway.
  iss must be one of the two Entra forms for the configured tenant, tid must be the tenant, and
  aud must equal azure.entra_audience exactly.
* Roles come from the roles claim: FinGuard.Analyst, FinGuard.Auditor and FinGuard.Agent map to
  Role.ANALYST, Role.AUDITOR and Role.AGENT. Other values are ignored. A token with no recognised
  role is refused.
* Principal id is the oid claim, never sub alone (sub is pairwise per application).
* Principal kind: HUMAN only when idtyp is absent or "user", a scp claim is present, and oid
  differs from sub. Anything else is SERVICE: unclear means SERVICE, never HUMAN. App-only tokens
  have no scp and oid equals sub. A token with the Agent role is always SERVICE.

Not verified against a real tenant: that the roles, scp, idtyp and oid claims appear in the
tokens of an actual app registration exactly as assumed here, and that the JWKS endpoint answers
as the public documentation describes.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from finguard.adapters.azure._sdk import require, setting
from finguard.config.profile import ClientProfile
from finguard.domain.models import Principal, PrincipalKind, Role
from finguard.errors import AuthenticationError, ConfigurationError

JwksFetcher = Callable[[], Mapping[str, Any]]

AUTHORITY = "https://login.microsoftonline.com"
ACCEPTED_ALGORITHM = "RS256"
ROLE_CLAIMS: Mapping[str, Role] = {
    "FinGuard.Analyst": Role.ANALYST,
    "FinGuard.Auditor": Role.AUDITOR,
    "FinGuard.Agent": Role.AGENT,
}
MAX_TOKEN_CHARS = 16 * 1024
LEEWAY_SECONDS = 60
JWKS_TTL_SECONDS = 3600.0
JWKS_MIN_REFETCH_SECONDS = 60.0
JWKS_TIMEOUT_SECONDS = 5.0
MAX_JWKS_BYTES = 256 * 1024
MAX_DISPLAY_NAME = 120
# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
_TENANT_ID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"
)
_PRINCIPAL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}\Z")


def default_jwks_fetcher(
    tenant_id: str,
    *,
    timeout: float = JWKS_TIMEOUT_SECONDS,
    http_get: Callable[..., httpx.Response] = httpx.get,
) -> JwksFetcher:
    """Fetch the tenant's signing keys from the public Entra endpoint. Redirects are not followed."""
    url = f"{AUTHORITY}/{tenant_id}/discovery/v2.0/keys"

    def fetch() -> Mapping[str, Any]:
        response = http_get(url, timeout=timeout, follow_redirects=False)
        response.raise_for_status()
        if len(response.content) > MAX_JWKS_BYTES:
            raise ValueError("The signing key document is oversized")
        document = response.json()
        if not isinstance(document, Mapping):
            raise ValueError("The signing key document is not a JSON object")
        return document

    return fetch


class EntraIdentityProvider:
    """Authenticates Entra ID access tokens into principals with FinGuard roles."""

    name = "entra"

    def __init__(
        self,
        tenant_id: str,
        audience: str,
        *,
        jwks_fetcher: JwksFetcher | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        jwks_ttl: float = JWKS_TTL_SECONDS,
        min_refetch: float = JWKS_MIN_REFETCH_SECONDS,
    ) -> None:
        if not _TENANT_ID.match(tenant_id):
            raise ConfigurationError("azure.entra_tenant_id must be the tenant GUID")
        if not audience:
            raise ConfigurationError("azure.entra_audience is required")
        self._jwt = require("jwt")
        self._tenant = tenant_id.lower()
        self._audience = audience
        self._issuers = frozenset(
            {f"{AUTHORITY}/{self._tenant}/v2.0", f"https://sts.windows.net/{self._tenant}/"}
        )
        self._fetch = jwks_fetcher or default_jwks_fetcher(self._tenant)
        self._monotonic = monotonic
        self._ttl = jwks_ttl
        self._min_refetch = min_refetch
        self._lock = threading.Lock()
        self._keys: dict[str, Any] = {}
        self._fetched_at: float | None = None
        self._last_attempt: float | None = None

    def authenticate(self, token: str) -> Principal:
        claims = self._validate(token)
        return self._principal(claims)

    def _validate(self, token: str) -> dict[str, Any]:
        jwt = self._jwt
        if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_CHARS:
            raise AuthenticationError("Malformed token")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise AuthenticationError("Malformed token") from None
        if header.get("alg") != ACCEPTED_ALGORITHM:
            raise AuthenticationError("The token signing algorithm is not accepted")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AuthenticationError("The token has no signing key identifier")
        key = self._signing_key(kid)
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=[ACCEPTED_ALGORITHM],
                leeway=LEEWAY_SECONDS,
                options={
                    "require": ["exp", "iat"],
                    "verify_aud": False,
                    "verify_iss": False,
                    "enforce_minimum_key_length": True,
                },
            )
        except jwt.ExpiredSignatureError:
            raise AuthenticationError("The token has expired") from None
        except (jwt.ImmatureSignatureError, jwt.InvalidIssuedAtError):
            raise AuthenticationError("The token is not valid yet") from None
        except jwt.MissingRequiredClaimError:
            raise AuthenticationError("The token lacks a required claim") from None
        except jwt.PyJWTError:
            raise AuthenticationError("The token signature or claims are invalid") from None
        except Exception:
            raise AuthenticationError("The token could not be validated") from None
        if claims.get("iss") not in self._issuers:
            raise AuthenticationError("The token issuer is not accepted")
        tid = claims.get("tid")
        if not isinstance(tid, str) or tid.lower() != self._tenant:
            raise AuthenticationError("The token tenant is not accepted")
        audience = claims.get("aud")
        if not isinstance(audience, str) or audience != self._audience:
            raise AuthenticationError("The token audience is not accepted")
        return claims

    def _signing_key(self, kid: str) -> Any:
        with self._lock:
            now = self._monotonic()
            if self._cache_valid(now) and kid in self._keys:
                return self._keys[kid]
            if self._last_attempt is None or now - self._last_attempt >= self._min_refetch:
                self._refresh(now)
            if not self._cache_valid(now):
                raise AuthenticationError("The token signing keys are unavailable")
            key = self._keys.get(kid)
        if key is None:
            raise AuthenticationError("The token signing key is not recognised")
        return key

    def _cache_valid(self, now: float) -> bool:
        return self._fetched_at is not None and now - self._fetched_at < self._ttl

    def _refresh(self, now: float) -> None:
        """Replace the cached keys. A failed fetch keeps the old cache, which expires on its own."""
        self._last_attempt = now
        try:
            keys = self._parse_jwks(self._fetch())
        except Exception:
            return
        if keys:
            self._keys = keys
            self._fetched_at = now

    def _parse_jwks(self, document: Mapping[str, Any]) -> dict[str, Any]:
        entries = document.get("keys")
        if not isinstance(entries, list):
            return {}
        keys: dict[str, Any] = {}
        for entry in entries:
            kid = entry.get("kid") if isinstance(entry, Mapping) else None
            key = self._load_key(entry) if isinstance(kid, str) and kid else None
            if key is not None:
                keys[kid] = key
        return keys

    def _load_key(self, entry: Mapping[str, Any]) -> Any | None:
        if entry.get("kty") != "RSA" or entry.get("use", "sig") != "sig":
            return None
        try:
            return self._jwt.PyJWK(dict(entry), algorithm=ACCEPTED_ALGORITHM).key
        except Exception:
            return None

    @staticmethod
    def _principal(claims: Mapping[str, Any]) -> Principal:
        roles = _roles(claims.get("roles"))
        if not roles:
            raise AuthenticationError("The token carries no FinGuard role")
        oid = claims.get("oid")
        if not isinstance(oid, str) or not _PRINCIPAL_ID.match(oid):
            raise AuthenticationError("The token has no usable object id")
        sub = claims.get("sub")
        scp = claims.get("scp")
        delegated_user = (
            claims.get("idtyp", "user") == "user"
            and isinstance(scp, str)
            and bool(scp.strip())
            and isinstance(sub, str)
            and sub != oid
        )
        kind = (
            PrincipalKind.HUMAN
            if delegated_user and Role.AGENT not in roles
            else PrincipalKind.SERVICE
        )
        return Principal(
            principal_id=oid,
            display_name=_display_name(claims, oid),
            kind=kind,
            roles=roles,
        )


def _roles(claim: Any) -> list[Role]:
    if not isinstance(claim, list):
        return []
    roles: list[Role] = []
    for value in claim:
        role = ROLE_CLAIMS.get(value) if isinstance(value, str) else None
        if role is not None and role not in roles:
            roles.append(role)
    return roles


def _display_name(claims: Mapping[str, Any], fallback: str) -> str:
    for claim in ("name", "preferred_username"):
        value = claims.get(claim)
        if isinstance(value, str):
            cleaned = "".join(ch for ch in value if ch.isprintable()).strip()[:MAX_DISPLAY_NAME]
            if cleaned:
                return cleaned
    return fallback


def build_identity(profile: ClientProfile, deps: Mapping[str, Any]) -> EntraIdentityProvider:
    """Build the provider, using an injected jwks_fetcher when present."""
    return EntraIdentityProvider(
        setting(profile.azure.entra_tenant_id, "entra_tenant_id"),
        setting(profile.azure.entra_audience, "entra_audience"),
        jwks_fetcher=deps.get("jwks_fetcher"),
    )
