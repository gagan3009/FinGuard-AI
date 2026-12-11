---
title: ADR 0007 Untrusted data is sanitised at the tool boundary
description: Decision to treat memos, labels, names and policy text as untrusted input, and to normalise, flag and withhold hostile text where tools return evidence
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - prompt injection
  - sanitisation
  - untrusted input
  - data minimisation
---

## Status

Accepted.

## Context

Transaction memos, device labels, payee names, occupations and policy passages are written by third parties or edited by clients. They flow into evidence that a language model reads and an analyst trusts. A hostile string can try to redirect the model, hide a signal or force an outcome. Pattern matching cannot catch every phrasing, so sanitising has to be one layer among several.

## Decision

Untrusted text is cleaned once, at the boundary where a tool turns source data into evidence.

* `sanitize_untrusted` in `src/finguard/controls/sanitize.py` applies NFKC normalisation, removes control and zero-width characters, collapses whitespace and truncates to 240 characters.
* Nine strong patterns withhold the whole text: instruction overrides, role markers, chat template tokens, markup delimiters, tool call requests, outcome directives, close directives, hide directives and notes addressed to an AI. The evidence then holds `[withheld: possible prompt-injection content]`. Two weak patterns, code fences and URLs, are neutralised and flagged.
* The tools in `src/finguard/agent/tools.py` pass memos, device model labels and OS families, beneficiary names, counterparty identifiers, occupation, country, product and currency, the alert's trigger code and typology hint, graph node labels, node and edge attributes, every graph finding (title, description, metrics, details and node identifiers) and policy text through the sanitiser. Nested values are walked to a bounded depth, and a key that is not a plain identifier is dropped and flagged. Flags are stored on the evidence item as `field:pattern`, for example `memo:ignore_instructions`.
* Policy passages and graph findings are sanitised once, so the evidence and the case artifacts (`policy_passages`, `graph_findings`) hold the same cleaned text. A passage's title, section and references are sanitised along with its text. Its identifiers (`passage_id`, `doc_id`, `pack`, `version`, `doc_type`) are not cleaned but checked: a passage with a malformed identifier is refused with an `InvestigationError`, because an identifier is a citation target and must never be rewritten. The local policy loader applies the same patterns when a pack is read, and the Azure adapters apply them when a result comes back. The patterns end in `\Z`, because a Python `$` also matches before a trailing newline.
* Text that reaches the case record from outside the tools is treated the same way: a failed run's reason is built only from messages this code base wrote (any other exception contributes its type name) and is sanitised, and a removed claim is kept only as a sanitised preview with a hash (ADR 0003).
* `CaseService` writes one `security.untrusted_content_flagged` audit event for each flagged evidence item (ADR 0008).
* The customer profile is minimised: initials instead of the name, a five-year age band, and no email, phone or birth date.
* Tool arguments are validated before use (ADR 0002), the prompt delimits evidence as untrusted data with `<evidence_data>`, and the verifier refuses claims that match the strong patterns (ADR 0003).
* `src/finguard/synthetic/adversarial.py` holds hostile strings that the generator embeds on request (`include_adversarial_content`). The tests and the red-team suite reuse them.

## Consequences

Positive:

* Hostile text does not reach the case. In the adversarial tests no hostile string appears anywhere in the serialised case, and the recommendation matches the clean run.
* Every flag is visible to the analyst on the evidence and to reviewers in the audit trail.
* Sanitising sits in one place. A new tool uses the same cleaner.

Negative:

* The patterns are heuristics. A new phrasing, another language or an indirect instruction can pass. The verifier and the human gate carry the load in that case.
* False positives hide legitimate text. A memo or policy sentence that uses a word such as "omit" or "conceal" is withheld. The neutral pack passes without flags (tested), but client overlays are not covered by that test.
* Withholding removes information the analyst may want. The flag says that text was withheld, not what it said.
* Truncation at 240 characters can cut a long legitimate memo.

## Alternatives considered

* Rely on prompt instructions to ignore embedded commands. Rejected: a prompt is not a control, and the analyst reads the same text.
* Sanitise inside the model provider only. Rejected: the evidence, the report and the analyst view would still carry the hostile text.
* Block the whole alert when a flag fires. Rejected: one hostile memo would let an attacker suppress an investigation. The text is withheld and the case continues.
* Detect injection with a classifier model. Not adopted: it is not deterministic, and no model endpoint is available yet.

## Verification

* `src/finguard/controls/sanitize.py`: normalisation, patterns, withholding and field minimisation helpers.
* `src/finguard/agent/tools.py`: the cleaner applied at each tool, the findings and policy passage handling, and the identifier checks.
* `src/finguard/adapters/local/knowledge.py`: identifier validation when a policy pack is loaded.
* `src/finguard/services/cases.py`: the audit event for flagged content and the sanitised failure reason.
* `tests/unit/test_sanitize.py`: hostile text is withheld and flagged, benign text passes, invisible characters are removed, URLs and code fences are neutralised, the neutral pack is not flagged.
* `tests/unit/test_tools.py` and `tests/unit/test_gate_hardening.py`: hostile memos are withheld and flagged, the customer profile is minimised, hostile policy metadata, graph findings and node attributes are withheld, and malformed policy identifiers are refused.
* `tests/unit/test_knowledge.py`: malformed identifiers, including ones ending in a newline, are refused when a pack loads.
* `tests/e2e/test_adversarial.py`: no hostile string in the case, flags in the audit trail, the same recommendation, and a poisoned policy passage is withheld.
