"""Tamper-evident audit log: append-only events chained by SHA-256 hashes.

Integrity rules of the file-backed sink
* append() writes the event durably first and adds it to the in-memory chain only after the
  write succeeded, so a failed write leaves no phantom event.
* Appends are serialised across threads (a lock) and across processes (an exclusive lock on the
  log file). Under that lock the sink first loads anything another process appended, so two
  writers continue one chain instead of forking it.
* verify() re-reads the persisted bytes, so a change made to the file while the process runs is
  detected. It also compares the persisted chain with the events this process wrote, which
  reveals removal of the newest events during the process lifetime.
* A record that cannot be read makes verify() report the log as invalid and makes append()
  refuse, so the system stops recording rather than extending a damaged chain.

The chain cannot detect removal of the newest events after a restart, because the remaining
prefix is still a valid chain, unless the head hash is anchored outside the log. The hash is
also unkeyed, so someone who can rewrite the whole file can recompute every later hash.
"""

from __future__ import annotations

import errno
import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

from finguard.clock import utc_now
from finguard.domain.canonical import canonical_json, sha256_hex
from finguard.domain.models import AuditEvent, Principal, VerificationResult
from finguard.errors import AuditError

GENESIS_HASH = "0" * 64
LOCK_OFFSET = 1 << 40
LOCK_TIMEOUT_SECONDS = 30.0
LOCK_POLL_SECONDS = 0.01
CONTENDED = frozenset({errno.EACCES, errno.EAGAIN, errno.EDEADLK})


def event_body(
    seq: int,
    ts: datetime,
    actor: str,
    actor_kind: str,
    action: str,
    case_id: str | None,
    payload: dict[str, Any],
    prev_hash: str,
) -> dict[str, Any]:
    """The canonical content of an event, which is what its hash covers."""
    return {
        "seq": seq,
        "ts": ts.isoformat(),
        "actor": actor,
        "actor_kind": actor_kind,
        "action": action,
        "case_id": case_id,
        "payload": json.loads(canonical_json(payload)),
        "prev_hash": prev_hash,
    }


_body = event_body


def event_hash(event: AuditEvent) -> str:
    return sha256_hex(
        event_body(
            event.seq,
            event.ts,
            event.actor,
            event.actor_kind.value,
            event.action,
            event.case_id,
            event.payload,
            event.prev_hash,
        )
    )


def verify_chain(events: list[AuditEvent]) -> VerificationResult:
    """Walk a chain and report the first bad event."""
    prev = GENESIS_HASH
    for index, event in enumerate(events, start=1):
        if event.seq != index:
            return _bad(index, event.seq, "sequence gap or reordering")
        if event.prev_hash != prev:
            return _bad(index, event.seq, "previous-hash link is broken")
        if event_hash(event) != event.hash:
            return _bad(index, event.seq, "event content does not match its hash")
        prev = event.hash
    return VerificationResult(
        valid=True, events_checked=len(events), head_hash=prev, detail="chain intact"
    )


def _bad(checked: int, seq: int, detail: str) -> VerificationResult:
    return VerificationResult(valid=False, events_checked=checked, first_bad_seq=seq, detail=detail)


def _parse(data: bytes) -> tuple[list[AuditEvent], int, str | None]:
    """Parse complete lines. Returns the events, the bytes consumed and a problem, if any."""
    end = data.rfind(b"\n") + 1
    events: list[AuditEvent] = []
    consumed = 0
    for raw in data[:end].splitlines(keepends=True):
        if raw.strip():
            try:
                events.append(AuditEvent.model_validate_json(raw))
            except ValueError:
                return events, consumed, f"unreadable record after event {len(events)}"
        consumed += len(raw)
    return events, consumed, None


@contextmanager
def _exclusive(handle: BinaryIO, timeout: float = LOCK_TIMEOUT_SECONDS) -> Iterator[None]:
    """An exclusive cross-process lock on the log. The locked byte lies far beyond the data, so
    readers of the real content are never blocked. Waits for other writers up to the timeout."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            _try_lock(handle)
            break
        except OSError as exc:
            if exc.errno not in CONTENDED or time.monotonic() >= deadline:
                raise AuditError("The audit log is locked by another writer") from exc
            time.sleep(LOCK_POLL_SECONDS)
    try:
        handle.seek(0)
        yield
    finally:
        _unlock(handle)


def _try_lock(handle: BinaryIO) -> None:
    """Take the lock without waiting. Raises OSError while another writer holds it."""
    if os.name == "nt":
        import msvcrt

        handle.seek(LOCK_OFFSET)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle: BinaryIO) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(LOCK_OFFSET)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class HashChainAuditSink:
    """Append-only hash chain, optionally persisted as JSON lines."""

    name = "local-hashchain"

    def __init__(
        self, path: Path | None = None, *, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._events: list[AuditEvent] = []
        self._offset = 0
        self._problem: str | None = None
        if path is not None and path.exists():
            with self._lock:
                self._load_new(path.read_bytes()[self._offset :])

    def _load_new(self, data: bytes) -> None:
        events, consumed, problem = _parse(data)
        self._events.extend(events)
        self._offset += consumed
        self._problem = problem

    def _refresh(self) -> None:
        """Load records that another writer appended since the last read."""
        if self._path is None or not self._path.exists() or self._problem:
            return
        with self._path.open("rb") as handle:
            handle.seek(self._offset)
            self._load_new(handle.read())

    def _write_line(self, handle: BinaryIO, line: bytes) -> None:
        handle.seek(0, os.SEEK_END)
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())

    def append(
        self,
        actor: Principal,
        action: str,
        *,
        case_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> AuditEvent:
        with self._lock:
            if self._path is None:
                return self._chain(actor, action, case_id, payload)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a+b") as handle, _exclusive(handle):
                handle.seek(self._offset)
                self._load_new(handle.read())
                size = handle.seek(0, os.SEEK_END)
                if self._problem or size != self._offset:
                    raise AuditError("The audit log is damaged; no further events are recorded")
                event = self._chain(actor, action, case_id, payload, remember=False)
                line = (event.model_dump_json() + "\n").encode("utf-8")
                try:
                    self._write_line(handle, line)
                except OSError as exc:
                    raise AuditError("The audit event could not be written") from exc
                self._events.append(event)
                self._offset += len(line)
                return event

    def _chain(
        self,
        actor: Principal,
        action: str,
        case_id: str | None,
        payload: dict[str, Any] | None,
        *,
        remember: bool = True,
    ) -> AuditEvent:
        prev = self._events[-1].hash if self._events else GENESIS_HASH
        body = event_body(
            len(self._events) + 1,
            self._clock(),
            actor.principal_id,
            actor.kind.value,
            action,
            case_id,
            payload or {},
            prev,
        )
        event = AuditEvent(**body, hash=sha256_hex(body))
        if remember:
            self._events.append(event)
        return event

    def events(self, case_id: str | None = None) -> list[AuditEvent]:
        with self._lock:
            self._refresh()
            return [e for e in self._events if case_id is None or e.case_id == case_id]

    def head_hash(self) -> str:
        with self._lock:
            self._refresh()
            return self._events[-1].hash if self._events else GENESIS_HASH

    def verify(self) -> VerificationResult:
        with self._lock:
            if self._path is None:
                return verify_chain(self._events)
            if self._path.exists():
                with self._path.open("rb") as handle, _exclusive(handle):
                    data = handle.read()
            else:
                data = b""
            persisted, consumed, problem = _parse(data)
            if problem:
                return _bad(len(persisted), len(persisted) + 1, problem)
            if consumed != len(data):
                return _bad(len(persisted), len(persisted) + 1, "unterminated final record")
            result = verify_chain(persisted)
            if not result.valid:
                return result
            known = self._events
            if len(persisted) < len(known) or any(
                p.hash != k.hash for p, k in zip(persisted, known, strict=False)
            ):
                return _bad(
                    len(persisted),
                    len(persisted) + 1,
                    "persisted log differs from the events this process wrote",
                )
            return result
