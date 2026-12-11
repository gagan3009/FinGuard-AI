---
title: Architecture overview
description: How FinGuard AI turns an alert into a verified case, which module owns each layer, and the invariants that hold across all of them
author: FinGuard AI team
ms.date: 2026-12-09
ms.topic: concept
keywords:
  - architecture
  - ports and adapters
  - evidence
  - controls
---

## Purpose and scope

FinGuard AI assembles the case around a financial-crime alert. Detection platforms raise the alert. FinGuard gathers the risk indicators, the relationship graph and the applicable policy, writes a narrative in which every statement cites evidence, and hands the package to an accountable analyst who approves, escalates or closes it.

The first workflow is a suspected money-mule network on synthetic data. The core does not mention money mules. The workflow is a sealed playbook, a policy pack and a few signals, so a second typology reuses everything else (see the [onboarding guide](../guides/new-typology-and-client.md)).

## Layers

The layers follow the proposal's architecture: Experience, Orchestration, Data and intelligence, and Sources, with controls across every layer.

| Layer                  | Responsibility                                         | Code                                                                                      | Azure target                        |
|------------------------|--------------------------------------------------------|-------------------------------------------------------------------------------------------|-------------------------------------|
| Sources                | Alerts, accounts, transactions, devices, beneficiaries | `adapters/local/source.py`, `synthetic/`                                                  | Fabric lakehouse in OneLake         |
| Risk indicators        | Validated rules and a model with reason codes          | `signals/`, `adapters/local/signals.py`                                                   | Azure ML managed online endpoint    |
| Relationship graph     | Named, read-only relationship queries                  | `adapters/local/graph.py`                                                                 | Fabric graph (GQL)                  |
| Policy knowledge       | Citable policy and typology passages                   | `adapters/local/knowledge.py`, `packs/policy/`                                            | Azure AI Search                     |
| Orchestration          | Playbook run, bounded tools, evidence, recommendation  | `agent/`, `evidence/store.py`                                                             | Agent Framework with Foundry        |
| Narrative and verifier | Compose claims, verify each one against evidence       | `agent/composer.py`, `agent/prompting.py`, `evidence/verifier.py`                         | Foundry model deployment            |
| Experience             | Cases, decisions, API and case workspace               | `services/cases.py`, `api/app.py`, `ui/`                                                  | Container Apps and Cosmos DB        |
| Controls               | Data guard, sanitiser, decision gate, audit, identity  | `controls/`, `adapters/local/audit.py`, `adapters/local/identity.py`, `config/profile.py` | Entra ID and Log Analytics          |
| Evaluation             | KPI scorecard and red-team suite                       | `evals/`                                                                                  | Same harness against Azure adapters |
| Telemetry              | Traces and stage timings                               | `adapters/local/telemetry.py`                                                             | Azure Monitor                       |

All paths are under `src/finguard` unless they start with `packs`, `ui` or another top-level folder.

## From alert to decision

```mermaid
flowchart LR
  SRC["Source connector"] --> TOOLS["Read-only tools"]
  SIG["Signals"] --> TOOLS
  GR["Graph"] --> TOOLS
  KN["Policy knowledge"] --> TOOLS
  PB["Sealed playbook"] --> RUN["Runner"]
  TOOLS --> RUN
  RUN --> EV[("Evidence store")]
  EV --> RULES["Rule engine: recommendation"]
  RULES --> EV
  EV --> MODEL["Model provider: draft claims"]
  MODEL --> VER["Claim verifier"]
  VER -->|accepted claims| CASE["Case pending review"]
  VER -->|removed claims| LOG[("Audit log")]
  CASE --> ANA{"Analyst decision"}
  ANA --> LOG
```

1. The runner executes the approved playbook. Every tool call passes the allow-list, the call budget and argument validation, and untrusted text is sanitised where a tool turns data into evidence.
2. Each tool result becomes an evidence item with a stable identifier and a content hash.
3. The rule engine applies the playbook's criteria and decision rule to the validated signals and graph findings. The result is stored as evidence, so claims can cite it.
4. The model provider writes draft claims from the evidence. The deterministic composer is the default and the regression baseline.
5. The verifier keeps a claim only when it can tie the claim to cited evidence. Removed claims are logged with their reasons.
6. The case waits for an analyst. Only a human principal with the analyst role can set a disposition, with a written rationale.

```mermaid
sequenceDiagram
  participant A as Analyst in the UI
  participant API as API
  participant S as CaseService
  participant R as Runner
  participant T as Tools and adapters
  participant V as ClaimVerifier
  participant D as CaseRepository
  participant L as AuditSink
  A->>API: POST /api/cases with an alert id
  API->>S: create_case
  S->>L: case.create.requested
  S->>R: run
  loop each playbook step
    R->>T: call the tool through the gate
    T-->>R: sanitised evidence items
  end
  R->>R: rule engine computes the recommendation
  R->>R: model provider composes draft claims
  R-->>S: investigation result
  S->>V: verify the draft
  V-->>S: accepted claims, removed claims, report
  S->>D: save the case as pending review
  S->>L: evidence collected, flagged content, removed claims, submitted for review
  API-->>A: the case
  A->>API: POST /api/cases/ID/decision
  API->>S: decide
  S->>S: human, analyst role, rationale and pending state are required
  S->>D: save the decided case
  S->>L: case.decision
```

If the runner raises an error, the service stores the case as failed and audits `case.failed`. A failed run never produces a recommendation or a narrative.

## Design invariants

* Models score and rules recommend. Risk figures come only from validated signals. The language model explains and never decides ([ADR 0004](../adr/0004-models-score-rules-recommend-language-model-explains.md)).
* Agency is bounded. A sealed, approved playbook is the only source of permitted steps. Tools are read-only, allow-listed and schema-validated ([ADR 0002](../adr/0002-agent-orchestration-with-agent-framework-behind-a-bounded-gate.md), [ADR 0009](../adr/0009-sealed-playbooks-and-versioned-policy-packs.md)).
* Provenance or silence. A claim without resolvable supporting evidence is removed and logged ([ADR 0003](../adr/0003-provenance-or-silence-claim-verifier.md)).
* The human gate exists by construction. No code path sets a disposition without an authenticated human analyst ([ADR 0005](../adr/0005-human-decision-gate-by-construction.md)).
* Data stays data. Memos, labels, names and policy text are untrusted and sanitised at the tool boundary ([ADR 0007](../adr/0007-untrusted-data-sanitised-at-the-tool-boundary.md)).
* Synthetic first, fail closed. The data guard and profile validation refuse to start when a mandatory control is off ([ADR 0006](../adr/0006-synthetic-first-data-and-the-data-guard.md)).
* Deterministic by default. The same inputs give the same case draft. Language models are opt-in and replayable ([ADR 0011](../adr/0011-deterministic-by-default-language-models-opt-in.md)).
* Tamper-evident audit. Every state change and security event joins a hash chain ([ADR 0008](../adr/0008-hash-chained-audit-log.md)).

## Ports and adapters

Every dependency on the outside world sits behind a port declared in `src/finguard/ports.py`. The profile chooses one adapter per port, and `build_runtime` in `src/finguard/config/factory.py` wires them ([ADR 0001](../adr/0001-local-first-ports-and-adapters.md)).

| Port               | Local adapter                                      | Azure adapter module (`adapters/azure`) | Azure service                         |
|--------------------|----------------------------------------------------|-----------------------------------------|---------------------------------------|
| `SourceConnector`  | `LakehouseSource` over local Delta tables          | `source.py`                             | Fabric lakehouse (OneLake)            |
| `SignalService`    | `LocalSignalService` (rules and gradient boosting) | `signals.py`                            | Azure ML online endpoint              |
| `GraphProvider`    | `NetworkXGraphProvider`                            | `graph.py`                              | Fabric graph (GQL)                    |
| `KnowledgeIndex`   | `BM25KnowledgeIndex`                               | `knowledge.py`                          | Azure AI Search                       |
| `ModelProvider`    | `DeterministicModelProvider`, OpenAI-compatible    | `models.py`                             | Foundry model deployment              |
| `PlaybookRunner`   | `ScriptedPlaybookRunner`, `AgentFrameworkRunner`   | `orchestrator.py`                       | Agent Framework with a Foundry client |
| `CaseRepository`   | `SqliteCaseRepository`                             | `casestore.py`                          | Cosmos DB for NoSQL                   |
| `IdentityProvider` | `MockIdentityProvider` (development only)          | `identity.py`                           | Microsoft Entra ID                    |
| `AuditSink`        | `HashChainAuditSink`                               | `audit.py`                              | Log Analytics (Logs Ingestion API)    |
| `Telemetry`        | `OtelTelemetry`                                    | `telemetry.py`                          | Azure Monitor                         |

The Azure adapters are written and tested against fakes. The identity, case store and audit adapters have also run against one live deployment; the data-plane and Foundry adapters have not ([data adapters](azure-adapters-data.md), [platform adapters](azure-adapters-platform.md), [deployment guide](../deployment/azure-deployment.md)).

## Profiles and configuration

A client profile is one YAML file that selects the adapters, the playbook, the policy packs, the thresholds and the controls.

| Profile                             | Purpose                                                            |
|-------------------------------------|--------------------------------------------------------------------|
| `configs/dev-local.yaml`            | Everything local and offline; the demo and the default for the CLI |
| `configs/client-b-structuring.yaml` | A second typology on the same core                                 |
| `configs/azure.yaml`                | Every adapter on Azure; settings come from environment variables   |

Validation fails closed. The profile cannot disable audit logging, the human gate or the data guard, and an Azure adapter needs its settings. Non-secret Azure settings can be supplied as `FINGUARD_AZURE_<SETTING>` environment variables.

## Domain objects

| Object           | Holds                                                                                       |
|------------------|---------------------------------------------------------------------------------------------|
| `Alert`          | The detection platform's trigger for an account                                             |
| `EvidenceItem`   | One tool result: kind, source system, content, content hash, flags and a stable identifier  |
| `SignalResult`   | A rule or model result with score, severity, reason codes and the transactions behind it    |
| `Claim`          | One narrative statement with citations, signal identifiers and machine-checkable assertions |
| `Narrative`      | Accepted claims, removed claims with reasons, and the verification report                   |
| `Recommendation` | The rule engine's advisory action, the criteria met and the policy passage behind each one  |
| `Case`           | Everything above plus the run trace, stage timings, the bundle hash and the decision        |
| `AuditEvent`     | One link in the hash chain: actor, action, case, payload, previous hash and its own hash    |

## Where to read next

* [Decision records](../adr/README.md)
* [Controls matrix](../security/controls-matrix.md) and [threat model](../security/threat-model.md)
* [Evaluation guide](../evaluation/evaluation-guide.md)
* [Add a typology or a client](../guides/new-typology-and-client.md)
* [Azure adapters](azure-adapters.md) and [Azure deployment](../deployment/azure-deployment.md)
* [Readiness and scale-out](../guides/readiness-and-scale-out.md)
