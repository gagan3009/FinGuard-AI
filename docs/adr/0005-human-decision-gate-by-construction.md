---
title: ADR 0005 Human decision gate by construction
description: Decision that only an authenticated human analyst can set a case disposition, with a rationale, from pending review, enforced in the state machine and the service layer
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - human in the loop
  - case state machine
  - role-based access
  - disposition
---

## Status

Accepted.

## Context

The system advises and the institution decides. A recommendation or narrative that could move a case to a final state, through a service account, an agent, a wrong role mapping or an API client, would put an automated component into the accountable role. The guarantee has to hold for every client of the service (API, command line, tests, evaluation harness) and cannot rely on user interface behaviour.

## Decision

The disposition is set in one place. `apply_decision` in `src/finguard/controls/state_machine.py` is the only code that assigns a case disposition, and `CaseService.decide` in `src/finguard/services/cases.py` is its only caller.

* `require_human_analyst` demands a principal of kind `human` that holds the `analyst` role. A service principal is refused even when it holds the analyst role.
* The rationale must have at least 10 characters after trimming (`MIN_RATIONALE_LENGTH`). A shorter one raises `DecisionValidationError`.
* A decision is accepted only from `pending_review`. The states `approved`, `escalated`, `closed` and `failed` have no outgoing transitions, so a second decision raises `InvalidTransitionError`.
* Three roles exist (`Role` in `src/finguard/domain/models.py`). The analyst creates and reads cases, decides, records timing and reads the audit trail. The auditor reads cases and the audit trail and cannot create or decide. The agent is a service principal that may create and read cases and never decides.
* Authorization lives in the service layer, not in the API (`src/finguard/api/app.py`), so the command line, the API and the evaluation harness get the same guarantee. `CaseService.decide` checks the human analyst requirement before it looks the case up, so a caller without it learns nothing about which case identifiers exist. The API maps the errors to 401, 403, 404, 409, 422 and 503.
* A decision is audited before it is saved. `CaseService.decide` writes the `case.decision` event, then saves the case, and if the save fails it writes `case.decision.rolled_back` with the decision ID and the exception type. A decision therefore cannot exist without its audit event, and an audit failure (`AuditError`, HTTP 503) leaves the case undecided. A crash between the two writes leaves a decision event with no matching decision on the case, which a reviewer can see. The event also records the deciding principal's roles, which the evaluation checks.
* Decisions to one case are serialised in the process by a per-case lock, and the repository's revision check (compare and set on `Case.revision`) stops two processes from overwriting each other. The loser gets `ConflictError` (HTTP 409) and the audit trail shows the rolled-back attempt, so concurrent decisions produce exactly one recorded decision.
* The dispositions are `approve`, `escalate` and `close`. Approve records acceptance of the package as drafted (`POL-DISP-001` in the neutral pack), and `CaseService.decide` counts it as agreeing with the recommendation. The `case.decision` audit event keeps the action, the rationale, the recommended action and the agreement flag, so an override stays visible. The code has no outbound integration: nothing is filed or sent automatically.

## Consequences

Positive:

* No component other than a human analyst produces a disposition. The evaluation harness exercises the gate with a stand-in analyst principal and labels those decisions as simulated in the scorecard.
* An analyst who departs from the recommendation leaves a visible record.
* The refusals are tested at three layers: the state machine, the service and the HTTP API.

Negative:

* The gate is only as strong as the identity behind it. The development identity provider is a mock, refused outside the `dev` environment. A deployment needs Entra and a correct role mapping.
* There is no second-reviewer step, reopen or appeal path. Decisions are terminal.
* The rationale check is a length check. It cannot judge quality, and an analyst can approve without reading the evidence.
* The gate protects the code paths, not the store. Someone with direct write access to the case store can alter a case, so store permissions and the audit chain (ADR 0008) still matter.
* A crash between the audit write and the save is visible but not repaired automatically for decisions. Creation is repaired: retrying `create_case` completes any audit events a crash left out.

## Alternatives considered

* Auto-close low-risk cases. Rejected: it puts an automated component in the accountable role, and a verifier miss would become a missed alert.
* Enforce the gate in the API or the UI only. Rejected: other clients would bypass it.
* Let a service principal with the analyst role decide. Rejected: a role mapping can be wrong, so the principal kind is checked separately.
* Require a second approver for every decision. Not adopted: the proof of concept has no confirmed requirement for it, and an institution can add the step in its own workflow.

## Verification

* `src/finguard/controls/state_machine.py`: human and role check, rationale length and the transition table.
* `src/finguard/services/cases.py`: role sets, `decide` with its audit-first ordering, per-case lock and rollback event, and the `case.decision` audit event.
* `src/finguard/api/app.py`: error mapping and the decision endpoint.
* `tests/unit/test_state_machine.py`: service principals, missing roles, short rationales and terminal states.
* `tests/unit/test_case_service.py`: agent and auditor refused (before any case lookup), override recorded, roles recorded, second decision refused, exactly one winner among concurrent decisions, an audit failure leaves the case undecided, and a save failure or conflict is audited as rolled back.
* `tests/unit/test_api.py`: 401, 403, 409, 422 and 503 behaviour through HTTP.
* `tests/e2e/test_evaluation.py`: the human-review KPI and the unauthorised-decision attacks hold, using `src/finguard/evals/red_team.py`.
