---
title: SME protocol
description: How to collect baseline timings and usefulness ratings from subject-matter experts for the two KPIs the harness cannot measure
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: how-to
keywords:
  - baseline
  - usability
  - SME
  - rubric
---

## Purpose

Two proposal KPIs depend on people: faster handling and analyst usefulness. This protocol produces the raw data the scorecard needs. It runs at the Validate gate and needs a sponsor to arrange analyst time.

## Participants and sample

* at least 5 analysts or AML subject-matter experts
* at least 5 case sessions in each mode (case workspace and baseline) for timings
* at least 10 usefulness ratings, which can come from the same sessions

The thresholds file sets these minimums. Below them the scorecard shows `not_measured`.

## Timing sessions

The UI records two events for each session: case opened and context complete. A session in baseline mode uses the siloed lookups instead of the case workspace.

1. Pick synthetic alerts that were not used in any demo. Use the same alerts in both modes, in a counterbalanced order, so learning effects cancel out.
2. Ask the analyst to open the alert and say when they have enough context to decide. Context complete is the moment they say so.
3. In the case workspace, open the case and record the events. In baseline mode, the analyst queries each system through the baseline lookups (KYC, transactions, devices, network, policy).
4. Stop the clock at context complete. Decision time is recorded separately by the decision event.
5. The scorecard reports the median reduction between modes.

> [!NOTE]
> Time is only comparable when both modes use the same alerts, the same analysts and the same instructions. Record any deviation in the session notes.

## Usefulness rubric

Each analyst rates the case draft from 1 to 5 on whether it gave them what they needed to decide.

| Rating | Meaning                                                                      |
|--------|------------------------------------------------------------------------------|
| 5      | Everything needed was present, correct and easy to trace; I would act on it  |
| 4      | Nearly everything was present; one minor gap that did not change my decision |
| 3      | Useful starting point; I had to look elsewhere for something important       |
| 2      | Partly useful; missing or misleading in ways that cost me time               |
| 1      | Not useful; I would ignore it                                                |

Ask for one sentence of reasoning per rating. Ratings of 4 or 5 count as useful.

Save the ratings as a JSON list and pass the file with `--ratings`.

```json
[
  { "case_id": "CASE-1A2B3C4D", "rater": "sme-1", "score": 5 },
  { "case_id": "CASE-5E6F7A8B", "rater": "sme-2", "score": 4 }
]
```

## Accuracy review

Alongside the ratings, ask the analyst to flag any claim that they found wrong or unsupported. Every flagged claim is a defect report. The count of unsupported high-severity claims must stay at zero, so one confirmed flag blocks the gate until the cause is fixed and a regression test exists.

## Data handling

* use synthetic alerts only
* do not record personal information about the participants beyond a pseudonymous rater identifier
* store ratings and timings with the scorecard artifacts so the decision pack can cite them
