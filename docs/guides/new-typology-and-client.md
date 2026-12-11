---
title: Add a typology or a client
description: Step-by-step guide to reuse FinGuard AI for a new typology or a new client without changing the core
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: how-to
keywords:
  - typology
  - playbook
  - policy pack
  - client profile
  - reuse
---

## What is reusable

The core never mentions money mules. The first scenario is a playbook, a policy pack and a few signals. A second typology that reuses the existing tools needs only data files. The stub in `packs/policy/structuring-stub` and `playbooks/structuring-review.yaml` proves it, and `tests/e2e/test_second_typology.py` runs it end to end.

| Asset                    | Location                      | New typology  | New client     |
|--------------------------|-------------------------------|---------------|----------------|
| Playbook                 | `playbooks/`                  | Write one     | Reuse or adapt |
| Policy and typology pack | `packs/policy/`               | Write one     | Add an overlay |
| Client profile           | `configs/`                    | Reuse         | Write one      |
| Signals and rules        | `src/finguard/signals/`       | Add if needed | Reuse          |
| Tools                    | `src/finguard/agent/tools.py` | Reuse         | Reuse          |
| Source connector         | `src/finguard/adapters/`      | Reuse         | Add if needed  |
| Thresholds               | `configs/thresholds.yaml`     | Review        | Ratify         |

## Add a typology

1. Write the policy pack. Copy `packs/policy/structuring-stub`. Each document starts with frontmatter (`doc_id`, `title`, `doc_type`, `pack`, `version`) and splits into passages with `## KEY Title` headings. Write the indicator guidance (typology document) and the escalation criteria plus the decision rule (policy document). Use original text and neutral language.
2. Write the playbook. Copy `playbooks/structuring-review.yaml`. Keep the allow-list as narrow as the investigation allows. Each step names a tool and its arguments. Criteria bind a policy passage to a check on validated evidence.
3. Choose the criteria checks. The rule engine supports three kinds today: a signal that triggered or met a score, shared devices around the account, and a linked community with an opening burst.
4. Seal the playbook so any later edit is detected.

   ```powershell
   python -m finguard.cli playbook seal playbooks/my-typology.yaml
   python -m finguard.cli playbook verify playbooks/my-typology.yaml
   ```

5. Add a client profile that points to the playbook and the pack. Copy `configs/client-b-structuring.yaml`.
6. Investigate an alert and read the case.

   ```powershell
   python -m finguard.cli investigate --profile configs/my-profile.yaml --alert SYN-ALR-0019
   ```

7. Copy the checks in `tests/e2e/test_second_typology.py` for your typology: every claim supported, only allowed tools used, recommendations cite your policy, the human gate holds, a tampered playbook is refused.
8. Run the scorecard with your profile and review the detection numbers against ground truth for your synthetic or de-identified data.
9. Replace the placeholder approval in the playbook with the accountable subject-matter expert, then seal again. A playbook that is not approved will not run outside the dev environment.

## What needs code

Some changes touch the core. Each one is small and covered by the same test style.

* a new kind of criterion goes in `src/finguard/agent/recommend.py`
* a new read-only tool goes in `src/finguard/agent/tools.py` with a Pydantic argument model that forbids extra fields
* a new rule goes in `src/finguard/signals/rules.py` with a policy passage that explains it
* a new data source is an adapter that satisfies the `SourceConnector` port and passes `tests/contract/test_source_contract.py`

## Add a client

1. Write a client profile. Set `client`, the data path, the adapters, the playbook and the policy packs.
2. Add a policy overlay for the client's own procedures. An overlay pack sets `kind: overlay` and `extends: neutral@1.0.0`, and replaces passages by ID. The base pack must load first. See `packs/policy/overlay-example`.
3. Pick the identity provider. `mock` runs only in the dev environment. Other environments use Entra or an equivalent provider that maps roles to analyst, auditor and agent.
4. Decide the data route. The proof of concept accepts synthetic data. Real data needs de-identification, an approval reference in `data.deidentification_approval_ref`, and a review of the data guard rules.
5. Ratify the thresholds in `configs/thresholds.yaml` with the client's sponsor and set `status: ratified`.
6. Run the contract tests against the client's adapters and the scorecard against the client's data.

> [!IMPORTANT]
> The profile validator refuses a configuration that disables audit logging, the human gate or the data guard. There is no switch for them.
