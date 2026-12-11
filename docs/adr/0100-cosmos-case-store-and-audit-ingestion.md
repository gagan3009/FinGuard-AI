---
title: ADR 0100 Cosmos case store and audit ingestion
description: Decisions behind the Azure case store (Cosmos DB), the Entra identity provider and the Log Analytics audit sink, and the limits that remain until they are validated against live services
author: FinGuard AI team
ms.date: 2026-12-10
ms.topic: concept
keywords:
  - Cosmos DB
  - optimistic concurrency
  - Microsoft Entra ID
  - Log Analytics
  - audit ingestion
  - hash chain
---

## Status

Accepted. The adapters are written and tested against fakes. They have not been validated against live Azure services, and this record says which assumptions that leaves open.

## Context

The local build keeps cases in SQLite, authenticates with mock tokens and chains audit events in a file. The Azure deployment needs a shared case store, real authentication and an audit log that survives the container. Each of them sits behind a port (`CaseRepository`, `IdentityProvider`, `AuditSink` in `src/finguard/ports.py`) and has to meet the same contract tests as the local adapter, including the revision rules of ADR 0005 and the hash chain of ADR 0008. No Azure subscription was available, so every decision below was made from public documentation and the installed SDK source, and the code was exercised through fakes of the services.

## Decision

**Case store.** `CosmosCaseRepository` in `src/finguard/adapters/azure/casestore.py` keeps one document per case in a Cosmos DB container partitioned by `/id`.

* The document wraps the case (`id`, `alert_id`, `status`, `created_at`, `schema_version`, `case`) so queries filter on top-level fields and never read inside the case.
* `Case.revision` is the concurrency token. A new case is created with `create_item` (409 becomes `ConflictError`). A loaded case is replaced only if the revision stored in the document equals the one it carries, and the document's etag is sent with `MatchConditions.IfNotModified`, so the service refuses a writer that slips in after the read (412 becomes `ConflictError`). Both checks are needed: the revision comparison stops a stale copy, and the etag closes the window between the read and the replace. A successful save stores revision + 1 and sets it on the passed-in case. A failed save leaves it unchanged. The etag stays out of the domain model.
* `get_by_alert` and `list` are parameterised cross-partition queries, sorted in the adapter by creation time and case ID, so no composite index is needed. A case ID that does not match a strict pattern anchored with `\Z` is never sent to the service.
* A document that fails `Case` validation, or whose wrapper fields disagree with the case, raises `CaseStoreError`. Throttling and transport errors raise `CaseStoreError` too. No SDK exception reaches the caller.

**Identity.** `EntraIdentityProvider` in `src/finguard/adapters/azure/identity.py` validates Entra access tokens with PyJWT.

* RS256 only, signature checked against the key with the token's `kid` from the tenant's JWKS. `exp` and `iat` are required, `nbf` is checked when present. `iss` must be one of the two Entra forms for the tenant, `tid` must be the tenant and `aud` must equal the configured audience exactly.
* The JWKS comes from an injected fetcher, is cached for an hour, is refetched at most once a minute, and authentication fails closed if no valid key can be had.
* Roles come from the `roles` claim (`FinGuard.Analyst`, `FinGuard.Auditor`, `FinGuard.Agent`). A token with no recognised role is refused. The principal ID is `oid`.
* The principal is `HUMAN` only for a clear delegated user token (`idtyp` absent or `user`, `scp` present, `oid` different from `sub`) without the Agent role. Everything else is `SERVICE`.
* Error messages never carry token text or claim values.

**Audit.** `LogsAnalyticsAuditSink` in `src/finguard/adapters/azure/audit.py` computes the local sink's hash chain (it reuses `event_body`, `verify_chain` and `GENESIS_HASH`) and ships each event as a row to a Log Analytics custom table through a data collection rule and the Logs Ingestion API. Reads use KQL.

* `append` is write-then-memory: the head advances only after a successful upload, and any failure raises `AuditError` and leaves the head alone. The constructor loads the head from the workspace and raises `AuditError` if it cannot, rather than start from the genesis hash.
* The application runs as one replica. Appends are serialised by a lock. A second writer would fork the chain.
* `events(case_id)` merges the events this process wrote that are not queryable yet, because ingestion takes minutes and the case service checks which events exist before it repairs an interrupted creation. `case_id` is validated against a strict pattern before it goes into a query.
* `verify()` reads the whole log in pages (about 100,000 events at most) and reports an invalid chain, never an exception and never a false valid, for any read failure or any broken, changed, duplicated or missing row. It also checks the rows against the hashes this process wrote. Events not queryable yet are reported as pending and do not invalidate a good chain, until they are overdue by an hour, when they are reported as lost.

## Consequences

Positive:

* A stale decision cannot overwrite a newer one in the shared store, and the rule holds even if another writer sneaks in between the read and the write.
* The case store, the identity provider and the audit sink meet the same contract tests as their local counterparts, and a test checks that the Azure sink produces the same chain as the local sink for the same events.
* A token that is forged, expired, for another tenant or audience, signed with an unexpected algorithm, or without a FinGuard role is refused, and an unclear token can never become a human principal that may decide a case.
* A failed upload never leaves a phantom event in memory, and a log that cannot be read is never reported as valid.

Negative:

* The audit sink supports one writer. A second replica, or a restart inside the ingestion latency window, forks the chain. The fork is detected by `verify()` but not prevented.
* Log Analytics is append-only by service design but is not write-once storage, and the hash is unkeyed. Removing the newest events after a restart, or rewriting the table with recomputed hashes, still verifies. Closing that needs the head hash anchored outside the workspace. None is configured.
* The chain relies on the payload surviving a round trip through a `dynamic` column. An integral float such as the `citation_coverage` of `1.0` in `case.submitted_for_review` may come back as `1` and break verification. This has not been tested against the service. The reader already accepts the payload as JSON text, which is the fallback.
* The case store scans for `list` and `get_by_alert`, and a case larger than the document limit cannot be saved.
* An ambiguous failure (a timeout after the service applied a write) is reported as a failure and leaves the caller to reload, in both the case store and the audit sink.
* `CaseStoreError` is a plain `FinGuardError`, so the API answers 400 for a service outage where 503 would be right. That needs a handler in `src/finguard/api/app.py`.
* Access tokens are accepted until they expire. There is no revocation check.
* None of the service behaviour was observed. The 409 and 412 mapping, the claims of a real token and the query results of a real workspace are read from documentation and SDK source.

## Alternatives considered

* Partition the case container by `/alert_id`. Rejected: the API addresses a case by its ID, so reads would need the alert ID too, and one alert can have several cases.
* Use `upsert_item` or an unconditional replace and rely on the revision alone. Rejected: the window between the read and the write would let a concurrent writer be overwritten.
* Send the etag only, without comparing the stored revision. Rejected: the adapter reads the etag fresh, so the etag protects only the short window after the read. The revision is what refuses a stale copy.
* Validate tokens with the platform's built-in authentication only. Not adopted: the platform can reject bad tokens, but the application still has to map the `roles` claim and decide whether a principal is a human, and it should not trust a header it cannot verify.
* PyJWT's own `PyJWKClient`. Not adopted: it does not give the once-a-minute refetch limit and the fail-closed rule over an injected fetcher that the tests need.
* Treat a token as `HUMAN` unless it looks like an app. Rejected: a wrongly trusted token could decide a case, so unclear means `SERVICE`.
* Azure Confidential Ledger or immutable blob storage as the audit store. Stronger against a rewrite, and a candidate for the head-hash anchor, but not adopted for the proof of concept: it adds a service, and the port stays the same if it is added later.
* Start the audit chain from the genesis hash when the workspace cannot be read. Rejected: it would silently fork a chain that exists.
* Re-read the head from the workspace before every append. Rejected: with minutes of ingestion latency the workspace would not show the newest event, so it would give the stale head and cause the fork it is meant to prevent.

## Verification

* `src/finguard/adapters/azure/casestore.py`: the revision and etag checks, the queries, the identifier pattern and the error mapping.
* `src/finguard/adapters/azure/identity.py`: token validation, the key cache and the principal kind.
* `src/finguard/adapters/azure/audit.py`: the chain, write-then-memory, the pending merge, paged verification and the fail-closed rules.
* `src/finguard/adapters/azure/testing_platform.py`: the fakes the tests use. They enforce the etag and match-condition rules, refuse any query text they do not know, and convert result columns with the real SDK classes.
* `tests/unit/test_azure_casestore.py`: the document shape, the etag sent with `IfNotModified`, a writer between the read and the replace, a stored revision that moved on, a deleted case, failures that leave the revision unchanged, malformed identifiers that never reach the service, parameter-only queries, deterministic ordering, corrupt documents that raise, and the builder.
* `tests/unit/test_azure_identity.py`: valid tokens and the human or service decision, every rejection listed above (audience, issuer, tenant, expiry, algorithm none, HS256 with the public key, wrong key, unknown role), an unknown key ID with one refetch, fetch failure failing closed, token text absent from errors and logs, and the builder and default fetcher.
* `tests/unit/test_azure_audit.py`: the same chain as the local sink, the row schema, a failed upload leaving the head alone, restart continuing the chain, a sink that refuses to start without a trustworthy head, tampered, removed, duplicated and unreadable rows, a read failure reported as invalid, pending ingestion and its grace period, paging and its bound, hostile case IDs, the builder, and a runtime built from a profile that stores, decides and audits a case.
* `tests/contract/test_case_repository_contract.py` and `tests/contract/test_audit_contract.py`: the contracts, run against these adapters through `tests/contract/azure_factories_platform.py`.
* Not covered by any test, and needing a live deployment: the behaviours listed under "What has not been verified" in the [platform adapters document](../architecture/azure-adapters-platform.md).
