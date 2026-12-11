"""Test doubles for the Azure platform adapters. These are not production adapters.

Each fake stands in for one Azure service so the adapters can be exercised without an Azure
subscription:

* FakeCosmosContainer is an in-memory container partitioned by /id. It raises the real
  azure.cosmos.exceptions classes (409, 412, 404), enforces the etag and match_condition rules of
  replace_item, understands only the query shapes the case store sends and requires the
  cross-partition flag, as the service does. It can inject failures and simulate a concurrent
  writer.
* FakeEntra mints RS256 test tokens with a cached RSA key and publishes the matching JWKS through
  FakeJwksFetcher. It can also produce the forged tokens an attacker would try (alg none, and
  HS256 signed with the public key).
* FakeLogsIngestionClient records what the audit sink uploads and keeps it as the workspace table;
  FakeLogsQueryClient answers the sink's KQL templates from that table (and refuses any other
  query text), with optional ingestion lag, injectable query failure and helpers that tamper
  with, remove or duplicate a stored row.

Written and tested against fakes; not validated against live Azure services.
"""

from __future__ import annotations

import base64
import copy
import functools
import hashlib
import hmac
import itertools
import json
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import jwt
from azure.core import MatchConditions
from azure.core.exceptions import HttpResponseError
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)
from azure.monitor.query import LogsQueryPartialResult, LogsQueryResult, LogsTable

TENANT_ID = "11111111-2222-3333-4444-555555555555"
OTHER_TENANT_ID = "99999999-8888-7777-6666-555555555555"
AUDIENCE = "api://finguard-ai-tests"
USER_OID = "0a0a0a0a-0000-4000-8000-000000000001"
USER_SUB = "AAAAAAAAAAAAAAAAAAAAAAAAAAAA-user-pairwise-subject"
APP_OID = "0b0b0b0b-0000-4000-8000-000000000002"
WORKSPACE_ID = "22222222-3333-4444-5555-666666666666"
RULE_ID = "dcr-0123456789abcdef0123456789abcdef"
TABLE = "FinGuardAudit_CL"
STREAM = f"Custom-{TABLE}"


class FakeCosmosContainer:
    """An in-memory Cosmos DB container partitioned by /id.

    documents holds the live stored documents, each with its _etag, so a test can inspect or
    corrupt what the repository wrote. calls lists the operations in order and queries the SQL
    text and parameters of every query. Query results come back newest first because the service
    promises no order, so a repository that sorts is not helped by the fake.
    """

    def __init__(self) -> None:
        self.documents: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.queries: list[tuple[str, list[dict[str, Any]]]] = []
        self._failures: dict[str, list[Exception]] = {}
        self._before: dict[str, Callable[[], None]] = {}
        self._versions = itertools.count(1)
        self._lock = threading.Lock()

    def fail(self, operation: str, error: Exception, *, times: int = 1) -> None:
        """Make the next calls to an operation (create_item, read_item, ...) raise error."""
        self._failures.setdefault(operation, []).extend([error] * times)

    def before(self, operation: str, hook: Callable[[], None]) -> None:
        """Run hook once, just before the next call to an operation does its work."""
        self._before[operation] = hook

    def external_write(self, item_id: str, mutate: Callable[[dict[str, Any]], None]) -> None:
        """Change a stored document as another writer would, which gives it a new etag."""
        with self._lock:
            document = self.documents[item_id]
            mutate(document)
            document["_etag"] = self._next_etag()

    def create_item(self, body: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        self._enter("create_item")
        with self._lock:
            item_id = _item_id(body)
            if item_id in self.documents:
                raise CosmosResourceExistsError(
                    status_code=409, message="Entity with the specified id already exists"
                )
            return copy.deepcopy(self._store(body))

    def read_item(self, item: str, partition_key: str, **kwargs: Any) -> dict[str, Any]:
        self._enter("read_item")
        with self._lock:
            document = self.documents.get(item)
            if document is None or partition_key != item:
                raise CosmosResourceNotFoundError(status_code=404, message="Entity not found")
            return copy.deepcopy(document)

    def replace_item(
        self,
        item: str,
        body: dict[str, Any],
        *,
        etag: str | None = None,
        match_condition: MatchConditions | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self._enter("replace_item")
        if match_condition is None and etag is not None:
            raise ValueError("'etag' specified without 'match_condition'.")
        if match_condition not in (None, MatchConditions.IfNotModified):
            raise TypeError(f"The fake supports only IfNotModified, not {match_condition}")
        if match_condition is not None and not etag:
            raise ValueError("'match_condition' specified without 'etag'.")
        with self._lock:
            current = self.documents.get(item)
            if current is None:
                raise CosmosResourceNotFoundError(status_code=404, message="Entity not found")
            if _item_id(body) != item:
                raise CosmosHttpResponseError(status_code=400, message="The id does not match")
            if etag is not None and etag != current["_etag"]:
                raise CosmosAccessConditionFailedError(
                    status_code=412, message="The condition specified by the etag was not met"
                )
            return copy.deepcopy(self._store(body))

    def query_items(
        self,
        query: str,
        parameters: list[dict[str, Any]] | None = None,
        *,
        enable_cross_partition_query: bool | None = None,
        partition_key: str | None = None,
        **kwargs: Any,
    ) -> Iterator[dict[str, Any]]:
        self._enter("query_items")
        self.queries.append((query, copy.deepcopy(parameters or [])))
        if partition_key is None and not enable_cross_partition_query:
            raise CosmosHttpResponseError(
                status_code=400, message="Cross partition query is required but disabled"
            )
        match = re.fullmatch(
            r"SELECT \* FROM c(?: WHERE c\.(?P<field>alert_id|status) = @(?P<param>\w+))?", query
        )
        if match is None:
            raise CosmosHttpResponseError(
                status_code=400, message="The fake does not know the query"
            )
        field, param = match.group("field"), match.group("param")
        with self._lock:
            documents = list(self.documents.values())[::-1]
            if field is None:
                if parameters:
                    raise CosmosHttpResponseError(status_code=400, message="Unexpected parameters")
                return iter(copy.deepcopy(documents))
            values = [p["value"] for p in parameters or [] if p.get("name") == f"@{param}"]
            if param != field or len(values) != 1 or len(parameters or []) != 1:
                raise CosmosHttpResponseError(status_code=400, message="The parameter is wrong")
            return iter(copy.deepcopy([d for d in documents if d.get(field) == values[0]]))

    def _enter(self, operation: str) -> None:
        self.calls.append(operation)
        hook = self._before.pop(operation, None)
        if hook is not None:
            hook()
        pending = self._failures.get(operation)
        if pending:
            raise pending.pop(0)

    def _next_etag(self) -> str:
        return f'"{next(self._versions):08x}"'

    def _store(self, body: dict[str, Any]) -> dict[str, Any]:
        stored = json.loads(json.dumps(body))
        stored["_etag"] = self._next_etag()
        stored["_ts"] = int(time.time())
        self.documents[stored["id"]] = stored
        return stored


def _item_id(body: Mapping[str, Any]) -> str:
    item_id = body.get("id")
    if not isinstance(item_id, str) or not item_id:
        raise CosmosHttpResponseError(status_code=400, message="The document has no id")
    return item_id


@functools.cache
def rsa_private_key(name: str) -> Any:
    """A 2048-bit RSA key, generated once per name for the whole test run."""
    from cryptography.hazmat.primitives.asymmetric import rsa

    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class FakeJwksFetcher:
    """A jwks_fetcher that serves the keys a FakeEntra publishes and counts its calls."""

    def __init__(self, entra: FakeEntra, error: Exception | None = None) -> None:
        self.entra = entra
        self.error = error
        self.calls = 0

    def __call__(self) -> dict[str, Any]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.entra.jwks()


class FakeEntra:
    """Mints Entra-style access tokens and publishes the JWKS that verifies them.

    published maps each published kid to the name of the RSA key behind it. A token signed with
    a key under a kid that is not published (or the wrong key under a published kid) is what a
    key rotation, or an attacker, looks like to the provider.
    """

    def __init__(self, tenant_id: str = TENANT_ID, audience: str = AUDIENCE) -> None:
        self.tenant_id = tenant_id
        self.audience = audience
        self.published: dict[str, str] = {"kid-1": "primary"}

    def jwks(self) -> dict[str, Any]:
        keys = []
        for kid, name in self.published.items():
            public = rsa_private_key(name).public_key()
            jwk = jwt.algorithms.RSAAlgorithm.to_jwk(public, as_dict=True)
            keys.append({"kty": "RSA", "use": "sig", "kid": kid, "n": jwk["n"], "e": jwk["e"]})
        return {"keys": keys}

    def fetcher(self, error: Exception | None = None) -> FakeJwksFetcher:
        return FakeJwksFetcher(self, error)

    def claims(
        self,
        kind: str = "user",
        *,
        roles: Sequence[str] | None = None,
        expires_in: int = 3600,
        not_before_in: int = 0,
        remove: Sequence[str] = (),
        **overrides: Any,
    ) -> dict[str, Any]:
        """The claims of a delegated user token (kind user) or an app-only token (kind app)."""
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": f"https://login.microsoftonline.com/{self.tenant_id}/v2.0",
            "aud": self.audience,
            "tid": self.tenant_id,
            "iat": now,
            "nbf": now + not_before_in,
            "exp": now + expires_in,
            "ver": "2.0",
        }
        if kind == "user":
            claims |= {
                "oid": USER_OID,
                "sub": USER_SUB,
                "name": "Alex Analyst",
                "preferred_username": "alex@example.test",
                "scp": "access_as_user",
                "roles": list(roles if roles is not None else ["FinGuard.Analyst"]),
            }
        else:
            claims |= {
                "oid": APP_OID,
                "sub": APP_OID,
                "idtyp": "app",
                "roles": list(roles if roles is not None else ["FinGuard.Agent"]),
            }
        claims.update(overrides)
        for name in remove:
            claims.pop(name, None)
        return claims

    def token(
        self,
        kind: str = "user",
        *,
        kid: str | None = "kid-1",
        signing_key: str = "primary",
        algorithm: str = "RS256",
        **claim_options: Any,
    ) -> str:
        return self.sign(
            self.claims(kind, **claim_options),
            kid=kid,
            signing_key=signing_key,
            algorithm=algorithm,
        )

    def sign(
        self,
        claims: Mapping[str, Any],
        *,
        kid: str | None = "kid-1",
        signing_key: str = "primary",
        algorithm: str = "RS256",
    ) -> str:
        if algorithm == "HS256":
            return self._forge_hs256(claims, kid, signing_key)
        key = None if algorithm == "none" else rsa_private_key(signing_key)
        headers = {} if kid is None else {"kid": kid}
        return jwt.encode(dict(claims), key, algorithm=algorithm, headers=headers)

    @staticmethod
    def _forge_hs256(claims: Mapping[str, Any], kid: str | None, signing_key: str) -> str:
        """The algorithm-confusion forgery: HS256 keyed with the published public key."""
        from cryptography.hazmat.primitives import serialization

        secret = (
            rsa_private_key(signing_key)
            .public_key()
            .public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            )
        )
        header = {"alg": "HS256", "typ": "JWT", **({} if kid is None else {"kid": kid})}
        encoded_header = _b64(json.dumps(header).encode())
        body = _b64(json.dumps(dict(claims)).encode())
        signature = hmac.new(
            secret, f"{encoded_header}.{body}".encode("ascii"), hashlib.sha256
        ).digest()
        return f"{encoded_header}.{body}.{_b64(signature)}"


class FakeLogsIngestionClient:
    """Stands in for LogsIngestionClient and keeps the uploaded rows as the workspace table.

    rows are stored as the service would see them (after a JSON round trip), in arrival order.
    uploads records each call. fail() makes the next uploads raise; reject() makes them report a
    failed chunk through on_error, as the SDK does for a partial failure.
    """

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.uploads: list[dict[str, Any]] = []
        self._failures: list[Exception] = []
        self._rejections = 0

    def fail(self, error: Exception | None = None, *, times: int = 1) -> None:
        error = error or HttpResponseError(message="The data collection endpoint is unavailable")
        self._failures.extend([error] * times)

    def reject(self, *, times: int = 1) -> None:
        self._rejections += times

    def upload(
        self,
        rule_id: str,
        stream_name: str,
        logs: list[dict[str, Any]],
        *,
        on_error: Callable[[Any], None] | None = None,
        **kwargs: Any,
    ) -> None:
        self.uploads.append({"rule_id": rule_id, "stream_name": stream_name, "logs": list(logs)})
        if self._failures:
            raise self._failures.pop(0)
        if self._rejections:
            self._rejections -= 1
            error = HttpResponseError(message="The rows do not match the stream schema")
            if on_error is None:
                raise error
            on_error(SimpleNamespace(error=error, failed_logs=list(logs)))
            return
        self.rows.extend(json.loads(json.dumps(row)) for row in logs)

    def tamper(self, seq: int, **fields: Any) -> None:
        """Change columns of the stored row with this sequence number."""
        self._row(seq).update(fields)

    def remove(self, seq: int) -> None:
        self.rows.remove(self._row(seq))

    def duplicate(self, seq: int) -> None:
        self.rows.append(copy.deepcopy(self._row(seq)))

    def _row(self, seq: int) -> dict[str, Any]:
        return next(row for row in self.rows if row["Seq"] == seq)


_COLUMN_TYPES = {"TimeGenerated": "datetime", "Seq": "long", "Payload": "dynamic"}
_HEAD_QUERY = re.compile(
    r"let head = toscalar\((?P<table>\w+) \| summarize max\(Seq\)\); "
    r"(?P=table) \| where Seq == head \| project Seq, Hash"
)
_ROWS_QUERY = re.compile(
    r"(?P<table>\w+) \| where Seq >= (?P<start>\d+)"
    r'(?: \| where CaseId == "(?P<case>[^"\\]*)")?'
    r" \| order by Seq asc, TimeGenerated asc"
    r" \| project (?P<columns>\w+(?:, \w+)*) \| take (?P<limit>\d+)"
)


class FakeLogsQueryClient:
    """Stands in for LogsQueryClient over the rows a FakeLogsIngestionClient received.

    lag hides the newest uploaded rows, as ingestion latency does; set it back to 0 for "minutes
    later". hidden holds the sequence numbers of rows that are not visible yet whatever their
    position: the live service made later rows of a burst visible before earlier ones, which lag
    alone cannot produce. error makes every query raise and partial makes every answer a partial
    result. A query that is not one of the audit sink's templates, or that names another table,
    is refused with an HTTP 400 like the service would. Results are built with the real SDK
    result classes, so datetime columns are converted by the SDK. dynamic_as_string returns the
    Payload column as JSON text, which the adapter has to accept as well as an object.
    """

    def __init__(
        self,
        ingestion: FakeLogsIngestionClient,
        *,
        lag: int = 0,
        error: Exception | None = None,
        partial: bool = False,
        dynamic_as_string: bool = False,
        table: str = TABLE,
    ) -> None:
        self.ingestion = ingestion
        self.lag = lag
        self.hidden: set[int] = set()
        self.error = error
        self.partial = partial
        self.dynamic_as_string = dynamic_as_string
        self.table = table
        self.queries: list[str] = []

    def tamper(self, seq: int, **fields: Any) -> None:
        self.ingestion.tamper(seq, **fields)

    def remove(self, seq: int) -> None:
        self.ingestion.remove(seq)

    def duplicate(self, seq: int) -> None:
        self.ingestion.duplicate(seq)

    def query_workspace(
        self, workspace_id: str, query: str, *, timespan: Any, **kwargs: Any
    ) -> Any:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        visible = [
            row
            for row in self.ingestion.rows[: max(len(self.ingestion.rows) - self.lag, 0)]
            if row["Seq"] not in self.hidden
        ]
        if (head := _HEAD_QUERY.fullmatch(query)) is not None:
            self._check_table(head.group("table"))
            top = max((row["Seq"] for row in visible), default=None)
            rows = [row for row in visible if top is not None and row["Seq"] == top]
            return self._result(["Seq", "Hash"], rows)
        if (page := _ROWS_QUERY.fullmatch(query)) is not None:
            self._check_table(page.group("table"))
            rows = [row for row in visible if row["Seq"] >= int(page.group("start"))]
            if page.group("case") is not None:
                rows = [row for row in rows if row.get("CaseId") == page.group("case")]
            rows.sort(key=lambda row: (row["Seq"], str(row.get("TimeGenerated"))))
            return self._result(page.group("columns").split(", "), rows[: int(page.group("limit"))])
        raise HttpResponseError(message="The fake does not know the query")

    def _check_table(self, table: str) -> None:
        if table != self.table:
            raise HttpResponseError(message="Failed to resolve table or column expression")

    def _result(self, columns: list[str], rows: list[dict[str, Any]]) -> Any:
        table = LogsTable(
            name="PrimaryResult",
            columns=columns,
            columns_types=[_COLUMN_TYPES.get(column, "string") for column in columns],
            rows=[[self._cell(row, column) for column in columns] for row in rows],
        )
        if self.partial:
            return LogsQueryPartialResult(partial_data=[table])
        return LogsQueryResult(tables=[table])

    def _cell(self, row: Mapping[str, Any], column: str) -> Any:
        value = copy.deepcopy(row.get(column))
        if column == "TimeGenerated" and isinstance(value, str):
            try:
                stamp = datetime.fromisoformat(value).astimezone(UTC)
            except ValueError:
                return value
            return stamp.strftime("%Y-%m-%dT%H:%M:%S.%f") + "0Z"
        if column == "Payload" and self.dynamic_as_string and value is not None:
            return json.dumps(value)
        return value
