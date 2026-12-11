---
title: Azure platform adapters
description: The three Azure adapters for state and control (Cosmos DB case store, Microsoft Entra identity and Log Analytics audit sink), their settings, the roles they need, how they fail, and what has and has not been verified
author: FinGuard AI team
ms.date: 2026-12-10
ms.topic: reference
keywords:
  - Azure
  - Cosmos DB
  - Microsoft Entra ID
  - Log Analytics
  - audit
  - adapters
---

## Status

Written and tested against fakes, then run once against a live deployment on 2026-12-11. The first deployment validated the Entra identity adapter, the Cosmos case store and the Log Analytics audit round trip, and it found defects that the fakes had hidden (see the sections below and the [deployment guide](../deployment/azure-deployment.md#what-the-first-deployment-found)). It has not been run under load or across a restart. Statements in this document about services that the deployment did not exercise come from public documentation or from the installed SDK source (azure-cosmos 4.17.1, azure-monitor-ingestion 1.1.0, azure-monitor-query 2.0.0, PyJWT 2.15.1). The section [What has and has not been verified](#what-has-and-has-not-been-verified) lists both groups.

| Port             | Profile kind    | Azure service                         | Module        | Settings it requires (`azure:` in the profile)                                                    |
|------------------|-----------------|---------------------------------------|---------------|---------------------------------------------------------------------------------------------------|
| `CaseRepository` | `cosmos`        | Azure Cosmos DB for NoSQL             | `casestore.py` | `cosmos_endpoint`, `cosmos_database`, `cosmos_container`                                          |
| `IdentityProvider` | `entra`       | Microsoft Entra ID (token validation) | `identity.py` | `entra_tenant_id`, `entra_audience`                                                               |
| `AuditSink`      | `log_analytics` | Azure Monitor Log Analytics           | `audit.py`    | `log_analytics_workspace_id`, `audit_dcr_endpoint`, `audit_dcr_immutable_id`, `audit_dcr_stream` |

The modules are in `src/finguard/adapters/azure/`. Each setting can also come from an environment variable named `FINGUARD_AZURE_<SETTING>` in upper case (for example `FINGUARD_AZURE_COSMOS_ENDPOINT`), and `AZURE_REQUIRED` in `src/finguard/config/profile.py` refuses a profile that selects an adapter without its settings. These adapters follow the conventions in [Azure data-plane adapters](azure-adapters-data.md): one `build_*` function per adapter that takes the profile and a `deps` mapping, injected clients for tests, Entra ID credentials only (`DefaultAzureCredential`, which uses the managed identity in Azure), `https` endpoints only, optional SDKs that fail with an install hint, and error messages that carry an exception type or an HTTP status and never a response body or a token.

The test doubles are in `src/finguard/adapters/azure/testing_platform.py`: an in-memory Cosmos container, a token and key-set generator, and fake ingestion and query clients. They are used by the unit tests and registered with the shared contract tests in `tests/contract/azure_factories_platform.py`, so the Cosmos case store and the Log Analytics sink must pass the same tests as the SQLite store and the local audit sink.

## Case store: Cosmos DB

`CosmosCaseRepository` stores each case as one document in a container whose partition key is `/id`. Reading or writing one case is a point operation. The document wraps the case with the fields the queries filter on:

```json
{"id": "CASE-1A2B3C4D", "alert_id": "...", "status": "pending_review",
 "created_at": "2026-03-31T12:00:00.000000Z", "schema_version": "1.0.0",
 "case": { "...the Case as JSON, including its revision..." }}
```

* **Optimistic concurrency follows the port.** A case that was never saved (revision 0) is created with `create_item`; an existing id answers HTTP 409 and the adapter raises `ConflictError`. A loaded case replaces the stored one only if the stored revision equals the revision it carries. That is enforced twice. The adapter reads the document and compares the revision inside it, which refuses a stale copy. It then sends the document's etag with `MatchConditions.IfNotModified`, which makes the service refuse (HTTP 412) a writer that slipped in between the read and the replace. Both refusals, and a document deleted in between (HTTP 404), raise `ConflictError`. A successful save stores revision + 1 and sets it on the case that was passed in. A failed save leaves that revision unchanged. The etag is read fresh for each replace and never put on the domain model.
* **Queries are parameterised.** `get_by_alert` and `list` are cross-partition queries (`enable_cross_partition_query=True`) with fixed SQL text and `@alert_id` or `@status` parameters. No caller text is put in a query string. Ordering is done in the adapter, by creation time and then case ID, so no composite index is needed and the result is the same however the service returns the rows. `get_by_alert` returns the latest case.
* **Identifiers are checked before use.** A case ID must match `^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z`. `get` answers `NotFoundError` for any other value without calling the service, and `save` refuses it.
* **A document that cannot be trusted raises.** A stored document that does not validate as a `Case`, whose wrapper fields (`id`, `alert_id`, `status`) disagree with the case, or whose revision is below 1 raises `CaseStoreError`. `list` and `get_by_alert` do not skip it, so a corrupt case is never silently missing from a list.
* **Failures are typed.** Throttling (HTTP 429), service errors and transport errors raise `CaseStoreError`, a `FinGuardError` whose message holds the exception type and the HTTP status only. The SDK retries throttled requests itself before the error reaches the adapter.

The adapter does not create the database or the container. Create the container with partition key `/id` and leave the default indexing policy in place.

## Identity: Microsoft Entra ID

`EntraIdentityProvider` validates a bearer access token and turns it into a `Principal`. It raises `AuthenticationError` (HTTP 401 in the API) for any failure, with a message that names the category (expired, audience not accepted, no FinGuard role and so on) and never contains token text or claim values.

| Check              | Rule                                                                                                                                                                  |
|--------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Algorithm          | RS256 only. A token that declares another algorithm (none, HS256 and the rest) is refused before a key is looked up.                                                  |
| Signature          | Verified with the key whose `kid` matches the token header, from the tenant's JWKS. RSA keys under 2048 bits are refused.                                              |
| Time               | `exp` and `iat` are required, `nbf` is checked if present, with 60 seconds of leeway.                                                                                 |
| Issuer and tenant  | `iss` must be `https://login.microsoftonline.com/<tenant>/v2.0` or `https://sts.windows.net/<tenant>/`, and `tid` must be the tenant.                                  |
| Audience           | `aud` must be a string equal to `azure.entra_audience`. A list of audiences is refused.                                                                               |
| Roles              | The `roles` claim. `FinGuard.Analyst`, `FinGuard.Auditor` and `FinGuard.Agent` map to `analyst`, `auditor` and `agent`. Other values are ignored. No recognised role means the token is refused. |
| Principal id       | The `oid` claim, never `sub` alone. The display name is `name`, then `preferred_username`, then the id.                                                                |
| Principal kind     | `HUMAN` only when `idtyp` is absent or `user`, a `scp` claim is present and `oid` differs from `sub`. Everything else is `SERVICE`. A token with the Agent role is always `SERVICE`. |

Unclear means `SERVICE`, never `HUMAN`: the human decision gate (ADR 0005) accepts only a human analyst, so a mis-classified token can lose access but cannot gain the right to decide. App-only tokens have no `scp` and `oid` equals `sub`.

**The signing keys.** `jwks_fetcher` is a callable that returns the JWKS document. The default fetches `https://login.microsoftonline.com/<tenant>/discovery/v2.0/keys` with a 5 second timeout and without following redirects, and refuses an answer over 256 KB. Keys are cached for one hour. A token with an unknown `kid` triggers a refetch, and the provider fetches at most once a minute whatever the cause, so a flood of forged tokens cannot hammer the endpoint. If the fetch fails and no cached key is still inside its lifetime, authentication fails closed. A fetch that returns no usable key is treated as a failure and does not replace the cache.

`azure.entra_tenant_id` must be the tenant GUID. `azure.entra_audience` must equal the `aud` claim your tokens carry: for tokens from the v2.0 endpoint that is the client ID of the API's app registration (set `accessTokenAcceptedVersion` to 2 in its manifest), and for v1 tokens it is the application ID URI.

## Audit: Log Analytics

`LogsAnalyticsAuditSink` computes the same SHA-256 hash chain as the local sink. It reuses `event_body`, `GENESIS_HASH` and `verify_chain` from `adapters/local/audit.py`, and a test confirms that the same events produce identical events, hashes included, and the same verification result as the local sink. Each event is sent as one row through the Logs Ingestion API (a data collection endpoint and a data collection rule) to a custom table. Reads use KQL through the Log Analytics query API.

The row schema for the stream `Custom-FinGuardAudit_CL` (the table is `FinGuardAudit_CL`):

| Column          | Type     | Content                                      |
|-----------------|----------|----------------------------------------------|
| `TimeGenerated` | datetime | The event time as an ISO 8601 string, in UTC |
| `Seq`           | long     | The sequence number, starting at 1           |
| `Actor`         | string   | The principal ID                             |
| `ActorKind`     | string   | `human` or `service`                         |
| `Action`        | string   | The audited action                           |
| `CaseId`        | string   | The case ID, empty when the event has none   |
| `Payload`       | dynamic  | The payload object                           |
| `PrevHash`      | string   | The hash of the previous event               |
| `Hash`          | string   | The hash of this event                       |

The table and the data collection rule are not created by the adapter. The stream name must match `Custom-<Table>_CL`, and the table name used in queries is taken from it.

**Writing.**

* **Write, then remember.** `append` builds the event from the in-memory head and uploads it. Only when the upload succeeded does the head advance. Any upload failure, or a chunk the SDK reports as failed (`on_error`), raises `AuditError` (HTTP 503), and the head stays where it was, so no event the log does not hold becomes the base of the next one. Appends are serialised by a lock.
* **Starting up.** The constructor reads the head (last sequence number and hash) from the workspace. If that query fails, returns a partial result, or finds conflicting rows at the head, it raises `AuditError`. It never starts from the genesis hash when a chain may exist. An empty table starts a new chain.
* **One writer.** The head is kept in memory, so the container app must run as a single replica (minimum and maximum replicas both 1). More than one writer reuses sequence numbers and forks the chain.

**Reading.**

* `events(case_id)` reads the workspace and merges the events this process wrote that are not queryable yet (ingestion takes minutes). The case service relies on that: when a create is retried it checks which events exist, and without the merge it would append them again. A case ID must match the same strict pattern as above and is quoted in the query; anything else raises `AuditError` before a query or an upload is made.
* `verify()` reads every event from the workspace, in pages of 2,000 rows by sequence number, and walks the chain. It reports an invalid chain, with the first bad sequence number where it is known, for a query error, a partial result, an unreadable row, a gap, a duplicate, a broken link or a changed row. It never raises for a read problem, and it never reports a chain it could not read as valid. It also compares the rows with the hashes of the events this process wrote, so a rewritten row that carries a recomputed hash, or an event that was visible and then disappeared, is caught while the process runs.
* **Pending ingestion.** Events this process wrote that are not queryable yet are reported in the detail ("2 event(s) pending ingestion") and do not make a good chain invalid, whatever order the service makes them visible in. A hole in the stored rows that this process cannot fill, for example after a restart, is tolerated only while the event before it is younger than the grace period, and is reported as not yet visible. A row that is present and does not match still makes the chain invalid. A pending event or a hole older than the grace period (six hours) is reported as invalid, because an event that never arrives has been lost (a transformation that drops rows, or a schema mismatch, shows up this way). A row deleted right after it was written cannot be told from a late row, so a deletion is only reported once the grace period has passed.
* **Bound.** At most 50 queries of 2,000 rows are made, so roughly 100,000 events. A larger log is reported as not verified, never as valid.

## Roles the identities need

Assignments are made for the managed identity of the container app unless noted. These roles come from public documentation and have not been confirmed in a deployment.

| Adapter       | Role                                                                          | Scope                             | Why                                                                |
|---------------|-------------------------------------------------------------------------------|-----------------------------------|--------------------------------------------------------------------|
| Cosmos DB     | Cosmos DB Built-in Data Contributor (data-plane role `00000000-0000-0000-0000-000000000002`) | Container or database or account | Create, read, replace and query items                              |
| Log Analytics | Monitoring Metrics Publisher                                                  | The data collection rule          | Upload through the Logs Ingestion API                              |
| Log Analytics | Log Analytics Reader                                                          | The workspace                     | Run the KQL queries                                                |
| Entra ID      | None for validation: the key set is public. App roles `FinGuard.Analyst`, `FinGuard.Auditor` and `FinGuard.Agent` are defined on the API's app registration and assigned to users and to the agent's service principal. | Entra tenant | Produces the `roles` claim the provider reads |

The Cosmos DB data-plane role is assigned with `az cosmosdb sql role assignment create`, not with an Azure role assignment. Cosmos DB Built-in Data Reader is not enough, because the adapter writes.

## How the adapters fail

| Situation                                              | Result                                                             | HTTP status in the API |
|--------------------------------------------------------|--------------------------------------------------------------------|------------------------|
| Save of a stale copy, concurrent writer, deleted case  | `ConflictError`                                                    | 409                    |
| Save of a new case whose ID exists                     | `ConflictError`                                                    | 409                    |
| Unknown or malformed case ID on `get`                  | `NotFoundError`                                                    | 404                    |
| Cosmos throttling, service or transport error          | `CaseStoreError`                                                   | 400 (see the note)     |
| Stored case invalid or inconsistent                    | `CaseStoreError`                                                   | 400 (see the note)     |
| Any token failure, or signing keys unavailable         | `AuthenticationError`                                              | 401                    |
| Audit upload or read failure                           | `AuditError`                                                       | 503                    |
| `verify()` cannot read or finds a broken chain         | `VerificationResult(valid=False, ...)`, no exception               | 200                    |
| Missing or malformed setting, missing SDK              | `ConfigurationError` when the runtime is built                     | The system does not start |

`CaseStoreError` is a plain `FinGuardError`, which `src/finguard/api/app.py` maps to 400. A service outage is better answered with 503, which needs a handler in the API.

## Known limits

* **The audit chain has the local sink's limits.** Log Analytics is append-only by service design but is not write-once storage, and the hash is unkeyed. Removing the newest events after a restart, or rewriting the whole table and recomputing every hash, still leaves a valid chain. Closing that needs the head hash anchored outside the workspace. The proof of concept configures no anchor.
* **A restart inside the ingestion latency window can fork the chain.** The new process reads the head from the workspace, where the newest events may not be queryable yet, and reuses their sequence numbers. `verify()` reports the duplicate. Nothing prevents it.
* **An ambiguous upload failure.** An upload that times out after the service accepted the row is reported as a failure and not remembered. If the row arrives, the next event reuses its sequence number and `verify()` reports the duplicate. The Cosmos case store has the same shape: a timeout after the write applied leaves the caller's revision unchanged, so a retry meets a `ConflictError` and the caller reloads the case.
* **Payload numbers.** The chain needs the payload to survive a round trip through a `dynamic` column. `case.submitted_for_review` carries `citation_coverage`, which is often exactly `1.0`. If Log Analytics returns it as `1`, the hash no longer matches and `verify()` reports the log as invalid. If that happens, store the payload as its canonical JSON text in the `Payload` column; the reader already accepts a JSON string as well as an object.
* **The Cosmos case store scans.** `list` and `get_by_alert` are cross-partition queries that return whole cases, which costs request units and memory in proportion to the number of cases. That suits a proof of concept, not a large case volume. A case larger than the 2 MB document limit fails to save with a `CaseStoreError`.
* **No revocation.** An access token is accepted until it expires. The provider does not check revocation or continuous access evaluation.
* **One lock around key fetches.** A key fetch holds the provider's lock for up to its timeout, so other requests wait for it.
* **Authentication cost.** Every request validates its token. Nothing is cached per token.

## What has and has not been verified

The three adapters in this document were run once against a live deployment on 2026-12-11 (see [What the first deployment found](../deployment/azure-deployment.md#what-the-first-deployment-found)).

Verified live:

* **The audit round trip.** Events written through a real data collection rule were read back and verified as an intact chain. `TimeGenerated` kept its microseconds, `Payload` came back as the same JSON, and the head query and `timespan=None` returned the whole table. Rows became queryable between seconds and 61 minutes after they were accepted, not in write order, which is why `verify()` tolerates late and out-of-order rows.
* **Token claims.** A token from the real app registration carried `roles`, `scp` and `oid`, had an `oid` different from `sub`, and had no `idtyp`. It was accepted as a human analyst, and a wrong audience, a wrong tenant and a tampered signature were refused. The signing keys were fetched live.
* **Cosmos behaviour that the API exercised.** Cases were created, replaced with the revision counting up, and read back, and the alert queue's cross-partition reads worked with only the data-plane role.
* **The default clients.** `CosmosClient`, `LogsIngestionClient` and `LogsQueryClient` were all built with the arguments the SDK signatures show.
* **The roles** for registry pull, Cosmos data access, audit ingestion and audit read-back.

Not verified:

1. **A stale write against real Cosmos DB.** That the service refuses it with 412, that the SDK maps 409, 412 and 404 to the exception classes the adapter tests for (read in the SDK source, not run), and the request-unit cost of `list`. The 409 seen in the smoke test came from the case service refusing a second decision, not from Cosmos.
2. **A restart across the ingestion delay.** The sink reads its head from the table, so a restart while the newest events are not visible yet would reuse sequence numbers. See the first limit under Known limits in `src/finguard/adapters/azure/audit.py`.
3. **The Application Insights publisher role and the telemetry export.**
4. **Load.** Several writers, many cases, and the 50-page read bound.

## Related documents

* [ADR 0100: Cosmos case store and audit ingestion](../adr/0100-cosmos-case-store-and-audit-ingestion.md)
* [ADR 0008: Hash-chained audit log](../adr/0008-hash-chained-audit-log.md)
* [Azure data-plane adapters](azure-adapters-data.md)
* [Architecture overview](overview.md)
