from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from azure.core.exceptions import HttpResponseError

from finguard.adapters.azure import audit as audit_module
from finguard.adapters.azure.audit import INGESTION_GRACE, LogsAnalyticsAuditSink, build_audit
from finguard.adapters.azure.casestore import CosmosCaseRepository
from finguard.adapters.azure.identity import EntraIdentityProvider
from finguard.adapters.azure.testing_data import FakeCredential
from finguard.adapters.azure.testing_platform import (
    AUDIENCE,
    RULE_ID,
    STREAM,
    TENANT_ID,
    WORKSPACE_ID,
    FakeCosmosContainer,
    FakeEntra,
    FakeLogsIngestionClient,
    FakeLogsQueryClient,
)
from finguard.adapters.local.audit import GENESIS_HASH, HashChainAuditSink, event_hash
from finguard.config.factory import build_runtime
from finguard.config.profile import ClientProfile, PathsConfig
from finguard.domain.models import DispositionAction, Principal, PrincipalKind, Role
from finguard.errors import AuditError, ConfigurationError

REPO = Path(__file__).resolve().parents[2]
T0 = datetime(2026, 3, 31, 12, 0, 0, 123456, tzinfo=UTC)
ACTOR = Principal(
    principal_id="analyst-1",
    display_name="Alex",
    kind=PrincipalKind.HUMAN,
    roles=[Role.ANALYST],
)
RATIONALE = "Evidence reviewed in full; the recorded disposition reflects my own judgement."
DCR_ENDPOINT = "https://finguard-dce.eastus-1.ingest.monitor.azure.com"


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def ingestion() -> FakeLogsIngestionClient:
    return FakeLogsIngestionClient()


@pytest.fixture
def query(ingestion: FakeLogsIngestionClient) -> FakeLogsQueryClient:
    return FakeLogsQueryClient(ingestion)


def make_sink(
    ingestion, query, clock: Clock | None = None, **options: Any
) -> LogsAnalyticsAuditSink:
    return LogsAnalyticsAuditSink(
        ingestion,
        query,
        workspace_id=WORKSPACE_ID,
        rule_id=RULE_ID,
        stream_name=STREAM,
        clock=clock or Clock(),
        **options,
    )


@pytest.fixture
def sink(ingestion, query, clock) -> LogsAnalyticsAuditSink:
    return make_sink(ingestion, query, clock)


def append_events(sink: LogsAnalyticsAuditSink, count: int, case_id: str = "CASE-1") -> list:
    return [
        sink.append(ACTOR, f"test.action.{i}", case_id=case_id, payload={"i": i})
        for i in range(count)
    ]


# The chain


def test_given_the_same_events_when_appended_then_the_chain_equals_the_local_sinks(
    tmp_path, sink, clock
):
    # Arrange
    local = HashChainAuditSink(tmp_path / "audit.jsonl", clock=clock)
    payload = {"b": [1, 2.5, None], "a": {"é": True, "n": 3}}

    # Act
    azure_events = [
        sink.append(ACTOR, "x.first", case_id="CASE-1", payload=payload),
        sink.append(ACTOR, "x.second", payload={}),
    ]
    local_events = [
        local.append(ACTOR, "x.first", case_id="CASE-1", payload=payload),
        local.append(ACTOR, "x.second", payload={}),
    ]

    # Assert
    assert azure_events == local_events
    assert azure_events[0].prev_hash == GENESIS_HASH
    assert sink.verify() == local.verify()


@pytest.mark.parametrize("dynamic_as_string", [False, True])
def test_given_appended_events_when_read_back_then_they_equal_what_was_appended(
    ingestion, clock, dynamic_as_string
):
    # Arrange
    query = FakeLogsQueryClient(ingestion, dynamic_as_string=dynamic_as_string)
    sink = make_sink(ingestion, query, clock)
    appended = [
        sink.append(ACTOR, "x.first", case_id="CASE-1", payload={"k": [1, {"z": None}]}),
        sink.append(ACTOR, "x.second", payload={}),
    ]
    query.lag = 0

    # Act
    stored = sink.events()

    # Assert
    assert stored == appended
    assert sink.events("CASE-1") == appended[:1]
    assert sink.verify().detail == "chain intact"


def test_given_an_integral_float_payload_when_appended_then_it_is_stored_as_an_int_and_verifies(
    sink, ingestion
):
    # Arrange & Act
    event = sink.append(ACTOR, "case.submitted", case_id="CASE-1", payload={"coverage": 1.0})

    # Assert
    uploaded = ingestion.uploads[0]["logs"][0]["Payload"]["coverage"]
    assert type(uploaded) is int
    assert event.payload == {"coverage": 1}
    assert sink.verify().detail == "chain intact"


def test_given_an_event_when_appended_then_one_row_with_the_documented_schema_is_uploaded(
    sink, ingestion
):
    # Act
    event = sink.append(ACTOR, "case.decision", case_id="CASE-1", payload={"k": "v"})
    unscoped = sink.append(ACTOR, "system.start")

    # Assert
    assert ingestion.uploads[0] == {
        "rule_id": RULE_ID,
        "stream_name": STREAM,
        "logs": [
            {
                "TimeGenerated": "2026-03-31T12:00:00.123456+00:00",
                "Seq": 1,
                "Actor": "analyst-1",
                "ActorKind": "human",
                "Action": "case.decision",
                "CaseId": "CASE-1",
                "Payload": {"k": "v"},
                "PrevHash": GENESIS_HASH,
                "Hash": event.hash,
            }
        ],
    }
    assert ingestion.uploads[1]["logs"][0]["CaseId"] == ""
    assert unscoped.case_id is None


# Failing closed on write


@pytest.mark.parametrize("failure", ["error", "rejected-chunk"])
def test_given_ingestion_failure_when_appended_then_audit_error_and_the_head_does_not_move(
    sink, ingestion, failure
):
    # Arrange
    first = sink.append(ACTOR, "a")
    if failure == "error":
        ingestion.fail(HttpResponseError(message="SECRET-ENDPOINT-DETAIL"))
    else:
        ingestion.reject()

    # Act & Assert
    with pytest.raises(AuditError) as caught:
        sink.append(ACTOR, "lost")
    assert "SECRET" not in str(caught.value)
    assert sink.head_hash() == first.hash
    assert [e.action for e in sink.events()] == ["a"]

    retried = sink.append(ACTOR, "b")
    assert (retried.seq, retried.prev_hash) == (2, first.hash)
    assert sink.verify().valid


def test_given_unserialisable_payload_when_appended_then_audit_error_and_nothing_is_uploaded(
    sink, ingestion
):
    # Act & Assert
    with pytest.raises(AuditError):
        sink.append(ACTOR, "a", payload={"bad": float("nan")})
    assert ingestion.uploads == []


# Starting up


def test_given_existing_events_when_a_new_sink_starts_then_it_continues_the_chain(
    sink, ingestion, query, clock
):
    # Arrange
    events = append_events(sink, 3)

    # Act
    restarted = make_sink(ingestion, query, clock)
    next_event = restarted.append(ACTOR, "after.restart")

    # Assert
    assert (next_event.seq, next_event.prev_hash) == (4, events[-1].hash)
    result = restarted.verify()
    assert result.valid
    assert result.events_checked == 4


@pytest.mark.parametrize("problem", ["error", "partial", "conflicting-head", "unreadable-head"])
def test_given_head_cannot_be_trusted_when_a_sink_starts_then_it_refuses_to_start(
    sink, ingestion, clock, problem
):
    # Arrange
    append_events(sink, 2)
    query = FakeLogsQueryClient(ingestion)
    if problem == "error":
        query.error = HttpResponseError(message="forbidden")
    elif problem == "partial":
        query.partial = True
    elif problem == "conflicting-head":
        query.duplicate(2)
    else:
        query.tamper(2, Hash="not-a-hash")

    # Act & Assert
    with pytest.raises(AuditError):
        make_sink(ingestion, query, clock)


# Verification


@pytest.mark.parametrize(
    ("tamper", "first_bad_seq"),
    [
        (lambda q: q.tamper(2, Action="changed"), 2),
        (lambda q: q.tamper(2, Payload={"i": 99}), 2),
        (lambda q: q.tamper(3, PrevHash="0" * 64), 3),
        (lambda q: q.duplicate(2), 2),
        (lambda q: q.tamper(2, ActorKind="robot"), 2),
        (lambda q: q.tamper(2, TimeGenerated="not a time"), 2),
    ],
    ids=["action", "payload", "link", "duplicate", "bad-actor-kind", "bad-time"],
)
def test_given_a_changed_stored_row_when_verified_then_the_first_bad_event_is_reported(
    sink, query, tamper, first_bad_seq
):
    # Arrange
    append_events(sink, 4)
    tamper(query)

    # Act
    result = sink.verify()

    # Assert
    assert not result.valid
    assert result.first_bad_seq == first_bad_seq


def test_given_a_row_removed_before_it_was_seen_when_verified_then_it_is_pending_until_the_grace_ends(
    sink, query, clock
):
    # Arrange
    # A row that is missing from the log cannot be told from a row that is merely late, so it is
    # tolerated for the grace period and reported as lost after it.
    append_events(sink, 4)
    query.remove(2)

    # Act
    within = sink.verify()
    clock.now += INGESTION_GRACE + timedelta(minutes=1)
    after = sink.verify()

    # Assert
    assert within.valid
    assert "1 event(s) pending ingestion" in within.detail
    assert (after.valid, after.first_bad_seq) == (False, 2)
    assert "not ingested" in after.detail


def test_given_newest_row_rewritten_with_a_recomputed_hash_when_verified_then_this_process_notices(
    sink, query, ingestion, clock
):
    # Arrange
    events = append_events(sink, 3)
    forged = events[2].model_copy(update={"action": "forged"})
    forged = forged.model_copy(update={"hash": event_hash(forged)})
    query.tamper(3, Action="forged", Hash=forged.hash)

    # Act
    result = sink.verify()
    after_restart = make_sink(ingestion, query, clock).verify()

    # Assert
    assert (result.valid, result.first_bad_seq) == (False, 3)
    # Known limit (see the module docstring): a restarted sink has nothing to compare with, and
    # the rewritten tail is a valid chain. Closing that needs an anchor outside the workspace.
    assert after_restart.valid


def test_given_event_that_was_visible_and_then_removed_when_verified_then_it_is_reported(
    sink, query
):
    # Arrange
    append_events(sink, 3)
    assert sink.verify().valid
    query.remove(3)

    # Act
    result = sink.verify()

    # Assert
    assert (result.valid, result.first_bad_seq) == (False, 3)


@pytest.mark.parametrize("failure", ["error", "partial"])
def test_given_workspace_cannot_be_read_when_verified_then_invalid_with_a_safe_detail(
    sink, query, failure
):
    # Arrange
    append_events(sink, 2)
    if failure == "error":
        query.error = HttpResponseError(message="SECRET-WORKSPACE-DETAIL")
    else:
        query.partial = True

    # Act
    result = sink.verify()

    # Assert
    assert not result.valid
    assert "SECRET" not in result.detail
    assert result.detail


def test_given_events_not_yet_queryable_when_verified_then_they_are_pending_not_invalid(
    sink, query
):
    # Arrange
    appended = append_events(sink, 3)
    query.lag = 2

    # Act
    lagging = sink.verify()
    visible = sink.events("CASE-1")
    query.lag = 0
    caught_up = sink.verify()

    # Assert
    assert lagging.valid
    assert lagging.events_checked == 1
    assert "2 event(s) pending ingestion" in lagging.detail
    assert visible == appended
    assert (caught_up.valid, caught_up.events_checked, caught_up.detail) == (
        True,
        3,
        "chain intact",
    )
    assert sink.events() == appended


def test_given_pending_events_when_a_persisted_row_is_changed_then_verification_still_fails(
    sink, query
):
    # Arrange
    append_events(sink, 3)
    query.lag = 1
    query.tamper(1, Action="changed")

    # Act
    result = sink.verify()

    # Assert
    assert (result.valid, result.first_bad_seq) == (False, 1)


def test_given_events_never_ingested_when_the_grace_period_passes_then_verification_fails(
    sink, query, clock
):
    # Arrange
    append_events(sink, 2)
    query.lag = 1
    assert sink.verify().valid

    # Act
    clock.now += INGESTION_GRACE + timedelta(minutes=1)
    result = sink.verify()

    # Assert
    assert (result.valid, result.first_bad_seq) == (False, 2)
    assert "not ingested" in result.detail


def test_given_a_later_event_visible_before_an_earlier_one_when_verified_then_it_is_pending_not_a_gap(
    sink, query
):
    # Arrange
    # The live service made events 2 and 3 of four visible before events 1 and 4.
    appended = append_events(sink, 4)
    query.hidden = {1, 4}

    # Act
    partial = sink.verify()
    listed = sink.events("CASE-1")
    query.hidden = set()
    complete = sink.verify()

    # Assert
    assert partial.valid, partial.detail
    assert partial.events_checked == 2
    assert "2 event(s) pending ingestion" in partial.detail
    assert listed == appended
    assert (complete.valid, complete.events_checked, complete.detail) == (True, 4, "chain intact")


def test_given_a_hole_after_a_restart_when_verified_then_it_is_tolerated_only_within_the_grace_period(
    sink, ingestion, query, clock
):
    # Arrange
    append_events(sink, 4)
    query.hidden = {2}
    restarted = make_sink(ingestion, query, clock)

    # Act
    within = restarted.verify()
    clock.now += INGESTION_GRACE + timedelta(minutes=1)
    after = restarted.verify()

    # Assert
    assert within.valid, within.detail
    assert "1 earlier event(s) not yet visible" in within.detail
    assert (after.valid, after.first_bad_seq) == (False, 3)
    assert "sequence gap" in after.detail


def test_given_the_first_event_is_missing_after_a_restart_when_verified_then_it_is_invalid(
    sink, ingestion, query, clock
):
    # Arrange
    append_events(sink, 3)
    query.hidden = {1}
    restarted = make_sink(ingestion, query, clock)

    # Act
    result = restarted.verify()

    # Assert
    assert (result.valid, result.first_bad_seq) == (False, 2)


def test_given_a_changed_row_next_to_a_hole_when_verified_then_it_is_still_invalid(
    sink, ingestion, query, clock
):
    # Arrange
    append_events(sink, 4)
    query.hidden = {2}
    query.tamper(3, Action="changed")
    restarted = make_sink(ingestion, query, clock)

    # Act
    result = restarted.verify()

    # Assert
    assert (result.valid, result.first_bad_seq) == (False, 3)
    assert "does not match its hash" in result.detail


# Reading in pages


@pytest.mark.parametrize("page_size", [2, 3, 10])
def test_given_a_duplicate_sequence_number_at_any_page_boundary_when_verified_then_invalid(
    ingestion, query, clock, page_size
):
    # Arrange
    sink = make_sink(ingestion, query, clock, page_size=page_size)
    append_events(sink, 5)
    assert sink.verify().valid
    query.duplicate(2)

    # Act
    result = sink.verify()

    # Assert
    assert not result.valid


def test_given_more_events_than_the_read_bound_when_verified_then_it_is_not_reported_valid(
    ingestion, query, clock
):
    # Arrange
    sink = make_sink(ingestion, query, clock, page_size=2, max_pages=2)
    append_events(sink, 3)

    # Act & Assert
    result = sink.verify()
    assert not result.valid
    assert "too large" in result.detail
    with pytest.raises(AuditError):
        sink.events()


# Identifiers


@pytest.mark.parametrize("case_id", ['CASE-1" or 1==1 //', "CASE-1\n", "CASE-1\\", "CASE 1"])
def test_given_hostile_case_id_when_used_then_it_is_rejected_before_any_query_or_upload(
    sink, ingestion, query, case_id
):
    # Arrange
    queries, uploads = len(query.queries), len(ingestion.uploads)

    # Act & Assert
    with pytest.raises(AuditError):
        sink.events(case_id)
    with pytest.raises(AuditError):
        sink.append(ACTOR, "a", case_id=case_id)
    assert (len(query.queries), len(ingestion.uploads)) == (queries, uploads)


def test_given_valid_case_id_when_events_are_read_then_it_is_quoted_in_the_query(sink, query):
    # Act
    sink.events("CASE-1")

    # Assert
    assert 'where CaseId == "CASE-1"' in query.queries[-1]


# Construction from a profile


def audit_profile(**azure: str | None) -> ClientProfile:
    settings = {
        "log_analytics_workspace_id": WORKSPACE_ID,
        "audit_dcr_endpoint": DCR_ENDPOINT,
        "audit_dcr_immutable_id": RULE_ID,
        "audit_dcr_stream": STREAM,
        **azure,
    }
    return ClientProfile(azure=settings)


def test_given_injected_clients_when_built_then_the_sink_uses_them_and_the_deps_clock(
    ingestion, query, clock
):
    # Act
    built = build_audit(
        audit_profile(),
        {"logs_ingestion_client": ingestion, "logs_query_client": query, "clock": clock},
    )
    event = built.append(ACTOR, "a")

    # Assert
    assert built.name == "log_analytics"
    assert event.ts == T0
    assert ingestion.uploads[0]["stream_name"] == STREAM


def test_given_no_clients_when_built_then_the_sdk_clients_get_the_endpoint_and_credential(
    monkeypatch, ingestion, query
):
    # Arrange
    seen: list[tuple[str, dict[str, Any]]] = []

    def recorder(name: str, result: Any):
        def make(**kwargs: Any) -> Any:
            seen.append((name, kwargs))
            return result

        return make

    sdk = {
        "azure.monitor.ingestion": SimpleNamespace(
            LogsIngestionClient=recorder("ingestion", ingestion)
        ),
        "azure.monitor.query": SimpleNamespace(LogsQueryClient=recorder("query", query)),
    }
    monkeypatch.setattr(audit_module, "require", lambda name: sdk[name])
    credential = FakeCredential()

    # Act
    build_audit(audit_profile(), {"credential": credential})

    # Assert
    assert seen == [
        ("ingestion", {"endpoint": DCR_ENDPOINT, "credential": credential}),
        ("query", {"credential": credential}),
    ]


@pytest.mark.parametrize(
    ("azure", "message"),
    [
        ({"audit_dcr_stream": None}, r"azure\.audit_dcr_stream"),
        ({"log_analytics_workspace_id": None}, r"azure\.log_analytics_workspace_id"),
        ({"audit_dcr_stream": "Custom-Audit"}, "Custom-<Table>_CL"),
        ({"audit_dcr_stream": f"{STREAM}\n"}, "Custom-<Table>_CL"),
        ({"audit_dcr_stream": "Custom-A_CL | take 1"}, "Custom-<Table>_CL"),
    ],
)
def test_given_bad_settings_when_built_then_configuration_error(ingestion, query, azure, message):
    # Act & Assert
    with pytest.raises(ConfigurationError, match=message):
        build_audit(
            audit_profile(**azure),
            {"logs_ingestion_client": ingestion, "logs_query_client": query},
        )


def test_given_insecure_endpoint_when_the_default_client_is_needed_then_configuration_error(
    query,
):
    # Act & Assert
    with pytest.raises(ConfigurationError, match="https"):
        build_audit(
            audit_profile(audit_dcr_endpoint="http://insecure.example"),
            {"logs_query_client": query, "credential": FakeCredential()},
        )


# The runtime built from a profile


def test_given_the_azure_platform_adapters_when_runtime_is_built_then_a_case_is_stored_decided_and_audited(
    tmp_path, dataset_root, showcase, fixed_clock
):
    # Arrange
    container = FakeCosmosContainer()
    entra = FakeEntra()
    ingestion = FakeLogsIngestionClient()
    query = FakeLogsQueryClient(ingestion)
    profile = ClientProfile(
        data={"path": dataset_root},
        adapters={"case_store": "cosmos", "identity": "entra", "audit": "log_analytics"},
        policy_packs=[REPO / "packs" / "policy" / "neutral"],
        playbook={"path": REPO / "playbooks" / "money-mule.yaml"},
        paths=PathsConfig(
            audit_log=tmp_path / "audit.jsonl", case_db=tmp_path / "cases.sqlite3", model_dir=None
        ),
        azure={
            "cosmos_endpoint": "https://finguard-test.documents.azure.com:443/",
            "cosmos_database": "finguard",
            "cosmos_container": "cases",
            "log_analytics_workspace_id": WORKSPACE_ID,
            "audit_dcr_endpoint": DCR_ENDPOINT,
            "audit_dcr_immutable_id": RULE_ID,
            "audit_dcr_stream": STREAM,
            "entra_tenant_id": TENANT_ID,
            "entra_audience": AUDIENCE,
        },
    )

    # Act
    runtime = build_runtime(
        profile,
        clock=fixed_clock,
        overrides={
            "cosmos_container": container,
            "jwks_fetcher": entra.fetcher(),
            "logs_ingestion_client": ingestion,
            "logs_query_client": query,
        },
    )
    analyst = runtime.identity.authenticate(entra.token("user"))
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)
    uploaded = len(ingestion.rows)
    query.lag = uploaded
    repeated = runtime.service.create_case(showcase["mule_alert_id"], analyst)
    query.lag = 0
    runtime.service.decide(case.case_id, analyst, DispositionAction.ESCALATE, RATIONALE)

    # Assert
    assert isinstance(runtime.repository, CosmosCaseRepository)
    assert isinstance(runtime.identity, EntraIdentityProvider)
    assert isinstance(runtime.audit, LogsAnalyticsAuditSink)
    assert analyst.kind == PrincipalKind.HUMAN
    assert repeated.case_id == case.case_id
    # The events of the first create were still pending, and the repair check saw them.
    assert len(ingestion.rows) == uploaded + 1
    stored = runtime.repository.get(case.case_id)
    assert stored.decision is not None
    assert stored.revision == container.documents[case.case_id]["case"]["revision"] == 2
    verified = runtime.service.verify_audit(analyst)
    assert (verified.valid, verified.events_checked) == (True, len(ingestion.rows))
