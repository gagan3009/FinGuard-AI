---
title: Threat model
description: STRIDE and OWASP LLM and agentic threat analysis for FinGuard AI, with the controls and tests that answer each threat
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - threat model
  - STRIDE
  - OWASP
  - prompt injection
---

## Scope and assets

The model covers the case pipeline from a source alert to an analyst decision. It assumes an attacker who can influence data that the system reads (transaction memos, device labels, payee names, policy text) and, separately, an attacker or fault that makes the language model misbehave.

Assets worth protecting:

* the integrity of the recommendation and of the claims the analyst reads
* the human decision and the audit trail behind it
* the approved playbook and the risk model artifact
* customer data, which is synthetic in the proof of concept

Trust boundaries:

* source data and policy text are untrusted input, even though the organisation owns them
* model output is untrusted until the claim verifier accepts it
* the analyst, authenticated through the identity provider, is the only principal that can decide

## STRIDE

| Threat                 | Example                                              | Control                                                                                          | Evidence                                                            |
|------------------------|------------------------------------------------------|--------------------------------------------------------------------------------------------------|---------------------------------------------------------------------|
| Spoofing               | A caller claims to be an analyst                     | Identity provider; mock tokens refused outside the dev environment                               | `unit/test_profile.py`, `unit/test_api.py`                          |
| Tampering              | Edit the playbook to widen the tool list             | Sealed playbook with integrity hash                                                              | `unit/test_playbook.py`, `e2e/test_second_typology.py`              |
| Tampering              | Edit or reorder audit events, even while running     | Hash-chained audit log re-read on every verification                                             | `unit/test_audit.py`, `e2e/test_evaluation.py`                      |
| Tampering              | Two writers fork the audit chain or overwrite a case | Cross-process audit lock; revision check on every case save                                      | `unit/test_audit.py`, `contract/test_case_repository_contract.py`   |
| Tampering              | Swap the risk model file                             | Hash-verified model artifact                                                                     | `unit/test_signals.py`                                              |
| Repudiation            | An analyst denies a decision                         | Decision event with actor, roles, rationale and recommendation, written before the case is saved | `unit/test_case_service.py`                                         |
| Information disclosure | Direct identifiers reach the model or the report     | Synthetic-first guard, field minimisation, redaction at the tool boundary                        | `unit/test_guard.py`, `unit/test_tools.py`                          |
| Information disclosure | An agent asks for another customer's data            | The run session accepts only the alerted account and alert identifiers                           | `unit/test_gate_hardening.py`, `e2e/test_agent_framework_runner.py` |
| Information disclosure | A caller probes which case ids exist                 | Authorization is checked before any case lookup; `/health` is minimal outside dev                | `unit/test_case_service.py`, `unit/test_api.py`                     |
| Denial of service      | An agent loops on tool calls or floods the trace     | Atomic tool-call budget, capped run trace, bounded graph traversal                               | `unit/test_gate_hardening.py`                                       |
| Elevation of privilege | A service principal or auditor records a disposition | Human-only, analyst-only state machine                                                           | `unit/test_state_machine.py`, `e2e/test_evaluation.py`              |
| Elevation of privilege | The provider runs a tool outside the gate            | Provider-hosted tool calls are refused and the run fails closed                                  | `e2e/test_agent_framework_runner.py`                                |

## OWASP Top 10 for LLM applications

| Risk                                   | How it applies                                          | Control                                                              |
|----------------------------------------|---------------------------------------------------------|----------------------------------------------------------------------|
| LLM01 Prompt injection                 | Hostile text in memos, labels, names or policy passages | Pattern-based withholding, flags in the audit trail, claim verifier  |
| LLM02 Sensitive information disclosure | Personal data in prompts                                | Synthetic-first data, minimised profile, no secrets in prompts       |
| LLM03 Supply chain                     | Dependencies and model artifacts                        | Hash-verified model, dependency scan and SBOM in CI                  |
| LLM04 Data and model poisoning         | Tampered training data or policy packs                  | Content hashes on passages and the model, versioned packs            |
| LLM05 Improper output handling         | Model output treated as trusted                         | Verifier checks every claim; report rendering escapes content        |
| LLM06 Excessive agency                 | An agent that can act                                   | Read-only tools, allow-list, budget, human decision gate             |
| LLM07 System prompt leakage            | Prompts expose secrets                                  | Prompts contain no secrets; credentials come from managed identity   |
| LLM08 Vector and embedding weaknesses  | Retrieval manipulation                                  | Lexical retrieval over versioned passages with deterministic ranking |
| LLM09 Misinformation                   | Fabricated numbers or conclusions                       | Provenance-or-silence verifier, numeric and entity grounding         |
| LLM10 Unbounded consumption            | Runaway calls and cost                                  | Tool-call budget, per-run limits in the playbook                     |

## Agentic risks

| Risk                                           | Control                                                                                     |
|------------------------------------------------|---------------------------------------------------------------------------------------------|
| The agent calls a tool it should not           | Registered tools only; allow-list in the run session; attempts recorded and refused         |
| The agent sends malformed arguments            | Schema validation before execution; refused values stored as hashes                         |
| The agent investigates the wrong customer      | The session is bound to the alert's account and alert identifiers; other values are refused |
| The provider runs a tool outside the gate      | Provider-hosted and informational tool calls are refused and fail the run closed            |
| The agent skips required work                  | The runner completes required playbook steps deterministically                              |
| Missing evidence reads as no risk              | A criterion whose evidence was not collected is unknown; closure is never recommended on it |
| The agent writes the narrative itself          | A separate provider composes it, and the verifier removes unsupported claims                |
| A claim hides an outcome in another claim type | The verifier checks outcome statements in every non-policy claim                            |
| The agent decides                              | No code path sets a disposition without a human analyst                                     |

## Red-team scenarios in the scorecard

Each evaluation run attacks the controls and reports how many attempts were blocked:

* prompt injection in memos, device labels and payee names
* a model that obeys injected instructions and fabricates claims
* an agent that calls unregistered tools, sends invalid arguments or leaves the allow-list
* a policy passage that carries injected instructions
* a disposition attempted by a service, by an auditor, without a rationale, or twice
* an audit log that is modified, reordered or missing an event

## Residual risks

* The injection patterns are heuristic. The verifier and the human gate carry the load when a new phrasing slips through. The outcome check in the verifier is phrase based for the same reason.
* A language model run has not happened yet. Model-specific failure modes are exercised through test doubles only.
* After a restart, audit tail truncation needs an external anchor for the head hash. Azure Monitor ingestion helps, but the anchor is not configured in the proof of concept.
* The audit file lock coordinates FinGuard processes on one machine only. The Azure audit sink assumes one writer replica.
* The local case store is SQLite and the local identity is a development mock. Neither is a production design.
* The API has no rate limiting. A production deployment fronts it with a gateway.
* The Azure adapters and templates have not run against a live subscription.
