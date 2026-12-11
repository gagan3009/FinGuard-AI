---
title: ADR 0013 Jurisdiction-neutral policy pack with client overlays
description: Decision to ship original, jurisdiction-neutral policy and typology text and to let clients add or replace procedures through overlay packs that extend a base pack by ID and version
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - policy pack
  - overlay
  - FATF
  - Wolfsberg
---

## Status

Accepted.

## Context

Escalation criteria and typology guidance must be written down so that every claim and recommendation can cite them. Each jurisdiction and institution has its own obligations and procedures. Writing for one jurisdiction first would hard-wire its rules into the accelerator, and copying published guidance raises copyright questions. Clients need to add their own procedures without forking the base text and losing updates to it.

## Decision

* `packs/policy/neutral` (pack `neutral`, version 1.0.0, kind `base`) holds original text for the money-mule typology, escalation criteria, evidence standards, AI governance and case dispositions. Its manifest describes the text as aligned in spirit with public financial-crime guidance and the Wolfsberg Group principles, and as not legal advice. The typology documents cite FATF public typology guidance as a concept reference only, with no text reproduced.
* A client adds an overlay pack with `kind: overlay` and `extends: neutral@1.0.0`. `load_packs` in `src/finguard/adapters/local/knowledge.py` loads packs in the order of the profile's `policy_packs` list. It refuses an overlay whose base is not loaded first or whose version differs. A later pack replaces a passage with the same ID and adds new ones, and the merged passages are sorted by ID.
* `packs/policy/overlay-example` shows the mechanism. It replaces `POL-ESC-001#D2`, adds `POL-ESC-001#C5` and contains no real regulatory content.
* Passages are split at level-two headings and identified as `DOC#KEY`. Each carries its pack ID, version and a content hash, and the evidence records them, so a citation shows which pack version it came from.
* Profiles select the packs. `configs/dev-local.yaml` lists the neutral pack, and `configs/client-b-structuring.yaml` lists the `structuring-stub` pack.
* Policy text is untrusted input like any other (ADR 0007). The neutral pack passes the sanitiser without flags.

## Consequences

Positive:

* The accelerator carries no jurisdiction's rules and reproduces no published text, so it can be demonstrated anywhere.
* A client adds procedures in a small overlay and keeps taking updates to the base. The loader enforces the order and the base version.
* Each citation names its pack and version, and a replaced passage shows a different content hash in the evidence.
* The same pack format serves a second typology (ADR 0009).

Negative:

* Original text is not authoritative. Alignment with FATF concepts and the Wolfsberg principles is a design intent that a subject-matter expert has not reviewed (the readiness checklist lists that approval as open).
* Replace-by-ID is the only operation. An overlay cannot delete a passage, and when two overlays replace the same ID the one loaded last wins without a warning.
* A replaced criterion passage changes what the analyst reads, not the thresholds the engine applies. Those live in the sealed playbook and the rules code, so an overlay that changes a number in prose can disagree with them.
* Overlays load by list order, so a profile that orders the packs wrongly fails at start-up.

## Alternatives considered

* Start with one jurisdiction's pack. Rejected: it would hard-wire local rules and need legal authorship.
* Reproduce or quote published guidance. Rejected: copyright and accuracy risk. The pack paraphrases concepts in original words and names the sources as references.
* Fork the base pack for each client. Rejected: forks diverge and stop receiving updates.
* Keep policy text in prompts or code. Rejected: it would not be citable, versioned or reviewable.

## Verification

* `src/finguard/adapters/local/knowledge.py`: `load_packs`, the overlay checks and passage parsing.
* `packs/policy/neutral/pack.yaml`, `packs/policy/overlay-example/pack.yaml` and `packs/policy/structuring-stub/pack.yaml`: the manifests.
* `configs/dev-local.yaml` and `configs/client-b-structuring.yaml`: pack selection per profile.
* `tests/unit/test_knowledge.py`: an overlay replaces and adds passages, and it is refused without its base or when loaded before it.
* `tests/unit/test_sanitize.py`: every passage of the neutral pack passes the sanitiser without flags.
* `tests/e2e/test_second_typology.py`: a second pack serves a second typology and its recommendations cite only its own policy.
