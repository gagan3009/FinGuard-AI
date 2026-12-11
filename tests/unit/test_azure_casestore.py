from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from azure.core import MatchConditions
from azure.cosmos.exceptions import CosmosHttpResponseError

from finguard.adapters.azure import casestore
from finguard.adapters.azure.casestore import (
    SELECT_ALL,
    SELECT_BY_ALERT,
    SELECT_BY_STATUS,
    CaseStoreError,
    CosmosCaseRepository,
    build_case_repository,
)
from finguard.adapters.azure.testing_data import FakeCredential
from finguard.adapters.azure.testing_platform import FakeCosmosContainer
from finguard.config.profile import ClientProfile
from finguard.domain.models import Case, CaseStatus
from finguard.errors import ConfigurationError, ConflictError, FinGuardError, NotFoundError

T0 = datetime(2026, 3, 31, 12, 0, tzinfo=UTC)
ENDPOINT = "https://finguard-test.documents.azure.com:443/"


def make_case(
    case_id: str = "CASE-1",
    alert_id: str = "ALR-1",
    status: CaseStatus = CaseStatus.PENDING_REVIEW,
    minutes: int = 0,
) -> Case:
    return Case(
        case_id=case_id,
        alert_id=alert_id,
        account_id="SYN-ACC-00001",
        status=status,
        created_at=T0 + timedelta(minutes=minutes),
        created_by="analyst-1",
        playbook_id="pb",
        playbook_version="1.0.0",
        playbook_hash="hash",
        orchestrator="scripted-playbook",
    )


class SpyContainer(FakeCosmosContainer):
    """Records the keyword arguments of every replace_item call."""

    def __init__(self) -> None:
        super().__init__()
        self.replace_kwargs: list[dict[str, Any]] = []

    def replace_item(self, item: str, body: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        self.replace_kwargs.append(kwargs)
        return super().replace_item(item, body, **kwargs)


@pytest.fixture
def container() -> SpyContainer:
    return SpyContainer()


@pytest.fixture
def repo(container: SpyContainer) -> CosmosCaseRepository:
    return CosmosCaseRepository(container)


def cosmos_profile(**azure: str | None) -> ClientProfile:
    settings = {
        "cosmos_endpoint": ENDPOINT,
        "cosmos_database": "finguard",
        "cosmos_container": "cases",
        **azure,
    }
    return ClientProfile(azure=settings)


# Documents


def test_given_new_case_when_saved_then_a_wrapper_document_keyed_by_case_id_is_created(
    repo, container
):
    # Act
    repo.save(make_case("CASE-1", "ALR-9", CaseStatus.ESCALATED))

    # Assert
    stored = container.documents["CASE-1"]
    assert stored["alert_id"] == "ALR-9"
    assert stored["status"] == "escalated"
    assert stored["created_at"] == "2026-03-31T12:00:00.000000Z"
    assert stored["schema_version"] == make_case().schema_version
    assert (stored["case"]["case_id"], stored["case"]["revision"]) == ("CASE-1", 1)
    assert container.calls == ["create_item"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["case"].pop("account_id"),
        lambda d: d["case"].update(revision=0),
        lambda d: d.update(status="closed"),
        lambda d: d.update(alert_id="ALR-OTHER"),
        lambda d: d["case"].update(case_id="CASE-2"),
    ],
    ids=["schema", "no-revision", "wrapper-status", "wrapper-alert", "wrapper-id"],
)
def test_given_corrupt_document_when_read_then_it_raises_and_list_does_not_skip_it(
    repo, container, mutate
):
    # Arrange
    repo.save(make_case("CASE-1"))
    repo.save(make_case("CASE-2", "ALR-2"))
    container.external_write("CASE-1", mutate)

    # Act & Assert
    with pytest.raises(CaseStoreError):
        repo.get("CASE-1")
    with pytest.raises(CaseStoreError):
        repo.list()


# Optimistic concurrency


def test_given_loaded_case_when_saved_then_the_etag_read_a_moment_ago_is_sent_as_if_not_modified(
    repo, container
):
    # Arrange
    case = make_case()
    repo.save(case)
    etag = container.documents["CASE-1"]["_etag"]

    # Act
    repo.save(case)

    # Assert
    assert container.replace_kwargs == [
        {"etag": etag, "match_condition": MatchConditions.IfNotModified}
    ]
    assert container.documents["CASE-1"]["case"]["revision"] == case.revision == 2


def test_given_writer_between_read_and_replace_when_saved_then_the_etag_check_refuses_it(
    repo, container
):
    # Arrange
    case = make_case()
    repo.save(case)
    container.before(
        "replace_item",
        lambda: container.external_write("CASE-1", lambda d: d["case"].update(status="closed")),
    )
    case.status = CaseStatus.APPROVED

    # Act & Assert
    with pytest.raises(ConflictError):
        repo.save(case)
    assert case.revision == 1
    assert container.documents["CASE-1"]["case"]["status"] == "closed"


def test_given_stored_revision_moved_on_when_saved_then_it_is_refused_before_any_replace(
    repo, container
):
    # Arrange
    case = make_case()
    repo.save(case)
    container.external_write("CASE-1", lambda d: d["case"].update(revision=5))
    case.status = CaseStatus.CLOSED

    # Act & Assert
    with pytest.raises(ConflictError):
        repo.save(case)
    assert case.revision == 1
    assert "replace_item" not in container.calls
    assert container.documents["CASE-1"]["case"]["status"] == "pending_review"


@pytest.mark.parametrize("when", ["before-read", "before-replace"])
def test_given_case_deleted_when_a_loaded_copy_is_saved_then_conflict_is_raised(
    repo, container, when
):
    # Arrange
    case = make_case()
    repo.save(case)
    remove = lambda: container.documents.pop("CASE-1")  # noqa: E731
    if when == "before-read":
        remove()
    else:
        container.before("replace_item", remove)

    # Act & Assert
    with pytest.raises(ConflictError):
        repo.save(case)
    assert case.revision == 1


# Failures


@pytest.mark.parametrize("status", [429, 503])
def test_given_service_failure_when_saved_then_case_store_error_and_revision_is_unchanged(
    repo, container, status
):
    # Arrange
    case = make_case()
    container.fail("create_item", CosmosHttpResponseError(status_code=status, message="BODY-TEXT"))

    # Act & Assert
    with pytest.raises(CaseStoreError, match=f"HTTP {status}") as created:
        repo.save(case)
    assert case.revision == 0
    assert "BODY-TEXT" not in str(created.value)
    assert "CASE-1" not in container.documents

    repo.save(case)
    container.fail("replace_item", CosmosHttpResponseError(status_code=status, message="BODY-TEXT"))
    with pytest.raises(CaseStoreError):
        repo.save(case)
    assert case.revision == 1
    assert container.documents["CASE-1"]["case"]["revision"] == 1


@pytest.mark.parametrize(
    ("operation", "call"),
    [
        ("read_item", lambda repo: repo.get("CASE-1")),
        ("query_items", lambda repo: repo.get_by_alert("ALR-1")),
        ("query_items", lambda repo: repo.list()),
    ],
    ids=["get", "get_by_alert", "list"],
)
def test_given_transport_failure_when_reading_then_a_finguard_error_is_raised(
    repo, container, operation, call
):
    # Arrange
    repo.save(make_case())
    container.fail(operation, ConnectionResetError("socket details"))

    # Act & Assert
    with pytest.raises(CaseStoreError, match="ConnectionResetError") as caught:
        call(repo)
    assert isinstance(caught.value, FinGuardError)
    assert "socket details" not in str(caught.value)


# Identifiers and queries


@pytest.mark.parametrize("case_id", ["", "CASE/1", "CASE-1\n", "x" * 129, "CASE 1", "../c"])
def test_given_malformed_id_when_get_then_not_found_without_calling_the_service(
    repo, container, case_id
):
    # Act & Assert
    with pytest.raises(NotFoundError):
        repo.get(case_id)
    assert container.calls == []


def test_given_id_cosmos_cannot_store_when_saved_then_it_is_refused_without_calling_the_service(
    repo, container
):
    # Act & Assert
    with pytest.raises(CaseStoreError):
        repo.save(make_case("CASE/1"))
    assert container.calls == []


def test_given_hostile_text_when_querying_then_it_travels_only_as_a_parameter(repo, container):
    # Arrange
    hostile = "ALR-1' OR 1=1 --"

    # Act
    repo.get_by_alert(hostile)
    repo.list(status=CaseStatus.CLOSED)
    repo.list()

    # Assert
    assert container.queries == [
        (SELECT_BY_ALERT, [{"name": "@alert_id", "value": hostile}]),
        (SELECT_BY_STATUS, [{"name": "@status", "value": "closed"}]),
        (SELECT_ALL, []),
    ]


def test_given_unordered_results_when_listed_then_order_and_latest_are_deterministic(
    repo, container
):
    # Arrange
    repo.save(make_case("CASE-B", "ALR-1", minutes=1))
    repo.save(make_case("CASE-A", "ALR-1", minutes=1))
    repo.save(make_case("CASE-C", "ALR-1", minutes=0))

    # Act
    listed = [c.case_id for c in repo.list()]
    latest = repo.get_by_alert("ALR-1")

    # Assert
    assert listed == ["CASE-C", "CASE-A", "CASE-B"]
    assert latest is not None
    assert latest.case_id == "CASE-B"


# Construction from a profile


def test_given_injected_container_when_built_then_cases_are_stored_in_it(container):
    # Act
    built = build_case_repository(cosmos_profile(), {"cosmos_container": container})
    built.save(make_case())

    # Assert
    assert built.name == "cosmos"
    assert "CASE-1" in container.documents


def test_given_no_container_when_built_then_client_comes_from_the_profile_and_credential(
    monkeypatch,
):
    # Arrange
    seen: list[tuple[Any, ...]] = []

    class FakeClient:
        def __init__(self, url: str, credential: Any) -> None:
            seen.append(("client", url, credential))

        def get_database_client(self, name: str) -> FakeClient:
            seen.append(("database", name))
            return self

        def get_container_client(self, name: str) -> FakeCosmosContainer:
            seen.append(("container", name))
            return FakeCosmosContainer()

    real_require = casestore.require
    monkeypatch.setattr(
        casestore,
        "require",
        lambda name: (
            SimpleNamespace(CosmosClient=FakeClient)
            if name == "azure.cosmos"
            else real_require(name)
        ),
    )
    credential = FakeCredential()

    # Act
    build_case_repository(cosmos_profile(), {"credential": credential})

    # Assert
    assert seen == [
        ("client", ENDPOINT, credential),
        ("database", "finguard"),
        ("container", "cases"),
    ]


@pytest.mark.parametrize(
    ("azure", "message"),
    [
        ({"cosmos_database": None}, r"azure\.cosmos_database"),
        ({"cosmos_endpoint": "http://insecure.example"}, "https"),
    ],
)
def test_given_bad_settings_when_built_then_configuration_error(azure, message):
    # Act & Assert
    with pytest.raises(ConfigurationError, match=message):
        build_case_repository(cosmos_profile(**azure), {"credential": FakeCredential()})
