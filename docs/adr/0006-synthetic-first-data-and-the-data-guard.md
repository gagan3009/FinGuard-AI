---
title: ADR 0006 Synthetic-first data and the data guard
description: Decision to run the proof of concept on seeded synthetic data, to refuse data that does not look synthetic, and to refuse start-up when a mandatory control is disabled
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - synthetic data
  - data guard
  - profile validation
  - fail closed
---

## Status

Accepted.

## Context

A financial-crime proof of concept handles data that would be personal and sensitive in production. Real data needs a lawful basis, de-identification and approvals that are not in place, and a leak into a prompt, a log or a repository cannot be undone. Evaluation also needs ground-truth labels, which a generator provides by construction.

## Decision

The proof of concept runs on synthetic data and checks that the data stays synthetic.

* `src/finguard/synthetic` generates a seeded population. The same `ScenarioConfig` yields the same data (default seed 20261208, profiles `standard` and `shifted`). Identifiers carry the `SYN-` prefix, emails use a reserved domain, phone numbers use a fictional range, and the manifest declares `synthetic: true` with a content hash.
* `src/finguard/synthetic/lakehouse.py` writes Delta tables with `deltalake` under `tables/`. Ground-truth labels go to `eval/ground_truth`, outside the folder the runtime source reads, and `read_ground_truth` is documented as evaluation-only.
* The guard in `src/finguard/controls/guard.py` refuses data that does not look synthetic. It checks the manifest flag, the `SYN-` prefix and text fields for Luhn-valid card numbers, national identifier patterns, valid IBANs, emails outside reserved domains, phone numbers outside the fictional range and public IPv4 addresses.
* `LakehouseSource` runs the guard when it loads (`enforce_guard`, set from `controls.data_guard`). `finguard guard-check` scans files for the same patterns, and CI runs it over `configs`, `packs`, `playbooks`, `docs` and `README.md`.
* Profile validation in `src/finguard/config/profile.py` fails closed. The system does not start, and `ConfigurationError` lists every violation, when `controls.audit_enabled`, `controls.human_gate_required` or `controls.data_guard` is false, when the mock identity runs outside `dev`, when `playbook.require_approved` or `playbook.verify_integrity` is false outside `dev`, when `data.mode` is `de_identified` without a `deidentification_approval_ref`, or when an Azure adapter is selected without the settings it needs (`AZURE_REQUIRED`). Unknown profile keys are refused as well.
* Non-secret Azure settings can arrive as `FINGUARD_AZURE_<SETTING>` environment variables, which override the profile file so a deployment injects endpoints without editing it. No environment variable can change the environment, the adapters or the mandatory controls, and the loaded profile is validated after the overrides apply.

## Consequences

Positive:

* A real-looking value stops the load or fails the CI step, so personal data does not enter by accident.
* Ground truth exists by construction and never reaches the runtime tools.
* The same seed regenerates the same dataset, and the manifest content hash identifies it, so evaluation is repeatable.
* Configuration cannot weaken the mandatory controls. There is no switch for them.

Negative:

* The guard is pattern-based defence in depth, and the manifest flag is a declaration. It cannot prove that data is not real, and it can reject unusual synthetic values.
* The standard profile separates the classes cleanly. Results show that the workflow and the controls work, not how detection performs on a real portfolio. The shifted profile softens mule behaviour to show the effect.
* Real or de-identified data needs a separate route: an approval reference, a review of the guard rules and an approved playbook. The proof of concept supplies none of these.

## Alternatives considered

* Use de-identified production data from the start. Rejected: the approvals and the lawful basis are not in place.
* Use a public dataset. Rejected: the scenario needs device, payee and ring structure with known labels, which a generator controls.
* Rely on policy and review to keep real data out. Rejected: a mistake would surface after the exposure, not before it.

## Verification

* `src/finguard/controls/guard.py` and `src/finguard/adapters/local/source.py`: the guard and its enforcement on load.
* `src/finguard/synthetic/generator.py` and `src/finguard/synthetic/lakehouse.py`: seeded generation, Delta tables and separate ground truth.
* `src/finguard/config/profile.py`: profile validation.
* `tests/unit/test_guard.py`: each pattern, reserved values pass, a non-synthetic manifest is refused, repository content is clean.
* `tests/unit/test_generator.py`: same config gives the same content hash, identifiers carry the prefix, ground truth exists, injection strings appear only on request.
* `tests/unit/test_lakehouse.py`: ground truth lives outside the runtime tables.
* `tests/unit/test_profile.py`: each mandatory control is enforced, violating profiles are refused at start-up, each Azure adapter without its settings is refused, and environment overrides take precedence over the file.
