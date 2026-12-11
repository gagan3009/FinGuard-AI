---
title: ADR 0004 Models score, rules recommend, the agent assembles evidence, the language model explains
description: Decision to separate risk scoring, the advisory recommendation, evidence assembly and narrative writing into four components with different authority
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - risk scoring
  - rule engine
  - deterministic baseline
  - explainability
---

## Status

Accepted.

## Context

A single language model that finds the risk, recommends the outcome and writes the story produces fluent conclusions that nobody can reproduce or audit. The recommendation steers analyst attention, so it must be reproducible, explainable by policy and independent of the model that writes the narrative.

## Decision

Four components hold separate authority.

* Validated signals score. `src/finguard/signals` computes account features through `SourceConnector` (`features.py`), evaluates five versioned rules (`rules.py`, ruleset 1.0.0) and scores a gradient-boosting model with SHAP reason codes (`model.py`). `LocalSignalService` in `src/finguard/adapters/local/signals.py` returns every rule result, triggered or not, plus the model result when a model artifact is loaded.
* A rule engine recommends. `evaluate_criteria` in `src/finguard/agent/recommend.py` applies the criteria and decision rule of the sealed playbook to signals and graph findings. In the money-mule playbook, three or more of four criteria met means escalate, one or none means close, and anything else means insufficient evidence. The result is stored as evidence of kind `recommendation`, with the policy passage behind each criterion, so claims can cite it.
* Missing evidence is unknown, not clean. A criterion is evaluated only when the tool that produces its evidence ran in this run, and only signals and graph findings whose subject is the alerted account count. Otherwise the criterion is recorded as not evaluated (`CriterionResult.evaluated` is false and `Recommendation.criteria_unevaluated` counts it). Not-evaluated criteria are neither met nor unmet: the engine recommends closure only if the outcome would still be closure were every unknown criterion met, and it reports lower confidence when any was unknown. With no evidence at all the result is `insufficient_evidence`, never `close`. The rationale names the criteria that could not be evaluated, and the case workspace shows them as not evaluated.
* The agent assembles evidence. It runs read-only tools (ADR 0002). It neither scores nor decides.
* The language model explains. A `ModelProvider` writes narrative claims from the evidence bundle. The prompt in `src/finguard/agent/prompting.py` tells it to restate the engine's recommendation with a canonical phrase. The verifier (ADR 0003) requires risk claims to cite validated signals and recommendation claims to match the engine's action.

`DeterministicModelProvider` in `src/finguard/agent/composer.py` writes the claims from templates. The same evidence always yields the same claims, so it is the regression baseline for any language model run. Evidence IDs derive from a hash of kind, tool, arguments and content, not from retrieval time, so the same alert yields the same bundle hash across runs.

## Consequences

Positive:

* The recommendation is reproducible and traceable to a criterion and a policy passage. Swapping or breaking the model does not change it.
* Analysts see reason codes (rule observations and SHAP contributions) instead of a bare score.
* The deterministic baseline makes regressions visible without a model endpoint.

Negative:

* The engine supports three criterion kinds: a signal check, shared devices and a linked community. A new kind needs code in `recommend.py`.
* Thresholds live in the rules code and the sealed playbook and are set against the synthetic scenario only. That scenario separates the classes cleanly, so detection figures are sanity checks (ADR 0010).
* Without a model artifact only rules run, and the criterion that needs the model score is not evaluated. It counts as unknown, which can lower the outcome to insufficient evidence but never to closure on that criterion's account.
* A language model adds explanation, not insight. A risk it perceives that the signals missed does not reach the case.

## Alternatives considered

* Let the language model score and recommend. Rejected: unreproducible and not verifiable against evidence.
* Use the model score alone as the recommendation. Rejected: no link to policy and no reason a reviewer can follow.
* Use rules without a model. Rejected: it would drop the multivariate score and the SHAP reason codes. The rules remain the fallback when no artifact exists.

## Verification

* `src/finguard/signals/rules.py`, `src/finguard/signals/model.py` and `src/finguard/signals/features.py`: rules, model with SHAP reason codes and hash-verified artifact, features.
* `src/finguard/agent/recommend.py`: the rule engine, including the handling of criteria whose evidence was not collected.
* `src/finguard/agent/composer.py`: the deterministic baseline.
* `tests/unit/test_signals.py`: rule boundaries, reason codes and the model artifact hash check.
* `tests/unit/test_recommend.py`: no evidence gives insufficient evidence, not closure; unknown criteria never count as unmet; signals about another account are ignored.
* `tests/unit/test_determinism.py`: identical evidence IDs, claims and bundle hashes across runs, clocks and runtimes.
* `tests/e2e/test_alert_to_decision.py`: showcase alerts yield the expected recommendations, and risk figures trace to validated signals.
