"""Ports: the contracts that every adapter (local or Azure) must satisfy.

Contract tests in tests/contract run against each adapter so an Azure adapter is only
accepted when it behaves like the local reference implementation.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from finguard.domain.models import (
    Account,
    Alert,
    AlertStatus,
    AuditEvent,
    Beneficiary,
    Case,
    CaseStatus,
    Customer,
    Device,
    DeviceLink,
    GraphFinding,
    GraphView,
    InvestigationResult,
    NarrativeDraft,
    NarrativeRequest,
    PolicyPassage,
    Principal,
    SignalResult,
    Transaction,
    VerificationResult,
)


@runtime_checkable
class SourceConnector(Protocol):
    """Read-only access to operational data (transactions, customers, devices, alerts)."""

    name: str
    as_of: datetime

    def list_alerts(self, status: AlertStatus | None = None) -> list[Alert]: ...

    def get_alert(self, alert_id: str) -> Alert: ...

    def get_account(self, account_id: str) -> Account: ...

    def get_customer(self, customer_id: str) -> Customer: ...

    def get_transactions(
        self,
        account_id: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Transaction]: ...

    def get_device_links(self, account_id: str) -> list[DeviceLink]: ...

    def get_device(self, device_id: str) -> Device: ...

    def get_accounts_for_device(self, device_id: str) -> list[DeviceLink]: ...

    def get_beneficiary(self, beneficiary_id: str) -> Beneficiary: ...

    def get_counterparty_payers(self, counterparty_id: str) -> list[str]: ...


@runtime_checkable
class SignalService(Protocol):
    """Validated rules and ML models that produce risk indicators with reason codes."""

    name: str

    def score_account(self, account_id: str, as_of: datetime) -> list[SignalResult]: ...


@runtime_checkable
class GraphProvider(Protocol):
    """Named, read-only relationship queries. No free-form query is exposed to agents."""

    name: str

    def neighborhood(self, account_id: str, hops: int = 2, max_nodes: int = 60) -> GraphView: ...

    def shared_attributes(self, account_id: str) -> list[GraphFinding]: ...

    def fund_flows(self, account_id: str, max_hops: int = 3) -> GraphFinding: ...

    def community(self, account_id: str) -> list[GraphFinding]: ...


@runtime_checkable
class KnowledgeIndex(Protocol):
    """Policy and typology knowledge with stable, citable passage identifiers."""

    name: str

    def search(
        self,
        query: str,
        *,
        k: int = 5,
        doc_types: Sequence[str] | None = None,
        doc_ids: Sequence[str] | None = None,
    ) -> list[PolicyPassage]: ...

    def get_passage(self, passage_id: str) -> PolicyPassage: ...

    def list_doc_ids(self) -> list[str]: ...


@runtime_checkable
class ModelProvider(Protocol):
    """Composes a case narrative from evidence. It never produces risk scores."""

    name: str
    model: str | None

    def compose_narrative(self, request: NarrativeRequest) -> NarrativeDraft: ...


@runtime_checkable
class PlaybookRunner(Protocol):
    """Executes an approved playbook for one alert and returns the unverified result."""

    name: str

    def run(self, alert: Alert, principal: Principal, case_id: str) -> InvestigationResult: ...


@runtime_checkable
class CaseRepository(Protocol):
    """Persistence for cases, with optimistic concurrency.

    save() uses Case.revision as the concurrency token. A case that has never been saved has
    revision 0 and is created only if no case with that id exists. A case loaded from the
    repository has the stored revision and replaces the stored case only if that revision is still
    current. Otherwise save() raises ConflictError, so a stale copy can never overwrite a newer
    decision. A successful save stores revision + 1 and sets it on the case that was passed in.
    """

    def save(self, case: Case) -> None: ...

    def get(self, case_id: str) -> Case: ...

    def get_by_alert(self, alert_id: str) -> Case | None: ...

    def list(self, *, status: CaseStatus | None = None) -> list[Case]: ...


@runtime_checkable
class IdentityProvider(Protocol):
    """Authenticates a bearer token into a principal with roles."""

    name: str

    def authenticate(self, token: str) -> Principal: ...


@runtime_checkable
class AuditSink(Protocol):
    """Append-only, tamper-evident audit log."""

    name: str

    def append(
        self,
        actor: Principal,
        action: str,
        *,
        case_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> AuditEvent: ...

    def events(self, case_id: str | None = None) -> list[AuditEvent]: ...

    def verify(self) -> VerificationResult: ...


@runtime_checkable
class Telemetry(Protocol):
    """Tracing and metrics."""

    name: str

    def span(self, name: str, **attributes: Any) -> AbstractContextManager[Any]: ...

    def record_metric(self, name: str, value: float, **attributes: Any) -> None: ...
