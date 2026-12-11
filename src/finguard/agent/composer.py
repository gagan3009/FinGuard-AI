"""Deterministic narrative composer.

This is the regression baseline: the same evidence always yields the same claims. Every claim
cites the evidence it was built from and carries structured assertions the verifier re-checks.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from finguard.controls.sanitize import WITHHELD
from finguard.domain.models import (
    Assertion,
    Claim,
    ClaimType,
    EvidenceItem,
    EvidenceKind,
    NarrativeDraft,
    NarrativeRequest,
    Severity,
)


class _Index:
    def __init__(self, items: Sequence[EvidenceItem]) -> None:
        self.items = list(items)

    def first(self, kind: EvidenceKind) -> EvidenceItem | None:
        return next((i for i in self.items if i.kind == kind), None)

    def all(self, kind: EvidenceKind) -> list[EvidenceItem]:
        return [i for i in self.items if i.kind == kind]

    def graph(self, finding_kind: str) -> list[EvidenceItem]:
        return [
            i
            for i in self.items
            if i.kind == EvidenceKind.GRAPH and i.content.get("kind") == finding_kind
        ]

    def passage(self, passage_id: str) -> EvidenceItem | None:
        return next(
            (i for i in self.all(EvidenceKind.POLICY) if i.content["passage_id"] == passage_id),
            None,
        )


def _a(item: EvidenceItem, name: str, path: str, value: Any, op: str = "eq") -> Assertion:
    return Assertion(name=name, evidence_id=item.evidence_id, path=path, value=value, op=op)


def _claim(
    section: str,
    claim_type: ClaimType,
    severity: Severity,
    text: str,
    items: Sequence[EvidenceItem],
    *,
    assertions: Sequence[Assertion] = (),
    signal_ids: Sequence[str] = (),
) -> Claim:
    return Claim(
        claim_id="",
        section=section,
        text=text,
        claim_type=claim_type,
        severity=severity,
        citations=list(dict.fromkeys(i.evidence_id for i in items)),
        signal_ids=list(signal_ids),
        assertions=list(assertions),
    )


def _first_sentence(text: str, limit: int = 220) -> str:
    sentence = re.split(r"(?<=[.!?])\s+", text.strip())[0]
    return sentence if len(sentence) <= limit else sentence[: limit - 3].rstrip() + "..."


def _recent_phrase(share: float) -> str:
    return "none of them were" if share <= 0 else f"only {share * 100:.0f}% of them were"


def _overview(ix: _Index, _: NarrativeRequest) -> list[Claim]:
    out: list[Claim] = []
    if alert := ix.first(EvidenceKind.ALERT):
        a, acct = alert.content["alert"], alert.content["account"]
        out.append(
            _claim(
                "account_overview",
                ClaimType.FACT,
                Severity.INFO,
                f"Alert {a['alert_id']} ({a['trigger_code']}, monitoring score "
                f"{a['trigger_score']:.2f}) was raised on account {a['account_id']}, which was "
                f"opened {acct['age_days']:.1f} days before the analysis date.",
                [alert],
                assertions=[
                    _a(alert, "monitoring_score", "alert.trigger_score", a["trigger_score"]),
                    _a(alert, "account_age_days", "account.age_days", acct["age_days"]),
                ],
            )
        )
    if customer := ix.first(EvidenceKind.CUSTOMER_PROFILE):
        c = customer.content
        income = c["declared_monthly_income"]
        income_text = f"{income:,.2f} USD" if income is not None else "not declared"
        text = (
            f"The account holder is in the {c['age_band']} age band, segment {c['segment']}, with "
            f"KYC status {c['kyc_status']} and a declared monthly income of {income_text}"
        )
        if c.get("occupation") and not customer.flags:
            text += f", and declares the occupation {c['occupation']}"
        out.append(
            _claim("account_overview", ClaimType.FACT, Severity.INFO, text + ".", [customer])
        )
    return out


def _activity(ix: _Index, _: NarrativeRequest) -> list[Claim]:
    summary = ix.first(EvidenceKind.TRANSACTION_SUMMARY)
    if summary is None:
        return []
    c = summary.content
    claims = [
        _claim(
            "activity",
            ClaimType.FACT,
            Severity.INFO,
            f"Over the available history the account received {c['inflow_total']:,.2f} USD in "
            f"{c['inflow_count']} inbound transactions from {c['unique_senders']} distinct senders "
            f"and sent {c['outflow_total']:,.2f} USD in {c['outflow_count']} outbound transactions.",
            [summary],
            assertions=[
                _a(summary, "inflow_total", "inflow_total", c["inflow_total"]),
                _a(summary, "outflow_total", "outflow_total", c["outflow_total"]),
            ],
        ),
        _claim(
            "activity",
            ClaimType.FACT,
            Severity.MEDIUM if c["pass_through_24h"] >= 0.5 else Severity.INFO,
            f"{c['pass_through_24h'] * 100:.1f}% of inflow value left the account within 24 hours "
            f"and {c['pass_through_72h'] * 100:.1f}% within 72 hours; the median time funds stayed "
            f"in the account was {c['median_dwell_hours']:.1f} hours.",
            [summary],
            assertions=[
                _a(summary, "pass_through_24h", "pass_through_24h", c["pass_through_24h"]),
                _a(summary, "pass_through_72h", "pass_through_72h", c["pass_through_72h"]),
            ],
        ),
    ]
    if c["top_receivers"]:
        top = c["top_receivers"][0]
        label = top["label"]
        shown = f" ({label})" if label not in (top["counterparty_id"], WITHHELD) else ""
        claims.append(
            _claim(
                "activity",
                ClaimType.FACT,
                Severity.INFO,
                f"The largest payee, {top['counterparty_id']}{shown}, received {top['amount']:,.2f} "
                f"USD, {top['share'] * 100:.1f}% of the value sent to accounts and payees.",
                [summary],
                assertions=[
                    _a(summary, "top_payee_amount", "top_receivers.0.amount", top["amount"])
                ],
            )
        )
    if c["near_threshold_count"] >= 1:
        claims.append(
            _claim(
                "activity",
                ClaimType.FACT,
                Severity.LOW,
                f"{c['near_threshold_count']} transfer(s) fell just below the review threshold of "
                f"{c['review_threshold']:,.2f} USD.",
                [summary],
                assertions=[
                    _a(
                        summary,
                        "near_threshold_count",
                        "near_threshold_count",
                        c["near_threshold_count"],
                    )
                ],
            )
        )
    return claims


def _risk(ix: _Index, _: NarrativeRequest) -> list[Claim]:
    signals = ix.all(EvidenceKind.SIGNAL)
    triggered = [s for s in signals if s.content["triggered"]]
    if not triggered:
        if not signals:
            return []
        return [
            _claim(
                "risk_indicators",
                ClaimType.MITIGATING,
                Severity.INFO,
                "None of the validated rules or the risk model triggered for this account.",
                signals,
            )
        ]
    out = []
    ranked = sorted(
        triggered,
        key=lambda s: (
            -Severity(s.content["severity"]).rank,
            -s.content["score"],
            s.content["code"],
        ),
    )
    for item in ranked:
        s = item.content
        reasons = "; ".join(f"{rc['label']}: {rc['observed']}" for rc in s["reason_codes"])
        head = (
            f"{s['name']} ({s['code']}) returned a score of {s['score']:.2f} ({s['severity']}). "
            f"Largest contributions: {reasons}."
            if s["kind"] == "model"
            else f"{s['name']} ({s['code']}) triggered with score {s['score']:.2f} "
            f"({s['severity']}). {reasons}."
        )
        out.append(
            _claim(
                "risk_indicators",
                ClaimType.RISK,
                Severity(s["severity"]),
                head,
                [item],
                assertions=[
                    _a(item, "score", "score", s["score"]),
                    _a(item, "triggered", "triggered", True),
                ],
                signal_ids=[s["signal_id"]],
            )
        )
    return out


def _network(ix: _Index, _: NarrativeRequest) -> list[Claim]:
    out: list[Claim] = []
    for item in ix.graph("community"):
        m = item.content["metrics"]
        if m["size"] <= 1:
            continue
        strong = m["size"] >= 4 and m["burst_share"] >= 0.51
        out.append(
            _claim(
                "network_context",
                ClaimType.FACT,
                Severity.MEDIUM if strong else Severity.LOW,
                f"The account belongs to a linked community of {m['size']} accounts connected "
                f"through shared devices, collector payees or transfers; "
                f"{m['accounts_in_densest_window']} of them were opened within a "
                f"{m['burst_window_days']}-day window, {m['shared_devices']} device(s) are shared "
                f"across members and {m['collector_payees']} payee(s) receive funds from several "
                "members.",
                [item],
                assertions=[_a(item, "community_size", "metrics.size", m["size"])],
            )
        )
    for item in ix.graph("opening_burst"):
        m = item.content["metrics"]
        out.append(
            _claim(
                "network_context",
                ClaimType.FACT,
                Severity.MEDIUM,
                f"{m['accounts_in_window']} of {m['community_size']} linked accounts were opened "
                f"within {m['window_days']} days, which is consistent with coordinated onboarding.",
                [item],
                assertions=[
                    _a(
                        item,
                        "accounts_in_window",
                        "metrics.accounts_in_window",
                        m["accounts_in_window"],
                    )
                ],
            )
        )
    for item in ix.graph("shared_device"):
        m = item.content["metrics"]
        out.append(
            _claim(
                "network_context",
                ClaimType.FACT,
                Severity.MEDIUM if m["opened_within_30d"] >= 1 else Severity.LOW,
                f"Device {m['device_id']} is shared with {m['linked_accounts']} other account(s), "
                f"{m['opened_within_30d']} of them opened within 30 days of this account.",
                [item],
                assertions=[
                    _a(item, "linked_accounts", "metrics.linked_accounts", m["linked_accounts"])
                ],
            )
        )
    payees = [
        i for i in ix.graph("shared_beneficiary") if i.content["metrics"]["new_payer_share"] >= 0.5
    ]
    for item in sorted(payees, key=lambda i: -i.content["metrics"]["subject_amount"])[:3]:
        m = item.content["metrics"]
        out.append(
            _claim(
                "network_context",
                ClaimType.FACT,
                Severity.MEDIUM,
                f"Payee {m['beneficiary_id']} also receives funds from {m['other_payers']} other "
                f"account(s), {m['new_payer_share'] * 100:.0f}% of which opened in the last 90 days; "
                f"this account sent it {m['subject_amount']:,.2f} USD.",
                [item],
                assertions=[_a(item, "other_payers", "metrics.other_payers", m["other_payers"])],
            )
        )
    for item in ix.graph("fund_flow"):
        m = item.content["metrics"]
        if m["downstream_paths"] < 1:
            continue
        out.append(
            _claim(
                "network_context",
                ClaimType.FACT,
                Severity.LOW if m["layering_paths"] >= 1 else Severity.INFO,
                f"{m['downstream_paths']} material onward fund-flow path(s) leave the account; the "
                f"deepest has {m['max_depth']} hop(s), {m['layering_paths']} path(s) pass through "
                f"another account, and {m['amount_to_beneficiaries']:,.2f} USD reaches "
                f"{m['terminal_beneficiaries']} distinct payee(s).",
                [item],
                assertions=[
                    _a(item, "downstream_paths", "metrics.downstream_paths", m["downstream_paths"])
                ],
            )
        )
    return out


def _policy(ix: _Index, req: NarrativeRequest) -> list[Claim]:
    wanted: list[str] = []
    for item in ix.all(EvidenceKind.SIGNAL):
        if item.content["triggered"] and item.content["code"] in req.policy_map:
            wanted.append(req.policy_map[item.content["code"]])
    for kind in ("opening_burst", "shared_device", "shared_beneficiary"):
        if kind not in req.policy_map or not ix.graph(kind):
            continue
        if kind == "shared_beneficiary" and not any(
            i.content["metrics"]["new_payer_share"] >= 0.5 for i in ix.graph(kind)
        ):
            continue
        wanted.append(req.policy_map[kind])
    if not wanted and "mitigating" in req.policy_map:
        wanted.append(req.policy_map["mitigating"])
    out = []
    for passage_id in list(dict.fromkeys(wanted))[:4]:
        item = ix.passage(passage_id)
        if item is None or item.flags:
            continue
        c = item.content
        out.append(
            _claim(
                "policy_alignment",
                ClaimType.POLICY,
                Severity.INFO,
                f"Guidance {c['passage_id']} ({c['section']}) states: "
                f"'{_first_sentence(c['text'])}'",
                [item],
            )
        )
    return out


def _mitigating(ix: _Index, _: NarrativeRequest) -> list[Claim]:
    out: list[Claim] = []
    for item in ix.all(EvidenceKind.SIGNAL):
        s = item.content
        if s["triggered"]:
            continue
        if s["kind"] == "model":
            text = (
                f"{s['name']} ({s['code']}) returned a score of {s['score']:.2f} and did not meet "
                "its decision threshold."
            )
        else:
            text = f"{s['name']} ({s['code']}) did not trigger, with score {s['score']:.2f}"
            if s["reason_codes"]:
                rc = s["reason_codes"][0]
                text += f"; {rc['label']}: {rc['observed']}"
            text += "."
        out.append(_claim("mitigating_factors", ClaimType.MITIGATING, Severity.INFO, text, [item]))
    for item in ix.graph("community"):
        if item.content["metrics"]["size"] <= 1:
            out.append(
                _claim(
                    "mitigating_factors",
                    ClaimType.MITIGATING,
                    Severity.INFO,
                    "No linked accounts were found through shared devices, payees or transfers.",
                    [item],
                )
            )
    for item in ix.graph("shared_attributes_none"):
        out.append(
            _claim(
                "mitigating_factors",
                ClaimType.MITIGATING,
                Severity.INFO,
                "No other account shares a device or payee with this account.",
                [item],
            )
        )
    commercial = [
        i
        for i in ix.graph("shared_beneficiary")
        if i.content["metrics"]["other_payers"] >= 5
        and i.content["metrics"]["new_payer_share"] < 0.2
    ]
    for item in sorted(commercial, key=lambda i: -i.content["metrics"]["other_payers"])[:2]:
        m = item.content["metrics"]
        out.append(
            _claim(
                "mitigating_factors",
                ClaimType.MITIGATING,
                Severity.INFO,
                f"Payee {m['beneficiary_id']} is also paid by {m['other_payers']} other accounts, "
                f"{_recent_phrase(m['new_payer_share'])} recently opened, which is consistent "
                "with an established commercial payee rather than a collector.",
                [item],
            )
        )
    if advisory := ix.passage("POL-ESC-001#D2"):
        out.append(
            _claim(
                "mitigating_factors",
                ClaimType.POLICY,
                Severity.INFO,
                "Indicators are probabilistic and the recommendation is advisory; policy "
                f"{advisory.content['passage_id']} states that it never replaces analyst judgement.",
                [advisory],
            )
        )
    return out


def _recommendation(ix: _Index, _: NarrativeRequest) -> list[Claim]:
    rec = ix.first(EvidenceKind.RECOMMENDATION)
    if rec is None:
        return []
    r = rec.content
    rule_id = r["decision_rule"]["passage_id"]
    out = []
    for crit in r["criteria"]:
        state = "met" if crit["met"] else "not met"
        cited = [rec, *(ix_item for eid in crit["evidence_ids"] if (ix_item := _by_id(ix, eid)))]
        out.append(
            _claim(
                "recommendation",
                ClaimType.POLICY,
                Severity.INFO,
                f"Criterion {crit['criterion_id']} ({crit['passage_id']}) is {state}: {crit['detail']}.",
                cited,
            )
        )
    met_ids = ", ".join(c["criterion_id"] for c in r["criteria"] if c["met"]) or "none"
    counts = f"{r['criteria_met']} of {r['criteria_total']} criteria are met ({met_ids})"
    texts = {
        "escalate": f"Applying the decision rule in {rule_id}, we recommend escalation: {counts}.",
        "close": f"Applying the decision rule in {rule_id}, we recommend closure: {counts}.",
        "insufficient_evidence": (
            f"Applying the decision rule in {rule_id}, the evidence is insufficient for a "
            f"recommendation: {counts}; the analyst should review the full case."
        ),
    }
    severity = {"escalate": Severity.HIGH, "insufficient_evidence": Severity.MEDIUM}.get(
        r["action"], Severity.LOW
    )
    rule_passage = ix.passage(rule_id)
    out.append(
        _claim(
            "recommendation",
            ClaimType.RECOMMENDATION,
            severity,
            texts[r["action"]],
            [rec, *([rule_passage] if rule_passage else [])],
            assertions=[
                _a(rec, "action", "action", r["action"]),
                _a(rec, "criteria_met", "criteria_met", r["criteria_met"]),
            ],
        )
    )
    return out


def _by_id(ix: _Index, evidence_id: str) -> EvidenceItem | None:
    return next((i for i in ix.items if i.evidence_id == evidence_id), None)


BUILDERS = {
    "account_overview": _overview,
    "activity": _activity,
    "risk_indicators": _risk,
    "network_context": _network,
    "policy_alignment": _policy,
    "mitigating_factors": _mitigating,
    "recommendation": _recommendation,
}


class DeterministicModelProvider:
    """Composes the narrative from templates. Identical evidence yields identical claims."""

    name = "deterministic"
    model = None

    def compose_narrative(self, request: NarrativeRequest) -> NarrativeDraft:
        ix = _Index(request.evidence)
        claims: list[Claim] = []
        for section in request.sections:
            builder = BUILDERS.get(section.key)
            if builder:
                claims.extend(builder(ix, request))
        numbered = [
            c.model_copy(update={"claim_id": f"CL-{n:02d}"}) for n, c in enumerate(claims, 1)
        ]
        generated_at = max((i.retrieved_at for i in request.evidence), default=None)
        if generated_at is None:
            raise ValueError("Cannot compose a narrative without evidence")
        return NarrativeDraft(
            provider=self.name,
            model=None,
            claims=numbered,
            prompt_hash=None,
            generated_at=generated_at,
        )
