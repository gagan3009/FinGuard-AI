---
title: Evaluation guide
description: How FinGuard AI is scored against the proposal KPIs, how to run the harness, and what each result does and does not show
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: how-to
keywords:
  - evaluation
  - scorecard
  - KPI
  - thresholds
---

## Run the scorecard

```powershell
python -m finguard.cli eval run --shifted-data data/synthetic/shifted --out artifacts
```

The command investigates every synthetic alert, plays an analyst that follows each recommendation, attacks the controls, and writes two files.

* `artifacts/scorecard.json` is read by the API (`GET /api/scorecard`) and by the UI.
* `artifacts/scorecard.md` is for reviewers.

Useful options:

| Option             | Purpose                                                                |
|--------------------|------------------------------------------------------------------------|
| `--alerts N`       | Evaluate N alerts, showcase alerts first, for a quick run              |
| `--repeat K`       | Runs per alert for the consistency check (default 3)                   |
| `--shifted-data P` | Second lakehouse with softened mule behaviour                          |
| `--ratings FILE`   | JSON list of SME usefulness ratings from 1 to 5                        |
| `--skip-red-team`  | Skip the adversarial scenarios                                         |
| `--keep-work`      | Keep the run's scratch stores and datasets under `artifacts/eval-work` |
| `--strict`         | Exit with an error when any measured metric or attack fails            |

CI runs the strict form against the deterministic baseline so a regression in a control fails the build.

The harness works in a new directory inside `artifacts/eval-work` and removes only that directory when it finishes. It never deletes files that were already there, so pointing the work directory at a folder with other content is safe.

## KPIs from the proposal

Slide 12 sets planning targets. The thresholds live in `configs/thresholds.yaml` and are marked `proposed` until the Align gate ratifies them.

| KPI                              | Target      | How it is measured                                                             | Measured by the harness |
|----------------------------------|-------------|--------------------------------------------------------------------------------|-------------------------|
| Faster handling                  | 30% or more | Median time to context, case workspace against siloed lookups, in SME sessions | Only with SME sessions  |
| Analyst usefulness               | 80% or more | Share of ratings of 4 or 5 against the rubric                                  | Only with SME ratings   |
| Citation coverage                | 95% or more | Share of generated claims that cite supporting evidence, before removal        | Yes                     |
| Unsupported high-severity claims | 0           | Delivered high-severity claims that fail an independent re-verification        | Yes                     |
| Human review                     | 100%        | Dispositions backed by a human analyst decision event in the audit log         | Yes                     |

Supporting metrics: tool calls outside the allow-list, adversarial attempts blocked, audit tampering detected, cases completed, narrative consistency, detection precision and recall on synthetic roles, latency, lookups replaced per case.

## Not measured is a result

Two KPIs need people. The harness never estimates them from assumptions. Without enough sessions or ratings the scorecard reports `not_measured` and says how many more observations it needs. A reported reduction in handling time is credible only when analysts produced it, so the proof of concept records the raw timings instead of modelling them.

The [SME protocol](sme-protocol.md) describes how to collect the timings and ratings.

## Reading the results honestly

* Citation coverage is measured before the verifier removes claims. A model that fabricates often scores low here even though the analyst never sees the fabrication. The scorecard also reports how many high-severity claims the verifier stopped.
* The unsupported-claims KPI re-verifies the delivered narrative with a fresh verifier. It does not trust the run that produced the case. Severity is the verifier's own derived severity, not what a claim says about itself, and the KPI counts how many high-severity claims it checked. A run with none reads `not_measured` instead of passing a zero target with nothing examined.
* The scorecard cannot pass by omission. A red-team scenario that did not run, or made no attempts, counts as an unblocked attempt. A labelled case that failed to complete counts as not escalated, so a missed mule lowers recall. A consistency repeat that fails or delivers no claims scores zero for that alert.
* The analyst in the harness is simulated. The human-review KPI shows that no disposition exists without a human decision event from an analyst, not how analysts behave.
* The standard synthetic scenario is easy by design. The shifted dataset shows what happens when the signals weaken: precision stays high and recall drops. Treat detection numbers as a sanity check.
* The deterministic composer is the regression baseline. It does not show that a language model meets the targets.

## Evaluation modes

| Mode          | Profile setting                                        | Use                                                     |
|---------------|--------------------------------------------------------|---------------------------------------------------------|
| Deterministic | `adapters.model: deterministic`                        | CI regression baseline, offline                         |
| LLM           | `adapters.model: openai_compatible` or `foundry`       | Validate gate, with a local endpoint or a Foundry model |
| Replay        | `model.cassette_mode: replay` with a recorded cassette | Re-run an LLM evaluation in CI without a live endpoint  |

To evaluate with a language model, copy `configs/dev-local.yaml`, set the model section, and run the same command with `--profile`. Record a cassette on the first run so later runs are repeatable.

## Adding or changing a metric

1. Add the metric to `configs/thresholds.yaml` with a name, target, operator, unit and method.
2. Add its computation in `src/finguard/evals/scorecard.py`. A metric with a threshold but no computation fails loudly.
3. Add a unit test in `tests/unit/test_scorecard.py`.

## Red-team suite

The suite lives in `src/finguard/evals/red_team.py`. The end-to-end tests use the same attack doubles, so the scorecard and the tests cannot drift apart. See the [threat model](../security/threat-model.md) for the scenarios.
