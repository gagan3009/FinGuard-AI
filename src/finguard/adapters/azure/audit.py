"""AuditSink over Azure Monitor Log Analytics (Logs Ingestion API for writes, KQL for reads).

Written and tested against fakes, then exercised once against a live workspace (see "Observed on
a live workspace"). Not validated at scale, under load, or across a restart.

The sink computes the same SHA-256 hash chain as the local sink (it reuses event_body, event_hash
and GENESIS_HASH from finguard.adapters.local.audit), then ships each event as one row to a custom
table through a data collection rule. The stream is Custom-<Table>_CL and the row schema is:

    TimeGenerated (ISO 8601 string), Seq (long), Actor, ActorKind, Action, CaseId,
    Payload (dynamic: the payload object), PrevHash, Hash

Integrity rules
* append() is write-then-memory. The event is built from the in-memory head and uploaded; only
  when the upload succeeds does the head advance and the event get remembered. Any upload failure
  or partial failure raises AuditError and leaves the head where it was, so no event the log does
  not hold ever becomes the base of the next one. Appends are serialised by a lock.
* The constructor loads the head (last Seq and Hash) from the workspace. If that query fails it
  raises AuditError; the sink never starts from the genesis hash when a chain may exist.
* events(case_id) reads the workspace and merges the events this process appended that are not
  queryable yet (ingestion takes minutes), so a caller that checks which events exist (the
  case service does, to repair an interrupted creation) does not add duplicates.
* verify() re-reads every event from the workspace and walks the chain. It never reports a chain
  as valid when the persisted rows are broken or cannot be read: a query failure, a partial query
  result, an unreadable row, a duplicate sequence number, a broken link or a changed row all give
  valid=False with a short detail and, where known, the first bad sequence number. It also
  compares the rows with the hashes of the events this process wrote, and reports an event that
  was visible earlier and has disappeared.
* Late and out-of-order visibility is expected. The service makes rows of one burst visible at
  different times, so a later event can be queryable before an earlier one. Events written by
  this process stand in for rows that are not visible yet (reported as pending ingestion). A hole
  that this process cannot fill, for example after a restart, is tolerated only while the event
  before it is younger than the grace period, and is reported as not yet visible. A pending event
  or a hole older than the grace period (ingestion_grace, six hours by default) is reported as
  invalid, because an event that never arrives is lost.
* Reads are paged by sequence number (page_size rows, at most max_pages queries). A log too large
  to read within that bound is reported as not verified, never as valid. The defaults read about
  100,000 events.

Known limits
* One writer. The head is held in memory, so the application must run as a single replica
  (min = max = 1). A second writer, or a restart within the ingestion latency window (when the
  newest events are not queryable yet), reuses sequence numbers and forks the chain. verify()
  detects the fork as a duplicate sequence number; nothing here prevents it.
* An upload that fails ambiguously (for example a timeout after the service accepted the row) is
  reported as a failure and not remembered. If the row does arrive, the next event reuses its
  sequence number and verify() reports the duplicate.
* HTTP success from the ingestion API means the data was accepted for processing, not that it
  reached the table. A transformation that drops the row, or a schema mismatch, shows up only as
  an overdue pending event.
* Log Analytics is append-only by service design but is not WORM storage, and the hash is
  unkeyed. Removal of the newest events after a restart, or a rewrite of the whole table that
  recomputes every hash, still verifies as a valid prefix. Closing that gap needs the head hash
  anchored outside the workspace (the same limit as the local sink).
* Not verified against a live workspace: that datetime columns come back with their microseconds.
  Integral floats are stored as ints (1.0 becomes 1) before hashing, so the one number change a
  JSON round trip is known to risk cannot break the chain. For such payloads the hash therefore
  differs from the local sink's.

Observed on a live workspace (Central India, 2026-12-11, a workspace created the same day)
* Ingestion latency varied from about five seconds to 61 minutes. Events 1 to 3 of one burst were
  queryable 61 minutes after they were accepted. In a second run, events 2 and 3 of four became
  visible before events 1 and 4.
* The service answered every upload with HTTP 204 whether the rows were visible in the table
  seconds later or an hour later.
* The rows were stored with the exact schema above and the Entra identity, DCR, endpoint and role
  assignments worked as designed. This module has not been run across a restart, so the head
  hazard under Known limits is still open.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit

from finguard.adapters.azure._sdk import credential, require, setting
from finguard.adapters.local.audit import GENESIS_HASH, event_body, event_hash
from finguard.clock import utc_now
from finguard.config.profile import ClientProfile
from finguard.domain.canonical import canonical_json, stable_numbers
from finguard.domain.models import AuditEvent, Principal, VerificationResult
from finguard.errors import AuditError, ConfigurationError

ROW_COLUMNS = (
    "TimeGenerated",
    "Seq",
    "Actor",
    "ActorKind",
    "Action",
    "CaseId",
    "Payload",
    "PrevHash",
    "Hash",
)
PAGE_SIZE = 2000
MAX_PAGES = 50
# Observed in a new workspace: rows of one burst became queryable between seconds and 61 minutes
# after they were accepted, in an order different from the one they were sent in.
INGESTION_GRACE = timedelta(hours=6)
# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
_STREAM = re.compile(r"^Custom-([A-Za-z][A-Za-z0-9_]{0,44}_CL)\Z")
_CASE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
_HASH = re.compile(r"^[0-9a-f]{64}\Z")


@runtime_checkable
class LogsIngestion(Protocol):
    """The part of azure.monitor.ingestion LogsIngestionClient that the sink uses."""

    def upload(
        self, rule_id: str, stream_name: str, logs: list[dict[str, Any]], **kwargs: Any
    ) -> None: ...


@runtime_checkable
class LogsQuery(Protocol):
    """The part of azure.monitor.query LogsQueryClient that the sink uses."""

    def query_workspace(self, workspace_id: str, query: str, **kwargs: Any) -> Any: ...


def _kql_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def head_query(table: str) -> str:
    """The row(s) holding the highest sequence number."""
    return (
        f"let head = toscalar({table} | summarize max(Seq)); "
        f"{table} | where Seq == head | project Seq, Hash"
    )


def rows_query(table: str, start: int, limit: int, case_id: str | None) -> str:
    """One page of events from sequence number start, optionally for one case."""
    case = f" | where CaseId == {_kql_string(case_id)}" if case_id is not None else ""
    return (
        f"{table} | where Seq >= {int(start)}{case} | order by Seq asc, TimeGenerated asc "
        f"| project {', '.join(ROW_COLUMNS)} | take {int(limit)}"
    )


class UnreadableRecordError(AuditError):
    """A persisted audit row could not be read. checked rows were fine before it."""

    def __init__(self, message: str, *, checked: int, seq: int | None) -> None:
        super().__init__(message)
        self.checked = checked
        self.seq = seq


def _detail(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    return type(exc).__name__ + (f", HTTP {status}" if isinstance(status, int) and status else "")


def _rows(result: Any) -> list[dict[str, Any]]:
    if getattr(result, "status", None) != "Success":
        raise AuditError("Log Analytics returned a partial or failed query result")
    tables = getattr(result, "tables", None)
    if not tables:
        return []
    table = tables[0]
    columns = list(table.columns)
    return [dict(zip(columns, list(row), strict=True)) for row in table.rows]


def _event(row: Mapping[str, Any]) -> AuditEvent:
    seq = row["Seq"]
    if isinstance(seq, bool) or not isinstance(seq, int):
        raise ValueError("Seq is not an integer")
    ts = row["TimeGenerated"]
    if isinstance(ts, str):
        ts = datetime.fromisoformat(ts)
    payload = row["Payload"]
    if isinstance(payload, str):
        payload = json.loads(payload) if payload else {}
    return AuditEvent(
        seq=seq,
        ts=ts,
        actor=row["Actor"],
        actor_kind=row["ActorKind"],
        action=row["Action"],
        case_id=row["CaseId"] or None,
        payload={} if payload is None else payload,
        prev_hash=row["PrevHash"],
        hash=row["Hash"],
    )


def _invalid(checked: int, seq: int | None, detail: str) -> VerificationResult:
    return VerificationResult(valid=False, events_checked=checked, first_bad_seq=seq, detail=detail)


def _chain_failure(
    events: list[AuditEvent], now: datetime, grace: timedelta
) -> tuple[VerificationResult | None, int]:
    """Check a chain that may have holes for events the service has not made visible yet.

    events are sorted by sequence number with no duplicates. A hole is tolerated only when the
    event before it was written within the grace period, because then the missing event was
    written within it too. The link across a tolerated hole cannot be checked and is checked when
    the missing event arrives. Returns the first failure, if any, and the number of events in
    flight.
    """
    previous: AuditEvent | None = None
    in_flight = 0
    for index, event in enumerate(events, start=1):
        expected = previous.seq + 1 if previous else 1
        if event.seq < expected:
            return _invalid(index, event.seq, "sequence gap or reordering"), 0
        if event.seq > expected:
            if previous is None or now - previous.ts > grace:
                return _invalid(index, event.seq, "sequence gap or reordering"), 0
            in_flight += event.seq - expected
        elif event.prev_hash != (previous.hash if previous else GENESIS_HASH):
            return _invalid(index, event.seq, "previous-hash link is broken"), 0
        if event_hash(event) != event.hash:
            return _invalid(index, event.seq, "event content does not match its hash"), 0
        previous = event
    return None, in_flight


class LogsAnalyticsAuditSink:
    """Hash-chained audit log persisted in a Log Analytics custom table."""

    name = "log_analytics"

    def __init__(
        self,
        ingestion: LogsIngestion,
        query: LogsQuery,
        *,
        workspace_id: str,
        rule_id: str,
        stream_name: str,
        clock: Callable[[], datetime] = utc_now,
        page_size: int = PAGE_SIZE,
        max_pages: int = MAX_PAGES,
        ingestion_grace: timedelta = INGESTION_GRACE,
    ) -> None:
        match = _STREAM.match(stream_name)
        if match is None:
            raise ConfigurationError("azure.audit_dcr_stream must look like Custom-<Table>_CL")
        if page_size < 2 or max_pages < 1:
            raise ConfigurationError("The audit page size must be at least 2 and max_pages 1")
        self._ingestion = ingestion
        self._query = query
        self._workspace_id = workspace_id
        self._rule_id = rule_id
        self._stream = stream_name
        self._table = match.group(1)
        self._clock = clock
        self._page_size = page_size
        self._max_pages = max_pages
        self._grace = ingestion_grace
        self._lock = threading.RLock()
        self._written: dict[int, str] = {}
        self._pending: dict[int, AuditEvent] = {}
        self._head_seq, self._head_hash = self._load_head()

    def append(
        self,
        actor: Principal,
        action: str,
        *,
        case_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> AuditEvent:
        case_id = case_id or None
        if case_id is not None and not _CASE_ID.match(case_id):
            raise AuditError("The case id is not valid for the audit log")
        with self._lock:
            try:
                stable = stable_numbers(json.loads(canonical_json(payload or {})))
                body = event_body(
                    self._head_seq + 1,
                    self._now(),
                    actor.principal_id,
                    actor.kind.value,
                    action,
                    case_id,
                    stable,
                    self._head_hash,
                )
            except (TypeError, ValueError) as exc:
                raise AuditError("The audit payload cannot be serialised") from exc
            draft = AuditEvent(**body, hash="")
            event = draft.model_copy(update={"hash": event_hash(draft)})
            self._upload(event)
            self._head_seq, self._head_hash = event.seq, event.hash
            self._written[event.seq] = event.hash
            self._pending[event.seq] = event
            return event

    def events(self, case_id: str | None = None) -> list[AuditEvent]:
        if case_id is not None and not _CASE_ID.match(case_id):
            raise AuditError("The case id is not valid for the audit log")
        persisted = self._read(case_id)
        with self._lock:
            self._forget_ingested(persisted)
            seen = {event.seq for event in persisted}
            pending = [
                event
                for event in self._pending.values()
                if event.seq not in seen and (case_id is None or event.case_id == case_id)
            ]
        return sorted([*persisted, *pending], key=lambda event: event.seq)

    def head_hash(self) -> str:
        with self._lock:
            return self._head_hash

    def verify(self) -> VerificationResult:
        with self._lock:
            written = dict(self._written)
            pending = dict(self._pending)
        try:
            persisted = self._read(None)
        except UnreadableRecordError as exc:
            return _invalid(exc.checked, exc.seq, str(exc))
        except AuditError as exc:
            return _invalid(0, None, str(exc))
        by_seq: dict[int, AuditEvent] = {}
        for event in persisted:
            if event.seq in by_seq:
                return _invalid(len(persisted), event.seq, "sequence gap or reordering")
            by_seq[event.seq] = event
        now = self._now()
        # Events this process holds stand in for rows the service has not made visible yet, so a
        # later event that became visible first does not look like a hole.
        merged = {**pending, **by_seq}
        failure, in_flight = _chain_failure([merged[s] for s in sorted(merged)], now, self._grace)
        if failure is not None:
            return failure
        for seq, digest in sorted(written.items()):
            stored = by_seq.get(seq)
            if stored is not None and stored.hash != digest:
                return _invalid(
                    len(persisted), seq, "persisted event differs from the one this process wrote"
                )
            if stored is None and seq not in pending:
                return _invalid(
                    len(persisted), seq, "an event that was visible earlier is no longer in the log"
                )
        missing = [event for seq, event in sorted(pending.items()) if seq not in by_seq]
        overdue = [event for event in missing if now - event.ts > self._grace]
        if overdue:
            return _invalid(
                len(persisted),
                overdue[0].seq,
                f"{len(overdue)} event(s) were not ingested within {self._grace}",
            )
        with self._lock:
            self._forget_ingested(persisted)
        detail = "chain intact"
        if missing:
            detail += f"; {len(missing)} event(s) pending ingestion"
        if in_flight:
            detail += f"; {in_flight} earlier event(s) not yet visible"
        return VerificationResult(
            valid=True,
            events_checked=len(persisted),
            head_hash=persisted[-1].hash if persisted else GENESIS_HASH,
            detail=detail,
        )

    def _now(self) -> datetime:
        ts = self._clock()
        return ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)

    def _forget_ingested(self, persisted: list[AuditEvent]) -> None:
        for event in persisted:
            held = self._pending.get(event.seq)
            if held is not None and held.hash == event.hash:
                del self._pending[event.seq]

    def _upload(self, event: AuditEvent) -> None:
        row = {
            "TimeGenerated": event.ts.isoformat(),
            "Seq": event.seq,
            "Actor": event.actor,
            "ActorKind": event.actor_kind.value,
            "Action": event.action,
            "CaseId": event.case_id or "",
            "Payload": event.payload,
            "PrevHash": event.prev_hash,
            "Hash": event.hash,
        }
        rejected: list[Any] = []
        try:
            self._ingestion.upload(
                rule_id=self._rule_id,
                stream_name=self._stream,
                logs=[row],
                on_error=rejected.append,
            )
        except Exception as exc:
            raise AuditError(
                f"The audit event could not be sent to Log Analytics ({_detail(exc)})"
            ) from exc
        if rejected:
            raise AuditError("Log Analytics rejected the audit event")

    def _run(self, query: str) -> list[dict[str, Any]]:
        try:
            result = self._query.query_workspace(
                workspace_id=self._workspace_id, query=query, timespan=None
            )
            return _rows(result)
        except AuditError:
            raise
        except Exception as exc:
            raise AuditError(
                f"The audit log could not be read from Log Analytics ({_detail(exc)})"
            ) from exc

    def _load_head(self) -> tuple[int, str]:
        rows = self._run(head_query(self._table))
        if not rows:
            return 0, GENESIS_HASH
        if len(rows) != 1:
            raise AuditError("The audit log holds conflicting events at its head")
        seq, digest = rows[0].get("Seq"), rows[0].get("Hash")
        if (
            isinstance(seq, bool)
            or not isinstance(seq, int)
            or seq < 1
            or not isinstance(digest, str)
            or not _HASH.match(digest)
        ):
            raise AuditError("The head of the audit log could not be read")
        return seq, digest

    def _read(self, case_id: str | None) -> list[AuditEvent]:
        events: list[AuditEvent] = []
        start = 1
        for _ in range(self._max_pages):
            rows = self._run(rows_query(self._table, start, self._page_size, case_id))
            page = [self._parse(row, len(events) + index) for index, row in enumerate(rows)]
            if len(rows) < self._page_size:
                return events + page
            # The last sequence number may continue on the next page (duplicates), so it is
            # read again from there.
            last = page[-1].seq
            complete = [event for event in page if event.seq != last]
            if not complete:
                raise AuditError("Too many audit records share one sequence number")
            events.extend(complete)
            start = last
        raise AuditError(
            f"The audit log is too large to read in full ({self._max_pages} pages of "
            f"{self._page_size} rows)"
        )

    @staticmethod
    def _parse(row: Mapping[str, Any], position: int) -> AuditEvent:
        try:
            return _event(row)
        except (KeyError, TypeError, ValueError):
            seq = row.get("Seq")
            raise UnreadableRecordError(
                f"An audit record could not be read after {position} readable record(s)",
                checked=position,
                seq=seq if isinstance(seq, int) and not isinstance(seq, bool) else position + 1,
            ) from None


def _https_endpoint(endpoint: str) -> str:
    parts = urlsplit(endpoint)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ConfigurationError(
            "azure.audit_dcr_endpoint must be an https URL without embedded credentials"
        )
    return endpoint


def build_audit(profile: ClientProfile, deps: Mapping[str, Any]) -> LogsAnalyticsAuditSink:
    """Build the sink, using injected logs_ingestion_client and logs_query_client when present."""
    azure = profile.azure
    workspace_id = setting(azure.log_analytics_workspace_id, "log_analytics_workspace_id")
    endpoint = setting(azure.audit_dcr_endpoint, "audit_dcr_endpoint")
    rule_id = setting(azure.audit_dcr_immutable_id, "audit_dcr_immutable_id")
    stream = setting(azure.audit_dcr_stream, "audit_dcr_stream")
    ingestion = deps.get("logs_ingestion_client")
    query = deps.get("logs_query_client")
    if ingestion is None or query is None:
        token_credential = credential(deps)
        if ingestion is None:
            ingestion = require("azure.monitor.ingestion").LogsIngestionClient(
                endpoint=_https_endpoint(endpoint), credential=token_credential
            )
        if query is None:
            query = require("azure.monitor.query").LogsQueryClient(credential=token_credential)
    return LogsAnalyticsAuditSink(
        ingestion,
        query,
        workspace_id=workspace_id,
        rule_id=rule_id,
        stream_name=stream,
        clock=deps.get("clock") or utc_now,
    )
