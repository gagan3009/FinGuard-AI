---
title: ADR 0008 Hash-chained audit log
description: Decision to record every state change and security event in an append-only log whose events are chained by SHA-256 hashes, and the limits of that guarantee
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - audit log
  - hash chain
  - tamper evidence
  - head hash anchor
---

## Status

Accepted.

## Context

Reviewers and supervisors need to see what the system did, who decided and why, and whether the record was changed afterwards. A plain log can be edited without trace. A managed immutable store is not available in the local build, so the local adapter has to detect edits by itself, and its limits have to be stated.

## Decision

The `AuditSink` port in `src/finguard/ports.py` is append-only and exposes `append`, `events` and `verify`. The local adapter `HashChainAuditSink` in `src/finguard/adapters/local/audit.py` implements it.

* Each event holds a sequence number, a timestamp, the actor and its kind, the action, the case ID, a payload and the previous event's hash. Its own hash is the SHA-256 of the canonical JSON of those fields. The first event links to a genesis hash of 64 zeros. `event_body`, `event_hash`, `verify_chain` and `GENESIS_HASH` are public, so another adapter can reuse the same chain.
* `append` writes the event to the file first, flushed with `fsync`, and adds it to the in-memory chain only after the write succeeded. A failed write raises `AuditError` (HTTP 503) and leaves no phantom event, so the in-memory head never runs ahead of what is on disk.
* Appends are serialised across threads by a lock and across processes by an exclusive lock on the file (a byte-range lock on a byte far past the data on Windows, `flock` elsewhere). Under that lock the sink first loads anything another process appended, so two writers continue one chain instead of forking it. A writer that cannot get the lock within 30 seconds raises `AuditError`.
* `verify` re-reads the persisted bytes every time, so an edit made while a sink is live is detected, not only an edit made before it started. It also compares the persisted chain with the events this process wrote, which reveals removal of newest events during the process lifetime. It walks the chain and reports the first bad event: a sequence gap or reordering, a broken previous-hash link, content that no longer matches its hash, an unreadable record or an unterminated final record.
* The sink fails closed. A damaged log (an unreadable record or a torn final line) makes `verify` report invalid and makes `append` raise `AuditError`: the system stops recording rather than extend a chain it cannot vouch for.
* `CaseService` in `src/finguard/services/cases.py` appends `case.create.requested`, `evidence.collected`, `security.untrusted_content_flagged`, `narrative.claim_removed`, `case.submitted_for_review`, `case.failed`, `case.decision`, and the integrity events `case.decision.rolled_back`, `case.create.superseded` and `case.create.not_persisted`. The decision event keeps the action, the rationale, the recommended action, whether they agree and the deciding principal's roles. A decision is audited before it is saved (ADR 0005). Creation is idempotent: retrying `create_case` after a crash adds any missing events, marked `repaired`. Reads, listings and timing events are not audited.
* The log is exposed through `GET /api/cases/{case_id}/audit` and `GET /api/audit/verify` (analyst and auditor roles), `finguard verify-audit`, the case report and the `audit_valid` field of `/health` in the dev environment and of `/api/status` for authenticated readers elsewhere.

The chain detects modification, insertion and reordering, in a live process as well as at rest. After a restart it cannot detect removal of the newest events, because the remaining prefix is still a valid chain, unless the head hash is anchored outside the log. The hash is also unkeyed: someone who can rewrite the file and recompute every later hash produces a chain that verifies. An external anchor for the head hash closes both gaps. The proof of concept does not configure one.

## Consequences

Positive:

* Edits, insertions and reordering are detectable offline, with no extra service, including edits made while the application runs.
* Several processes (for example the API server and `finguard decide`) can share one log without forking it.
* A write that fails leaves no trace in memory, and a damaged log stops further recording.
* Each case links to its events by case ID and bundle hash, and every override and security event is recorded.
* Hostile text is not copied into the log: removed claims appear as hashes.
* The audit contract tests can run against the mapped Azure adapter (Log Analytics) through the optional hook in `tests/contract/conftest.py`.

Negative:

* Truncation of the newest events after a restart and a full rewrite go undetected without an external anchor.
* The file lock is advisory between cooperating FinGuard processes. A process that writes the file without taking it is not stopped, though the result is detected by `verify`. It does not work across machines, so a shared network file system is not supported.
* Every append and every `verify` reads the log from the last known offset or in full, so verification cost grows with the log.
* Payloads carry the analyst's free-text rationale, so retention and access rules apply to the log.

## Alternatives considered

* Plain log files or a database table. Rejected: an edit leaves no trace.
* A keyed MAC or signature on each event. Not adopted yet: it needs key management that the local build does not have, and it closes the rewrite gap only if the key stays out of reach of whoever writes the file.
* A managed immutable store as the only sink. Not adopted for the local build: it needs a subscription. The Azure adapter sits behind the same port.
* Keep the chain in memory and trust it. Rejected: a live process would report a valid chain after the file was edited, and two writers would fork it.

## Verification

* `src/finguard/adapters/local/audit.py`: the chain, the write-then-memory order, the cross-process lock, persistence and `verify`.
* `src/finguard/services/cases.py`: the audited actions and their payloads.
* `tests/unit/test_audit.py`: edit detected at its event, gap, reorder, broken link, a chain that continues after reopening, a live edit, removal of the newest event from a live sink, no phantom event after a failed write, two sinks and three writer processes on one file, threads, a torn or unreadable record, and a lock timeout.
* `tests/contract/test_audit_contract.py`: the contract that every `AuditSink` meets.
* `tests/e2e/test_alert_to_decision.py`: the audit sequence from alert to decision and a valid chain.
* `tests/e2e/test_evaluation.py`: the `audit_tamper` scenario blocks every attempt, using `src/finguard/evals/red_team.py`, which modifies, reorders and removes an event.
