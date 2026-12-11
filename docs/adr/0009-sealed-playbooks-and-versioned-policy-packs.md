---
title: ADR 0009 Sealed playbooks and versioned policy packs
description: Decision to define each investigation as an approved, integrity-hashed playbook and to supply policy and typology knowledge as versioned packs with citable passages
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - playbook
  - integrity hash
  - policy pack
  - second typology
---

## Status

Accepted.

## Context

What an agent may do, which evidence it must gather and which criteria drive the recommendation are decisions that an accountable expert approves and that must not change unnoticed. The policy text that the criteria cite changes at a different pace than the code. A second typology should reuse the core without code changes.

## Decision

A playbook is a YAML file that `Playbook` in `src/finguard/agent/playbook.py` validates. Unknown fields are refused.

* It holds the approval block (status `draft` or `approved`, approver, date, note), the tool allow-list, `max_tool_calls`, the ordered steps, the narrative sections, the criteria with the policy passage each one cites, the decision rule and the policy map.
* `integrity_sha256` is the SHA-256 of the canonical JSON of the playbook without that field. `load_playbook` refuses a playbook whose hash differs, one that is not approved, one that allows an unregistered tool, one with a step outside the allow-list or beyond the call budget, and one with a variable other than `$alert_id` or `$account_id`.
* `finguard playbook seal PATH` rewrites the hash line after an approved edit, and `finguard playbook verify PATH` checks a file. Outside the `dev` environment the profile requires approval and integrity verification (ADR 0006). Each case records the playbook ID, version and hash.
* Policy and typology knowledge ships as packs under `packs/policy`. The loader in `src/finguard/adapters/local/knowledge.py` splits each document into passages at level-two headings. A passage has an ID such as `POL-ESC-001#C1`, a content hash, and the pack ID and version. The packs are `neutral`, `overlay-example` and `structuring-stub`. ADR 0013 covers the overlay rules.
* A second typology is data only. `playbooks/structuring-review.yaml`, the `structuring-stub` pack and `configs/client-b-structuring.yaml` run through the same core with a narrower allow-list and three criteria.

## Consequences

Positive:

* A change to tools, steps, criteria or thresholds is detected at load time and refused until the playbook is sealed again. The case records the hash that produced it.
* Reviewers read and diff a playbook as data.
* A new typology needs a playbook, a pack and a profile. In the second-typology tests every case is fully supported, only the narrower allow-list is used, only its own policy is cited, the same human gate applies and a tampered playbook is refused.
* Passages are citable by ID, with their pack version and content hash recorded in the evidence.

Negative:

* The seal is an unkeyed hash stored in the file. It proves that the content matches the recorded hash, not who approved it. Anyone who can edit the file can run the seal command, so approval has to be controlled by review of the change.
* Approval metadata is free text. Both shipped playbooks carry the approver `synthetic-placeholder`, which a named subject-matter expert has to replace.
* The seal covers the playbook, not the pack text its criteria cite. A changed passage alters the evidence and its recorded hash, but not the playbook hash.
* A typology that needs a new tool or criterion kind needs code, so it is not data only.

## Alternatives considered

* Hard-code the investigation in Python. Rejected: no review path for the expert, and every change is a code release.
* Load unsealed YAML. Rejected: a silent edit could widen the agent's tools or change the criteria.
* Sign playbooks with a key. Not adopted yet: a signature would add authorship but needs key management.
* Put the policy text inside the playbook. Rejected: policy changes per client and at its own pace, so packs version it separately.

## Verification

* `src/finguard/agent/playbook.py`: the model, validation, `load_playbook` and `seal_playbook`.
* `src/finguard/adapters/local/knowledge.py`: passage parsing and pack loading.
* `playbooks/money-mule.yaml` and `playbooks/structuring-review.yaml`: the sealed playbooks.
* `tests/unit/test_playbook.py`: sealed playbooks load, tampering, unknown tools, out-of-list steps, unknown variables, unapproved playbooks and over-budget steps are refused, re-sealing works, and every cited passage exists in the pack.
* `tests/unit/test_knowledge.py`: one passage per section with stable IDs and identical content hashes.
* `tests/unit/test_cli.py`: the shipped playbooks verify and an edited one fails the command.
* `tests/e2e/test_second_typology.py`: the second typology runs end to end on the same core.
