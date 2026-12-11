---
title: ADR 0010 Evaluation harness and a scorecard that reports not measured instead of estimating
description: Decision to score the proof of concept against thresholds with a seeded harness, to report KPIs that need people as not measured, and to state limitations in the output
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - evaluation
  - scorecard
  - KPI
  - red team
---

## Status

Accepted.

## Context

The proposal sets targets for faster handling, analyst usefulness, citation coverage, unsupported high-severity claims and human review. Two of these depend on analysts' time and judgement, which a synthetic run cannot supply. A number invented to fill the gap would look like evidence and mislead a sponsor. The evaluation must also show that the controls hold when attacked, and it must not trust the pipeline it grades.

## Decision

`src/finguard/evals` runs seeded cases through every stage and writes a scorecard. `finguard eval run` is the entry point, and `GET /api/scorecard` serves the result to analysts and auditors.

* Targets live in `configs/thresholds.yaml`, loaded by `thresholds.py`: five KPIs and thirteen supporting metrics, each with a target, an operator, a unit, a minimum sample size and a method. The status is `proposed` until the sponsor ratifies it. A null target means report only. The harness hard-codes no target.
* A metric is `not_measured` and carries no number when it has no data or fewer observations than `min_samples`. Faster handling needs timing events recorded in SME sessions (case opened to context complete, workspace against siloed lookups) in the case database. Usefulness needs SME ratings. Neither is estimated, and the notes say how many more observations are needed.
* Citation coverage is measured before removal, from the verifier verdicts on all generated claims, so a model that fabricates scores low even though the analyst never sees the fabrication. The high-severity claims the verifier removed are reported next to it.
* Unsupported high-severity claims are counted by re-verifying the delivered claims with a fresh `ClaimVerifier` against the stored evidence (`facts.py`). Severity is the verifier's effective severity, not the claim's own (ADR 0003), and the sample size is the number of high-severity claims, so a run with none reads `not_measured` rather than an unearned pass. Human review counts the dispositions that have a `case.decision` audit event by a human principal who held the analyst role.
* The red-team suite in `red_team.py` attacks six controls: hostile data, an obedient model, tool abuse, a poisoned policy passage, unauthorised decisions and audit tampering. Each attempt counts as blocked only if its own refusal is on record: tool abuse requires each forbidden call to be refused for the right reason and checks that no tool ran or produced evidence outside its playbook's allow-list, and the poisoned-policy scenario requires the targeted passage itself to be flagged and withheld wherever it appears. The end-to-end tests reuse its attack doubles, and mutation tests prove the suite reports a failure when the allow-list or the sanitiser is broken.
* The scorecard requires every expected scenario. A scenario that did not run, or made no attempts, counts as one unblocked attempt, so it cannot disappear from the ratio. A labelled case that failed to complete counts as not escalated, so a failed mule is a missed detection rather than a case that drops out of recall. A consistency repeat that fails, or delivers no claims, scores the alert zero.
* The harness decides cases through a stand-in analyst, repeats runs for a consistency metric and can evaluate a shifted dataset next to the standard one. Its scratch stores live in a new directory inside the work directory it is given, removed afterwards unless `--keep-work` is set. It never deletes anything it did not create.
* `scorecard.py` puts the mode (deterministic or LLM), the thresholds status and the limitations into the output: synthetic data, simulated analyst decisions, sanity-check detection, the baseline composer, not-measured KPIs and proposed thresholds. `--strict` exits non-zero on a failed metric or attack, and the CI workflow includes that form.

## Consequences

Positive:

* The scorecard cannot overstate. A KPI without data reads `not_measured`, and the raw timings that SME sessions produce become the evidence.
* Coverage and the unsupported-claim count do not depend on the run that produced the case.
* A regression in a control fails the strict run.
* Limitations travel with the numbers, in both the JSON and the Markdown output.

Negative:

* The headline value claims, faster handling and usefulness, stay unproven until SME sessions happen. The proof of concept shows mechanics, not time saved.
* The harness analyst is simulated. The human-review KPI shows that no disposition exists without a human decision event, not how analysts behave.
* Detection metrics on synthetic data are sanity checks. The standard scenario separates the classes cleanly, and the shifted dataset exists to show what happens when the signals weaken.
* The thresholds are proposed, so a pass is not acceptance until they are ratified.
* The deterministic baseline says nothing about a language model. A run in LLM mode is still needed (ADR 0011).

## Alternatives considered

* Estimate time savings from assumptions. Rejected: an assumed saving presented as a result is not evidence.
* Report pass or fail without sample sizes or methods. Rejected: a reader cannot judge the figures.
* Measure citation coverage after removal. Rejected: removed claims would no longer count, which hides fabrication.
* Reuse the case's own verifier run for the unsupported-claim KPI. Rejected: the grader would grade itself.

## Verification

* `src/finguard/evals/thresholds.py`, `src/finguard/evals/facts.py`, `src/finguard/evals/scorecard.py`, `src/finguard/evals/harness.py`, `src/finguard/evals/red_team.py` and `src/finguard/evals/metrics.py`: the harness modules.
* `configs/thresholds.yaml`: the proposed targets, sample sizes and methods.
* `tests/unit/test_scorecard.py`: not-measured handling, operators, each KPI computation, missing or empty attack scenarios, failed labelled cases and rendering with limitations.
* `tests/unit/test_eval_metrics.py`: percentile, overlap, confusion and ratio helpers.
* `tests/unit/test_cli.py`: `finguard eval run` writes the scorecard, and `--strict` fails when a target is unreachable.
* `tests/e2e/test_evaluation.py`: no metric or attack fails on a sample run, SME KPIs are not estimated, the scorecard round-trips and only reviewers read it through the API, and a forged delivered claim is counted.
* `tests/e2e/test_evaluation_integrity.py`: the harness never deletes files it did not create, failed or empty consistency repeats score zero, and the red-team suite reports a failure when the allow-list or the sanitiser is broken.
