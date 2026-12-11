---
title: Demo script
description: A 20-minute walkthrough of the FinGuard AI proof of concept that shows the workflow, the controls and the limits
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: how-to
keywords:
  - demo
  - walkthrough
  - showcase alerts
---

## Before you start

Prepare the data, the risk model and three investigated cases with one command. It is safe to run again.

```powershell
python -m finguard.cli demo
python -m finguard.cli eval run --shifted-data data/synthetic/shifted --out artifacts
python -m finguard.cli serve --port 8000
```

Open the case workspace in a browser. The development login offers an analyst, an auditor and a service account.

> [!NOTE]
> All data is synthetic. Say so at the start. Nothing in the demo is a performance claim.

## Storyline

The detection platform raised an alert. Today an analyst gathers context from five systems before deciding. FinGuard AI assembles that context into a case with every statement tied to evidence, and the analyst still decides.

## Three alerts

| Alert        | Story                   | Recommendation | What to show                                                          |
|--------------|-------------------------|----------------|-----------------------------------------------------------------------|
| SYN-ALR-0019 | Money mule network      | Escalate       | Rapid pass-through, shared devices, collector payee, linked ring      |
| SYN-ALR-0032 | One-off property sale   | Close          | Large inflow that looks risky but has no network and an older account |
| SYN-ALR-0015 | Students sharing a flat | Close          | Shared device that is a household, not a ring                         |

For each alert:

1. Open the case. Point at the recommendation and the criteria that were met, with the policy passage behind each one.
2. Click a claim. Show the evidence it cites and the source system.
3. Show the relationship graph for the mule case. Explain that the graph is evidence, not a score.
4. Open the removed claims panel, if any. Explain that a claim without evidence never reaches the analyst.
5. Record a decision as the analyst. Show that a rationale is required.

## Controls to demonstrate

* Sign in as the auditor and try to decide a case. The system refuses.
* Verify the audit chain. Show the decision event with the actor and rationale.
* Show the playbook. Explain that it is approved, sealed and read-only.
* Run a second typology without touching the core:

  ```powershell
  python -m finguard.cli investigate --profile configs/client-b-structuring.yaml --alert SYN-ALR-0019
  ```

## Scorecard

Open the scorecard page. Walk through it in this order.

1. The KPIs that are measured: citation coverage, unsupported high-severity claims, human review.
2. The two KPIs marked not measured. Explain that they need analyst sessions and that the protocol is ready.
3. The adversarial table. Explain what each attack tried to do.
4. The shifted dataset. Recall drops when signals weaken. Explain why the scorecard shows it.
5. The limitations list. Read it aloud.

## What to say at the end

Proven here:

* the workflow from alert to audited decision runs end to end
* every claim in a delivered case is traceable or removed
* no disposition exists without a human analyst
* a second typology needs only data files

Not proven yet:

* behaviour with a language model, which needs a model endpoint
* time savings and usefulness, which need analyst sessions
* the Azure adapters and templates, which need a sandbox subscription
* detection quality on real data

The [readiness checklist](readiness-and-scale-out.md) lists the work between this proof of concept and a pilot.
