---
title: Azure data-plane adapters
description: The four Azure adapters that read data and policy (lakehouse, risk model, graph and policy search), how they fail, and what has and has not been verified
author: FinGuard AI team
ms.date: 2026-12-10
ms.topic: reference
keywords:
  - Azure
  - Fabric
  - Azure Machine Learning
  - Azure AI Search
  - adapters
---

## Status

Written and tested against fakes. Not validated against live Azure services. No Azure subscription, Fabric workspace, Azure Machine Learning endpoint or search service was available while these adapters were built. Every claim in this document about a service's behaviour comes from its public documentation or from the installed SDK source, not from a run.

The adapters live in `src/finguard/adapters/azure/`. Each one implements a port from `src/finguard/ports.py` and is selected by the client profile, so the core, the playbook and the verifier are the same code whether the data is local or in Azure.

| Port              | Profile kind       | Azure service                         | Module         | Settings it requires                          |
|-------------------|--------------------|---------------------------------------|----------------|-----------------------------------------------|
| `SourceConnector` | `fabric_lakehouse` | Microsoft Fabric lakehouse (OneLake)  | `source.py`    | `fabric_workspace_id`, `fabric_lakehouse_id`  |
| `SignalService`   | `azure_ml`         | Azure Machine Learning online endpoint | `signals.py`   | `ml_scoring_uri` (`ml_deployment` is optional) |
| `GraphProvider`   | `fabric_graph`     | Microsoft Fabric graph (GQL)          | `graph.py`     | `fabric_workspace_id`, `fabric_graph_id`      |
| `KnowledgeIndex`  | `azure_ai_search`  | Azure AI Search                       | `knowledge.py` | `search_endpoint`, `search_index`             |

The settings sit under `azure:` in the profile. Each can also come from an environment variable named `FINGUARD_AZURE_<SETTING>` in upper case, which is how the container app supplies them. `AZURE_REQUIRED` in `src/finguard/config/profile.py` is the source of truth, and a profile that selects an adapter without its settings is refused when it loads.

## How the adapters are built

* **One builder per adapter.** `build_source`, `build_signals`, `build_graph` and `build_knowledge` take the profile and a `deps` mapping. `src/finguard/config/factory.py` finds them by profile kind.
* **Clients are injected.** Each adapter talks to Azure through a small protocol (`OneLakeClient`, `ScoringClient`, `GqlClient`, `SearchClientLike`). The default client wraps the real SDK or an HTTP call. Tests inject a fake through `deps`, which is why nothing here needed Azure.
* **Entra ID only.** The default credential is `DefaultAzureCredential`, which picks the managed identity in Azure. No adapter accepts a key, a connection string or a SAS token, and endpoints must be `https` URLs without embedded credentials.
* **The SDKs are optional.** `_sdk.require` turns a missing package into a `ConfigurationError` that tells the user to install the `azure` extra, at build time and not inside a request.
* **Identifiers are validated before use.** Workspace, lakehouse, graph, index and account identifiers must match a strict pattern anchored with `\Z`. A Python `$` also matches before a trailing newline, so it would let one through.
* **They fail closed.** A failed call raises an error. No adapter returns an empty or partial result that could be read as "no data", "no policy applies" or "a low score". Error messages carry the exception type or the HTTP status, never a response body or a token.

## Source: Fabric lakehouse

`FabricLakehouseSource` loads the same Delta tables as the local lakehouse source, through `DeltaOneLakeClient`.

* **Tables** are read with `deltalake` from `abfss://<workspace>@onelake.dfs.fabric.microsoft.com/<lakehouse>/Tables/<name>`, with a bearer token for the storage scope.
* **The manifest** is read from `Files/finguard/manifest.json` with the Azure Data Lake client.
* **The data guard runs on the manifest first.** A manifest that is missing, unreadable, malformed, lacking a valid `as_of`, or not declared synthetic stops the load. Nothing defaults to synthetic.
* **Rows are validated** against the same Pydantic models as the local source, so a schema drift fails with a clear error and not with a wrong value.

`finguard generate --out <dir>` writes the Delta tables and the manifest. There is no command that loads them into a Fabric lakehouse. Copying them in is a manual step, described in the [deployment guide](../deployment/azure-deployment.md).

## Signals: Azure Machine Learning

`AzureMlSignalService` keeps the validated rules local and reuses them unchanged. Only the model score comes from the endpoint.

* **The request carries numeric features only.** No account, customer or device identifier leaves the process.
* **The response is validated.** The probability must be a finite number between 0 and 1, `model_version` must be present, and the reason codes must be a short list of the expected shape. Anything else raises `InvestigationError`.
* **Retries are bounded.** Timeouts and 5xx responses retry at most twice with exponential backoff. A 4xx is final. Redirects are not followed, so the token only goes to the configured URI. A response over 64 KB is refused.
* **A score is never made up.** If the endpoint fails, the investigation fails and the case records the failure.

The scoring contract (`{"features": {...}}` in, `{"probability", "reason_codes", "model_version"}` out) is this project's own. `scripts/azureml_score.py` is the scoring script that serves it. The managed endpoint, its deployment and the model registration were not created or tested.

## Graph: Fabric graph with GQL

`FabricGraphProvider` runs named, read-only GQL queries and applies the parts that cannot be expressed in GQL on the returned rows, with the same thresholds, ordering and limits as the local provider.

This is the least verified adapter. Three things are assumed and unproven:

* The GQL text. The query syntax was written from public documentation of a service that is in public preview.
* The graph model: the node labels, edge labels and properties the queries read are listed at the top of `graph.py`. A real Fabric graph has to be built to match them.
* Whether the service honours a separate `parameters` field. The documented request has only `query`. If the service ignores `parameters`, the queries fail and the adapter fails closed. Values are never interpolated into the query text.

A result that reaches the row limit, or a community that exceeds the expansion bounds, raises an error and does not return a truncated picture.

## Knowledge: Azure AI Search

`AzureAiSearchKnowledgeIndex` keeps the passage identifiers and content hashes of the local index, so citations do not change when the index moves to Azure.

* **Keys.** Search keys allow only letters, digits, dashes, underscores and equals signs, so the index key is the URL-safe Base64 of the passage ID, and the citable ID is stored in the `passage_id` field.
* **Queries cannot be injected into.** The query text is reduced to alphanumeric terms. The OData filter is built only from values that match a strict identifier pattern, and anything else is rejected before a request is made.
* **Every returned passage is checked against its content hash.** A mismatch raises an error, so a passage altered in the index cannot be cited.
* **Ordering is deterministic:** score descending, then passage ID.
* **Populating the index.** `finguard azure index-policy --profile <profile>` creates or updates the index from the profile's policy packs and, by default, deletes passages the packs no longer hold, so a retired passage cannot be cited. The running app needs Search Index Data Reader. The command needs Search Service Contributor and Search Index Data Contributor. Retrieval is keyword search; semantic ranking and vectors are not used.

## Access the identity needs

These are the roles to check in a sandbox. They come from documentation and were not tried.

| Resource                    | What the app's managed identity needs                                                      |
|-----------------------------|--------------------------------------------------------------------------------------------|
| Fabric workspace            | A workspace role that can read the lakehouse tables and run graph queries. Bicep cannot grant it. |
| Azure ML online endpoint    | Permission to call the scoring action on the endpoint, for example the built-in AzureML Data Scientist role |
| Azure AI Search             | Search Index Data Reader                                                                   |

## What is tested

| Area                                  | Test file                                       |
|---------------------------------------|-------------------------------------------------|
| Source adapter and the data guard     | `tests/unit/test_azure_source.py`               |
| Signals adapter and response checks   | `tests/unit/test_azure_signals.py`              |
| Graph adapter and its row handling    | `tests/unit/test_azure_graph.py`                |
| Knowledge adapter, filters and index  | `tests/unit/test_azure_knowledge.py`            |
| Same behaviour as the local adapters  | `tests/contract/`, through `azure_factories_data.py` |

The contract tests run each adapter against the same cases as its local counterpart, using the fakes in `src/finguard/adapters/azure/testing_data.py`. They prove that the adapters honour the ports and the failure rules. They do not prove that the Azure services behave as the fakes do.

## Known gaps

* No adapter has run against a live service.
* The Fabric graph adapter depends on a preview API and on a graph model that nobody has built.
* Loading the synthetic data into the lakehouse and building the graph model are manual steps without tooling.
* There is no load or latency test. Investigations call the graph and the endpoint many times, so latency in Azure may differ from the local runs.
