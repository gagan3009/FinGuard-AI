---
title: ADR 0001 Local-first ports and adapters, Azure-ready
description: Decision to build FinGuard AI behind ports with local reference adapters, a mapped Azure adapter set and shared contract tests
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - ports and adapters
  - contract tests
  - Azure
  - local-first
---

## Status

Accepted.

## Context

The proof of concept must show an alert-to-decision workflow before an Azure subscription is available. The factory maps ten Azure targets: Fabric (lakehouse and graph), Azure Machine Learning, Azure AI Search, Foundry (model and Agent Service), Cosmos DB, Microsoft Entra ID, Log Analytics and Azure Monitor. A build that depends on those services from the first commit cannot run, be tested or be demonstrated offline. A build that ignores them risks a rewrite when a sandbox arrives.

## Decision

Every dependency on the outside world sits behind a port, a `typing.Protocol` declared in `src/finguard/ports.py`. The ten ports are `SourceConnector`, `SignalService`, `GraphProvider`, `KnowledgeIndex`, `ModelProvider`, `PlaybookRunner`, `CaseRepository`, `IdentityProvider`, `AuditSink` and `Telemetry`.

* `src/finguard/adapters/local` holds the reference adapters for nine ports. The deterministic composer and the two playbook runners live in `src/finguard/agent`.
* `build_runtime` in `src/finguard/config/factory.py` picks one adapter per port from the client profile and returns a `Runtime`. Tests pass `overrides` to supply ready-made components. Any override that is not a component (for example `cosmos_container` or `search_client`) reaches the Azure builders through `deps`, which is how fakes of the Azure services are injected.
* `AZURE_BUILDERS` in the same module maps each pair of port and Azure kind to a builder, `finguard.adapters.azure.<module>:build_<name>(profile, deps)`. The factory imports the module lazily, so the core installs and runs without Azure packages. A failed import raises `ConfigurationError` that points to the azure extra, and the SDKs themselves load lazily through `src/finguard/adapters/azure/_sdk.py`.
* Domain logic reaches data only through ports. `src/finguard/signals/features.py` computes features through `SourceConnector`, so the same code runs on the local lakehouse and on an Azure-backed source.
* Contract tests in `tests/contract` run one set of assertions against every registered adapter of six ports: source, signals, graph, knowledge, audit and case repository. The registry merges the `FACTORIES` mapping of every `tests/contract/azure_factories*.py` file, which adds the Azure adapters built on in-memory fakes.
* No Azure subscription is needed during the proof of concept. An Azure adapter is accepted when it passes the contract suite against fakes.

## Consequences

Positive:

* The whole workflow runs, is tested and can be demonstrated offline and in CI.
* An Azure adapter has to behave like the local reference, so switching is a profile change plus a builder.
* The core imports no Azure SDK, which keeps its dependency footprint small.
* Each port is one seam for test doubles.

Negative:

* Azure adapters are validated against fakes only. Latency, throttling, consistency and permission behaviour stays untested until a sandbox exists.
* Ports are a common denominator. A service capability that no port exposes needs a port change before the core can use it.
* The model, runner, identity and telemetry ports have no shared contract module. Unit and end-to-end tests cover them.
* Two implementations per port cost maintenance effort, and the local adapter is the reference by convention rather than by written specification.

## Alternatives considered

* Build on Azure services from the start. Rejected: it needs a subscription that is not available, blocks offline tests and ties CI to cloud state.
* Build local only and port later. Rejected: with no seam, the later port would change core code and invalidate its tests.
* Use cloud emulators. Rejected: not every target service has one, so the offline workflow would stay incomplete.

## Verification

* `src/finguard/ports.py`: the ten port protocols.
* `src/finguard/config/factory.py`: `build_runtime`, `AZURE_BUILDERS` and the lazy Azure import.
* `src/finguard/adapters/local`: the reference adapters.
* `tests/contract/conftest.py`: the adapter registry and the merge of the `azure_factories*.py` files.
* `tests/contract/test_source_contract.py`, `tests/contract/test_signal_contract.py`, `tests/contract/test_graph_contract.py`, `tests/contract/test_knowledge_contract.py`, `tests/contract/test_audit_contract.py` and `tests/contract/test_case_repository_contract.py`: the shared assertions.
* `tests/unit/test_profile.py`: an Azure adapter whose module cannot be imported raises a `ConfigurationError` that explains how to enable it, and a profile that selects an Azure adapter without its settings is refused.
