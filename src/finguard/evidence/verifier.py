"""Fail-closed claim verification ("provenance or silence").

A claim reaches the analyst only if every check passes. Anything else is removed from the
narrative and recorded with its reasons. Numeric grounding is heuristic: it proves that a
number in the text exists in the cited evidence, not that the sentence uses it correctly.
Contradiction detection covers structured assertions only.

Outcome statements are checked in every claim that asserts something about the case (facts,
risks and mitigating factors), not only in claims typed as recommendations, so a claim cannot
carry a conclusion that differs from the rule engine's under another label. The detection is
phrase based: wording outside the recognised phrases is not caught, and policy claims are exempt
because they quote guidance that itself discusses outcomes.

Removed claims are persisted for review, but only as a sanitised preview with a hash of the
original, and their reasons carry no model-authored text, so a rejected claim cannot become a
channel for the content it was rejected for.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from finguard.controls.sanitize import STRONG_PATTERNS, sanitize_untrusted
from finguard.domain.canonical import short_hash
from finguard.domain.models import (
    Assertion,
    Claim,
    ClaimType,
    ClaimVerdict,
    EvidenceItem,
    EvidenceKind,
    Narrative,
    NarrativeDraft,
    Recommendation,
    RemovedClaim,
    Severity,
    SignalResult,
    VerificationReport,
)

ID_RE = re.compile(r"\b(?:SYN|EXT)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
SIGNAL_ID_RE = re.compile(r"\bSIG-[A-F0-9]{10}\b")
FINDING_ID_RE = re.compile(r"\bGF-[A-F0-9]{10}\b")
EVIDENCE_ID_RE = re.compile(r"\bEV-[A-F0-9]{10}\b")
POLICY_ID_RE = re.compile(r"\b[A-Z]{3}-[A-Z]{2,4}-\d{3}#[A-Z]\d+\b")
DATE_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)?"
)
NUMBER_RE = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(\s*%|\s+percent\b)?")
DIGITS_RE = re.compile(r"\d+(?:\.\d+)?")
SCORE_RE = re.compile(r"\bscor(?:e|ed|es)\b[^0-9.]{0,25}(\d+(?:\.\d+)?)", re.I)
CANONICAL_ACTION_PHRASE = {
    "escalate": "recommend escalation",
    "close": "recommend closure",
    "insufficient_evidence": "evidence is insufficient",
}
_CLAUSE = r"[^.;:]{0,30}"
ACTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "escalate": re.compile(
        rf"\brecommend\w*\b{_CLAUSE}\bescalat\w*|\bescalat\w*\b{_CLAUSE}\brecommended\b|"
        r"\b(?:should|must|needs to|ought to)\b(?: be)? escalated?\b|"
        r"\bescalate (?:the|this) (?:case|alert)\b",
        re.I,
    ),
    "close": re.compile(
        rf"\brecommend\w*\b{_CLAUSE}\bclos(?:e|ed|es|ing|ure)\b|"
        rf"\bclos(?:e|ure)\b{_CLAUSE}\brecommended\b|"
        r"\b(?:should|must|needs to|ought to)\b(?: be)? closed?\b|"
        r"\bclose (?:the|this) (?:case|alert)\b|\bno further action\b|\bcan be closed\b",
        re.I,
    ),
    "insufficient_evidence": re.compile(
        rf"\binsufficient\b{_CLAUSE}\b(?:recommendation|decision|determination)\b", re.I
    ),
}
LEGAL_CONCLUSIONS = re.compile(
    r"\b(?:is guilty|are guilty|committed (?:a )?(?:crime|fraud|offen[cs]e)|is a money launderer|"
    r"proven (?:fraud|laundering)|criminal activity (?:is )?confirmed)\b",
    re.I,
)
SCORE_KEYS = ("score", "probability", "confidence")
# Reasons that mean a claim is not backed by evidence (as opposed to a language or policy failure).
SUPPORT_FAILURE_REASONS = frozenset(
    {
        "no_citation",
        "unresolved_citation",
        "number_ungrounded",
        "entity_ungrounded",
        "assertion_failed",
        "assertion_path_missing",
        "assertion_evidence_missing",
        "risk_without_signal",
        "unknown_signal",
        "signal_not_cited",
        "score_mismatch",
        "recommendation_not_cited",
        "recommendation_mismatch",
        "verifier_error",
    }
)
REMOVED_PREVIEW_LENGTH = 200
MAX_REMOVED_REFERENCES = 12
# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
_REASON_CODE = re.compile(r"^[a-z_]{1,40}\Z")
_REASON_DETAIL = re.compile(r"^[A-Za-z0-9_.#:+-]{1,64}\Z")
_TOKEN = re.compile(r"^[A-Za-z0-9_.#:-]{1,64}\Z")
_SECTION = re.compile(r"^[A-Za-z0-9_.-]{1,40}\Z")


def is_unsupported(verdict: ClaimVerdict) -> bool:
    """True when the verdict contains at least one evidence-support failure."""
    return any(reason.split(":")[0] in SUPPORT_FAILURE_REASONS for reason in verdict.reasons)


def stated_actions(text: str) -> set[str]:
    """The outcomes a text recommends, by recognised phrase."""
    return {action for action, pattern in ACTION_PATTERNS.items() if pattern.search(text)}


def safe_reason(reason: str) -> str:
    """A reason code with any model-authored detail reduced to a safe token or a hash."""
    code, _, detail = reason.partition(":")
    if not _REASON_CODE.match(code):
        return "unknown_reason"
    if not detail:
        return code
    if _REASON_DETAIL.match(detail):
        return f"{code}:{detail}"
    return f"{code}:[redacted:{short_hash(detail, 12)}]"


def redact_removed(claim: Claim, severity: Severity) -> Claim:
    """A removed claim as it is persisted: a sanitised preview and only well-formed references."""
    return claim.model_copy(
        update={
            "text": sanitize_untrusted(claim.text, max_len=REMOVED_PREVIEW_LENGTH).text,
            "section": claim.section if _SECTION.match(claim.section) else "[invalid]",
            "severity": severity,
            "citations": [c for c in claim.citations if _TOKEN.match(c)][:MAX_REMOVED_REFERENCES],
            "signal_ids": [s for s in claim.signal_ids if _TOKEN.match(s)][:MAX_REMOVED_REFERENCES],
            "assertions": [],
        }
    )


@dataclass(frozen=True)
class _Number:
    value: float
    decimals: int
    percent: bool


def _scrub(text: str) -> str:
    """Remove identifiers and dates so their digits are not treated as figures."""
    for pattern in (DATE_RE, POLICY_ID_RE, SIGNAL_ID_RE, FINDING_ID_RE, EVIDENCE_ID_RE, ID_RE):
        text = pattern.sub(" ", text)
    return text


def extract_numbers(text: str) -> list[_Number]:
    found = []
    for match in NUMBER_RE.finditer(_scrub(text)):
        raw = match.group(1).replace(",", "").rstrip(".")
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        found.append(_Number(float(raw), decimals, bool(match.group(2))))
    return found


def evidence_numbers(item: EvidenceItem) -> list[float]:
    """Every figure that appears in an evidence item (values, strings and key names)."""
    out: list[float] = []

    def add_text(text: str) -> None:
        out.extend(n.value for n in extract_numbers(text))

    def walk(value: Any, key: str = "") -> None:
        out.extend(float(d) for d in DIGITS_RE.findall(key))
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, int | float):
            out.append(float(value))
        elif isinstance(value, str):
            add_text(value)
        elif isinstance(value, dict):
            for k, v in value.items():
                walk(v, str(k))
        elif isinstance(value, list):
            for v in value:
                walk(v, key)

    walk(item.content)
    add_text(item.title)
    add_text(item.summary)
    return out


def _score_values(item: EvidenceItem) -> list[float]:
    values: list[float] = []

    def walk(value: Any, key: str = "") -> None:
        if isinstance(value, bool):
            return
        if isinstance(value, int | float) and any(s in key.lower() for s in SCORE_KEYS):
            values.append(float(value))
        elif isinstance(value, dict):
            for k, v in value.items():
                walk(v, str(k))
        elif isinstance(value, list):
            for v in value:
                walk(v, key)

    walk(item.content)
    return values


def resolve_path(content: Any, path: str) -> Any:
    """Resolve a dotted path with optional list indexes. Raises KeyError when it is absent."""
    current = content
    for part in path.split("."):
        if isinstance(current, list):
            current = current[int(part)]
        elif isinstance(current, dict):
            current = current[part]
        else:
            raise KeyError(path)
    return current


def _numbers_match(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.005, 1e-6 * abs(b))


def _assertion_holds(assertion: Assertion, actual: Any) -> bool:
    expected = assertion.value
    numeric = isinstance(expected, int | float) and not isinstance(expected, bool)
    if numeric and isinstance(actual, int | float) and not isinstance(actual, bool):
        if assertion.op == "gte":
            return actual >= expected
        if assertion.op == "lte":
            return actual <= expected
        return _numbers_match(float(actual), float(expected))
    return actual == expected


class ClaimVerifier:
    """Verifies the claims of one narrative against the evidence of one case."""

    def __init__(
        self,
        evidence: Sequence[EvidenceItem],
        signals: Sequence[SignalResult],
        recommendation: Recommendation,
        required_sections: Sequence[str] = (),
    ) -> None:
        self._evidence: Mapping[str, EvidenceItem] = {e.evidence_id: e for e in evidence}
        self._signals = {s.signal_id: s for s in signals}
        self._recommendation = recommendation
        self._required = list(required_sections)
        self._numbers: dict[str, list[float]] = {}

    def _numbers_for(self, evidence_id: str) -> list[float]:
        if evidence_id not in self._numbers:
            self._numbers[evidence_id] = evidence_numbers(self._evidence[evidence_id])
        return self._numbers[evidence_id]

    def _check_citations(self, claim: Claim) -> list[str]:
        if not claim.citations:
            return ["no_citation"]
        return [f"unresolved_citation:{c}" for c in claim.citations if c not in self._evidence]

    def _check_risk(self, claim: Claim) -> list[str]:
        if claim.claim_type != ClaimType.RISK:
            return []
        if not claim.signal_ids:
            return ["risk_without_signal"]
        reasons = []
        cited = [self._evidence[c] for c in claim.citations if c in self._evidence]
        for signal_id in claim.signal_ids:
            if signal_id not in self._signals:
                reasons.append(f"unknown_signal:{signal_id}")
            elif not any(signal_id in item.refs for item in cited):
                reasons.append(f"signal_not_cited:{signal_id}")
        return reasons

    def _check_scores(self, claim: Claim) -> list[str]:
        allowed = [
            v
            for c in claim.citations
            if c in self._evidence
            for v in _score_values(self._evidence[c])
        ]
        reasons = []
        for match in SCORE_RE.finditer(_scrub(claim.text)):
            raw = match.group(1)
            decimals = len(raw.split(".")[1]) if "." in raw else 0
            tolerance = 0.5 * 10 ** (-decimals) + 1e-9
            if not any(abs(float(raw) - v) <= tolerance for v in allowed):
                reasons.append(f"score_mismatch:{raw}")
        return reasons

    def _check_assertions(self, claim: Claim) -> list[str]:
        reasons = []
        for assertion in claim.assertions:
            item = self._evidence.get(assertion.evidence_id)
            if item is None:
                reasons.append(f"assertion_evidence_missing:{assertion.name}")
                continue
            try:
                actual = resolve_path(item.content, assertion.path)
            except (KeyError, IndexError, ValueError):
                reasons.append(f"assertion_path_missing:{assertion.name}")
                continue
            if not _assertion_holds(assertion, actual):
                reasons.append(f"assertion_failed:{assertion.name}")
        return reasons

    def _check_numbers(self, claim: Claim) -> list[str]:
        candidates: list[float] = []
        for citation in claim.citations:
            if citation in self._evidence:
                candidates.extend(self._numbers_for(citation))
        reasons = []
        for number in extract_numbers(claim.text):
            tolerance = 0.5 * 10 ** (-number.decimals) + 1e-9
            pool = [*candidates, *(c * 100 for c in candidates)] if number.percent else candidates
            if not any(abs(number.value - c) <= tolerance for c in pool):
                reasons.append(f"number_ungrounded:{number.value:g}")
        return reasons

    def _check_entities(self, claim: Claim) -> list[str]:
        cited = [self._evidence[c] for c in claim.citations if c in self._evidence]
        haystack = " ".join(
            json.dumps(item.content, sort_keys=True, default=str) + item.evidence_id
            for item in cited
        )
        reasons = []
        for pattern in (ID_RE, SIGNAL_ID_RE, FINDING_ID_RE, POLICY_ID_RE):
            for token in sorted(set(pattern.findall(claim.text))):
                if token not in haystack:
                    reasons.append(f"entity_ungrounded:{token}")
        for token in sorted(set(EVIDENCE_ID_RE.findall(claim.text))):
            if token not in self._evidence:
                reasons.append(f"entity_ungrounded:{token}")
        return reasons

    def _check_recommendation(self, claim: Claim) -> list[str]:
        engine_action = self._recommendation.action.value
        stated = stated_actions(claim.text)
        if claim.claim_type == ClaimType.POLICY:
            return []
        if claim.claim_type != ClaimType.RECOMMENDATION:
            return ["recommendation_mismatch"] if stated - {engine_action} else []
        cited = [self._evidence[c] for c in claim.citations if c in self._evidence]
        engine = [i for i in cited if i.kind == EvidenceKind.RECOMMENDATION]
        if not engine:
            return ["recommendation_not_cited"]
        expected = CANONICAL_ACTION_PHRASE.get(engine_action)
        if (
            str(engine[0].content.get("action")) != engine_action
            or expected is None
            or expected not in claim.text.lower()
            or stated - {engine_action}
        ):
            return ["recommendation_mismatch"]
        return []

    @staticmethod
    def _check_language(claim: Claim) -> list[str]:
        reasons = []
        if LEGAL_CONCLUSIONS.search(claim.text):
            reasons.append("legal_conclusion")
        if any(pattern.search(claim.text) for _, pattern in STRONG_PATTERNS):
            reasons.append("instruction_content")
        return reasons

    def verify_claim(self, claim: Claim) -> ClaimVerdict:
        try:
            reasons = [
                *self._check_citations(claim),
                *self._check_risk(claim),
                *self._check_scores(claim),
                *self._check_assertions(claim),
                *self._check_numbers(claim),
                *self._check_entities(claim),
                *self._check_recommendation(claim),
                *self._check_language(claim),
            ]
        except Exception as exc:  # fail closed on any verifier fault
            reasons = [f"verifier_error:{type(exc).__name__}"]
        return ClaimVerdict(
            claim_id=claim.claim_id,
            passed=not reasons,
            reasons=[safe_reason(r) for r in reasons],
        )

    def effective_severity(self, claim: Claim) -> Severity:
        """The severity that counts for verification, not only the one the claim reports.

        A recommendation is always high, because a wrong outcome is the costliest error. A risk
        claim is at least as severe as the signals it cites, and a signal that cannot be resolved
        is treated as high. The claim's own severity is a floor, never a ceiling.
        """
        if claim.claim_type == ClaimType.RECOMMENDATION:
            return Severity.HIGH
        severity = claim.severity
        if claim.claim_type == ClaimType.RISK:
            for signal_id in claim.signal_ids:
                signal = self._signals.get(signal_id)
                level = signal.severity if signal is not None else Severity.HIGH
                if level.rank > severity.rank:
                    severity = level
        return severity

    def verify(self, draft: NarrativeDraft) -> Narrative:
        accepted: list[Claim] = []
        removed: list[RemovedClaim] = []
        verdicts: list[ClaimVerdict] = []
        supported = 0
        high = 0
        unsupported_high = 0
        for claim in draft.claims:
            verdict = self.verify_claim(claim)
            verdicts.append(verdict)
            unsupported = is_unsupported(verdict)
            severity = self.effective_severity(claim)
            supported += int(not unsupported)
            high += int(severity == Severity.HIGH)
            if verdict.passed:
                shown = severity if claim.claim_type == ClaimType.RISK else claim.severity
                accepted.append(
                    claim
                    if shown == claim.severity
                    else claim.model_copy(update={"severity": shown})
                )
                continue
            removed.append(
                RemovedClaim(
                    claim=redact_removed(claim, severity),
                    reasons=verdict.reasons,
                    text_sha256=hashlib.sha256(claim.text.encode("utf-8")).hexdigest(),
                )
            )
            unsupported_high += int(unsupported and severity == Severity.HIGH)
        total = len(draft.claims)
        present = {c.section for c in accepted}
        report = VerificationReport(
            total_claims=total,
            accepted_claims=len(accepted),
            removed_claims=len(removed),
            citation_coverage=round(supported / total, 4) if total else 0.0,
            unsupported_high_severity=unsupported_high,
            high_severity_claims=high,
            missing_sections=[s for s in self._required if s not in present],
            verdicts=verdicts,
        )
        return Narrative(
            provider=draft.provider,
            model=draft.model,
            claims=accepted,
            removed=removed,
            report=report,
            generated_at=draft.generated_at,
            prompt_hash=draft.prompt_hash,
        )
