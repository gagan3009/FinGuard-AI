---
title: Controls matrix
description: Every FinGuard AI control, where the code enforces it and which automated tests fail when it breaks
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: reference
keywords:
  - controls
  - responsible AI
  - Wolfsberg
  - verification
---

## How to read this matrix

Each row is a control that the code enforces, not a policy that people are asked to follow. The third column lists the tests that fail if the control stops working. Paths are relative to `src/finguard` for code and `tests` for tests.

Run the whole set with `python -m pytest -q`. The evaluation harness re-checks the headline controls on every run and reports them in the scorecard (see the [evaluation guide](../evaluation/evaluation-guide.md)).

## Controls

| Control                                                            | Enforced in                                                          | Tests that fail if it breaks                                                                            |
|--------------------------------------------------------------------|----------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------|
| Synthetic-first data guard                                         | `controls/guard.py`, `adapters/local/source.py`, `config/factory.py` | `unit/test_guard.py`, `unit/test_lakehouse.py`                                                          |
| Untrusted text is sanitised at the tool boundary                   | `controls/sanitize.py`, `agent/tools.py`                             | `unit/test_sanitize.py`, `unit/test_tools.py`, `unit/test_gate_hardening.py`, `e2e/test_adversarial.py` |
| Policy identifiers are validated, never rewritten                  | `agent/tools.py`, `adapters/local/knowledge.py`                      | `unit/test_gate_hardening.py`, `unit/test_knowledge.py`                                                 |
| Tools are read-only, allow-listed and validated                    | `agent/tools.py`, `agent/session.py`                                 | `unit/test_tools.py`, `unit/test_gate_hardening.py`, `e2e/test_agent_framework_runner.py`               |
| Tool calls are bound to the case being investigated                | `agent/session.py`, `agent/runner.py`                                | `unit/test_gate_hardening.py`, `e2e/test_agent_framework_runner.py`                                     |
| Tool-call budget holds under concurrency; refused calls are traced | `agent/session.py`, `agent/maf_runner.py`                            | `unit/test_gate_hardening.py`, `e2e/test_agent_framework_runner.py`                                     |
| Refused arguments are redacted, bounded and capped                 | `agent/session.py`                                                   | `unit/test_gate_hardening.py`, `e2e/test_agent_framework_runner.py`                                     |
| A tool call the provider ran itself fails the run closed           | `agent/maf_runner.py`                                                | `e2e/test_agent_framework_runner.py`                                                                    |
| Playbook is approved and sealed                                    | `agent/playbook.py`                                                  | `unit/test_playbook.py`, `e2e/test_second_typology.py`                                                  |
| Customer profile is minimised                                      | `agent/tools.py`                                                     | `unit/test_tools.py`                                                                                    |
| Risk comes from validated signals, never the LLM                   | `agent/recommend.py`, `evidence/verifier.py`                         | `unit/test_verifier.py`, `e2e/test_alert_to_decision.py`                                                |
| Missing evidence is never read as no risk                          | `agent/recommend.py`                                                 | `unit/test_recommend.py`                                                                                |
| Every claim cites evidence or is removed                           | `evidence/verifier.py`, `services/cases.py`                          | `unit/test_verifier.py`, `e2e/test_adversarial.py`                                                      |
| No claim type can carry an outcome the engine did not reach        | `evidence/verifier.py`                                               | `unit/test_verifier.py`                                                                                 |
| Claim severity cannot be understated                               | `evidence/verifier.py`                                               | `unit/test_verifier.py`                                                                                 |
| Removed claims and failure reasons carry no hostile text           | `evidence/verifier.py`, `services/cases.py`                          | `unit/test_verifier.py`, `unit/test_case_service.py`                                                    |
| Verifier fails closed on any fault                                 | `evidence/verifier.py`                                               | `unit/test_verifier.py`                                                                                 |
| Recommendation is computed by a rule engine                        | `agent/recommend.py`                                                 | `unit/test_determinism.py`, `e2e/test_alert_to_decision.py`                                             |
| Only a human analyst can decide a case                             | `controls/state_machine.py`, `services/cases.py`                     | `unit/test_state_machine.py`, `unit/test_case_service.py`, `unit/test_api.py`                           |
| A decision is audited before it is saved                           | `services/cases.py`                                                  | `unit/test_case_service.py`                                                                             |
| Concurrent writers cannot overwrite a decision                     | `services/cases.py`, `adapters/local/casestore.py`                   | `unit/test_case_service.py`, `contract/test_case_repository_contract.py`                                |
| Role-based access to cases, audit and scorecard                    | `services/cases.py`, `api/app.py`                                    | `unit/test_api.py`, `e2e/test_evaluation.py`                                                            |
| The unauthenticated health endpoint reveals nothing outside dev    | `api/app.py`                                                         | `unit/test_api.py`                                                                                      |
| Audit log is tamper evident, including while running               | `adapters/local/audit.py`                                            | `unit/test_audit.py`, `contract/test_audit_contract.py`, `e2e/test_evaluation.py`                       |
| A failed or damaged audit log stops recording                      | `adapters/local/audit.py`, `api/app.py`                              | `unit/test_audit.py`, `unit/test_api.py`                                                                |
| Configuration that weakens a control is refused                    | `config/profile.py`                                                  | `unit/test_profile.py`                                                                                  |
| Agent or model failure fails closed                                | `services/cases.py`, `agent/maf_runner.py`                           | `e2e/test_agent_framework_runner.py`, `unit/test_case_service.py`                                       |
| Same inputs give the same case draft                               | `agent/composer.py`, `evidence/store.py`                             | `unit/test_determinism.py`                                                                              |
| Risk model artifact is hash verified                               | `signals/model.py`                                                   | `unit/test_signals.py`                                                                                  |
| Adapters honour the port contracts                                 | `ports.py`, `adapters/`                                              | `contract/` (six modules, run against local and Azure adapters)                                         |
| Headline KPIs are scored against thresholds                        | `evals/`                                                             | `unit/test_scorecard.py`, `e2e/test_evaluation.py`                                                      |
| The scorecard cannot pass by omission                              | `evals/scorecard.py`, `evals/red_team.py`, `evals/harness.py`        | `unit/test_scorecard.py`, `e2e/test_evaluation_integrity.py`                                            |

## Wolfsberg principles to controls

The proposal (slide 11) commits to the Wolfsberg Group principles for using AI and machine learning in financial crime compliance. This table shows which controls serve each principle.

| Principle                      | Controls                                                                                        |
|--------------------------------|-------------------------------------------------------------------------------------------------|
| Legitimate purpose             | Sealed money-mule playbook, allow-listed read-only tools, no profiling tools                    |
| Proportionate use              | Synthetic-first data guard, customer profile minimisation, redaction at the tool boundary       |
| Design and technical expertise | Validated signals, deterministic recommendation engine, contract tests, evaluation scorecard    |
| Accountability and oversight   | Human decision gate, role-based access, tamper-evident audit, mandatory rationale               |
| Openness and transparency      | Source-linked claims, removed claims logged, audit export, published scorecard with limitations |

## What the controls do not cover

* The sanitiser and the injection patterns are heuristics. A new phrasing can slip past them. The claim verifier and the human gate are the controls that still hold in that case.
* The verifier's outcome check recognises phrases such as "we recommend closure" or "this case should be closed". A claim that conveys a different outcome in other words is not caught by it.
* After a restart, removing the newest audit events cannot be detected without anchoring the head hash outside the log. The scorecard states this limit. The audit file lock coordinates FinGuard processes on one machine; it does not work across machines.
* The provider-hosted tool check relies on the markers Agent Framework puts on tool calls. A provider that runs a tool without marking it is not detected.
* The deterministic composer is not a language model. Controls around model behaviour are exercised with test doubles until a model endpoint is available.
* The Azure adapters are tested against fakes. The Entra identity adapter, the Cosmos case store and the Log Analytics audit sink have also run against one live deployment (2026-12-11). The data-plane adapters (lakehouse, risk-model endpoint, graph, search) and the Foundry adapters have not run against any live service.
