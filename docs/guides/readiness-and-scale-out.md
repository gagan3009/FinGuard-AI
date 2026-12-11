---
title: Readiness and scale-out
description: Gate checklists for the FinGuard AI proof of concept, the honest status of each item, and the backlog for scale-out
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: reference
keywords:
  - readiness
  - gates
  - scale-out
  - backlog
---

## How the gates work

The proof of concept moves through four gates: Align, Build, Validate and Package. A gate closes when its exit criteria are met and a sponsor has reviewed the evidence. Status here is written plainly: done, partly done, or blocked by something outside the code.

## Align gate

| Exit criterion                                  | Status | Note                                                             |
|-------------------------------------------------|--------|------------------------------------------------------------------|
| Scenario and scorecard defined                  | Done   | `configs/thresholds.yaml` holds the slide 12 targets as proposed |
| Thresholds ratified by the sponsor              | Open   | Needs a sponsor decision; status stays `proposed` until then     |
| Playbook approved by an accountable AML expert  | Open   | The approval in the repository is a synthetic placeholder        |
| Azure sandbox access agreed                     | Open   | Requested on slide 14; blocks live validation of the adapters    |
| SME sessions scheduled for baseline and ratings | Open   | Protocol ready in `docs/evaluation/sme-protocol.md`              |

## Build gate

| Exit criterion                                       | Status  | Note                                                                                        |
|------------------------------------------------------|---------|---------------------------------------------------------------------------------------------|
| One command runs seeded cases to an audited decision | Done    | `finguard demo` and `finguard eval run`                                                     |
| Case workspace shows the full case                   | Done    | Built and walked through by hand in a browser; component tests run in CI; no screen-reader check or scripted browser test (`ui/README.md`) |
| Local adapters pass the contract tests               | Done    | Six contract modules                                                                        |
| Scorecard runs on the output                         | Done    | `artifacts/scorecard.json` and `.md`                                                        |
| Adversarial suite in CI                              | Written | Runs in the scorecard and the e2e tests; the CI workflow has not run on a hosted runner yet |

## Validate gate

| Exit criterion                                 | Status  | Note                                                        |
|------------------------------------------------|---------|-------------------------------------------------------------|
| Evaluation with a language model               | Blocked | Needs a model endpoint (local OpenAI-compatible or Foundry) |
| Timings and ratings from SME sessions          | Blocked | Needs analyst time arranged by the sponsor                  |
| Azure adapters validated in a sandbox          | Blocked | Written and tested against fakes only                       |
| Infrastructure deployed from the templates     | Blocked | Templates compile; no subscription to deploy into           |
| Detection sanity on a shifted dataset reviewed | Done    | Reported next to the standard result                        |

## Package gate

| Exit criterion                               | Status  | Note                                                          |
|----------------------------------------------|---------|---------------------------------------------------------------|
| Second typology reuses the core              | Done    | `tests/e2e/test_second_typology.py`                           |
| Controls matrix and threat model             | Done    | `docs/security/`                                              |
| Onboarding guide for a typology and a client | Done    | `docs/guides/new-typology-and-client.md`                      |
| Dependency lock committed                    | Open    | Generate `uv.lock` on a network with public PyPI access       |
| Licence, secret and SBOM checks in CI        | Written | Workflow is in place; it has not run on a hosted runner yet   |
| Decision pack for management                 | Open    | Assemble from the scorecard once the Validate evidence exists |

## Scale-out backlog

Ordered by the risk each item removes.

1. Run the evaluation with a language model and set a replay cassette for CI.
2. Run the SME sessions and publish measured time savings and usefulness.
3. Validate the Azure adapters and deploy the templates in a sandbox.
4. Move the audit head hash to an external anchor so truncation is detectable.
5. Replace the local identity with Entra, and map real roles.
6. Agree the de-identification route and approvals for non-synthetic data.
7. Add typologies with the onboarding guide, starting with the highest alert volume.
8. Integrate with the case management system the analysts already use.
9. Add model governance: drift monitoring, threshold review and retraining approvals.
10. Add API rate limiting, load tests and a high-availability case store.
11. Run a privacy, legal and regulatory review for each jurisdiction before any live data.
