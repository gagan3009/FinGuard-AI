"""Evidence report export: a self-contained, source-attributed view of a case."""

from __future__ import annotations

import html
from collections.abc import Sequence

from finguard.domain.models import AuditEvent, Case, Claim

SECTION_TITLES = {
    "account_overview": "Account and customer context",
    "activity": "Transaction activity",
    "risk_indicators": "Risk indicators",
    "network_context": "Network and relationship context",
    "policy_alignment": "Policy and typology alignment",
    "mitigating_factors": "Mitigating factors and limits",
    "recommendation": "Recommendation for analyst review",
}


def _by_section(claims: Sequence[Claim]) -> dict[str, list[Claim]]:
    grouped: dict[str, list[Claim]] = {}
    for claim in claims:
        grouped.setdefault(claim.section, []).append(claim)
    return grouped


def _cites(claim: Claim) -> str:
    return " ".join(f"[{c}]" for c in claim.citations)


def render_markdown(case: Case, audit: Sequence[AuditEvent] = ()) -> str:
    """Render the case as Markdown. Every statement shows the evidence it cites."""
    lines = [f"# Case {case.case_id}", ""]
    lines += [
        f"* Alert: {case.alert_id}",
        f"* Account: {case.account_id}",
        f"* Status: {case.status.value}",
        f"* Data: {'synthetic' if case.synthetic else 'non-synthetic'}",
        f"* Playbook: {case.playbook_id} {case.playbook_version} (sha256 {case.playbook_hash[:12]})",
        f"* Evidence bundle hash: {case.evidence_bundle_hash[:16]}",
        "",
    ]
    if case.failure_reason:
        lines += [f"The investigation failed: {case.failure_reason}", ""]
        return "\n".join(lines) + "\n"
    rec = case.recommendation
    if rec is not None:
        lines += [
            "## Recommendation (advisory)",
            "",
            f"{rec.action.value} with {rec.confidence} confidence: "
            f"{rec.criteria_met} of {rec.criteria_total} criteria met.",
            "",
        ]
        for c in rec.criteria:
            lines.append(f"* {c.criterion_id} {'met' if c.met else 'not met'}: {c.detail}")
        lines.append("")
    if case.narrative is not None:
        report = case.narrative.report
        lines += [
            "## Narrative",
            "",
            f"Composed by {case.narrative.provider}. {report.accepted_claims} of {report.total_claims} "
            f"claims passed verification; citation coverage {report.citation_coverage:.0%}.",
            "",
        ]
        for section, claims in _by_section(case.narrative.claims).items():
            lines += [f"### {SECTION_TITLES.get(section, section)}", ""]
            lines += [f"* {c.text} {_cites(c)}" for c in claims]
            lines.append("")
        if case.narrative.removed:
            lines += ["## Claims removed by the verifier", ""]
            lines += [
                f"* {r.claim.claim_id} removed ({', '.join(r.reasons)})"
                for r in case.narrative.removed
            ]
            lines.append("")
    lines += ["## Evidence", ""]
    lines += [
        f"* {e.evidence_id} {e.kind.value}: {e.title} (tool {e.tool}, hash {e.content_hash[:12]})"
        + (f" flags: {', '.join(e.flags)}" if e.flags else "")
        for e in case.evidence
    ]
    lines.append("")
    if case.decision is not None:
        d = case.decision
        lines += [
            "## Decision",
            "",
            f"{d.action.value} by {d.decided_by} at {d.decided_at.isoformat()}.",
            "",
            f"Rationale: {d.rationale}",
            "",
        ]
    if audit:
        lines += ["## Audit trail", ""]
        lines += [f"* {e.seq} {e.ts.isoformat()} {e.actor} {e.action} {e.hash[:12]}" for e in audit]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_html(case: Case, audit: Sequence[AuditEvent] = ()) -> str:
    """Render the case as a standalone HTML document with escaped content."""
    esc = html.escape
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        f"<title>Case {esc(case.case_id)}</title>",
        "<style>body{font-family:system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem}"
        "code{background:#eef;padding:0 .25rem}</style></head><body>",
        f"<h1>Case {esc(case.case_id)}</h1>",
        f"<p>Alert {esc(case.alert_id)}, account {esc(case.account_id)}, status "
        f"<strong>{esc(case.status.value)}</strong></p>",
    ]
    if case.recommendation is not None:
        rec = case.recommendation
        parts.append(
            f"<h2>Recommendation (advisory)</h2><p>{esc(rec.action.value)}: {rec.criteria_met} of "
            f"{rec.criteria_total} criteria met.</p>"
        )
    if case.narrative is not None:
        parts.append("<h2>Narrative</h2>")
        for section, claims in _by_section(case.narrative.claims).items():
            parts.append(f"<h3>{esc(SECTION_TITLES.get(section, section))}</h3><ul>")
            for c in claims:
                cites = " ".join(f"<code>{esc(x)}</code>" for x in c.citations)
                parts.append(f"<li>{esc(c.text)} {cites}</li>")
            parts.append("</ul>")
    parts.append("<h2>Evidence</h2><ul>")
    parts += [
        f"<li><code>{esc(e.evidence_id)}</code> {esc(e.kind.value)}: {esc(e.title)}</li>"
        for e in case.evidence
    ]
    parts.append("</ul>")
    if case.decision is not None:
        d = case.decision
        parts.append(
            f"<h2>Decision</h2><p>{esc(d.action.value)} by {esc(d.decided_by)}.</p>"
            f"<p>{esc(d.rationale)}</p>"
        )
    if audit:
        parts.append("<h2>Audit trail</h2><ul>")
        parts += [f"<li>{e.seq} {esc(e.action)} by {esc(e.actor)}</li>" for e in audit]
        parts.append("</ul>")
    parts.append("</body></html>")
    return "".join(parts)
