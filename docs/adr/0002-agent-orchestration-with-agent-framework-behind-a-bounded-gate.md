---
title: ADR 0002 Agent orchestration with Microsoft Agent Framework behind a bounded gate
description: Decision to run investigations through an agent whose every tool call passes an allow-list, a call budget and schema validation, with deterministic completion of required steps
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - Microsoft Agent Framework
  - bounded agency
  - tool allow-list
  - run trace
---

## Status

Accepted.

## Context

The investigation needs an agent that selects and runs tool calls. An agent can skip required steps, call tools it should not, send malformed or hostile arguments, or loop. Microsoft Agent Framework supplies the agent and function-calling machinery. It does not know the approved playbook's allow-list or call budget, and the evidence bundle has to be complete and reproducible whatever the model does.

## Decision

Two `PlaybookRunner` implementations share one gate. `ScriptedPlaybookRunner` in `src/finguard/agent/runner.py` runs the approved playbook steps in order. `AgentFrameworkRunner` in `src/finguard/agent/maf_runner.py` lets an Agent Framework `Agent` choose the calls, with the sealed plan in its instructions.

* Every call from either runner goes through `RunSession.call` in `src/finguard/agent/session.py`. It checks the playbook allow-list, then the call budget, then tool registration, then parses the arguments against the tool's Pydantic model (`extra="forbid"`, identifier patterns), then checks the case scope, and only then runs the tool. A refused call raises `ToolNotAllowedError` and is recorded in the run trace.
* Parsing and execution are separate steps (`ToolRegistry.parse` and `ToolRegistry.execute`). Only a parse failure is an argument refusal. A `ValidationError` raised inside a tool is a failed call that ran, and is traced as allowed with its error.
* The session is bound to the case. The runners pass the alert's `alert_id` and `account_id` as the scope, and a call that names any other value for those arguments is refused. An agent therefore cannot pull evidence about another customer into this case.
* The budget counts every attempt, refused or not, under a lock, so concurrent calls cannot overrun it. The trace itself is capped at four times the budget, and refused calls beyond the cap are counted in a single `gate:suppressed` record instead of being stored, so a hostile agent cannot grow the case record without bound.
* The eleven tools are read-only. `ToolRegistry` in `src/finguard/agent/tools.py` refuses to hold a tool that is not read-only.
* The framework rejects unregistered tool names and schema-invalid arguments before any function runs. After the run, `AgentFrameworkRunner` reads the response messages and records those attempts in the run trace through `RunSession.refuse`.
* A tool call that the provider ran or reported itself (a hosted function call, an informational call, or MCP, code-interpreter, search, shell or computer tool calls) did not pass the gate. The runner records it as refused and fails the run closed, rather than trusting evidence it cannot attribute.
* Refused arguments are redacted and bounded. Only argument names that some registered tool accepts are kept, at most eight of them, and the rest are counted. Identifier-like values stay readable, anything else is stored as `[redacted:` followed by a 12-character hash, and containers and out-of-range numbers are stored as their shape only, so a hostile payload is not persisted but can still be matched.
* Required playbook steps that the agent skipped are completed deterministically after the run. They appear in the trace as `completion:<step id>`, next to the agent's own `agent:<n>` calls. If a required step fails, the run fails and the case is stored as failed with the calls recorded so far (`InvestigationError.run_trace`).
* The agent never composes the verified narrative. The runner ignores the agent's final text and calls the configured `ModelProvider` once the evidence is complete. The claim verifier then checks the draft (see ADR 0003).
* `PlaybookFollowingChatClient` is an offline stand-in that issues the playbook steps in order. It is not a language model. Tests and demonstrations use it.
* The runner takes either a reusable `chat_client` or a `chat_client_factory`. Async service clients are not safe to share across event loops, and `run_sync` creates a new loop for each call, so the factory is called inside the loop that runs the agent and the client it returns is closed afterwards. A factory failure becomes an `InvestigationError` and the case is stored as failed. A client passed as `chat_client` is the caller's and is never closed by the runner. The Azure adapter uses the factory.

## Consequences

Positive:

* A misbehaving or manipulated agent cannot widen its tools, write anything, reach another customer's data or shape the evidence bundle. Its attempts are refused and traced.
* Refused attempts are visible to reviewers: the `evidence.collected` audit event carries the `refused_calls` count, and a failed case keeps the calls made before the failure.
* With the offline client, the agent-driven run yields the same evidence IDs as the scripted run for the same alert.
* The orchestrator is replaceable. Foundry Agent Service is the mapped Azure target, and the gate stays the same.

Negative:

* The plan is in the agent's instructions, so the agent adds little beyond ordering. The value of a language model as planner is unproven because no language model has run.
* Refused calls count against the budget. If an agent exhausts it before the required steps are done, the completion step is refused too and the case is stored as failed.
* The runner relies on Agent Framework behaviour (function invocation layer, rejection of unregistered tools and invalid arguments, and the `hosted` and `informational_only` markers on tool calls). Tests exercise it through the offline client only. A provider that executes a tool without marking it is not detected by this check.
* Deterministic completion can hide how little the agent did. The trace keeps the split visible.

## Alternatives considered

* Scripted runner only. Deterministic, but it gives no agent behaviour to evaluate. It stays as the default and the regression baseline.
* Framework defaults with no gate. Rejected: allow-list, budget and trace would depend on framework behaviour and model compliance.
* Trust the model to finish the plan. Rejected: a skipped step would silently weaken the evidence.
* Let the agent write the narrative in the same loop. Rejected: the narrative must be a separate artifact that the verifier can check.
* Trust the identifiers the agent supplies. Rejected: a schema-valid account identifier is still the wrong customer, so the case scope is enforced in the session.

## Verification

* `src/finguard/agent/session.py`: allow-list, budget, case scope, run trace, `refuse`, argument redaction and the trace cap.
* `src/finguard/agent/maf_runner.py` and `src/finguard/agent/runner.py`: the two runners and the shared `finalize` step.
* `src/finguard/agent/tools.py`: the eleven read-only tools, the registry guard and the parse and execute split.
* `tests/e2e/test_agent_framework_runner.py`: evidence parity with the scripted run, completion of skipped steps, refusal and audit of unregistered, out-of-allow-list and out-of-scope calls, no persistence of invalid payloads, fail-closed on agent failure and on provider-hosted tool calls, and a client built inside the running loop and closed after a factory run.
* `tests/unit/test_tools.py` and `tests/unit/test_gate_hardening.py`: read-only registry, allow-list, invalid arguments, case scope, the atomic budget under concurrent calls, handler errors that are not refusals, bounded refusal records and the trace cap.
* `src/finguard/evals/red_team.py`: the `tool_abuse` scenario that the scorecard reports.
