"""CaseRepository over Azure Cosmos DB for NoSQL.

Written and tested against fakes; not validated against live Azure services.

Each case is one document in a container that is partitioned by /id, so every read and write of a
single case is a point operation. The document wraps the case with the fields the queries filter
on, so a query never has to look inside the case:

    {"id": case_id, "alert_id": ..., "status": ..., "created_at": ..., "schema_version": ...,
     "case": <the Case as JSON, including its revision>}

Case.revision is the concurrency token, as the CaseRepository port documents. A new case (revision
0) is created with create_item and fails with ConflictError when the id exists (HTTP 409). A
loaded case replaces the stored one only if the stored revision equals the revision it carries,
and that is enforced twice: the revision inside the stored document is compared first, then the
document's etag is sent with MatchConditions.IfNotModified, so a writer that slips in between the
read and the replace is refused by the service (HTTP 412). Either refusal is a ConflictError. A
successful save stores revision + 1 and sets it on the case that was passed in; a failed save
leaves that case's revision unchanged. The etag is read fresh for each replace and is never put on
the domain model.

Failures are not hidden. A transport, throttling or service failure raises CaseStoreError, never a
raw SDK exception. A stored document that does not validate as a Case, or whose wrapper fields
disagree with the case, raises CaseStoreError as well: it is never skipped and never repaired
silently. Queries are parameterised; no caller text is ever placed in the query string.

An ambiguous failure (for example a timeout after the service applied a write) surfaces as
CaseStoreError and leaves the caller's revision unchanged, so a retry of the same save can meet a
ConflictError because the first attempt had succeeded. The caller reloads the case to find out.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit

from pydantic import ValidationError

from finguard.adapters.azure._sdk import credential, require, setting
from finguard.config.profile import ClientProfile
from finguard.domain.models import Case, CaseStatus
from finguard.errors import (
    CaseStoreError,
    ConfigurationError,
    ConflictError,
    FinGuardError,
    NotFoundError,
)

# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
_CASE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
SELECT_ALL = "SELECT * FROM c"
SELECT_BY_ALERT = "SELECT * FROM c WHERE c.alert_id = @alert_id"
SELECT_BY_STATUS = "SELECT * FROM c WHERE c.status = @status"


@runtime_checkable
class CosmosContainer(Protocol):
    """The part of azure.cosmos ContainerProxy that the repository uses."""

    def create_item(self, body: dict[str, Any], **kwargs: Any) -> Mapping[str, Any]: ...

    def read_item(self, item: str, partition_key: str, **kwargs: Any) -> Mapping[str, Any]: ...

    def replace_item(self, item: str, body: dict[str, Any], **kwargs: Any) -> Mapping[str, Any]: ...

    def query_items(self, query: str, **kwargs: Any) -> Iterable[Mapping[str, Any]]: ...


def _document(case: Case, revision: int) -> dict[str, Any]:
    return {
        "id": case.case_id,
        "alert_id": case.alert_id,
        "status": case.status.value,
        "created_at": case.created_at.strftime(TIMESTAMP_FORMAT),
        "schema_version": case.schema_version,
        "case": case.model_copy(update={"revision": revision}).model_dump(mode="json"),
    }


def _status_of(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None)
    return status if isinstance(status, int) and status > 0 else None


def _failure(exc: Exception, action: str) -> CaseStoreError:
    status = _status_of(exc)
    detail = type(exc).__name__ + (f", HTTP {status}" if status else "")
    return CaseStoreError(f"The case store could not {action} ({detail})")


class CosmosCaseRepository:
    """Stores each case as one Cosmos DB document with optimistic concurrency."""

    name = "cosmos"

    def __init__(self, container: CosmosContainer) -> None:
        self._container = container
        self._errors = require("azure.cosmos.exceptions")
        self._match_conditions = require("azure.core").MatchConditions

    def save(self, case: Case) -> None:
        case_id = case.case_id
        if not _CASE_ID.match(case_id):
            raise CaseStoreError("The case id is not valid for the Cosmos case store")
        revision = case.revision + 1
        document = _document(case, revision)
        if case.revision == 0:
            self._create(case_id, document)
        else:
            self._replace(case_id, case.revision, document)
        case.revision = revision

    def get(self, case_id: str) -> Case:
        if not _CASE_ID.match(case_id):
            raise NotFoundError("Unknown case id")
        document = self._read(case_id)
        if document is None:
            raise NotFoundError(f"Unknown case: {case_id}")
        return self._decode(document)

    def get_by_alert(self, alert_id: str) -> Case | None:
        cases = self._select(SELECT_BY_ALERT, [{"name": "@alert_id", "value": alert_id}])
        return max(cases, key=_order, default=None)

    def list(self, *, status: CaseStatus | None = None) -> list[Case]:
        if status is None:
            cases = self._select(SELECT_ALL, [])
        else:
            cases = self._select(SELECT_BY_STATUS, [{"name": "@status", "value": status.value}])
        return sorted(cases, key=_order)

    def _create(self, case_id: str, document: dict[str, Any]) -> None:
        try:
            self._container.create_item(body=document)
        except FinGuardError:
            raise
        except Exception as exc:
            if isinstance(exc, self._errors.CosmosResourceExistsError):
                raise ConflictError(f"Case {case_id} already exists") from exc
            raise _failure(exc, "save the case") from exc

    def _replace(self, case_id: str, expected: int, document: dict[str, Any]) -> None:
        current = self._read(case_id)
        if current is None:
            raise ConflictError(f"Case {case_id} no longer exists; reload and retry")
        if _stored_revision(current) != expected:
            raise ConflictError(f"Case {case_id} was changed by another writer; reload and retry")
        etag = current.get("_etag")
        if not isinstance(etag, str) or not etag:
            raise CaseStoreError("The case store did not return an etag for the case")
        try:
            self._container.replace_item(
                item=case_id,
                body=document,
                etag=etag,
                match_condition=self._match_conditions.IfNotModified,
            )
        except FinGuardError:
            raise
        except Exception as exc:
            if isinstance(
                exc,
                self._errors.CosmosAccessConditionFailedError
                | self._errors.CosmosResourceNotFoundError,
            ):
                raise ConflictError(
                    f"Case {case_id} was changed by another writer; reload and retry"
                ) from exc
            raise _failure(exc, "save the case") from exc

    def _read(self, case_id: str) -> Mapping[str, Any] | None:
        try:
            return self._container.read_item(item=case_id, partition_key=case_id)
        except FinGuardError:
            raise
        except Exception as exc:
            if isinstance(exc, self._errors.CosmosResourceNotFoundError):
                return None
            raise _failure(exc, "read the case") from exc

    def _select(self, query: str, parameters: list[dict[str, Any]]) -> list[Case]:
        try:
            documents = list(
                self._container.query_items(
                    query=query, parameters=parameters, enable_cross_partition_query=True
                )
            )
        except FinGuardError:
            raise
        except Exception as exc:
            raise _failure(exc, "query the cases") from exc
        return [self._decode(document) for document in documents]

    @staticmethod
    def _decode(document: Mapping[str, Any]) -> Case:
        try:
            case = Case.model_validate(document.get("case"))
        except ValidationError:
            raise CaseStoreError("A stored case does not match the case schema") from None
        if (
            document.get("id") != case.case_id
            or document.get("alert_id") != case.alert_id
            or document.get("status") != case.status.value
            or case.revision < 1
        ):
            raise CaseStoreError(f"The stored document for case {case.case_id} is inconsistent")
        return case


def _order(case: Case) -> tuple[Any, str]:
    return case.created_at, case.case_id


def _stored_revision(document: Mapping[str, Any]) -> int:
    body = document.get("case")
    revision = body.get("revision") if isinstance(body, Mapping) else None
    if isinstance(revision, bool) or not isinstance(revision, int):
        raise CaseStoreError("A stored case has no readable revision")
    return revision


def _https_endpoint(endpoint: str) -> str:
    parts = urlsplit(endpoint)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ConfigurationError(
            "azure.cosmos_endpoint must be an https URL without embedded credentials"
        )
    return endpoint


def build_case_repository(profile: ClientProfile, deps: Mapping[str, Any]) -> CosmosCaseRepository:
    """Build the repository, using an injected cosmos_container when present."""
    azure = profile.azure
    endpoint = setting(azure.cosmos_endpoint, "cosmos_endpoint")
    database = setting(azure.cosmos_database, "cosmos_database")
    container_name = setting(azure.cosmos_container, "cosmos_container")
    container = deps.get("cosmos_container")
    if container is None:
        client = require("azure.cosmos").CosmosClient(
            url=_https_endpoint(endpoint), credential=credential(deps)
        )
        container = client.get_database_client(database).get_container_client(container_name)
    return CosmosCaseRepository(container)
