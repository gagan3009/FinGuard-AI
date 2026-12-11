---
title: ADR 0003 Provenance-or-silence claim verifier that fails closed
description: Decision to deliver a narrative claim to the analyst only when a deterministic verifier can tie it to cited evidence, and to remove it otherwise
author: FinGuard AI team
ms.date: 2026-12-08
ms.topic: concept
keywords:
  - claim verification
  - provenance
  - fail closed
  - citation coverage
---

## Status

Accepted.

## Context

A generated narrative can state facts that no evidence supports. In financial-crime work an unsupported statement, especially a high-severity one, can misdirect an analyst or flow into a regulatory submission. The rule that decides what reaches the analyst must not depend on trusting the author of the text, whether that is a template, a language model or an agent.

## Decision

Every claim in a narrative draft passes `ClaimVerifier` in `src/finguard/evidence/verifier.py` or is removed. A claim carries its section, type, severity, citations, signal IDs and structured assertions. The verifier applies these checks to each claim:

* Citations: at least one is present and every cited evidence ID exists in the case bundle.
* Risk claims: the listed signal IDs exist and appear in the cited evidence.
* Scores: any figure that follows the word score matches a score, probability or confidence value in the cited evidence.
* Assertions: each structured assertion (evidence ID, path, value, operator) resolves against the cited evidence content and holds.
* Numeric grounding: every figure in the text occurs in the cited evidence. A percentage may match a fraction multiplied by 100.
* Entity grounding: synthetic and external identifiers, signal, finding and policy passage IDs occur in the cited evidence, and evidence IDs exist in the bundle.
* Recommendation claims: they cite the rule-engine evidence and use the canonical phrase for its action ("recommend escalation", "recommend closure" or "evidence is insufficient").
* Outcome statements in any claim: a fact, risk or mitigating claim that recommends an outcome other than the engine's (for example "this case should be closed" under an escalate recommendation) is removed as `recommendation_mismatch`, so a conclusion cannot be carried under another claim type. Policy claims are exempt because they quote guidance that itself discusses outcomes. Detection is by recognised phrase, so wording outside those phrases is not caught.
* Language: legal conclusions and instruction-like content (the strong sanitiser patterns) are refused.

The verifier fails closed. An exception inside any check becomes the reason `verifier_error:<exception type>`, and the claim is removed. Every check that proves a claim is not backed by evidence counts toward `unsupported_high_severity` and lowers citation coverage, including the risk, score and recommendation checks. Reasons never carry model-authored text: a reason detail that is not a short identifier-like token is replaced by `[redacted:<hash>]`.

Severity is not taken from the claim alone. The verifier derives an effective severity: a recommendation claim is always high, a risk claim is at least as severe as the signals it cites (and high when a cited signal does not exist), and the claim's own severity is only a floor. The report's `high_severity_claims` is the number of claims whose effective severity is high, so the "no unsupported high-severity claims" KPI has a real denominator and cannot pass for lack of anything to check.

Removal is visible but not a second channel for the content it removed. `Narrative.removed` keeps each removed claim as a sanitised preview of at most 200 characters, with only well-formed section, citation and signal identifiers, no assertions, and `text_sha256`, the hash of the original text. `VerificationReport` records citation coverage before removal, the count of removed high-severity claims (`unsupported_high_severity`), the count of high-severity claims (`high_severity_claims`) and the required sections left empty. `CaseService` in `src/finguard/services/cases.py` writes one `narrative.claim_removed` audit event per removed claim with its ID, severity, reasons and the same hash, never the text.

## Consequences

Positive:

* Fabricated figures, identifiers and recommendations are removed before an analyst sees them. The obedient-model red-team scenario shows three fabricated claims removed while the engine recommendation stands.
* One verifier checks every provider (deterministic composer, OpenAI-compatible provider, Agent Framework provider), so the quality bar does not depend on the author.
* The evaluation harness can re-run the verifier independently on delivered claims (ADR 0010).

Negative:

* Numeric grounding is heuristic. It proves that a number exists in the cited evidence, not that the sentence uses it correctly. Contradiction detection covers structured assertions only.
* The outcome check is phrase based. A claim that conveys a different outcome in wording the patterns do not recognise is not caught by it, so the analyst's review and the engine's recommendation remain the backstop.
* A correct claim can be removed, for example a paraphrase with a derived or rounded figure, so a language model can produce thinner narratives. Empty sections are reported, not blocked.
* Language and instruction checks are patterns and share the limits of the sanitiser (ADR 0007).
* The verifier compares claims with evidence, not evidence with the world. Wrong evidence yields supported but wrong claims.

## Alternatives considered

* Instruct the model to cite and trust it. Rejected: a prompt is not a control.
* Use a second model as judge. Rejected as the gate: it is not deterministic and cannot be re-run independently. It could be added as an extra review.
* Flag unsupported claims and deliver them. Rejected: flagged text still shapes what the reader believes.
* Have the analyst check every claim. Rejected: it does not scale, and the analyst already reviews the case (ADR 0005).

## Verification

* `src/finguard/evidence/verifier.py`: the checks, the effective severity, the redaction of removed claims and reasons, the fail-closed handler and the report.
* `src/finguard/services/cases.py`: verification during case creation and the audit of removed claims.
* `tests/unit/test_verifier.py`: each check rejects its failure case, matching figures pass, a verifier fault fails closed, outcome statements are caught in every non-policy claim type, severity is derived and cannot be understated, and removed claims and reasons carry no model text.
* `tests/unit/test_case_service.py`: an unsupported claim is removed and audited, and a removed claim is stored only as a preview and a hash.
* `tests/e2e/test_adversarial.py`: claims from a model that obeyed injected instructions are removed and logged.
* `src/finguard/evals/facts.py`: independent re-verification of delivered claims.
