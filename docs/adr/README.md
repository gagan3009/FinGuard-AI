---
title: Architecture decision records
description: Index of the decisions behind FinGuard AI, with the numbering convention and how to add a new record
author: FinGuard AI team
ms.date: 2026-12-09
ms.topic: reference
keywords:
  - ADR
  - architecture decisions
---

## Index

| Number                                                                         | Decision                                                                                 | Status   |
|--------------------------------------------------------------------------------|------------------------------------------------------------------------------------------|----------|
| [0001](0001-local-first-ports-and-adapters.md)                                 | Local-first ports and adapters, Azure-ready                                              | Accepted |
| [0002](0002-agent-orchestration-with-agent-framework-behind-a-bounded-gate.md) | Agent orchestration with Microsoft Agent Framework behind a bounded gate                 | Accepted |
| [0003](0003-provenance-or-silence-claim-verifier.md)                           | Provenance-or-silence claim verifier that fails closed                                   | Accepted |
| [0004](0004-models-score-rules-recommend-language-model-explains.md)           | Models score, rules recommend, the agent assembles evidence, the language model explains | Accepted |
| [0005](0005-human-decision-gate-by-construction.md)                            | Human decision gate by construction                                                      | Accepted |
| [0006](0006-synthetic-first-data-and-the-data-guard.md)                        | Synthetic-first data and the data guard                                                  | Accepted |
| [0007](0007-untrusted-data-sanitised-at-the-tool-boundary.md)                  | Untrusted data is sanitised at the tool boundary                                         | Accepted |
| [0008](0008-hash-chained-audit-log.md)                                         | Hash-chained audit log                                                                   | Accepted |
| [0009](0009-sealed-playbooks-and-versioned-policy-packs.md)                    | Sealed playbooks and versioned policy packs                                              | Accepted |
| [0010](0010-evaluation-harness-and-honest-scorecard.md)                        | Evaluation harness and a scorecard that reports not measured instead of estimating       | Accepted |
| [0011](0011-deterministic-by-default-language-models-opt-in.md)                | Deterministic by default, language models opt in with replay                             | Accepted |
| [0012](0012-technology-choices.md)                                             | Technology choices                                                                       | Accepted |
| [0013](0013-jurisdiction-neutral-policy-pack-with-client-overlays.md)          | Jurisdiction-neutral policy pack with client overlays                                    | Accepted |
| [0100](0100-cosmos-case-store-and-audit-ingestion.md)                          | Cosmos case store, Entra identity and Log Analytics audit ingestion                      | Accepted |
| [0101](0101-foundry-chat-client-and-telemetry-boundaries.md)                   | Foundry chat client and telemetry boundaries, and the phase 1 profile that leaves them out | Accepted |

## Numbering

* 0001 to 0099 record decisions about the core: architecture, controls, evaluation and technology
* 0100 and above record decisions about the Azure adapters and the deployment, which depend on services that are not validated yet

Numbers are never reused. A record that no longer holds is marked Superseded and names its replacement.

## Format

Each record has frontmatter and these sections in order: Status, Context, Decision, Consequences (positive and negative), Alternatives considered, and Verification. Verification lists the source modules and the tests that enforce or demonstrate the decision, and every path in it must exist.

## Add a record

1. Copy the closest existing record and keep its section order.
2. Use the next free number and a short kebab-case name.
3. State the negative consequences plainly. A record with only upsides is incomplete.
4. List real tests in Verification. If no test covers the decision, say so and open the gap.
5. Add a row to the index above.

## Related documents

* [Architecture overview](../architecture/overview.md)
* [Controls matrix](../security/controls-matrix.md)
* [Threat model](../security/threat-model.md)
