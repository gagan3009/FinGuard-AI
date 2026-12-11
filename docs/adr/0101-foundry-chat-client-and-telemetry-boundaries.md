---
title: ADR 0101 Foundry chat client and telemetry boundaries
description: Decisions behind the Foundry model provider, the Foundry-backed playbook runner and the Azure Monitor telemetry adapter, and the phase 1 profile that leaves them out
author: FinGuard AI team
ms.date: 2026-12-11
ms.topic: concept
keywords:
  - Microsoft Foundry
  - Agent Framework
  - Azure Monitor
  - telemetry
  - phased migration
---

## Status

Accepted. The adapters are written and tested against fakes. They have not been validated against a live Foundry project or a live Application Insights resource.

## Context

ADR 0002 puts a model-driven agent behind a bounded gate, and ADR 0004 keeps the language model out of scoring and out of the recommendation. The Azure deployment adds a Foundry project as the model host and Application Insights as the telemetry sink. Two things needed deciding: how to reach Foundry without weakening the gate, and what may leave the process as telemetry. A third followed from the first deployment attempt: the full Azure profile needs Microsoft Fabric, Azure Machine Learning and a Foundry model deployment, none of which a first deployment should depend on.

## Decision

**The Foundry adapters reuse the existing runner and provider.** `FoundryPlaybookRunner` extends `AgentFrameworkRunner` and `FoundryModelProvider` extends `AgentFrameworkModelProvider`. They add a Foundry chat client and nothing else, so the allow-list, argument validation, call budget, case scope and the refusal of provider-hosted tool calls apply unchanged. No hosted tool, MCP server, code interpreter, file search, web search or shell is enabled.

**The client and its credential live inside one event loop.** The Foundry chat client uses the asynchronous project client, so it needs an asynchronous credential, and an asynchronous client must not outlive the loop that created it. The adapter passes a factory. The factory builds the credential and the client inside the running loop, and closing the client closes a credential the factory created. A credential injected through the dependencies is left open, because its owner closes it. If constructing the client fails, the credential is closed in the background.

**Telemetry sends operational facts only.** An attribute is exported only if its key is a short lowercase identifier that does not look like content (payload, text, prompt, rationale, claim, evidence, token and similar words) and its value is a string, number or boolean. Strings are truncated to 128 characters. Evidence, narrative text, prompts, rationales and customer data never reach Application Insights.

**Telemetry never breaks an investigation.** A failure to start or end a span, or to record a metric, is swallowed and counted. An exception raised by the body of a span is re-raised untouched.

**The connection string is not in the profile.** The profile names an environment variable, the adapter reads it and refuses to start when it is unset, and no error message carries its value. Azure Monitor is configured once per process.

**The first deployment leaves these adapters out.** `configs/azure-core.yaml` puts only the platform services in Azure (case store, identity, audit log, telemetry) and keeps the data plane, the deterministic narrative and the scripted playbook local. The image bakes in the synthetic dataset and the trained model. `configs/azure.yaml` selects every Azure adapter, including the two decided here. The template makes the Fabric, Azure Machine Learning, Search and Foundry settings optional so that either profile deploys from it.

## Consequences

Positive:

* The control story does not change when the model moves to Foundry. One gate covers both runners.
* A deployment without Fabric, Azure Machine Learning or a model can be tested first, with the services that carry the audit and the human decision gate.
* A telemetry fault cannot fail a case, and no content reaches the telemetry sink by accident.

Negative:

* Phase 1 does not exercise the Azure data adapters. A defect in them shows up only when Phase 2 starts.
* The key filter is a word list. A key that carries content under an innocent name would pass, so callers must keep content out of attributes.
* The Foundry model provider is not wrapped by the record and replay layer of ADR 0011, so a run with a real model is not yet repeatable.
* The credential type, the role the identity needs and the service's behaviour under throttling are taken from documentation and the SDK source, not from a run.

## Alternatives considered

* A separate Foundry agent runner that reimplements the gate. Rejected: two gates drift apart.
* Letting Foundry host the tools. Rejected: provider-hosted calls run outside the gate and cannot be audited by it.
* Putting the connection string in the profile or as a template parameter. Rejected: it is a credential-like value and does not belong in a file under version control.
* Sending the full payloads to telemetry for debugging. Rejected: the audit log is the record, and telemetry must be safe to share more widely.
* Deploying the full Azure profile first. Rejected: it blocks on services that cost the most and are the least validated.

## Verification

* `src/finguard/adapters/azure/models.py`, `orchestrator.py`, `telemetry.py` and `testing_agents.py` hold the adapters and their fakes.
* `tests/unit/test_azure_models.py` checks the credential lifetime for an injected credential, an owned credential and a failed construction, plus the settings checks and the missing SDK message.
* `tests/unit/test_azure_orchestrator.py` checks that the Foundry runner reaches the same evidence as the scripted run and refuses a provider-hosted tool call.
* `tests/unit/test_azure_telemetry.py` checks the attribute filter, the secret handling and that a broken exporter raises nothing.
* `tests/unit/test_azure_profile.py` checks that both profiles load, that the phase 1 profile needs none of the later-phase settings, that it builds a working runtime with fakes, and that the template and the profiles agree on settings.
